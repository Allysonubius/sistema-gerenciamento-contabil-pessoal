"""Investimentos: taxas do dia sozinhas, comparativo no prazo, o mês e o longo prazo.

A rede é simulada: os testes nunca saem para a internet.
"""
from __future__ import annotations

import importlib
import io
import json
import socket
import urllib.error

import pytest

# Os módulos de app são importados só depois do fixture `sistema` (que troca o
# banco pelo temporário): importados no topo, falariam com o banco real.
mercado = planejamento = None


@pytest.fixture(autouse=True)
def _modulos(sistema):
    global mercado, planejamento
    mercado = importlib.import_module("app.mercado")
    planejamento = importlib.import_module("app.planejamento")
    yield

CSV = (
    "Tipo Titulo;Data Vencimento;Data Base;Taxa Compra Manha;Taxa Venda Manha;"
    "PU Compra Manha;PU Venda Manha;PU Base Manha\n"
    "Tesouro Selic;01/03/2031;08/12/2026;0,12;0,13;20366,01;20346,97;20346,97\n"
    "Tesouro Prefixado;01/01/2029;08/12/2026;14,12;14,24;763,43;760,00;760,00\n"
    "Tesouro Prefixado;01/01/2032;08/12/2026;14,61;14,73;503,50;500,00;500,00\n"
    "Tesouro IPCA+;15/05/2035;08/12/2026;7,62;7,74;2587,79;2580,00;2580,00\n"
    "Tesouro Educa+;15/12/2030;08/12/2026;7,17;7,29;3414,34;3400,00;3400,00\n"
    "Tesouro Prefixado;01/01/2020;08/12/2026;10,00;10,10;999,00;998,00;998,00\n"
    "Tesouro IGPM+ com Juros Semestrais;01/01/2031;08/12/2026;6,00;6,10;5000,00;1;1\n"
    "Tesouro Selic;01/03/2031;05/12/2026;0,11;0,12;20300,00;20290,00;20290,00\n"
)
SGS = {433: [{"data": f"01/{m:02d}/2026", "valor": "0.38"} for m in range(1, 13)],
       432: [{"data": "09/12/2026", "valor": "13.75"}],
       12: [{"data": "08/12/2026", "valor": "0.050788"}],
       13522: [{"data": "01/10/2026", "valor": "4.63"}]}


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


@pytest.fixture()
def rede(monkeypatch, _modulos):
    """Responde como as fontes oficiais; conta o que foi pedido."""
    pedidos = []
    # sgs_304: séries que dão 304 em "ultimos/1"; sgs_fora: séries que falham
    # por qualquer caminho; tesouro_fora: o portal do Tesouro não responde;
    # passageiro: quantos 503 dar antes de responder.
    estado = {"publicado": "2026-12-09T10:21:14", "falhar": False, "sgs_304": set(),
              "sgs_fora": set(), "tesouro_fora": False, "passageiro": 0}

    def http(codigo):
        return urllib.error.HTTPError("u", codigo, "erro", {}, None)

    def abrir(url):
        pedidos.append(url)
        if estado["falhar"]:
            raise urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        if estado["passageiro"]:
            estado["passageiro"] -= 1
            raise http(503)
        if "resource_show" in url or url.endswith(".csv"):
            if estado["tesouro_fora"]:
                raise http(503)
            if "resource_show" in url:
                return _Resposta(json.dumps({"result": {
                    "last_modified": estado["publicado"],
                    "url": "https://exemplo/taxas.csv"}}).encode())
            return _Resposta(CSV.encode("latin-1"))
        codigo = int(url.split("bcdata.sgs.")[1].split("/")[0])
        if codigo in estado["sgs_fora"]:
            raise http(304)
        if codigo in estado["sgs_304"] and "ultimos/1?" in url:
            raise http(304)
        return _Resposta(json.dumps(SGS[codigo]).encode())

    monkeypatch.setattr(mercado, "_abrir", abrir)
    monkeypatch.setattr(mercado, "ESPERA_ENTRE_TENTATIVAS_S", 0)
    return pedidos, estado


