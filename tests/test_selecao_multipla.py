"""Selecionar várias linhas: somar, apagar, pagar e cancelar de uma vez."""
from __future__ import annotations

import importlib

import pytest


class AppFalso:
    def __init__(self):
        self.recados: list[str] = []

    def notificar(self, texto: str) -> None:
        self.recados.append(texto)

    def atualizar_dependentes(self) -> None:
        pass

    def ir_para(self, _destino) -> None:
        pass


class PerguntasFalsas:
    def __init__(self, resposta=None):
        self.resposta = resposta
        self.perguntas: list[str] = []
        self.avisos: list[tuple] = []
        self.itens = None

    def avisar(self, _m, titulo, texto, destaque=""):
        self.avisos.append((titulo, texto, destaque))

    def escolher(self, _m, _t, pergunta, opcoes, detalhe=""):
        self.perguntas.append(pergunta)
        return self.resposta

    def marcar(self, _m, _t, pergunta, itens, detalhe="", resumo=None):
        self.perguntas.append(pergunta)
        self.itens = itens
        return [i[2] for i in itens if i[3]]


# --------------------------------------------------------------------------- #
# A tabela
# --------------------------------------------------------------------------- #
@pytest.fixture()
def tabela(raiz_tk):
    from app.ui.widgets import Tabela
    tab = Tabela(raiz_tk, [("nome", "Nome", 100, "w"), ("valor", "Valor", 90, "e"),
                           ("juros", "Com juros", 90, "e")])
    tab.inserir(("A", "R$ 1.234,56", "—"), iid=1)
    tab.inserir(("B", "- R$ 34,56", "10,00"), iid=2)
    tab.inserir(("C", "100,00 ▼", "5,00"), iid=3)
    yield tab
    tab.destroy()


def test_tabela_aceita_varias_linhas(tabela):
    tabela.tree.selection_set(("3", "1"))
    assert tabela.selecionados() == ["1", "3"], "na ordem da lista"


def test_soma_das_linhas_selecionadas(tabela):
    tabela.tree.selection_set(("1", "2", "3"))
    somas = tabela.soma_da_selecao()

    assert somas["valor"] == 1300.0
    assert "juros" not in somas, "coluna com '—' não é somada pela metade"


def test_rotulo_da_soma_aparece_com_mais_de_uma(tabela):
    tabela.tree.selection_set(("2", "3"))
    tabela.atualizar_soma()
    texto = tabela.lbl_selecao.cget("text")

    assert "2 selecionadas" in texto
    assert "65,44" in texto and "15,00" in texto
    assert tabela.lbl_selecao.winfo_manager() == "grid"

    tabela.tree.selection_set(("2",))
    tabela.atualizar_soma()
    assert tabela.lbl_selecao.winfo_manager() == ""


def test_ctrl_a_seleciona_tudo(tabela):
    tabela._selecionar_tudo()
    assert tabela.selecionados() == ["1", "2", "3"]


# --------------------------------------------------------------------------- #
# Contas a pagar
# --------------------------------------------------------------------------- #
@pytest.fixture()
def tela(sistema, contas, raiz_tk):
    modulo = importlib.reload(importlib.import_module("app.ui.financeiro"))
    financeiro = modulo.Financeiro(raiz_tk, AppFalso())
    yield modulo, financeiro
    for filho in raiz_tk.winfo_children():
        filho.destroy()


def tres_contas(sistema, contas) -> list[int]:
    dia = f"{sistema.mes_atual()}-15"
    return [sistema.salvar_titulo(None, "PAGAR", nome, "", valor, dia, contas["despesa"], None)
            for nome, valor in (("Luz", 80.0), ("Água", 45.5), ("Gás", 30.0))]


def selecionar(financeiro, ids) -> None:
    financeiro.recarregar()
    financeiro.tabela.tree.selection_set(tuple(str(i) for i in ids))


def test_apagar_varias_de_uma_vez(sistema, contas, tela, monkeypatch):
    modulo, financeiro = tela
    luz, agua, gas = tres_contas(sistema, contas)
    selecionar(financeiro, (luz, agua))
    falsas = PerguntasFalsas("sim")
    monkeypatch.setattr(modulo, "perguntas", falsas)

    financeiro.excluir()

    assert sistema.obter_titulo(luz) is None and sistema.obter_titulo(agua) is None
    assert sistema.obter_titulo(gas) is not None, "a não selecionada fica"
    assert "125,50" in falsas.perguntas[0], "a pergunta diz quanto soma"


