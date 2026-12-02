"""Conta fixa sem prazo com meses sem pagar: dividir o atraso, sem parar a conta.

A mensalidade de novembro que ficou sem pagar, somada à de dezembro, pesa o
dobro num mês só. A conta não tem prazo — mas o atraso tem um total, e é ele
que se divide, em parcelas à parte, enquanto a mensalidade segue normal.
"""
from __future__ import annotations

import pytest


def mes_anterior(sistema, meses: int = 1) -> str:
    mes = sistema.mes_atual()
    for _ in range(meses):
        mes = sistema._mes_anterior(mes)
    return mes


@pytest.fixture()
def mensalidade(sistema, contas):
    """Conta fixa sem prazo que começou há dois meses e nunca foi paga."""
    titulo = sistema.salvar_titulo(None, "PAGAR", "Mensalidade", "", 60.0,
                                   f"{mes_anterior(sistema, 2)}-05", contas["despesa"], None,
                                   multa_pct=0, juros_mes_pct=0)
    sistema.tornar_recorrente(titulo)
    rec = sistema.obter_titulo(titulo)["recorrencia_id"]
    sistema.gerar_titulos_recorrentes()
    return rec


def abertos(sistema, rec) -> list:
    from app import db
    return db.query("SELECT * FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
                    " ORDER BY competencia", (rec,))


def atrasados(sistema, rec) -> list:
    return [t for t in abertos(sistema, rec)
            if t["competencia"] < sistema.mes_atual() or t["vencimento"] < sistema.hoje_iso()]


def test_com_atraso_pode_dividir(sistema, contas, mensalidade):
    pode, motivo = sistema.pode_reparcelar(abertos(sistema, mensalidade)[0]["id"])
    assert pode, motivo


def test_a_base_e_so_o_atraso(sistema, contas, mensalidade):
    base = sistema.base_do_reparcelamento(abertos(sistema, mensalidade)[0]["id"])

    assert base["so_atrasadas"]
    assert base["quantas"] == len(atrasados(sistema, mensalidade))
    assert base["total"] == pytest.approx(60.0 * base["quantas"])
    assert all(t["competencia"] < sistema.mes_atual() or t["vencimento"] < sistema.hoje_iso()
               for t in base["abertas"])


def test_dividir_o_atraso_mantem_a_conta_se_repetindo(sistema, contas, mensalidade):
    antes = atrasados(sistema, mensalidade)
    futuros_antes = [t["id"] for t in abertos(sistema, mensalidade) if t not in antes]
    total = round(60.0 * len(antes), 2)
    proximo = f"{sistema._mes_seguinte(sistema.mes_atual())}-10"

    resultado = sistema.reparcelar(antes[0]["id"], 3, proximo)

    assert resultado["so_atrasadas"]
    novos = [sistema.obter_titulo(i) for i in resultado["ids"]]
    assert round(sum(float(t["valor"]) for t in novos), 2) == total
    assert all("atrasado" in t["descricao"] for t in novos)
    assert all(t["recorrencia_id"] is None for t in novos), "parcelas à parte"

    from app import db
    rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (mensalidade,))
    assert rec["ativo"] == 1 and not rec["fim"], "a conta continua se repetindo"
    assert [t["id"] for t in abertos(sistema, mensalidade)] == futuros_antes, \
        "os meses em dia não mudam"
    for antigo in antes:
        cancelado = sistema.obter_titulo(antigo["id"])
        assert cancelado["status"] == "CANCELADO", "fica no histórico"
        assert "renegociado" in (cancelado["observacao"] or "")


def test_a_geracao_nao_recria_os_meses_renegociados(sistema, contas, mensalidade):
    antes = atrasados(sistema, mensalidade)
    sistema.reparcelar(antes[0]["id"], 2, sistema.hoje_iso())

    sistema.gerar_titulos_recorrentes()

    assert atrasados(sistema, mensalidade) == []


def test_pagar_tudo_num_mes_so(sistema, contas, mensalidade):
    antes = atrasados(sistema, mensalidade)
    resultado = sistema.reparcelar(antes[0]["id"], 1, sistema.hoje_iso())

    assert len(resultado["ids"]) == 1
    novo = sistema.obter_titulo(resultado["ids"][0])
    assert novo["descricao"] == "Mensalidade — atrasado"
    assert float(novo["valor"]) == pytest.approx(60.0 * len(antes))