# --------------------------------------------------------------------------- #
# Mercado
# --------------------------------------------------------------------------- #
def test_indices_do_banco_central(rede):
    indices = mercado.consultar_indices()
    assert indices["selic"] == 13.75
    assert indices["ipca_12m"] == 4.63
    assert indices["cdi"] == pytest.approx(13.65, abs=0.02), "CDI diário anualizado em 252"
    assert indices["selic_data"] == "2026-12-09"


def test_tesouro_le_so_o_ultimo_pregao_e_o_que_esta_a_venda(rede):
    tesouro = mercado.consultar_tesouro(hoje="2026-12-09")
    assert tesouro["data_base"] == "2026-12-08"
    tipos = {(t["tipo"], t["vencimento"]) for t in tesouro["titulos"]}
    assert ("Tesouro Selic", "2031-03-01") in tipos
    assert ("Tesouro Prefixado", "2020-01-01") not in tipos, "já vencido"
    assert not any("IGPM" in t[0] for t in tipos), "fora de venda"
    selic = next(t for t in tesouro["titulos"] if t["tipo"] == "Tesouro Selic")
    assert selic["taxa"] == 0.12, "o pregão anterior (0,11) não é lido"


def test_consulta_guarda_e_vale_pelo_dia(sistema, rede):
    pedidos, _estado = rede
    dados, falha = mercado.atualizar_se_preciso()
    assert falha == "" and dados["tesouro"]["titulos"]
    assert mercado.esta_em_dia()
    antes = len(pedidos)

    mercado.atualizar_se_preciso()
    assert len(pedidos) == antes, "já consultou hoje: não vai à rede"


def test_tesouro_so_e_relido_quando_a_api_diz_que_mudou(sistema, rede):
    pedidos, estado = rede
    mercado.consultar()
    pedidos.clear()
    mercado.consultar()
    assert not any(p.endswith(".csv") for p in pedidos), "mesma publicação: só a API"

    estado["publicado"] = "2026-12-10T10:00:00"
    pedidos.clear()
    mercado.consultar()
    assert any(p.endswith(".csv") for p in pedidos)


def test_sem_internet_fica_a_ultima_consulta(sistema, rede):
    _pedidos, estado = rede
    mercado.consultar()
    estado["falhar"] = True

    dados, falha = mercado.atualizar_se_preciso(forcar=True)
    assert dados is not None and dados["tesouro"]["titulos"]
    assert "Não consegui" in falha


# --------------------------------------------------------------------------- #
# Quando algo dá errado
# --------------------------------------------------------------------------- #
def test_304_do_banco_central_tenta_outro_caminho(rede):
    """O SGS às vezes responde 304 sem ter sido perguntado — numa série só."""
    _pedidos, estado = rede
    estado["sgs_304"] = {13522}
    avisos = []
    indices = mercado.consultar_indices(avisos=avisos)
    assert indices["ipca_12m"] == 4.63
    assert avisos == [], "achou o dado por outro caminho: nada a avisar"


def test_ipca_cai_para_a_serie_mensal(rede):
    _pedidos, estado = rede
    estado["sgs_fora"] = {13522}
    indices = mercado.consultar_indices()
    assert indices["ipca_12m"] == pytest.approx(((1.0038 ** 12) - 1) * 100, abs=0.01)


def test_indice_fora_mantem_o_anterior_e_avisa(rede):
    _pedidos, estado = rede
    estado["sgs_fora"] = {432}
    avisos = []
    indices = mercado.consultar_indices({"selic": 12.5, "selic_data": "2026-12-01"}, avisos)
    assert indices["selic"] == 12.5 and indices["cdi"] > 0
    assert len(avisos) == 1 and avisos[0].startswith("Selic: mantido")
    assert "304" in avisos[0] and "HTTP Error" not in avisos[0]


def test_indice_fora_sem_anterior_falha_com_mensagem_clara(rede):
    _pedidos, estado = rede
    estado["sgs_fora"] = {432}
    with pytest.raises(mercado.FalhaNaConsulta, match="^Selic: "):
        mercado.consultar_indices()


