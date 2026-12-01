"""A conta atrasada e a do mês, numa linha só.

Com as atrasadas trazidas para o mês, a mesma mensalidade aparecia duas vezes:
a de novembro, pendente, e a de dezembro. Dois itens de 60 que o olho precisa
encontrar e somar, em vez de uma pendência de 120 dita com todas as letras.
"""
from __future__ import annotations

import importlib
from datetime import date

import pytest


class AppFalso:
    def notificar(self, texto: str) -> None:
        pass

    def atualizar_dependentes(self) -> None:
        pass

    def ir_para(self, _destino) -> None:
        pass


def mes_anterior(sistema) -> str:
    return sistema._mes_anterior(sistema.mes_atual())


@pytest.fixture()
def mensalidade(sistema, contas):
    """Conta fixa que começou no mês passado: o mês passado ficou sem pagar."""
    titulo = sistema.salvar_titulo(None, "PAGAR", "Mensalidade", "", 60.0,
                                   f"{mes_anterior(sistema)}-01", contas["despesa"], None,
                                   multa_pct=0, juros_mes_pct=0)
    sistema.tornar_recorrente(titulo)
    return sistema.obter_titulo(titulo)["recorrencia_id"]


@pytest.fixture()
def tela(sistema, contas, raiz_tk):
    modulo = importlib.reload(importlib.import_module("app.ui.financeiro"))
    financeiro = modulo.Financeiro(raiz_tk, AppFalso())
    yield modulo, financeiro
    for filho in raiz_tk.winfo_children():
        filho.destroy()


def titulos_da_serie(sistema, rec_id: int) -> list:
    from app import db
    return db.query("SELECT * FROM titulo WHERE recorrencia_id = ? AND status='ABERTO'"
                    " ORDER BY vencimento", (rec_id,))


def linhas(financeiro) -> list[dict]:
    colunas = [c[0] for c in financeiro.tabela.colunas]
    return [dict(zip(colunas, financeiro.tabela.tree.item(i, "values")), iid=i)
            for i in financeiro.tabela.tree.get_children()]


def da_mensalidade(financeiro) -> list[dict]:
    return [l for l in linhas(financeiro) if l["descricao"].startswith("Mensalidade")]


# --------------------------------------------------------------------------- #
def test_atrasada_e_a_do_mes_viram_uma_linha(sistema, contas, mensalidade, tela):
    _modulo, financeiro = tela
    financeiro.recarregar()

    mostradas = da_mensalidade(financeiro)
    assert len(mostradas) == 1, "sem item duplicado"
    assert mostradas[0]["valor"] == "120,00", "a soma dos dois meses"
    assert "2 meses juntos" in mostradas[0]["descricao"]
    assert "pendente" in mostradas[0]["situacao"], "a pendência continua dita"
    assert "+" in mostradas[0]["mes"], "e de quais meses ela é"


def test_juntar_nao_muda_os_totais(sistema, contas, mensalidade, tela):
    _modulo, financeiro = tela
    financeiro.var_juntar.set(False)
    financeiro.recarregar()
    separado = (financeiro.lbl_pagar.cget("text"), financeiro.lbl_depois.cget("text"))

    financeiro.var_juntar.set(True)
    financeiro.recarregar()
    junto = (financeiro.lbl_pagar.cget("text"), financeiro.lbl_depois.cget("text"))

    assert separado == junto


def test_desligado_mostra_mes_a_mes(sistema, contas, mensalidade, tela):
    _modulo, financeiro = tela
    financeiro.var_juntar.set(False)
    financeiro.recarregar()

    assert len(da_mensalidade(financeiro)) == 2


def test_serie_em_dia_nao_e_juntada(sistema, contas, tela):
    """Sem pendência, cada linha é um vencimento diferente: nada a juntar."""
    _modulo, financeiro = tela

    def item(titulo_id, vencimento):
        titulo = {"id": titulo_id, "status": "ABERTO", "tipo": "PAGAR",
                  "recorrencia_id": 99, "vencimento": vencimento, "valor": 30.0,
                  "valor_atualizado": 30.0, "competencia": vencimento[:7],
                  "descricao": "Em dia"}
        return {"titulo": titulo, "atrasada": False, "pendente": False, "tags": (),
                "valores": [""] * 12}

    exibir = [item(1, "2030-01-10"), item(2, "2030-02-10")]
    assert financeiro._juntar_pendencias(exibir) == exibir
    assert financeiro._grupos == {}


def test_boletos_avulsos_de_mesmo_nome_nao_se_juntam(sistema, contas, tela):
    """Dois boletos avulsos são duas dívidas; juntá-los esconderia uma."""
    anterior = mes_anterior(sistema)
    for data in (f"{anterior}-10", f"{sistema.mes_atual()}-10"):
        sistema.salvar_titulo(None, "PAGAR", "Boleto", "", 40.0, data,
                              contas["despesa"], None)
    _modulo, financeiro = tela
    financeiro.recarregar()

    assert len([l for l in linhas(financeiro) if l["descricao"] == "Boleto"]) == 2


def test_conta_remarcada_do_mes_anterior_tambem_junta(sistema, contas, mensalidade, tela):
    """A de novembro remarcada para dezembro não está atrasada, mas é de novembro."""
    antiga = titulos_da_serie(sistema, mensalidade)[0]
    sistema.remarcar_titulo(antiga["id"], f"{sistema.mes_atual()}-01")
    _modulo, financeiro = tela
    financeiro.recarregar()

    mostradas = da_mensalidade(financeiro)
    assert len(mostradas) == 1
    assert mostradas[0]["valor"] == "120,00"


