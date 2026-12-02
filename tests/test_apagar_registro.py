"""Apagar em Entradas e Saídas o que foi registrado errado — inclusive pagamentos.

O registro que nasceu do pagamento de uma conta era recusado e mandava a pessoa
para outra tela. Apagar ali agora desfaz o pagamento: o dinheiro volta e a conta
volta para Em aberto — ou some junto, se ela mesma foi um engano.
"""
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


class PerguntasFalsas:
    def __init__(self, resposta):
        self.resposta = resposta
        self.opcoes = None
        self.avisos = []

    def escolher(self, _m, _t, _pergunta, opcoes, detalhe=""):
        self.opcoes = [o[2] for o in opcoes]
        return self.resposta

    def avisar(self, *a, **k):
        self.avisos.append((a, k))


@pytest.fixture()
def conta_paga(sistema, contas):
    titulo = sistema.salvar_titulo(None, "PAGAR", "Assinatura", "", 50.0,
                                   sistema.hoje_iso(), contas["despesa"], None)
    lancamento = sistema.baixar_titulo(titulo, sistema.hoje_iso(), 50.0, contas["banco"])
    return titulo, lancamento


def test_apagar_o_pagamento_reabre_a_conta(sistema, contas, conta_paga):
    titulo, lancamento = conta_paga
    saldo_antes = sistema.saldo_conta(contas["banco"])

    resultado = sistema.apagar_registro(lancamento)

    assert resultado["tipo"] == "pagamento" and not resultado["conta_apagada"]
    assert sistema.obter_titulo(titulo)["status"] == "ABERTO"
    assert sistema.saldo_conta(contas["banco"]) == pytest.approx(saldo_antes + 50.0)
    from app import db
    assert db.query_one("SELECT 1 FROM lancamento WHERE id = ?", (lancamento,)) is None


def test_apagar_o_pagamento_e_a_conta(sistema, contas, conta_paga):
    titulo, lancamento = conta_paga

    sistema.apagar_registro(lancamento, tambem_a_conta=True)

    assert sistema.obter_titulo(titulo) is None


def test_registro_manual_continua_sendo_apagado(sistema, contas):
    lancamento = sistema.salvar_lancamento(
        None, sistema.hoje_iso(), "Lanche",
        [sistema.Partida(contas["despesa"], "D", 12.0),
         sistema.Partida(contas["banco"], "C", 12.0)])

    assert sistema.apagar_registro(lancamento)["tipo"] == "registro"
    from app import db
    assert db.query_one("SELECT 1 FROM lancamento WHERE id = ?", (lancamento,)) is None


def test_inexistente_e_recusado(sistema):
    with pytest.raises(sistema.RegraNegocioError):
        sistema.apagar_registro(999999)


# --------------------------------------------------------------------------- #
# A tela
# --------------------------------------------------------------------------- #
@pytest.fixture()
def tela(sistema, raiz_tk):
    modulo = importlib.reload(importlib.import_module("app.ui.lancamentos"))
    app = AppFalso()
    janela = modulo.Lancamentos(raiz_tk, app)
    yield modulo, janela, app
    for filho in raiz_tk.winfo_children():
        filho.destroy()


def test_tela_oferece_reabrir_ou_apagar_a_conta(sistema, contas, conta_paga, tela,
                                                monkeypatch):
    titulo, lancamento = conta_paga
    modulo, janela, app = tela
    janela.recarregar()
    janela.tabela.tree.selection_set((str(lancamento),))
    falsas = PerguntasFalsas("reabrir")
    monkeypatch.setattr(modulo, "perguntas", falsas)

    janela.excluir()

    assert falsas.opcoes == [None, "reabrir", "tudo"], "a opção segura vem primeiro"
    assert sistema.obter_titulo(titulo)["status"] == "ABERTO"
    assert "voltaram para Em aberto" in app.recados[-1]


def test_tela_apaga_a_conta_junto_quando_pedido(sistema, contas, conta_paga, tela,
                                                monkeypatch):
    titulo, lancamento = conta_paga
    modulo, janela, _app = tela
    janela.recarregar()
    janela.tabela.tree.selection_set((str(lancamento),))
    monkeypatch.setattr(modulo, "perguntas", PerguntasFalsas("tudo"))

    janela.excluir()

    assert sistema.obter_titulo(titulo) is None


def test_desistir_nao_apaga_nada(sistema, contas, conta_paga, tela, monkeypatch):
    titulo, lancamento = conta_paga
    modulo, janela, _app = tela
    janela.recarregar()
    janela.tabela.tree.selection_set((str(lancamento),))
    monkeypatch.setattr(modulo, "perguntas", PerguntasFalsas(None))

    janela.excluir()

    assert sistema.obter_titulo(titulo)["status"] == "QUITADO"
