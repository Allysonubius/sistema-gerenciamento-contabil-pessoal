"""Relatórios: balancete, razão, DRE, balanço e a visão mês a mês."""
from __future__ import annotations

from datetime import date
from app import db
from app.services import (CENTAVO, GRUPO_DO_FLUXO, _dia_anterior, grupo_da_conta, listar_carteiras, listar_contas, mes_atual, mes_nome, meses_de_compromisso, obter_conta, partidas_do_lancamento, primeiro_mes_registrado, saldo_com_filhos, saldo_conta)


# --------------------------------------------------------------------------- #
# Relatórios
# --------------------------------------------------------------------------- #
def balancete(desde: str, ate: str, ocultar_zerados: bool = True) -> list[dict]:
    linhas: list[dict] = []
    for conta in listar_contas():
        if conta["aceita_lancamento"]:
            row = db.query_one(
                "SELECT COALESCE(SUM(CASE WHEN p.tipo='D' THEN p.valor END),0) AS d,"
                "       COALESCE(SUM(CASE WHEN p.tipo='C' THEN p.valor END),0) AS c"
                " FROM partida p JOIN lancamento l ON l.id=p.lancamento_id"
                " WHERE p.conta_id=? AND l.data BETWEEN ? AND ?",
                (conta["id"], desde, ate),
            )
            debito, credito = float(row["d"]), float(row["c"])
            anterior = saldo_conta(conta["id"], ate=_dia_anterior(desde))
        else:
            debito = credito = anterior = 0.0

        saldo = saldo_com_filhos(conta["id"], ate=ate)
        if conta["aceita_lancamento"] and ocultar_zerados and not any(
            (abs(debito) > CENTAVO, abs(credito) > CENTAVO, abs(saldo) > CENTAVO, abs(anterior) > CENTAVO)
        ):
            continue
        linhas.append({
            "codigo": conta["codigo"],
            "nome": conta["nome"],
            "sintetica": not conta["aceita_lancamento"],
            "anterior": round(anterior, 2),
            "debito": round(debito, 2),
            "credito": round(credito, 2),
            "saldo": saldo,
            "natureza": conta["natureza"],
        })
    if ocultar_zerados:
        # Remove sintéticas sem nenhuma analítica visível abaixo delas.
        visiveis = {l["codigo"] for l in linhas if not l["sintetica"]}
        linhas = [
            l for l in linhas
            if not l["sintetica"] or any(v.startswith(l["codigo"] + ".") for v in visiveis)
        ]
    return linhas




def razao(conta_id: int, desde: str, ate: str) -> tuple[float, list[dict]]:
    conta = obter_conta(conta_id)
    if conta is None:
        return 0.0, []
    saldo = saldo_conta(conta_id, ate=_dia_anterior(desde))
    movimentos = db.query(
        "SELECT l.id, l.data, l.historico, l.documento, p.tipo, p.valor"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE p.conta_id = ? AND l.data BETWEEN ? AND ?"
        " ORDER BY l.data, l.id",
        (conta_id, desde, ate),
    )
    linhas, acumulado = [], saldo
    for m in movimentos:
        delta = m["valor"] if m["tipo"] == conta["natureza"] else -m["valor"]
        acumulado = round(acumulado + delta, 2)
        contrapartida = db.query(
            "SELECT c.codigo, c.nome FROM partida p JOIN conta c ON c.id = p.conta_id"
            " WHERE p.lancamento_id = ? AND p.conta_id <> ?",
            (m["id"], conta_id),
        )
        linhas.append({
            "data": m["data"],
            "lancamento": m["id"],
            "historico": m["historico"],
            "documento": m["documento"],
            "contrapartida": ", ".join(f"{c['codigo']} {c['nome']}" for c in contrapartida),
            "debito": m["valor"] if m["tipo"] == "D" else 0.0,
            "credito": m["valor"] if m["tipo"] == "C" else 0.0,
            "saldo": acumulado,
        })
    return saldo, linhas


def dre(desde: str, ate: str) -> dict:
    def agrupar(tipo: str) -> list[dict]:
        rows = db.query(
            "SELECT c.id, c.codigo, c.nome, c.natureza,"
            " COALESCE(SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END),0) AS liquido"
            " FROM conta c JOIN partida p ON p.conta_id = c.id"
            " JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE c.tipo = ? AND l.data BETWEEN ? AND ?"
            " GROUP BY c.id ORDER BY c.codigo",
            (tipo, desde, ate),
        )
        saida = []
        for r in rows:
            valor = float(r["liquido"]) if r["natureza"] == "D" else -float(r["liquido"])
            if abs(valor) > CENTAVO:
                saida.append({"codigo": r["codigo"], "nome": r["nome"], "valor": round(valor, 2)})
        return saida

    receitas = agrupar("RECEITA")
    despesas = agrupar("DESPESA")
    total_receitas = round(sum(r["valor"] for r in receitas), 2)
    total_despesas = round(sum(d["valor"] for d in despesas), 2)
    return {
        "receitas": receitas,
        "despesas": despesas,
        "total_receitas": total_receitas,
        "total_despesas": total_despesas,
        "resultado": round(total_receitas - total_despesas, 2),
    }


