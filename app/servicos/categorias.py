"""Categorias sem uso e o que existe dentro de uma conta."""
from __future__ import annotations

from datetime import date
from datetime import timedelta
from app import db
from app.services import (ROTULO_TIPO, _mes_seguinte, hoje_iso, mes_nome, obter_conta, resumo_fechamento)


# --------------------------------------------------------------------------- #
# Categorias que nunca foram usadas
# --------------------------------------------------------------------------- #
# Onde uma conta pode estar amarrada. Aparecendo em qualquer um destes lugares
# ela não está sem uso, mesmo sem nenhum lançamento.
VINCULOS_DE_CONTA = (
    ("partida", "conta_id"),
    ("conta", "pai_id"),
    ("conta", "conta_garantia_id"),
    ("conta", "conta_pagamento_id"),
    ("titulo", "conta_id"),
    ("titulo", "conta_pagamento_id"),
    ("recorrencia", "conta_id"),
    ("recorrencia", "conta_pagamento_id"),
    ("orcamento", "conta_id"),
    ("meta", "conta_id"),
    ("emprestimo", "conta_id"),
    ("compra_parcelada", "cartao_id"),
    ("compra_parcelada", "categoria_id"),
    ("divida_quitacao", "conta_id"),
    ("divida_quitacao", "conta_dinheiro_id"),
    ("regra_categoria", "conta_id"),
    ("fatura", "conta_id"),
)


def contas_sem_uso() -> list[dict]:
    """Categorias analíticas ativas que nunca foram usadas e nada referencia.

    Carteiras e cartões ficam de fora de propósito: uma conta de dinheiro
    recém-criada ainda não tem movimento e não é sobra do plano padrão.
    """
    where = " AND ".join(
        f"NOT EXISTS (SELECT 1 FROM {tabela} v WHERE v.{coluna} = c.id)"
        for tabela, coluna in VINCULOS_DE_CONTA)
    return [{"id": r["id"], "codigo": r["codigo"], "nome": r["nome"],
             "tipo": r["tipo"], "rotulo": ROTULO_TIPO.get(r["tipo"], r["tipo"])}
            for r in db.query(
                "SELECT c.id, c.codigo, c.nome, c.tipo FROM conta c"
                " WHERE c.aceita_lancamento = 1 AND c.ativo = 1 AND c.eh_carteira = 0"
                f" AND {where} ORDER BY c.codigo")]














# --------------------------------------------------------------------------- #
# O que existe dentro de uma conta
# --------------------------------------------------------------------------- #
# Arquivar uma categoria é uma decisão pequena, mas é uma decisão: a pessoa
# merece ver o que há dentro antes de dizer sim, em vez de confiar na palavra
# do programa de que "nunca foi usada".
def uso_da_conta(conta_id: int) -> dict:
    """Tudo o que está ligado a uma conta, contado um a um."""
    def contar(sql: str, *params) -> int:
        linha = db.query_one(sql, params)
        return int(linha["n"]) if linha else 0

    movimento = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(p.valor),0) AS total, MAX(l.data) AS ultimo"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE p.conta_id = ?", (conta_id,))
    conta = obter_conta(conta_id)
    return {
        "id": conta_id,
        "nome": conta["nome"] if conta else "",
        "codigo": conta["codigo"] if conta else "",
        "ativa": bool(conta["ativo"]) if conta else False,
        "lancamentos": int(movimento["n"]) if movimento else 0,
        "movimentado": round(float(movimento["total"] or 0), 2) if movimento else 0.0,
        "ultimo_uso": (movimento["ultimo"] or "") if movimento else "",
        "titulos": contar("SELECT COUNT(*) AS n FROM titulo WHERE conta_id = ?"
                          " OR conta_pagamento_id = ?", conta_id, conta_id),
        "contas_fixas": contar("SELECT COUNT(*) AS n FROM recorrencia WHERE conta_id = ?"
                               " OR conta_pagamento_id = ?", conta_id, conta_id),
        "orcamentos": contar("SELECT COUNT(*) AS n FROM orcamento WHERE conta_id = ?",
                             conta_id),
        "metas": contar("SELECT COUNT(*) AS n FROM meta WHERE conta_id = ?", conta_id),
        "compras": contar("SELECT COUNT(*) AS n FROM compra_parcelada WHERE cartao_id = ?"
                          " OR categoria_id = ?", conta_id, conta_id),
        "filhas": contar("SELECT COUNT(*) AS n FROM conta WHERE pai_id = ?", conta_id),
        "regras": contar("SELECT COUNT(*) AS n FROM regra_categoria WHERE conta_id = ?",
                         conta_id),
    }


def esta_vazia(uso: dict) -> bool:
    """Nada em lugar nenhum — é o que autoriza arquivar sem pensar duas vezes."""
    return not any(uso[chave] for chave in (
        "lancamentos", "titulos", "contas_fixas", "orcamentos", "metas", "compras",
        "filhas", "regras"))


def detalhe_das_contas_sem_uso() -> list[dict]:
    """As candidatas a arquivar, cada uma com a prova de que está vazia."""
    detalhes = []
    for conta in contas_sem_uso():
        uso = uso_da_conta(conta["id"])
        pai = db.query_one(
            "SELECT p.nome FROM conta c LEFT JOIN conta p ON p.id = c.pai_id"
            " WHERE c.id = ?", (conta["id"],))
        detalhes.append({**conta, **uso,
                         "grupo": (pai["nome"] if pai and pai["nome"] else ""),
                         "vazia": esta_vazia(uso)})
    return detalhes


def arquivar_contas_sem_uso(ids: list[int] | None = None) -> int:
    """Tira do caminho as categorias sem uso — sem apagar nada.

    Desativar basta: elas somem dos seletores e de qualquer soma, e voltam a
    qualquer momento na tela Categorias. Apagar seria irreversível por um
    ganho que é só de arrumação.
    """
    candidatas = {c["id"] for c in contas_sem_uso()}
    alvos = candidatas if ids is None else candidatas & set(ids)
    if not alvos:
        return 0
    marcadores = ",".join("?" * len(alvos))
    # db.execute devolve o lastrowid, que num UPDATE não diz nada: o que
    # interessa aqui é quantas contas saíram do caminho.
    with db.transaction() as conn:
        conn.execute(f"UPDATE conta SET ativo = 0 WHERE id IN ({marcadores})",
                     tuple(alvos))
    return len(alvos)
