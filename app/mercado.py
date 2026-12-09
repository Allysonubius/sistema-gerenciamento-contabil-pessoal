"""O mercado de hoje: Selic, CDI, IPCA e os títulos do Tesouro Direto.

Fontes públicas e oficiais, sem cadastro nem token:

- Banco Central (SGS): Selic meta (série 432), CDI diário (12), IPCA acumulado
  em 12 meses (13522).
- Tesouro Transparente: a planilha de preços e taxas do Tesouro Direto. Ela tem
  o histórico inteiro (~15 MB), mas o pregão mais recente vem nas primeiras
  linhas: a leitura para assim que a data muda — alguns KB, não o arquivo todo.

Nada do usuário sai daqui: só as perguntas "qual é a taxa de hoje". O
resultado fica guardado no banco, e a consulta se repete uma vez por dia; sem
internet, vale a última que deu certo.

Isto é informação de mercado, não recomendação: o programa mostra as taxas e
faz as contas; a decisão de onde aplicar é de quem usa.
"""
from __future__ import annotations

import csv
import encodings.idna  # noqa: F401 - carregado já, não na primeira consulta
import http.client  # noqa: F401
import io
import json
import logging
import ssl  # noqa: F401
import urllib.error
import urllib.request
from datetime import date, datetime

from app import db
from app.config import APP_VERSION

URL_SGS = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados/ultimos/1?formato=json"
RECURSO_TESOURO = "796d2059-14e9-44e3-80c9-2d9e30b405c1"
# API do portal (CKAN): diz quando os dados foram publicados e onde estão.
URL_TESOURO_API = ("https://www.tesourotransparente.gov.br/ckan/api/3/action/resource_show"
                   f"?id={RECURSO_TESOURO}")
URL_TESOURO = ("https://www.tesourotransparente.gov.br/ckan/dataset/"
               "df56aa42-484a-4a59-8184-7676580c81e3/resource/"
               f"{RECURSO_TESOURO}/download/PrecoTaxaTesouroDireto.csv")
SERIES = {"selic": 432, "cdi_dia": 12, "ipca_12m": 13522}
TEMPO_LIMITE_S = 25
CHAVE_CACHE = "mercado_cache"

# Títulos que o Tesouro Direto não vende mais (só aparecem no histórico).
FORA_DE_VENDA = ("IGPM",)


def _abrir(url: str):
    requisicao = urllib.request.Request(url)
    requisicao.add_header("User-Agent", f"SistemaContabil/{APP_VERSION}")
    requisicao.add_header("Accept", "application/json, text/csv, */*")
    return urllib.request.urlopen(requisicao, timeout=TEMPO_LIMITE_S)


def _numero(texto: str) -> float:
    return float(str(texto).strip().replace(".", "").replace(",", ".")) \
        if "," in str(texto) else float(texto)


def _data_br(texto: str) -> str:
    dia, mes, ano = texto.strip().split("/")
    return f"{ano}-{mes}-{dia}"


def consultar_indices() -> dict:
    """Selic meta, CDI anualizado e IPCA em 12 meses, em % ao ano."""
    saida = {}
    for nome, codigo in SERIES.items():
        with _abrir(URL_SGS.format(codigo=codigo)) as resposta:
            dados = json.loads(resposta.read())
        ultimo = dados[-1]
        saida[nome] = _numero(ultimo["valor"])
        saida[f"{nome}_data"] = _data_br(ultimo["data"])
    # O CDI do SGS vem ao dia (% a.d.); anualizado em 252 dias úteis.
    saida["cdi"] = round(((1 + saida.pop("cdi_dia") / 100) ** 252 - 1) * 100, 2)
    saida["cdi_data"] = saida.pop("cdi_dia_data")
    return saida


def publicacao_tesouro() -> dict:
    """Pergunta à API do portal quando as taxas foram publicadas e onde estão."""
    with _abrir(URL_TESOURO_API) as resposta:
        dados = json.loads(resposta.read())
    recurso = dados.get("result") or {}
    return {"atualizado_em": str(recurso.get("last_modified") or ""),
            "url": str(recurso.get("url") or URL_TESOURO)}