def test_desistir_de_apagar_nao_apaga(sistema, contas, tela, monkeypatch):
    modulo, financeiro = tela
    luz, agua, _gas = tres_contas(sistema, contas)
    selecionar(financeiro, (luz, agua))
    monkeypatch.setattr(modulo, "perguntas", PerguntasFalsas(None))

    financeiro.excluir()

    assert sistema.obter_titulo(luz) is not None and sistema.obter_titulo(agua) is not None


def test_apagar_varias_deixa_as_pagas_de_fora(sistema, contas, tela, monkeypatch):
    modulo, financeiro = tela
    luz, agua, _gas = tres_contas(sistema, contas)
    sistema.baixar_titulo(luz, sistema.hoje_iso(), 80.0, contas["banco"])
    financeiro.cb_status.set("Todas")
    selecionar(financeiro, (luz, agua))
    monkeypatch.setattr(modulo, "perguntas", PerguntasFalsas("sim"))

    financeiro.excluir()

    assert sistema.obter_titulo(luz)["status"] == "QUITADO"
    assert sistema.obter_titulo(agua) is None


def test_pagar_varias_abre_a_lista_com_todas_marcadas(sistema, contas, tela, monkeypatch):
    modulo, financeiro = tela
    luz, agua, gas = tres_contas(sistema, contas)
    selecionar(financeiro, (luz, gas))
    falsas = PerguntasFalsas()
    monkeypatch.setattr(modulo, "perguntas", falsas)
    sequencia = []
    monkeypatch.setattr(financeiro, "_pagar_em_sequencia", sequencia.extend)

    financeiro.baixar()

    assert [i[3] for i in falsas.itens] == [True, True]
    assert "Luz" in falsas.itens[0][0], "com o nome de cada conta"
    assert sequencia == [luz, gas]


def test_cancelar_varias(sistema, contas, tela, monkeypatch):
    modulo, financeiro = tela
    luz, agua, gas = tres_contas(sistema, contas)
    selecionar(financeiro, (agua, gas))
    monkeypatch.setattr(modulo, "perguntas", PerguntasFalsas("sim"))

    financeiro.cancelar()

    assert sistema.obter_titulo(agua)["status"] == "CANCELADO"
    assert sistema.obter_titulo(gas)["status"] == "CANCELADO"
    assert sistema.obter_titulo(luz)["status"] == "ABERTO"


def test_desfazer_varios_pagamentos(sistema, contas, tela, monkeypatch):
    modulo, financeiro = tela
    luz, agua, _gas = tres_contas(sistema, contas)
    for titulo, valor in ((luz, 80.0), (agua, 45.5)):
        sistema.baixar_titulo(titulo, sistema.hoje_iso(), valor, contas["banco"])
    financeiro.cb_status.set("Já pagas")
    selecionar(financeiro, (luz, agua))
    monkeypatch.setattr(modulo, "perguntas", PerguntasFalsas("sim"))

    financeiro.estornar()

    assert sistema.obter_titulo(luz)["status"] == "ABERTO"
    assert sistema.obter_titulo(agua)["status"] == "ABERTO"


# --------------------------------------------------------------------------- #
# Entradas e saídas
# --------------------------------------------------------------------------- #
def test_apagar_varios_registros(sistema, contas, raiz_tk, monkeypatch):
    modulo = importlib.reload(importlib.import_module("app.ui.lancamentos"))
    hoje = sistema.hoje_iso()
    ids = [sistema.salvar_lancamento(
        None, hoje, f"Compra {n}",
        [sistema.Partida(contas["despesa"], "D", 10.0 * n),
         sistema.Partida(contas["banco"], "C", 10.0 * n)]) for n in (1, 2, 3)]
    tela = modulo.Lancamentos(raiz_tk, AppFalso())
    try:
        tela.recarregar()
        tela.tabela.tree.selection_set((str(ids[0]), str(ids[2])))
        falsas = PerguntasFalsas("reabrir")
        monkeypatch.setattr(modulo, "perguntas", falsas)

        tela.excluir()

        restantes = [int(i) for i in tela.tabela.tree.get_children()]
        assert ids[1] in restantes
        assert ids[0] not in restantes and ids[2] not in restantes
    finally:
        for filho in raiz_tk.winfo_children():
            filho.destroy()