def balanco(ate: str) -> dict:
    def grupo(tipo: str) -> list[dict]:
        saida = []
        for conta in db.query("SELECT * FROM conta WHERE tipo = ? ORDER BY codigo", (tipo,)):
            saldo = saldo_com_filhos(conta["id"], ate=ate)
            if abs(saldo) > CENTAVO:
                saida.append({
                    "codigo": conta["codigo"],
                    "nome": conta["nome"],
                    "sintetica": not conta["aceita_lancamento"],
                    "valor": saldo,
                })
        return saida

    ativo = grupo("ATIVO")
    passivo = grupo("PASSIVO")
    patrimonio = grupo("PATRIMONIO")
    resultado = dre("0001-01-01", ate)["resultado"]

    total_ativo = round(sum(a["valor"] for a in ativo if a["codigo"].count(".") == 0), 2)
    total_passivo = round(sum(p["valor"] for p in passivo if p["codigo"].count(".") == 0), 2)
    total_pl = round(sum(p["valor"] for p in patrimonio if p["codigo"].count(".") == 0) + resultado, 2)
    return {
        "ativo": ativo,
        "passivo": passivo,
        "patrimonio": patrimonio,
        "resultado_exercicio": resultado,
        "total_ativo": total_ativo,
        "total_passivo": total_passivo,
        "total_pl": total_pl,
        "diferenca": round(total_ativo - (total_passivo + total_pl), 2),
    }


def livro_diario(desde: str, ate: str) -> list[dict]:
    lancamentos = db.query(
        "SELECT * FROM lancamento WHERE data BETWEEN ? AND ? ORDER BY data, id", (desde, ate)
    )
    return [
        {
            "id": l["id"],
            "data": l["data"],
            "historico": l["historico"],
            "documento": l["documento"],
            "valor": l["valor"],
            "partidas": [dict(p) for p in partidas_do_lancamento(l["id"])],
        }
        for l in lancamentos
    ]


def fluxo_mensal(meses: int = 12) -> list[dict]:
    """Receitas e despesas por mês, até o mês corrente.

    Parcelas de compras já lançadas para o futuro ficam de fora: aqui o assunto
    é o que já aconteceu.
    """
    rows = db.query(
        "SELECT substr(l.data,1,7) AS mes, c.tipo,"
        " SUM(CASE WHEN p.tipo = c.natureza THEN p.valor ELSE -p.valor END) AS total"
        " FROM partida p JOIN lancamento l ON l.id=p.lancamento_id"
        " JOIN conta c ON c.id=p.conta_id WHERE c.tipo IN ('RECEITA','DESPESA')"
        " AND substr(l.data,1,7) <= ?"
        " GROUP BY mes, c.tipo ORDER BY mes", (mes_atual(),)
    )
    mapa: dict[str, dict] = {}
    for r in rows:
        item = mapa.setdefault(r["mes"], {"mes": r["mes"], "receita": 0.0, "despesa": 0.0})
        chave = "receita" if r["tipo"] == "RECEITA" else "despesa"
        item[chave] = round(float(r["total"] or 0.0), 2)
    serie = sorted(mapa.values(), key=lambda x: x["mes"])[-meses:]
    for item in serie:
        item["saldo"] = round(item["receita"] - item["despesa"], 2)
    return serie


# --------------------------------------------------------------------------- #
# Visão mês a mês
# --------------------------------------------------------------------------- #






def _variacao_das_carteiras(tamanho: int) -> dict[str, dict[str, float]]:
    """Quanto o dinheiro e o guardado variaram em cada período do histórico.

    ``tamanho`` é quantos caracteres da data formam o período: 7 para mês, 4
    para ano. Devolve ``{periodo: {"dinheiro": x, "guardado": y}}``.

    A separação é a mesma das outras telas: dinheiro é o que está nas contas
    marcadas como disponível; aplicações e saldos que não são dinheiro livre
    ficam em "guardado". Somados numa coluna só, o relatório dizia "em conta"
    para um valor que o resto da ferramenta chama de Dinheiro + Investido +
    Outros — e os dois números nunca batiam.

    Conta desativada continua contando no passado: o dinheiro que ela teve
    existiu, e tirá-la reescreveria os meses em que ele estava lá.
    """
    grupos = {c["id"]: grupo_da_conta(c)
              for c in listar_carteiras(apenas_ativas=False) if c["tipo"] == "ATIVO"}
    saida: dict[str, dict[str, float]] = {}
    for row in db.query(
            f"SELECT substr(l.data,1,{int(tamanho)}) AS periodo, p.conta_id,"
            " SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS total"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " JOIN conta c ON c.id = p.conta_id"
            " WHERE c.tipo='ATIVO' AND c.eh_carteira = 1"
            " GROUP BY periodo, p.conta_id"):
        chave = "dinheiro" if grupos.get(row["conta_id"]) == GRUPO_DO_FLUXO else "guardado"
        item = saida.setdefault(row["periodo"], {"dinheiro": 0.0, "guardado": 0.0})
        item[chave] = round(item[chave] + float(row["total"] or 0.0), 2)
    return saida