def consultar_tesouro(hoje: str | None = None, url: str | None = None) -> dict:
    """Os títulos à venda no pregão mais recente, com a taxa de compra."""
    hoje = hoje or date.today().isoformat()
    titulos, data_base = [], None
    with _abrir(url or URL_TESOURO) as resposta:
        texto = io.TextIOWrapper(resposta, encoding="latin-1", newline="")
        leitor = csv.reader(texto, delimiter=";")
        cabecalho = [c.strip() for c in next(leitor)]
        indice = {nome: cabecalho.index(nome) for nome in (
            "Tipo Titulo", "Data Vencimento", "Data Base", "Taxa Compra Manha",
            "PU Compra Manha")}
        for linha in leitor:
            if not linha or len(linha) < len(cabecalho):
                continue
            base = _data_br(linha[indice["Data Base"]])
            if data_base is None:
                data_base = base
            elif base != data_base:
                break                    # acabou o pregão mais recente: para de ler
            tipo = linha[indice["Tipo Titulo"]].strip()
            vencimento = _data_br(linha[indice["Data Vencimento"]])
            pu = _numero(linha[indice["PU Compra Manha"]] or "0")
            if vencimento <= hoje or pu <= 0 or any(f in tipo for f in FORA_DE_VENDA):
                continue
            titulos.append({"tipo": tipo, "vencimento": vencimento,
                            "taxa": _numero(linha[indice["Taxa Compra Manha"]]),
                            "pu": pu})
    titulos.sort(key=lambda t: (t["tipo"], t["vencimento"]))
    return {"data_base": data_base, "titulos": titulos}


def buscar(anterior: dict | None = None) -> dict:
    """Só a parte de rede — pode rodar fora da linha principal (não toca no banco).

    O Tesouro só é lido de novo quando a API do portal diz que houve
    publicação nova desde a consulta ``anterior``.
    """
    anterior = anterior or {}
    publicacao = publicacao_tesouro()
    tesouro = anterior.get("tesouro")
    if not tesouro or anterior.get("tesouro_publicado_em") != publicacao["atualizado_em"]:
        tesouro = consultar_tesouro(url=publicacao["url"])
    return {"indices": consultar_indices(), "tesouro": tesouro,
            "tesouro_publicado_em": publicacao["atualizado_em"],
            "consultado_em": datetime.now().isoformat(timespec="seconds")}


def salvar(dados: dict) -> None:
    db.set_config(CHAVE_CACHE, json.dumps(dados, ensure_ascii=False))


ERROS_DE_REDE = (urllib.error.URLError, OSError, TimeoutError, ValueError, KeyError,
                 IndexError, StopIteration)


def consultar() -> dict:
    """Consulta tudo e guarda. Levanta erro se a rede falhar."""
    dados = buscar(guardado())
    salvar(dados)
    return dados


def guardado() -> dict | None:
    """A última consulta que deu certo, ou None se nunca houve."""
    bruto = db.get_config(CHAVE_CACHE, "")
    if not bruto:
        return None
    try:
        return json.loads(bruto)
    except ValueError:
        return None


def esta_em_dia(dados: dict | None = None, hoje: str | None = None) -> bool:
    """A consulta guardada é de hoje?"""
    dados = dados if dados is not None else guardado()
    hoje = hoje or date.today().isoformat()
    return bool(dados) and str(dados.get("consultado_em", ""))[:10] == hoje


def atualizar_se_preciso(forcar: bool = False) -> tuple[dict | None, str]:
    """Consulta se a guardada não for de hoje. Devolve (dados, motivo da falha)."""
    if not forcar and esta_em_dia():
        return guardado(), ""
    try:
        return consultar(), ""
    except ERROS_DE_REDE as erro:
        logging.info("Consulta ao mercado falhou: %s", erro)
        return guardado(), f"Não consegui consultar agora ({erro}). Mostrando a última consulta."
