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
import socket
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

from app import db
from app.config import APP_VERSION

URL_SGS = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{codigo}/dados"
RECURSO_TESOURO = "796d2059-14e9-44e3-80c9-2d9e30b405c1"
# API do portal (CKAN): diz quando os dados foram publicados e onde estão.
URL_TESOURO_API = ("https://www.tesourotransparente.gov.br/ckan/api/3/action/resource_show"
                   f"?id={RECURSO_TESOURO}")
URL_TESOURO = ("https://www.tesourotransparente.gov.br/ckan/dataset/"
               "df56aa42-484a-4a59-8184-7676580c81e3/resource/"
               f"{RECURSO_TESOURO}/download/PrecoTaxaTesouroDireto.csv")
SERIES = {"selic": 432, "cdi_dia": 12, "ipca_12m": 13522}
SERIE_IPCA_MENSAL = 433
ROTULOS = {"selic": "Selic", "cdi_dia": "CDI", "ipca_12m": "IPCA"}
TEMPO_LIMITE_S = 25
TENTATIVAS = 2                       # por endereço, só para erros passageiros
ESPERA_ENTRE_TENTATIVAS_S = 1.5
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


class FalhaNaConsulta(Exception):
    """Nenhum caminho deu certo; a mensagem já vem em português."""


def explicar_erro(erro: BaseException, fonte: str = "") -> str:
    """O erro técnico, dito como a pessoa entende."""
    de = f" ({fonte})" if fonte else ""
    if isinstance(erro, FalhaNaConsulta):
        return str(erro)
    if isinstance(erro, FileNotFoundError) and "_MEI" in str(erro):
        return ("Os arquivos internos do programa sumiram enquanto ele estava aberto."
                " Feche o programa (também pelo ícone perto do relógio) e abra de novo.")
    if isinstance(erro, urllib.error.HTTPError):
        if erro.code == 304:
            return f"O servidor{de} respondeu sem os dados (304)."
        if erro.code == 429:
            return f"O servidor{de} pediu para esperar um pouco antes de consultar de novo."
        if erro.code >= 500:
            return f"O servidor{de} está com problema agora (erro {erro.code})."
        return f"O servidor{de} recusou a consulta (erro {erro.code})."
    motivo = getattr(erro, "reason", erro)
    if isinstance(motivo, (TimeoutError, socket.timeout)) or "timed out" in str(motivo).lower():
        return f"O servidor{de} não respondeu em {TEMPO_LIMITE_S} segundos."
    if isinstance(motivo, socket.gaierror) or "getaddrinfo" in str(motivo).lower():
        return "Sem internet agora (o endereço não foi encontrado)."
    if "certificate" in str(motivo).lower() or isinstance(motivo, ssl.SSLError):
        return f"A conexão segura{de} foi recusada."
    if isinstance(erro, (ValueError, KeyError, IndexError, StopIteration)):
        return f"O servidor{de} respondeu num formato inesperado."
    return f"Falha de rede{de}: {motivo}"


def _passageiro(erro: BaseException) -> bool:
    if isinstance(erro, urllib.error.HTTPError):
        return erro.code in (408, 429) or erro.code >= 500
    return isinstance(erro, (urllib.error.URLError, TimeoutError, socket.timeout,
                             ConnectionError))


def _json_de(urls: list[str]):
    """O primeiro endereço que responder com uma lista não vazia.

    304 sem pedido condicional é defeito do servidor — acontece no SGS numa
    série de cada vez —, então vai direto para o próximo endereço. Erros
    passageiros (servidor fora, demora) ganham mais uma tentativa.
    """
    ultimo_erro: BaseException | None = None
    for url in urls:
        for tentativa in range(TENTATIVAS):
            try:
                with _abrir(url) as resposta:
                    dados = json.loads(resposta.read())
                if isinstance(dados, list) and dados:
                    return dados
                raise ValueError("resposta vazia")
            except (urllib.error.URLError, OSError, ValueError) as erro:
                ultimo_erro = erro
                if _passageiro(erro) and tentativa + 1 < TENTATIVAS:
                    time.sleep(ESPERA_ENTRE_TENTATIVAS_S)
                    continue
                break
    raise ultimo_erro or ValueError("sem endereços")


def _enderecos_sgs(codigo: int, hoje: date) -> list[str]:
    base = URL_SGS.format(codigo=codigo)
    desde = (hoje - timedelta(days=430)).strftime("%d/%m/%Y")
    return [f"{base}/ultimos/1?formato=json", f"{base}/ultimos/2?formato=json",
            f"{base}?formato=json&dataInicial={desde}"]