def resumo_mensal(meses: list[str]) -> list[dict]:
    """Entrou, saiu, sobrou, acumulado e dinheiro em conta no fim de cada mês."""
    if not meses:
        return []

    movimento = {m: {"receita": 0.0, "despesa": 0.0} for m in meses}
    for row in db.query(
            "SELECT substr(l.data,1,7) AS mes, c.tipo,"
            " SUM(CASE WHEN p.tipo = c.natureza THEN p.valor ELSE -p.valor END) AS total"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " JOIN conta c ON c.id = p.conta_id"
            " WHERE c.tipo IN ('RECEITA','DESPESA') AND substr(l.data,1,7) BETWEEN ? AND ?"
            " GROUP BY mes, c.tipo", (meses[0], meses[-1])):
        if row["mes"] in movimento:
            chave = "receita" if row["tipo"] == "RECEITA" else "despesa"
            movimento[row["mes"]][chave] = round(float(row["total"] or 0.0), 2)

    # Variação do dinheiro e do guardado por mês, para acumular os saldos.
    variacao = _variacao_das_carteiras(7)
    saldo = round(sum(v["dinheiro"] for m, v in variacao.items() if m < meses[0]), 2)
    guardado = round(sum(v["guardado"] for m, v in variacao.items() if m < meses[0]), 2)

    linhas, acumulado = [], 0.0
    for mes in meses:
        receita = movimento[mes]["receita"]
        despesa = movimento[mes]["despesa"]
        sobrou = round(receita - despesa, 2)
        acumulado = round(acumulado + sobrou, 2)
        do_mes = variacao.get(mes, {"dinheiro": 0.0, "guardado": 0.0})
        saldo = round(saldo + do_mes["dinheiro"], 2)
        guardado = round(guardado + do_mes["guardado"], 2)
        linhas.append({
            "mes": mes,
            "nome": mes_nome(mes),
            "receita": receita,
            "despesa": despesa,
            "sobrou": sobrou,
            "acumulado": acumulado,
            "saldo_contas": saldo,
            "saldo_guardado": guardado,
        })
    return linhas


def anos_do_historico() -> list[str]:
    """Todos os anos entre o primeiro registro e o último, sem buracos."""
    row = db.query_one("SELECT MIN(data) AS a, MAX(data) AS b FROM lancamento")
    if not row or not row["a"]:
        return []
    primeiro, ultimo = int(row["a"][:4]), int(row["b"][:4])
    ultimo = max(ultimo, date.today().year)
    return [str(ano) for ano in range(primeiro, ultimo + 1)]


def resumo_anual() -> list[dict]:
    """Entrou, saiu, resultado e dinheiro em conta no fim de cada ano.

    É a visão que faltava: mês a mês mostra o detalhe, mas só o ano mostra se a
    vida financeira está melhorando ou piorando de um período para o outro.
    """
    anos = anos_do_historico()
    if not anos:
        return []

    movimento = {ano: {"receita": 0.0, "despesa": 0.0} for ano in anos}
    for row in db.query(
            "SELECT substr(l.data,1,4) AS ano, c.tipo,"
            " SUM(CASE WHEN p.tipo = c.natureza THEN p.valor ELSE -p.valor END) AS total"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " JOIN conta c ON c.id = p.conta_id"
            " WHERE c.tipo IN ('RECEITA','DESPESA') GROUP BY ano, c.tipo"):
        if row["ano"] in movimento:
            chave = "receita" if row["tipo"] == "RECEITA" else "despesa"
            movimento[row["ano"]][chave] = round(float(row["total"] or 0.0), 2)

    variacao = _variacao_das_carteiras(4)

    # Quantos meses cada ano teve de fato: o primeiro começa no mês do primeiro
    # registro e o ano corrente termina neste mês. Sem isso, a média mensal de
    # um ano de três meses sairia dividida por doze.
    primeiro_mes = primeiro_mes_registrado() or ""
    hoje = date.today()
    linhas, acumulado, saldo, guardado = [], 0.0, 0.0, 0.0
    for ano in anos:
        receita = movimento[ano]["receita"]
        despesa = movimento[ano]["despesa"]
        resultado = round(receita - despesa, 2)
        acumulado = round(acumulado + resultado, 2)
        do_ano = variacao.get(ano, {"dinheiro": 0.0, "guardado": 0.0})
        saldo = round(saldo + do_ano["dinheiro"], 2)
        guardado = round(guardado + do_ano["guardado"], 2)

        inicio = int(primeiro_mes[5:]) if primeiro_mes[:4] == ano else 1
        fim = hoje.month if int(ano) == hoje.year else 12
        meses = max(1, fim - inicio + 1)
        linhas.append({
            "ano": ano,
            "receita": receita,
            "despesa": despesa,
            "resultado": resultado,
            "acumulado": acumulado,
            "saldo_contas": saldo,
            "saldo_guardado": guardado,
            "meses": meses,
            "media_receita": round(receita / meses, 2),
            "media_despesa": round(despesa / meses, 2),
            "sobra_pct": round(resultado / receita * 100, 1) if receita > CENTAVO else 0.0,
            "parcial": int(ano) == hoje.year,
            "futuro": int(ano) > hoje.year,
        })
    return linhas


