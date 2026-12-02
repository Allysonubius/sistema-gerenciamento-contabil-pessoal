"""Marcar quais meses pagar, e janelas no meio da tela."""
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


def itens():
    return [("out", "", 1, True), ("nov", "", 2, False), ("dez", "", 3, False)]


def test_devolve_os_marcados_na_ordem(caixas, raiz_tk):
    caixa = caixas.CaixaDeMarcar(raiz_tk, "T", "Quais?", itens())
    caixa._itens[2][0].set(True)
    caixa._confirmar()

    assert caixa.resposta == [1, 3]


def test_sem_nada_marcado_nao_confirma(caixas, raiz_tk):
    caixa = caixas.CaixaDeMarcar(raiz_tk, "T", "Quais?", itens())
    try:
        caixa._itens[0][0].set(False)
        caixa._atualizar()
        assert caixa.btn_confirmar.instate(["disabled"])
        caixa._confirmar()
        assert caixa.resposta is None
    finally:
        if caixa.winfo_exists():
            caixa.destroy()


def test_resumo_acompanha_o_que_esta_marcado(caixas, raiz_tk):
    caixa = caixas.CaixaDeMarcar(raiz_tk, "T", "Quais?", itens(),
                                 resumo=lambda ids: f"{len(ids)} marcados")
    try:
        assert caixa.lbl_resumo.cget("text") == "1 marcados"
        caixa._itens[1][0].set(True)
        caixa._atualizar()
        assert caixa.lbl_resumo.cget("text") == "2 marcados"
    finally:
        caixa.destroy()


def test_fechar_sem_confirmar_devolve_nada(caixas, raiz_tk):
    caixa = caixas.CaixaDeMarcar(raiz_tk, "T", "Quais?", itens())
    caixa.destroy()

    assert caixa.resposta is None


def test_trazer_para_frente_nao_tira_a_janela_do_lugar(raiz_tk):
    """No Windows, -topmost numa janela recém-criada a jogava para o canto 0,0."""
    import tkinter as tk
    from app.ui.widgets import centralizar, trazer_para_frente

    janela = tk.Toplevel()
    try:
        centralizar(janela, 400, 200)
        pedida = janela._geometria_pedida
        trazer_para_frente(janela)
        janela.update()
        assert janela.geometry() == pedida
    finally:
        janela.destroy()


def test_janela_fica_no_meio_da_tela_na_vertical(raiz_tk):
    """No meio de verdade, e não colada no topo."""
    import tkinter as tk
    from app.ui.widgets import centralizar

    janela = tk.Toplevel()          # sem dono visível: a referência é a tela
    try:
        centralizar(janela, 400, 200)
        janela.update_idletasks()
        geometria = janela.geometry()            # "LxA+X+Y"
        _tamanho, x, y = geometria.split("+")
        altura = int(_tamanho.split("x")[1])
        tela = janela.winfo_screenheight()
        meio = int(y) + altura // 2
        assert abs(meio - tela // 2) <= 2
    finally:
        janela.destroy()