def _ipca_12m_pela_serie_mensal(hoje: date) -> tuple[float, str]:
    """Plano B do IPCA em 12 meses: compõe os últimos 12 meses da série mensal."""
    dados = _json_de(_enderecos_sgs(SERIE_IPCA_MENSAL, hoje)[2:])[-12:]
    if len(dados) < 12:
        raise ValueError("menos de 12 meses de IPCA")
    acumulado = 1.0
    for mes in dados:
        acumulado *= 1 + _numero(mes["valor"]) / 100
    return round((acumulado - 1) * 100, 2), _data_br(dados[-1]["data"])


def consultar_indices(anterior: dict | None = None, avisos: list | None = None,
                      hoje: date | None = None) -> dict:
    """Selic meta, CDI anualizado e IPCA em 12 meses, em % ao ano.

    Cada índice é buscado por conta própria: se um falhar por todos os
    caminhos, fica o valor da consulta ``anterior`` (com um aviso em
    ``avisos``), e os outros seguem atualizados. Sem valor anterior, falha.
    """
    hoje = hoje or date.today()
    anterior = anterior or {}
    avisos = avisos if avisos is not None else []
    saida = {}
    for nome, codigo in SERIES.items():
        try:
            ultimo = _json_de(_enderecos_sgs(codigo, hoje))[-1]
            saida[nome] = _numero(ultimo["valor"])
            saida[f"{nome}_data"] = _data_br(ultimo["data"])
            continue
        except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError) as erro:
            falha = erro
        if nome == "ipca_12m":
            try:
                saida[nome], saida[f"{nome}_data"] = _ipca_12m_pela_serie_mensal(hoje)
                continue
            except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError):
                pass
        chave = "cdi" if nome == "cdi_dia" else nome
        if chave in anterior:
            avisos.append(f"{ROTULOS[nome]}: mantido o valor da consulta anterior —"
                          f" {explicar_erro(falha, 'Banco Central')}")
            if nome == "cdi_dia":
                saida["cdi_pronto"] = anterior["cdi"]
                saida["cdi_dia_data"] = anterior.get("cdi_data", "")
            else:
                saida[nome] = anterior[nome]
                saida[f"{nome}_data"] = anterior.get(f"{nome}_data", "")
            continue
        raise FalhaNaConsulta(f"{ROTULOS[nome]}: {explicar_erro(falha, 'Banco Central')}")
    # O CDI do SGS vem ao dia (% a.d.); anualizado em 252 dias úteis.
    if "cdi_pronto" in saida:
        saida["cdi"] = saida.pop("cdi_pronto")
    else:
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
    avisos: list[str] = []
    tesouro = anterior.get("tesouro")
    publicado_em = anterior.get("tesouro_publicado_em", "")
    try:
        publicacao = publicacao_tesouro()
        if not tesouro or publicado_em != publicacao["atualizado_em"]:
            tesouro = consultar_tesouro(url=publicacao["url"])
            publicado_em = publicacao["atualizado_em"]
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError,
            StopIteration) as erro:
        if not tesouro:
            raise FalhaNaConsulta(f"Tesouro Direto: {explicar_erro(erro, 'Tesouro')}") from erro
        avisos.append("Tesouro Direto: mantidas as taxas da consulta anterior —"
                      f" {explicar_erro(erro, 'Tesouro')}")
        tesouro_antigo = explicar_erro(erro, "Tesouro")
    else:
        tesouro_antigo = ""
    antes = len(avisos)
    indices = consultar_indices(anterior.get("indices"), avisos)
    if tesouro_antigo and len(avisos) - antes == len(SERIES):
        # Nada veio novo: não é uma consulta de agora, é a anterior repetida.
        # Falha, para a anterior continuar com a data verdadeira dela.
        raise FalhaNaConsulta(tesouro_antigo)
    return {"indices": indices, "tesouro": tesouro, "tesouro_publicado_em": publicado_em,
            "avisos": avisos, "consultado_em": datetime.now().isoformat(timespec="seconds")}


def salvar(dados: dict) -> None:
    db.set_config(CHAVE_CACHE, json.dumps(dados, ensure_ascii=False))


ERROS_DE_REDE = (FalhaNaConsulta, urllib.error.URLError, OSError, TimeoutError, ValueError,
                 KeyError, IndexError, StopIteration)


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
        return guardado(), (f"Não consegui consultar agora: {explicar_erro(erro)}"
                            " Mostrando a última consulta.")
