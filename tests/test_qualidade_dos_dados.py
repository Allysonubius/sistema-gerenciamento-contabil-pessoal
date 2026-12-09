"""Dados que contam a história certa.

- A descrição diz onde foi (e não repete a categoria).
- O que caiu em "Despesas Diversas" muda de categoria em lote — e a ferramenta
  aprende para a próxima importação.
- O salário que entra diferente há meses vira sugestão de valor novo.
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


def gasto(sistema, contas, descricao, valor=10.0, categoria=None, data=None):
    return sistema.salvar_lancamento(
        None, data or sistema.hoje_iso(), descricao,
        [sistema.Partida(categoria or contas["despesa"], "D", valor),
         sistema.Partida(contas["banco"], "C", valor)])


def categoria_de(sistema, lancamento_id):
    from app import db
    return db.query_one(
        "SELECT p.conta_id FROM partida p JOIN conta c ON c.id = p.conta_id"
        " WHERE p.lancamento_id = ? AND c.tipo IN ('DESPESA','RECEITA')",
        (lancamento_id,))["conta_id"]


# --------------------------------------------------------------------------- #
# Descrição
# --------------------------------------------------------------------------- #
def test_sugere_as_descricoes_ja_usadas_na_categoria(sistema, contas):
    for texto in ("Mercado Bom Preço", "Mercado Bom Preço", "Feira do bairro"):
        gasto(sistema, contas, texto)
    nome = sistema.obter_conta(contas["despesa"])["nome"]
    gasto(sistema, contas, nome)          # descrição que só repete a categoria

    sugestoes = sistema.descricoes_usadas(contas["despesa"])

    assert sugestoes[0] == "Mercado Bom Preço", "a mais usada primeiro"
    assert "Feira do bairro" in sugestoes
    assert nome not in sugestoes, "repetir a categoria não é descrição"


# --------------------------------------------------------------------------- #
# Mudar categoria
# --------------------------------------------------------------------------- #
@pytest.fixture()
def outra_despesa(sistema):
    return sistema._conta_por_codigo("5.9.01")       # Despesas Diversas


def test_muda_so_a_categoria(sistema, contas, outra_despesa):
    lanc = gasto(sistema, contas, "PIX ENVIADO JOSE", 37.5, categoria=outra_despesa)
    saldo = sistema.saldo_conta(contas["banco"])

    assert sistema.mudar_categoria(lanc, contas["despesa"]) is True

    assert categoria_de(sistema, lanc) == contas["despesa"]
    assert sistema.saldo_conta(contas["banco"]) == pytest.approx(saldo), "dinheiro intacto"
    from app import db
    assert db.query_one("SELECT historico FROM lancamento WHERE id = ?",
                        (lanc,))["historico"] == "PIX ENVIADO JOSE"


def test_mesma_categoria_nao_mexe(sistema, contas):
    lanc = gasto(sistema, contas, "Algo")
    assert sistema.mudar_categoria(lanc, contas["despesa"]) is False


def test_gasto_nao_vira_recebimento(sistema, contas):
    lanc = gasto(sistema, contas, "Algo")
    with pytest.raises(sistema.RegraNegocioError):
        sistema.mudar_categoria(lanc, contas["receita"])


def test_aprende_para_a_proxima_importacao(sistema, contas, outra_despesa):
    from app import importacao
    lanc = gasto(sistema, contas, "PIX ENVIADO PADARIA CENTRAL", categoria=outra_despesa)

    sistema.mudar_categoria(lanc, contas["despesa"], aprender=True)

    item = importacao.ItemExtrato("2026-03-01", "PIX ENVIADO PADARIA CENTRAL", -8.0, "x1")
    assert importacao.sugerir_categoria(item)[0] == contas["despesa"]


def test_tela_muda_varios_de_uma_vez(sistema, contas, outra_despesa, raiz_tk):
    modulo = importlib.reload(importlib.import_module("app.ui.lancamentos"))
    ids = [gasto(sistema, contas, f"PIX ENVIADO {n}", categoria=outra_despesa)
           for n in ("ANA", "BIA", "CAIO")]
    tela = modulo.Lancamentos(raiz_tk, AppFalso())
    try:
        tela.recarregar()
        tela.tabela.tree.selection_set((str(ids[0]), str(ids[2])))
        dialogos = []
        original = modulo.DialogoNovaCategoria
        modulo.DialogoNovaCategoria = lambda *a: dialogos.append(original(*a)) or dialogos[-1]
        tela.mudar_categoria()
        dialogo = dialogos[0]
        dialogo.grab_release()
        dialogo.var_lembrar.set(False)
        dialogo.sel_categoria.set_conta_id(contas["despesa"])
        dialogo.salvar()

        assert categoria_de(sistema, ids[0]) == contas["despesa"]
        assert categoria_de(sistema, ids[2]) == contas["despesa"]
        assert categoria_de(sistema, ids[1]) == outra_despesa, "a não selecionada fica"
    finally:
        modulo.DialogoNovaCategoria = original
        for filho in raiz_tk.winfo_children():
            filho.destroy()


# --------------------------------------------------------------------------- #
# Salário diferente do previsto
# --------------------------------------------------------------------------- #
def meses_atras(sistema, n):
    mes = sistema.mes_atual()
    for _ in range(n):
        mes = sistema._mes_anterior(mes)
    return mes


@pytest.fixture()
def renda(sistema, contas):
    """Renda fixa de 3.000 começando há 3 meses, com os meses já gerados."""
    inicio = meses_atras(sistema, 3)
    rec = sistema.salvar_recorrencia(None, "RECEBER", "Empresa", "Empresa", 3000.0, 5,
                                     contas["receita"], None, inicio)
    sistema.gerar_titulos_recorrentes()
    titulo = sistema.salvar_titulo(None, "RECEBER", "Empresa", "", 3000.0, f"{inicio}-05",
                                   contas["receita"], None)
    from app import db
    db.execute("UPDATE titulo SET recorrencia_id = ?, competencia = ? WHERE id = ?",
               (rec, inicio, titulo))
    for n in (2, 1):
        mes = meses_atras(sistema, n)
        novo = sistema.salvar_titulo(None, "RECEBER", "Empresa", "", 3000.0, f"{mes}-05",
                                     contas["receita"], None)
        db.execute("UPDATE titulo SET recorrencia_id = ?, competencia = ? WHERE id = ?",
                   (rec, mes, novo))
    return rec


def receber_meses(sistema, contas, rec, valores):
    from app import db
    titulos = db.query("SELECT * FROM titulo WHERE recorrencia_id = ? AND competencia < ?"
                       " ORDER BY competencia", (rec, sistema.mes_atual()))
    for titulo, valor in zip(titulos, valores):
        sistema.baixar_titulo(titulo["id"], titulo["vencimento"], valor, contas["banco"])


def test_tres_meses_parecidos_abaixo_sugerem_o_valor_novo(sistema, contas, renda):
    receber_meses(sistema, contas, renda, [1840.55, 1850.10, 1845.00])

    sugestoes = sistema.sugestoes_de_reajuste_de_renda()

    assert len(sugestoes) == 1
    assert sugestoes[0]["sugerido"] == 1845.00
    assert sugestoes[0]["previsto"] == 3000.0


def test_um_mes_diferente_nao_sugere(sistema, contas, renda):
    receber_meses(sistema, contas, renda, [3000.0, 3000.0, 1840.55])
    assert sistema.sugestoes_de_reajuste_de_renda() == []


def test_valores_espalhados_nao_sugerem(sistema, contas, renda):
    """Um mês 1.000, outro 2.500: não é um salário novo, é variação."""
    receber_meses(sistema, contas, renda, [1000.0, 2500.0, 1800.0])
    assert sistema.sugestoes_de_reajuste_de_renda() == []


def test_ignorar_cala_a_sugestao(sistema, contas, renda):
    receber_meses(sistema, contas, renda, [1840.55, 1850.10, 1845.00])
    sistema.ignorar_reajuste_de_renda(renda, 1845.00)
    assert sistema.sugestoes_de_reajuste_de_renda() == []


def test_aplicar_pela_tela_muda_os_meses_em_aberto(sistema, contas, renda, raiz_tk):
    receber_meses(sistema, contas, renda, [1840.55, 1850.10, 1845.00])
    modulo = importlib.reload(importlib.import_module("app.ui.salarios"))
    tela = modulo.Salarios(raiz_tk, AppFalso())
    try:
        tela.recarregar()
        assert tela.faixa_reajuste.visivel
        tela._aplicar_reajuste()

        from app import db
        abertos = db.query("SELECT valor FROM titulo WHERE recorrencia_id = ?"
                           " AND status = 'ABERTO'", (renda,))
        assert abertos and all(float(t["valor"]) == 1845.00 for t in abertos)
        pagos = db.query("SELECT valor_liquidado FROM titulo WHERE recorrencia_id = ?"
                         " AND status = 'QUITADO'", (renda,))
        assert sorted(float(p["valor_liquidado"]) for p in pagos) == [1840.55, 1845.0,
                                                                     1850.10]
        assert not tela.faixa_reajuste.visivel
    finally:
        for filho in raiz_tk.winfo_children():
            filho.destroy()