# --------------------------------------------------------------------------- #
# Até onde a previsão precisa olhar
# --------------------------------------------------------------------------- #
# Projetar 90 dias enquanto há parcelas cadastradas até 2027 esconde justamente
# o que importa: o compromisso inteiro. O horizonte passa a ser o dos próprios
# títulos em aberto.
def ultimo_compromisso() -> str | None:
    """Vencimento mais distante entre as contas ainda em aberto."""
    row = db.query_one("SELECT MAX(vencimento) AS v FROM titulo WHERE status='ABERTO'")
    return row["v"] if row and row["v"] else None




def dias_de_compromisso(minimo: int = 90, maximo: int = 3660) -> int:
    fim = ultimo_compromisso()
    if not fim:
        return minimo
    dias = (date.fromisoformat(fim) - date.today()).days + 1
    return max(minimo, min(dias, maximo))


def horizonte_da_previsao() -> dict:
    """O que a previsão alcança hoje, em texto pronto para a tela."""
    fim = ultimo_compromisso()
    abertos = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(valor),0) AS total FROM titulo"
        " WHERE status='ABERTO'")
    return {
        "ate": fim or "",
        "meses": meses_de_compromisso(),
        "dias": dias_de_compromisso(),
        "titulos": int(abertos["n"]) if abertos else 0,
        "total": round(float(abertos["total"]), 2) if abertos else 0.0,
    }


def matriz_categorias(meses: list[str], tipo: str = "DESPESA") -> list[dict]:
    """Uma linha por categoria com o valor de cada mês, mais total e média."""
    if not meses:
        return []
    valores: dict[int, dict] = {}
    for row in db.query(
            "SELECT c.id, c.nome, substr(l.data,1,7) AS mes,"
            " SUM(CASE WHEN p.tipo = c.natureza THEN p.valor ELSE -p.valor END) AS total"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " JOIN conta c ON c.id = p.conta_id"
            " WHERE c.tipo = ? AND substr(l.data,1,7) BETWEEN ? AND ?"
            " GROUP BY c.id, mes", (tipo, meses[0], meses[-1])):
        item = valores.setdefault(row["id"], {"nome": row["nome"],
                                              "meses": {m: 0.0 for m in meses}})
        if row["mes"] in item["meses"]:
            item["meses"][row["mes"]] = round(float(row["total"] or 0.0), 2)

    linhas = []
    for item in valores.values():
        total = round(sum(item["meses"].values()), 2)
        if abs(total) < CENTAVO:
            continue
        item["total"] = total
        # Dividida por todos os meses da janela, e não só pelos que tiveram
        # movimento: é a única média que se pode somar. Pelos meses com
        # movimento, a soma das médias das categorias chegava a quase o dobro
        # da média da linha TOTAL, na mesma tabela.
        item["media"] = round(total / len(meses), 2)
        ultimo = item["meses"][meses[-1]]
        anterior = item["meses"][meses[-2]] if len(meses) > 1 else 0.0
        item["variacao"] = round(ultimo - anterior, 2)
        linhas.append(item)
    return sorted(linhas, key=lambda x: x["total"], reverse=True)


def despesas_por_categoria(desde: str, ate: str, limite: int = 10) -> list[dict]:
    rows = db.query(
        "SELECT c.nome, SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS total"
        " FROM partida p JOIN lancamento l ON l.id=p.lancamento_id"
        " JOIN conta c ON c.id=p.conta_id"
        " WHERE c.tipo='DESPESA' AND l.data BETWEEN ? AND ?"
        " GROUP BY c.id HAVING total > 0 ORDER BY total DESC LIMIT ?",
        (desde, ate, limite),
    )
    return [{"nome": r["nome"], "total": round(float(r["total"]), 2)} for r in rows]
