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


def test_pagar_a_linha_juntada_pergunta_quantas(sistema, contas, mensalidade, tela,
                                                monkeypatch):
    modulo, financeiro = tela
    financeiro.recarregar()
    linha = da_mensalidade(financeiro)[0]
    financeiro.tabela.tree.selection_set(linha["iid"])

    perguntado = {}

    class Falsas:
        def avisar(self, *_a, **_k):
            pass

        def escolher(self, _m, _t, pergunta, opcoes, detalhe=""):
            perguntado["pergunta"] = pergunta
            perguntado["opcoes"] = [o[2] for o in opcoes]
            return None

    monkeypatch.setattr(modulo, "perguntas", Falsas())
    financeiro.baixar()

    assert perguntado["opcoes"] == ["uma", "todas"], "pagar só a mais antiga vem primeiro"
    assert "120,00" in perguntado["pergunta"]


def test_pagar_todas_abre_um_pagamento_por_mes(sistema, contas, mensalidade, tela,
                                               monkeypatch):
    """Cada mês é um lançamento próprio, com a data em que de fato saiu."""
    modulo, financeiro = tela
    financeiro.recarregar()
    abertos = [t["id"] for t in titulos_da_serie(sistema, mensalidade)][:2]
    abertos_janelas = []

    class BaixaFalsa:
        def __init__(self, _master, titulo_id, ao_pagar):
            abertos_janelas.append(titulo_id)
            sistema.baixar_titulo(titulo_id, sistema.hoje_iso(), 60.0, contas["banco"])
            ao_pagar()

    monkeypatch.setattr(modulo, "DialogoBaixa", BaixaFalsa)
    monkeypatch.setattr(financeiro, "after", lambda _ms, funcao: funcao())
    financeiro._pagar_em_sequencia(abertos)

    assert abertos_janelas == abertos
    assert all(sistema.obter_titulo(i)["status"] == "QUITADO" for i in abertos)


def test_desistir_no_meio_interrompe_as_seguintes(sistema, contas, mensalidade, tela,
                                                  monkeypatch):
    modulo, financeiro = tela
    financeiro.recarregar()
    abertos = [t["id"] for t in titulos_da_serie(sistema, mensalidade)][:2]
    abertos_janelas = []

    class BaixaDesistida:
        def __init__(self, _master, titulo_id, ao_pagar):
            abertos_janelas.append(titulo_id)
            ao_pagar()            # fechou sem pagar

    monkeypatch.setattr(modulo, "DialogoBaixa", BaixaDesistida)
    monkeypatch.setattr(financeiro, "after", lambda _ms, funcao: funcao())
    financeiro._pagar_em_sequencia(abertos)

    assert abertos_janelas == abertos[:1]