def test_a_linha_juntada_age_sobre_a_mais_antiga(sistema, contas, mensalidade, tela):
    _modulo, financeiro = tela
    financeiro.recarregar()
    antiga = titulos_da_serie(sistema, mensalidade)[0]

    linha = da_mensalidade(financeiro)[0]
    assert linha["iid"] == str(antiga["id"])
    assert financeiro._grupos[linha["iid"]][0] == antiga["id"]


class PerguntasFalsas:
    """Responde à lista de meses como a pessoa responderia."""

    def __init__(self, resposta=None):
        self.resposta = resposta
        self.itens = None
        self.pergunta = ""

    def avisar(self, *_a, **_k):
        pass

    def marcar(self, _m, _t, pergunta, itens, detalhe="", resumo=None):
        self.pergunta = pergunta
        self.itens = itens
        self.resumo = resumo
        if callable(self.resposta):
            return self.resposta(itens)
        return self.resposta


def test_pagar_a_linha_juntada_deixa_escolher_os_meses(sistema, contas, mensalidade, tela,
                                                       monkeypatch):
    modulo, financeiro = tela
    financeiro.recarregar()
    linha = da_mensalidade(financeiro)[0]
    financeiro.tabela.tree.selection_set(linha["iid"])
    falsas = PerguntasFalsas()
    monkeypatch.setattr(modulo, "perguntas", falsas)
    financeiro.baixar()

    assert "120,00" in falsas.pergunta
    assert len(falsas.itens) == 2, "um item por mês"
    marcados = [item[3] for item in falsas.itens]
    assert marcados == [True, False], "só a mais antiga vem marcada"
    assert "Vence" in falsas.itens[0][1]
    assert "60,00" in falsas.resumo([falsas.itens[0][2]])


def test_paga_so_o_mes_marcado_mesmo_que_nao_seja_o_primeiro(sistema, contas, mensalidade,
                                                             tela, monkeypatch):
    modulo, financeiro = tela
    financeiro.recarregar()
    linha = da_mensalidade(financeiro)[0]
    financeiro.tabela.tree.selection_set(linha["iid"])
    monkeypatch.setattr(modulo, "perguntas",
                        PerguntasFalsas(lambda itens: [itens[1][2]]))
    abertas = []

    class BaixaFalsa:
        def __init__(self, _master, titulo_id, _ao_pagar, posicao=None):
            abertas.append((titulo_id, posicao))

    monkeypatch.setattr(modulo, "DialogoBaixa", BaixaFalsa)
    financeiro.baixar()

    segunda = financeiro._grupos[linha["iid"]][1]
    assert abertas == [(segunda, None)]


def test_desistir_da_lista_nao_abre_pagamento(sistema, contas, mensalidade, tela,
                                              monkeypatch):
    modulo, financeiro = tela
    financeiro.recarregar()
    financeiro.tabela.tree.selection_set(da_mensalidade(financeiro)[0]["iid"])
    monkeypatch.setattr(modulo, "perguntas", PerguntasFalsas(None))
    abertas = []
    monkeypatch.setattr(modulo, "DialogoBaixa", lambda *a, **k: abertas.append(a))
    financeiro.baixar()

    assert abertas == []


def test_pagar_todas_abre_um_pagamento_por_mes(sistema, contas, mensalidade, tela,
                                               monkeypatch):
    """Cada mês é um lançamento próprio, com a data em que de fato saiu."""
    modulo, financeiro = tela
    financeiro.recarregar()
    abertos = [t["id"] for t in titulos_da_serie(sistema, mensalidade)][:2]
    abertos_janelas = []

    class BaixaFalsa:
        def __init__(self, _master, titulo_id, ao_pagar, posicao=None):
            abertos_janelas.append((titulo_id, posicao))
            sistema.baixar_titulo(titulo_id, sistema.hoje_iso(), 60.0, contas["banco"])
            ao_pagar()

    monkeypatch.setattr(modulo, "DialogoBaixa", BaixaFalsa)
    monkeypatch.setattr(financeiro, "after", lambda _ms, funcao: funcao())
    financeiro._pagar_em_sequencia(abertos)

    assert abertos_janelas == [(abertos[0], (1, 2)), (abertos[1], (2, 2))], \
        "cada janela diz qual pagamento é"
    assert all(sistema.obter_titulo(i)["status"] == "QUITADO" for i in abertos)


def test_janela_de_pagamento_diz_qual_mes_esta_sendo_pago(sistema, contas, mensalidade,
                                                          tela):
    modulo, financeiro = tela
    antiga = titulos_da_serie(sistema, mensalidade)[0]
    janela = modulo.DialogoBaixa(financeiro, antiga["id"], lambda: None, posicao=(1, 2))
    try:
        texto = janela.lbl_identificacao.cget("text")
        assert "Pagamento 1 de 2" in texto
        assert sistema.mes_curto(antiga["competencia"]) in texto
        assert sistema.para_br(antiga["vencimento"]) in texto
        assert "1 de 2" in janela.title()
    finally:
        janela.destroy()


def test_desistir_no_meio_interrompe_as_seguintes(sistema, contas, mensalidade, tela,
                                                  monkeypatch):
    modulo, financeiro = tela
    financeiro.recarregar()
    abertos = [t["id"] for t in titulos_da_serie(sistema, mensalidade)][:2]
    abertos_janelas = []

    class BaixaDesistida:
        def __init__(self, _master, titulo_id, ao_pagar, posicao=None):
            abertos_janelas.append(titulo_id)
            ao_pagar()            # fechou sem pagar

    monkeypatch.setattr(modulo, "DialogoBaixa", BaixaDesistida)
    monkeypatch.setattr(financeiro, "after", lambda _ms, funcao: funcao())
    financeiro._pagar_em_sequencia(abertos)

    assert abertos_janelas == abertos[:1]