def test_tesouro_fora_mantem_as_taxas_e_atualiza_os_indices(sistema, rede):
    _pedidos, estado = rede
    mercado.consultar()
    estado["tesouro_fora"] = True
    dados = mercado.buscar(mercado.guardado())
    assert dados["tesouro"]["titulos"], "as taxas anteriores continuam"
    assert any(a.startswith("Tesouro Direto: mantidas") for a in dados["avisos"])
    assert dados["indices"]["selic"] == 13.75


def test_erro_passageiro_ganha_outra_tentativa(rede):
    _pedidos, estado = rede
    estado["passageiro"] = 1                 # um 503, depois responde
    assert mercado.consultar_indices()["selic"] == 13.75


@pytest.mark.parametrize("erro, trecho", [
    (urllib.error.HTTPError("u", 304, "x", {}, None), "sem os dados"),
    (urllib.error.HTTPError("u", 503, "x", {}, None), "com problema agora"),
    (urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed")), "Sem internet"),
    (urllib.error.URLError(TimeoutError("timed out")), "não respondeu"),
    (FileNotFoundError(2, "No such file", r"C:\Temp\_MEI123\base_library.zip"),
     "Feche o programa"),
])
def test_erros_ditos_em_portugues(erro, trecho):
    texto = mercado.explicar_erro(erro, "Banco Central")
    assert trecho in texto
    assert "Errno" not in texto and "HTTP Error" not in texto


def test_sem_internet_diz_sem_internet(sistema, rede):
    _pedidos, estado = rede
    mercado.consultar()
    estado["falhar"] = True
    antes = mercado.guardado()["consultado_em"]
    _dados, falha = mercado.atualizar_se_preciso(forcar=True)
    assert "Sem internet" in falha
    assert mercado.guardado()["consultado_em"] == antes, \
        "nada veio novo: a consulta guardada mantém a data verdadeira"


def test_tela_nunca_fica_presa_em_consultando(sistema, contas, rede, raiz_tk, monkeypatch):
    """Um erro inesperado na linha da rede vira mensagem, não tela travada."""
    modulo = importlib.reload(importlib.import_module("app.ui.investir"))
    monkeypatch.setattr(modulo.mercado, "buscar",
                        lambda _a: (_ for _ in ()).throw(RuntimeError("inesperado")))
    tela = modulo.Investir(raiz_tk, AppFalso())
    try:
        tela.atualizar_mercado(forcar=True)
        for _ in range(200):
            raiz_tk.update()
            if not tela._buscando:
                break
            import time
            time.sleep(0.02)
        assert not tela._buscando
        assert "Não consegui consultar agora" in tela.lbl_status.cget("text")
    finally:
        tela.destroy()


# --------------------------------------------------------------------------- #
# Contas
# --------------------------------------------------------------------------- #
def test_simulacao_com_ir_aporte_a_aporte():
    r = planejamento.simular(1000.0, 12, 12.0, "regressivo")
    assert r["aportado"] == 12000.0
    assert r["bruto"] == pytest.approx(12766.5, abs=0.5)
    # O primeiro aporte paga 20% (360 dias); o último, 22,5% sobre quase nada.
    assert 0.20 * (r["bruto"] - 12000) < r["imposto"] < 0.225 * (r["bruto"] - 12000)
    isento = planejamento.simular(1000.0, 12, 12.0, "isento")
    assert isento["imposto"] == 0 and isento["liquido"] == isento["bruto"]


def test_custodia_e_inflacao():
    sem = planejamento.simular(500.0, 24, 10.0, "isento")
    com = planejamento.simular(500.0, 24, 10.0, "isento", custodia_anual_pct=0.2,
                               inflacao_anual_pct=5.0)
    assert com["custodia"] > 0 and com["bruto"] < sem["bruto"]
    assert com["liquido_hoje"] < com["liquido"], "dinheiro de hoje desconta a inflação"


@pytest.mark.parametrize("dias, aliquota", [(1, 0.225), (180, 0.225), (181, 0.20),
                                            (360, 0.20), (720, 0.175), (721, 0.15)])
def test_tabela_regressiva(dias, aliquota):
    assert planejamento.aliquota_ir(dias) == aliquota


def test_aporte_necessario_bate_a_meta():
    aporte = planejamento.aporte_necessario(100000.0, 60, 10.0, 5000.0)
    chega = planejamento.simular(aporte, 60, 10.0, "isento", 0.0, 5000.0)["bruto"]
    assert chega == pytest.approx(100000.0, abs=1.0)
    assert planejamento.aporte_necessario(1000.0, 12, 10.0, 5000.0) == 0.0


def dados_mercado():
    return {"indices": {"selic": 13.75, "cdi": 13.65, "ipca_12m": 4.63},
            "tesouro": {"data_base": "2026-12-08", "titulos": [
                {"tipo": "Tesouro Selic", "vencimento": "2031-03-01", "taxa": 0.12, "pu": 1},
                {"tipo": "Tesouro Prefixado", "vencimento": "2029-01-01", "taxa": 14.12,
                 "pu": 1},
                {"tipo": "Tesouro Prefixado", "vencimento": "2032-01-01", "taxa": 14.61,
                 "pu": 1},
                {"tipo": "Tesouro IPCA+", "vencimento": "2035-05-15", "taxa": 7.62, "pu": 1},
                {"tipo": "Tesouro Educa+", "vencimento": "2030-12-15", "taxa": 7.17, "pu": 1},
            ]}}


def test_comparativo_ordenado_e_com_avisos(sistema):
    linhas = planejamento.comparativo(dados_mercado(), 500.0, 24, hoje="2026-12-09")
    nomes = [l["opcao"] for l in linhas]

    assert [l["liquido"] for l in linhas] == sorted((l["liquido"] for l in linhas),
                                                     reverse=True)
    assert not any("Educa+" in n for n in nomes), "pago em parcelas: fora da conta"
    assert "Tesouro Prefixado 2029" in nomes, "o que vence mais perto do fim do prazo"
    assert "Poupança" in nomes and any(n.startswith("CDB") for n in nomes)
    ipca = next(l for l in linhas if l["opcao"].startswith("Tesouro IPCA+"))
    assert any("vender antes" in a for a in ipca["avisos"])
    lci = next(l for l in linhas if l["opcao"].startswith("LCI"))
    assert lci["imposto"] == 0


def test_poupanca_segue_a_regra_da_selic():
    assert planejamento._poupanca_anual(13.75) == pytest.approx(6.17, abs=0.01)
    assert planejamento._poupanca_anual(8.0) == pytest.approx(5.6)


def test_conta_atrasada_zera_o_que_fica_livre(sistema, contas, monkeypatch):
    resumo = {"previsao": {"previsto": 2000.0}, "vencidos_pagar": 150.0, "investido": 0.0}
    monkeypatch.setattr(planejamento.services, "resumo_dashboard", lambda: resumo)
    situacao = planejamento.situacao_do_mes()
    assert situacao["livre"] == 0.0
    assert situacao["conferencia"][0]["ok"] is False

    resumo["vencidos_pagar"] = 0.0
    assert planejamento.situacao_do_mes()["livre"] > 0


def test_aportes_por_mes_nao_contam_rendimento(sistema, contas):
    # Uma aplicação simples: conta de investimento padrão do plano.
    investimento = next(c for c in sistema.listar_contas(apenas_analiticas=True)
                        if c["tipo"] == "ATIVO" and sistema.eh_investimento(c))
    hoje = sistema.hoje_iso()
    sistema.salvar_lancamento(None, hoje, "Aporte",
                              [sistema.Partida(investimento["id"], "D", 300.0),
                               sistema.Partida(contas["banco"], "C", 300.0)])
    sistema.registrar_rendimento(investimento["id"], 7.5, hoje)

    historico = planejamento.aportes_por_mes(12)
    assert historico[-1]["liquido"] == 300.0
    assert len(historico) == 12


# --------------------------------------------------------------------------- #
# A tela
# --------------------------------------------------------------------------- #
class AppFalso:
    def notificar(self, _t):
        pass

    def atualizar_dependentes(self):
        pass


def test_tela_busca_em_segundo_plano_e_mostra(sistema, contas, rede, raiz_tk, monkeypatch):
    modulo = importlib.reload(importlib.import_module("app.ui.investir"))
    tela = modulo.Investir(raiz_tk, AppFalso())
    try:
        tela.ao_exibir()
        for _ in range(200):                      # espera a linha da rede terminar
            raiz_tk.update()
            if not tela._buscando:
                break
            import time
            time.sleep(0.02)
        assert not tela._buscando
        assert tela.tab_titulos.tree.get_children(), "títulos do dia na tela"
        assert tela.tab_comparativo.tree.get_children(), "comparativo calculado"
        assert "consultadas em" in tela.lbl_status.cget("text")
    finally:
        tela.destroy()


# --------------------------------------------------------------------------- #
# Tipos de investimento e a simulação com base no que se ganha
# --------------------------------------------------------------------------- #
def test_cada_tipo_explica_liquidez_e_cuidado():
    for chave, info in planejamento.CATEGORIAS.items():
        for campo in ("nome", "protecao", "ir", "liquidez", "ideal", "por_que", "cuidado"):
            assert info[campo], (chave, campo)
    assert planejamento.CATEGORIAS["tesouro_selic"]["rapido"]
    assert not planejamento.CATEGORIAS["tesouro_ipca"]["rapido"]
    assert planejamento.CATEGORIAS["lci_lca"]["ir"] == "Isento"


def test_distribuicao_precisa_somar_100():
    with pytest.raises(planejamento.services.RegraNegocioError, match="100%"):
        planejamento.simular_distribuicao(dados_mercado(), 1000.0, 60,
                                          {"tesouro_selic": 50, "cdb": 30})


def test_separa_o_que_sai_rapido_do_que_fica_no_prazo():
    r = planejamento.simular_distribuicao(
        dados_mercado(), 1000.0, 60,
        {"tesouro_selic": 40, "cdb": 0, "lci_lca": 30, "tesouro_ipca": 30, "poupanca": 0},
        hoje="2026-12-28")
    rapido = sum(l["liquido"] for l in r["linhas"] if l["chave"] == "tesouro_selic")
    assert r["pode_tirar_rapido"] == pytest.approx(rapido, abs=0.01)
    assert r["fica_para_o_prazo"] > 0
    assert r["aportado"] == pytest.approx(60000.0)
    assert r["liquido"] == pytest.approx(r["pode_tirar_rapido"] + r["fica_para_o_prazo"])
    zerado = next(l for l in r["linhas"] if l["chave"] == "cdb")
    assert zerado["aporte"] == 0 and zerado["liquido"] == 0


def test_ipca_mais_usa_o_titulo_que_vence_perto_do_prazo():
    taxas = planejamento.taxas_das_categorias(dados_mercado(), 96, hoje="2026-12-28")
    assert "2035" in taxas["detalhes"]["tesouro_ipca"]


def test_aba_simula_com_a_renda(sistema, contas, rede, raiz_tk, monkeypatch):
    mercado.consultar()
    modulo = importlib.reload(importlib.import_module("app.ui.investir"))
    monkeypatch.setattr(modulo.planejamento, "renda_para_investir",
                        lambda *_a: {"renda": 3000.0, "pct": 10.0, "aporte": 300.0})
    tela = modulo.Investir(raiz_tk, AppFalso())
    try:
        tela.var_pct_investir.set("10")
        tela.var_anos_tipos.set("2")
        tela.simular_tipos()
        assert len(tela.tab_dist.tree.get_children()) == 5
        assert "300,00 por mês" in tela.lbl_renda.cget("text")
        assert "Pode tirar rápido" in tela.lbl_dist.cget("text")
        from app import db
        assert db.get_config("plano_pct_investir") == "10", "a escolha fica guardada"
    finally:
        tela.destroy()
