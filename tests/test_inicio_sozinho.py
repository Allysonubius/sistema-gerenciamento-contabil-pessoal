"""O Início se atualiza sozinho e mostra só o resumo.

Os quadros de contas, dívidas e vencimentos repetiam o que já tem tela própria;
e o botão "Atualizar" existia porque o painel não percebia as mudanças sozinho.
"""
from __future__ import annotations

import importlib

import pytest


class AppFalso:
    def notificar(self, texto: str) -> None:
        pass

    def atualizar_dependentes(self) -> None:
        pass

    def _atalho_novo_lancamento(self) -> None:
        pass


@pytest.fixture()
def inicio(sistema, contas, raiz_tk):
    modulo = importlib.reload(importlib.import_module("app.ui.dashboard"))
    tela = modulo.Dashboard(raiz_tk, AppFalso())
    tela.pack()
    raiz_tk.update_idletasks()
    yield modulo, tela
    tela.destroy()


def test_sem_botao_atualizar_e_sem_os_quadros_repetidos(inicio):
    _modulo, tela = inicio
    textos = []

    def varrer(widget):
        try:
            textos.append(str(widget.cget("text")))
        except Exception:
            pass
        for filho in widget.winfo_children():
            varrer(filho)

    varrer(tela)
    assert "Atualizar" not in textos
    assert "Quanto tem em cada conta" not in textos
    assert "O que você ainda deve" not in textos
    assert "Contas que vencem nos próximos 30 dias" not in textos
    assert "Registrar entrada ou saída" in textos, "o atalho de registrar continua"
    assert not hasattr(tela, "tab_contas") and not hasattr(tela, "tab_vencimentos")


def test_recarrega_sozinho_quando_o_banco_muda(sistema, contas, inicio, monkeypatch):
    _modulo, tela = inicio
    tela.recarregar()
    cargas = []
    original = tela.recarregar
    monkeypatch.setattr(tela, "recarregar", lambda: (cargas.append(1), original()))
    monkeypatch.setattr(tela, "winfo_ismapped", lambda: True)
    monkeypatch.setattr(tela, "after", lambda *_a, **_k: None)

    tela._vigiar()
    assert cargas == [], "nada mudou: não recarrega à toa"

    sistema.salvar_lancamento(
        None, sistema.hoje_iso(), "Padaria",
        [sistema.Partida(contas["despesa"], "D", 9.0),
         sistema.Partida(contas["banco"], "C", 9.0)])
    tela._vigiar()
    assert cargas == [1], "mudou o banco: recarrega"

    tela._vigiar()
    assert cargas == [1], "e só uma vez"


def test_recarrega_de_tempos_em_tempos_mesmo_sem_mudanca(sistema, contas, inicio,
                                                          monkeypatch):
    modulo, tela = inicio
    tela.recarregar()
    cargas = []
    monkeypatch.setattr(tela, "recarregar", lambda: cargas.append(1))
    monkeypatch.setattr(tela, "winfo_ismapped", lambda: True)
    monkeypatch.setattr(tela, "after", lambda *_a, **_k: None)
    tela._ultima_carga -= modulo.RECARGA_PERIODICA_S + 1

    tela._vigiar()
    assert cargas == [1], "os dias de atraso andam com o relógio"


def test_escondido_nao_recarrega(sistema, contas, inicio, monkeypatch):
    _modulo, tela = inicio
    cargas = []
    monkeypatch.setattr(tela, "recarregar", lambda: cargas.append(1))
    monkeypatch.setattr(tela, "winfo_ismapped", lambda: False)
    monkeypatch.setattr(tela, "after", lambda *_a, **_k: None)

    tela._vigiar()
    assert cargas == []
