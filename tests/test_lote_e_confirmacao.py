"""Várias linhas nas outras telas, e a confirmação que não diz "sim" sozinha."""
from __future__ import annotations

import importlib

import pytest


@pytest.fixture()
def caixas(sistema, raiz_tk, monkeypatch):
    modulo = importlib.reload(importlib.import_module("app.ui.perguntas"))
    monkeypatch.setattr(modulo._Caixa, "apresentar", lambda self, foco=None: None)
    yield modulo
    for filho in raiz_tk.winfo_children():
        filho.destroy()


# --------------------------------------------------------------------------- #
# Confirmação
# --------------------------------------------------------------------------- #
def test_confirmacao_nasce_no_nao(caixas, raiz_tk):
    """Fechar, Esc ou Enter distraído: a resposta é não."""
    caixa = caixas.CaixaDeConfirmacao(raiz_tk, "Apagar", "Apagar mesmo?")
    caixa.destroy()
    assert caixa.resposta is False


def test_confirmacao_so_e_sim_clicando_sim(caixas, raiz_tk):
    caixa = caixas.CaixaDeConfirmacao(raiz_tk, "Apagar", "Apagar mesmo?")
    caixa._sim()
    assert caixa.resposta is True


def test_nenhuma_tela_usa_mais_a_caixa_do_windows():
    from pathlib import Path
    raiz = Path(__file__).resolve().parent.parent / "app" / "ui"
    usando = [p.name for p in raiz.glob("*.py") if "messagebox." in p.read_text("utf-8")]
    assert usando == []


# --------------------------------------------------------------------------- #
# Uma linha por vez
# --------------------------------------------------------------------------- #
def test_acao_de_uma_linha_avisa_quando_ha_varias(sistema, raiz_tk, monkeypatch):
    from app.ui import perguntas
    from app.ui.widgets import Tabela
    avisos = []
    monkeypatch.setattr(perguntas, "avisar", lambda *a, **k: avisos.append((a, k)))
    tabela = Tabela(raiz_tk, [("nome", "Nome", 100, "w")])
    try:
        for n in (1, 2):
            tabela.inserir((f"L{n}",), iid=n)
        tabela.tree.selection_set(("1", "2"))
        assert tabela.unica(raiz_tk, "Corrigir") is None
        assert avisos and "Corrigir" in avisos[0][0][2]

        tabela.tree.selection_set(("2",))
        assert tabela.unica(raiz_tk) == "2"
    finally:
        tabela.destroy()


# --------------------------------------------------------------------------- #
# Importar: categoria e inclusão em lote
# --------------------------------------------------------------------------- #
def itens_extrato(contas):
    from app.importacao import ItemExtrato
    return [ItemExtrato("2026-03-0%d" % n, f"PIX LOJA {n}", -10.0 * n, f"id{n}")
            for n in (1, 2, 3)]


def test_categoria_para_varios_itens_de_uma_vez(sistema, contas, raiz_tk, monkeypatch):
    modulo = importlib.reload(importlib.import_module("app.ui.importar"))
    itens = itens_extrato(contas)
    dialogo = modulo.DialogoCategoria(raiz_tk, itens[:2], lambda: None)
    dialogo.grab_release()
    dialogo.var_lembrar.set(False)
    dialogo.sel_conta.set_conta_id(contas["despesa"])
    dialogo.salvar()

    assert [i.categoria_id for i in itens] == [contas["despesa"], contas["despesa"], None]
    assert all(i.origem_sugestao == "você escolheu" for i in itens[:2])


def test_incluir_ou_deixar_de_fora_varios(sistema, contas, raiz_tk):
    modulo = importlib.reload(importlib.import_module("app.ui.importar"))
    janela = modulo.JanelaImportar(raiz_tk, lambda: None)
    try:
        janela.grab_release()
        janela.itens = itens_extrato(contas)
        janela._render()
        janela.tabela.tree.selection_set(("0", "2"))
        janela.alternar()
        assert [i.importar for i in janela.itens] == [False, True, False]

        janela.tabela.tree.selection_set(("0", "1"))
        janela.alternar()            # um estava de fora: todos entram
        assert [i.importar for i in janela.itens] == [True, True, False]
    finally:
        janela.destroy()


# --------------------------------------------------------------------------- #
# Grupos (centros de custo)
# --------------------------------------------------------------------------- #
def test_ativar_e_apagar_varios_grupos(sistema, raiz_tk):
    modulo = importlib.reload(importlib.import_module("app.ui.plano_contas"))
    ids = [sistema.salvar_centro(None, nome) for nome in ("Casa", "Carro", "Viagem")]
    janela = modulo.DialogoCentros(raiz_tk)
    try:
        janela.grab_release()
        janela.recarregar()
        janela.tabela.tree.selection_set((str(ids[0]), str(ids[1])))
        janela.alternar()
        ativos = {c["id"]: c["ativo"] for c in sistema.listar_centros()}
        assert ativos[ids[0]] == 0 and ativos[ids[1]] == 0 and ativos[ids[2]] == 1

        janela.tabela.tree.selection_set((str(ids[0]), str(ids[2])))
        janela.excluir()
        restantes = {c["id"] for c in sistema.listar_centros()}
        assert ids[1] in restantes
        assert ids[0] not in restantes and ids[2] not in restantes
    finally:
        janela.destroy()
