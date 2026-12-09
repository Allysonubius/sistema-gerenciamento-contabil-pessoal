"""Orçamento por categoria e metas de poupança."""
from __future__ import annotations

from datetime import date
from datetime import datetime
from app import db
from app.services import (CENTAVO, RegraNegocioError, _ultimo_dia, hoje_iso, mes_atual, meses_do_historico, saldo_conta)


# --------------------------------------------------------------------------- #
# Orçamento por categoria
# --------------------------------------------------------------------------- #
def definir_orcamento(conta_id: int, valor: float, competencia: str = "") -> None:
    """Teto de gasto de uma categoria. Sem competência, vale para todos os meses."""
    if valor < 0:
        raise RegraNegocioError("O valor do orçamento não pode ser negativo.")
    if valor == 0:
        db.execute("DELETE FROM orcamento WHERE conta_id = ? AND competencia = ?",
                   (conta_id, competencia))
        return
    db.execute(
        "INSERT INTO orcamento (conta_id, competencia, valor) VALUES (?,?,?)"
        " ON CONFLICT(conta_id, competencia) DO UPDATE SET valor = excluded.valor",
        (conta_id, competencia, round(valor, 2)))


def teto_da_categoria(conta_id: int, competencia: str) -> tuple[float, bool]:
    """Devolve (valor, se_e_ajuste_do_mes)."""
    especifico = db.query_one(
        "SELECT valor FROM orcamento WHERE conta_id = ? AND competencia = ?",
        (conta_id, competencia))
    if especifico:
        return round(float(especifico["valor"]), 2), True
    padrao = db.query_one("SELECT valor FROM orcamento WHERE conta_id = ? AND competencia = ''",
                          (conta_id,))
    return (round(float(padrao["valor"]), 2), False) if padrao else (0.0, False)


DIAS_MINIMOS_PARA_RITMO = 5     # antes disso o mês é curto demais para extrapolar

# O orçamento se guia pelos três meses fechados mais recentes.
#
# Um mês só é um retrato, e retrato não distingue hábito de acidente: o mês do
# conserto do carro virava o teto do ano, e o mês de férias virava a promessa
# de que dali em diante se gasta pouco. Três meses bastam para separar as duas
# coisas e ainda são perto o suficiente da vida de agora — olhar meio ano para
# trás trazia valores de uma realidade que já mudou.
MESES_BASE_ORCAMENTO = 3


def _historico_da_categoria(conta_id: int, ate_competencia: str,
                            meses: int = MESES_BASE_ORCAMENTO) -> dict:
    """Quanto a categoria costuma consumir, olhando os meses fechados.

    Devolve média, mediana, piso, topo e quantas vezes o teto foi estourado. A
    mediana é o número honesto: um mês atípico (a viagem, o conserto do carro)
    puxa a média para cima e faria o orçamento inteiro mentir. O piso é o mês
    mais barato que de fato aconteceu — é a prova de que dá para gastar aquilo,
    e por isso é dele que sai a meta de enxugar.
    """
    anteriores = [m for m in meses_do_historico() if m < ate_competencia][-meses:]
    valores, estouros = [], 0
    for competencia in anteriores:
        ano, mes = (int(p) for p in competencia.split("-"))
        row = db.query_one(
            "SELECT COALESCE(SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END),0) AS t"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE p.conta_id = ? AND l.data BETWEEN ? AND ?",
            (conta_id, f"{competencia}-01",
             date(ano, mes, _ultimo_dia(ano, mes)).isoformat()))
        gasto = round(float(row["t"]), 2)
        valores.append(gasto)
        teto_do_mes, _ = teto_da_categoria(conta_id, competencia)
        if teto_do_mes > 0 and gasto > teto_do_mes + CENTAVO:
            estouros += 1

    usados = [v for v in valores if v > CENTAVO]
    if usados:
        ordenados = sorted(usados)
        meio = len(ordenados) // 2
        mediana = (ordenados[meio] if len(ordenados) % 2
                   else round((ordenados[meio - 1] + ordenados[meio]) / 2, 2))
        media = round(sum(usados) / len(usados), 2)
    else:
        mediana = media = 0.0
    # Média contando os meses sem gasto: é a única que pode ser somada entre
    # categorias sem inflar o total. Gasto que acontece de vez em quando não
    # pode entrar na projeção como se fosse todo mês.
    esperado = round(sum(valores) / len(valores), 2) if valores else 0.0
    return {"media": media, "mediana": round(mediana, 2), "esperado": esperado,
            "piso": round(min(usados), 2) if usados else 0.0,
            "topo": round(max(usados), 2) if usados else 0.0,
            "competencias": anteriores,
            "meses": len(valores), "meses_com_gasto": len(usados), "estouros": estouros}


def _comprometido_do_mes(inicio: str, fim: str) -> dict[int, float]:
    """O que já está contratado no mês e ainda não foi pago, por categoria.

    Conta fixa, boleto e parcela em aberto são gasto certo: deixá-los de fora
    fazia o "ainda posso gastar" prometer um dinheiro que já tem dono.
    """
    return {row["conta_id"]: round(float(row["total"]), 2) for row in db.query(
        "SELECT t.conta_id, SUM(t.valor) AS total FROM titulo t"
        " JOIN conta c ON c.id = t.conta_id"
        " WHERE t.tipo = 'PAGAR' AND t.status = 'ABERTO' AND c.tipo = 'DESPESA'"
        "   AND t.vencimento BETWEEN ? AND ? GROUP BY t.conta_id", (inicio, fim))}


def orcamento_do_mes(competencia: str | None = None,
                     incluir_sem_teto: bool = True) -> list[dict]:
    """Previsto × gasto × comprometido de cada categoria de despesa no mês."""
    competencia = competencia or mes_atual()
    inicio = f"{competencia}-01"
    ano, mes = (int(p) for p in competencia.split("-"))
    fim = date(ano, mes, _ultimo_dia(ano, mes)).isoformat()

    # Pela mesma noção de hoje que o resto do sistema usa: com date.today()
    # direto, o orçamento discordava de todas as outras telas sempre que a
    # data era simulada — e o teste da projeção passava 30 dias por mês.
    hoje = date.fromisoformat(hoje_iso())
    dias_no_mes = _ultimo_dia(ano, mes)
    if hoje.strftime("%Y-%m") == competencia:
        dias_corridos, dias_restantes = hoje.day, dias_no_mes - hoje.day
    elif hoje.strftime("%Y-%m") > competencia:
        dias_corridos, dias_restantes = dias_no_mes, 0
    else:
        dias_corridos, dias_restantes = 0, dias_no_mes

    gastos = {row["id"]: round(float(row["total"]), 2) for row in db.query(
        "SELECT c.id, SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS total"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " JOIN conta c ON c.id = p.conta_id"
        " WHERE c.tipo='DESPESA' AND l.data BETWEEN ? AND ? GROUP BY c.id", (inicio, fim))}
    # O que veio de baixa de conta a pagar é gasto certo, não ritmo do dia a dia.
    fixos_pagos = {row["id"]: round(float(row["total"]), 2) for row in db.query(
        "SELECT c.id, SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS total"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " JOIN conta c ON c.id = p.conta_id"
        " WHERE c.tipo='DESPESA' AND l.origem = 'BAIXA' AND l.data BETWEEN ? AND ?"
        " GROUP BY c.id", (inicio, fim))}
    comprometidos = _comprometido_do_mes(inicio, fim)

    linhas = []
    for conta in db.query("SELECT * FROM conta WHERE tipo='DESPESA' AND aceita_lancamento=1"
                          " AND ativo=1 ORDER BY codigo"):
        teto, ajustado = teto_da_categoria(conta["id"], competencia)
        gasto = gastos.get(conta["id"], 0.0)
        comprometido = comprometidos.get(conta["id"], 0.0)
        if teto <= 0 and gasto <= CENTAVO and comprometido <= CENTAVO:
            continue
        if teto <= 0 and not incluir_sem_teto:
            continue

        historico = _historico_da_categoria(conta["id"], competencia)
        variavel = round(max(gasto - fixos_pagos.get(conta["id"], 0.0), 0.0), 2)

        # Projeção = o que já saiu + o que está contratado + a estimativa do que
        # ainda se gasta no dia a dia. Mês que nem começou não tem ritmo nenhum:
        # ali vale só o que já está agendado, senão a conta vira ficção.
        if dias_restantes <= 0 or dias_corridos <= 0:
            estimado = 0.0
        elif dias_corridos >= DIAS_MINIMOS_PARA_RITMO and variavel > CENTAVO:
            estimado = round(variavel / dias_corridos * dias_restantes, 2)
        else:
            # Começo de mês: o histórico esperado da categoria, proporcional ao
            # que falta — já descontando o que ela consumiu até aqui.
            esperado = max(historico["esperado"] - variavel, 0.0)
            estimado = round(esperado * dias_restantes / dias_no_mes, 2)

        projecao = round(gasto + comprometido + estimado, 2)
        restante = round(teto - gasto, 2) if teto > 0 else 0.0
        livre = round(teto - gasto - comprometido, 2) if teto > 0 else 0.0
        linhas.append({
            "conta_id": conta["id"],
            "codigo": conta["codigo"],
            "nome": conta["nome"],
            "teto": teto,
            "ajuste_do_mes": ajustado,
            "gasto": gasto,
            "comprometido": comprometido,
            "restante": restante,
            "livre": livre,
            "percentual": round(gasto / teto * 100, 1) if teto > 0 else 0.0,
            "percentual_com_comprometido": (round((gasto + comprometido) / teto * 100, 1)
                                            if teto > 0 else 0.0),
            "projecao": projecao,
            "media_historica": historico["media"],
            "mediana_historica": historico["mediana"],
            "meses_historico": historico["meses_com_gasto"],
            "estouros_anteriores": historico["estouros"],
            # A base é o que a categoria costuma consumir nos meses fechados —
            # e serve de régua mesmo onde nunca se definiu um teto, que é
            # justamente onde o gasto crescia sem ninguém notar.
            "base": historico["mediana"],
            "piso_historico": historico["piso"],
            "topo_historico": historico["topo"],
            "meses_base": historico["meses"],
            "acima_da_base": (historico["mediana"] > CENTAVO
                              and gasto > historico["mediana"] + CENTAVO),
            "excesso_sobre_base": (round(gasto - historico["mediana"], 2)
                                   if historico["mediana"] > CENTAVO
                                   and gasto > historico["mediana"] + CENTAVO else 0.0),
            "vai_passar_da_base": (historico["mediana"] > CENTAVO
                                   and gasto <= historico["mediana"] + CENTAVO
                                   and projecao > historico["mediana"] + CENTAVO),
            "estourou": teto > 0 and gasto > teto + CENTAVO,
            "risco": teto > 0 and not gasto > teto and projecao > teto + CENTAVO,
            "por_dia_restante": (round(livre / dias_restantes, 2)
                                 if teto > 0 and dias_restantes > 0 and livre > 0 else 0.0),
        })
    return sorted(linhas, key=lambda x: (-x["teto"], -x["gasto"]))


def renda_do_mes(competencia: str | None = None) -> dict:
    """O que entra no mês: o que já caiu mais o que ainda está previsto.

    É a âncora do orçamento — planejar sem saber quanto entra é adivinhação.
    """
    competencia = competencia or mes_atual()
    ano, mes = (int(p) for p in competencia.split("-"))
    inicio = f"{competencia}-01"
    fim = date(ano, mes, _ultimo_dia(ano, mes)).isoformat()

    recebido = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN p.tipo='C' THEN p.valor ELSE -p.valor END),0) AS t"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " JOIN conta c ON c.id = p.conta_id"
        " WHERE c.tipo = 'RECEITA' AND l.data BETWEEN ? AND ?", (inicio, fim))["t"]
    a_receber = db.query_one(
        "SELECT COALESCE(SUM(valor),0) AS t FROM titulo WHERE tipo = 'RECEBER'"
        " AND status = 'ABERTO' AND vencimento BETWEEN ? AND ?", (inicio, fim))["t"]
    recebido, a_receber = round(float(recebido), 2), round(float(a_receber), 2)
    return {"recebido": recebido, "a_receber": a_receber,
            "total": round(recebido + a_receber, 2)}


def renda_tipica(competencia: str | None = None,
                 meses: int = MESES_BASE_ORCAMENTO) -> dict:
    """Quanto costuma entrar por mês, pelos meses fechados mais recentes.

    Só conta o que de fato caiu na conta — previsão de recebimento é promessa,
    e orçamento feito de promessa é orçamento que fura.
    """
    competencia = competencia or mes_atual()
    anteriores = [m for m in meses_do_historico() if m < competencia][-meses:]
    valores = []
    for anterior in anteriores:
        ano, mes = (int(p) for p in anterior.split("-"))
        row = db.query_one(
            "SELECT COALESCE(SUM(CASE WHEN p.tipo='C' THEN p.valor ELSE -p.valor END),0) AS t"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " JOIN conta c ON c.id = p.conta_id"
            " WHERE c.tipo = 'RECEITA' AND l.data BETWEEN ? AND ?",
            (f"{anterior}-01", date(ano, mes, _ultimo_dia(ano, mes)).isoformat()))
        valores.append(round(float(row["t"]), 2))

    usados = sorted(v for v in valores if v > CENTAVO)
    if not usados:
        return {"tipica": 0.0, "piso": 0.0, "meses": len(valores), "competencias": anteriores}
    meio = len(usados) // 2
    mediana = (usados[meio] if len(usados) % 2
               else round((usados[meio - 1] + usados[meio]) / 2, 2))
    return {"tipica": round(mediana, 2), "piso": usados[0],
            "meses": len(usados), "competencias": anteriores}


def renda_de_referencia(competencia: str | None = None) -> dict:
    """A renda com que vale a pena planejar o mês.

    O mês em andamento quase sempre mostra menos do que vai entrar: o salário
    ainda não caiu, e só o que já caiu aparece. Planejar por esse número fazia
    o orçamento cortar tudo para caber numa renda que ainda ia chegar — e um
    plano que manda gastar menos do que as contas fixas já consomem não é
    plano, é ruído.

    Por isso, para o mês corrente ou futuro, vale o maior entre o que o mês já
    conhece e o que costuma entrar. Mês fechado é história: ali vale o que
    realmente entrou, e ponto.
    """
    competencia = competencia or mes_atual()
    do_mes = renda_do_mes(competencia)
    historico = renda_tipica(competencia)
    fechado = competencia < mes_atual()
    if fechado or do_mes["total"] >= historico["tipica"] - CENTAVO:
        usada, origem = do_mes["total"], "mes"
    else:
        usada, origem = historico["tipica"], "historico"
    return {
        "do_mes": do_mes["total"],
        "recebido": do_mes["recebido"],
        "a_receber": do_mes["a_receber"],
        "tipica": historico["tipica"],
        "meses_tipica": historico["meses"],
        "usada": round(usada, 2),
        "origem": origem,
    }


def resumo_orcamento(competencia: str | None = None) -> dict:
    competencia = competencia or mes_atual()
    linhas = orcamento_do_mes(competencia)
    com_teto = [l for l in linhas if l["teto"] > 0]
    previsto = round(sum(l["teto"] for l in com_teto), 2)
    gasto_com_teto = round(sum(l["gasto"] for l in com_teto), 2)
    gasto_total = round(sum(l["gasto"] for l in linhas), 2)
    comprometido = round(sum(l["comprometido"] for l in linhas), 2)
    projecao = round(sum(l["projecao"] for l in linhas), 2)
    renda = renda_do_mes(competencia)
    referencia = renda_de_referencia(competencia)

    return {
        "previsto": previsto,
        "gasto": gasto_com_teto,
        "gasto_total": gasto_total,
        "comprometido": comprometido,
        "sem_teto": round(gasto_total - gasto_com_teto, 2),
        "restante": round(previsto - gasto_com_teto, 2),
        # O que ainda dá para gastar depois de descontar o que já tem dono.
        "livre": round(previsto - gasto_com_teto - sum(l["comprometido"] for l in com_teto), 2),
        "percentual": round(gasto_com_teto / previsto * 100, 1) if previsto else 0.0,
        "projecao": projecao,
        # O que saiu do hábito, independentemente de haver teto. Ordenado pelo
        # tamanho do excesso: a pergunta é "onde o dinheiro vazou", e a resposta
        # útil começa pelo maior vazamento.
        "base_total": round(sum(l["base"] for l in linhas), 2),
        "acima_da_base": sorted((l for l in linhas if l["acima_da_base"]),
                                key=lambda l: -l["excesso_sobre_base"]),
        "excesso_sobre_base": round(sum(l["excesso_sobre_base"] for l in linhas), 2),
        "vao_passar_da_base": sorted((l for l in linhas if l["vai_passar_da_base"]),
                                     key=lambda l: -l["projecao"]),
        "renda": renda,
        "renda_referencia": referencia,
        # Quanto do que entra no mês já está planejado para sair.
        "percentual_da_renda": (round(previsto / renda["total"] * 100, 1)
                                if renda["total"] > CENTAVO else 0.0),
        "sobra_prevista": round(renda["total"] - projecao, 2),
        # O número que importa para segurar o gasto: o que ainda dá para gastar
        # sem fechar o mês no vermelho, já descontado o que tem dono.
        "limite_ate_o_fim": round(max(renda["total"] - gasto_total - comprometido, 0.0), 2),
        "estouradas": [l for l in linhas if l["estourou"]],
        "em_risco": [l for l in linhas if l["risco"]],
        "sem_teto_relevantes": [l for l in linhas if l["teto"] <= 0
                                and l["gasto"] + l["comprometido"] > CENTAVO],
        "categorias": linhas,
    }


def plano_sugerido(competencia: str | None = None, meses: int = MESES_BASE_ORCAMENTO,
                   folga_pct: float = 10.0) -> dict:
    """Propõe quanto gastar em cada categoria para o mês caber na renda.

    A base são os **três meses fechados mais recentes**, e dentro deles o mês
    mais barato de cada categoria: não é um número inventado para apertar, é um
    valor que já aconteceu — logo, cabe. O que já está contratado (conta fixa,
    boleto lançado) não entra na conta de corte — ele é piso, não escolha.

    A renda que ancora o plano é a de referência: o mês em andamento mostra só
    o que já caiu, e planejar por ele cortava tudo para caber num salário que
    ainda ia chegar.

    Quando nem o mínimo cabe na renda, o plano corta os variáveis na mesma
    proporção e avisa que o buraco é estrutural.
    """
    competencia = competencia or mes_atual()
    ano, mes = (int(p) for p in competencia.split("-"))
    inicio, fim = f"{competencia}-01", date(ano, mes, _ultimo_dia(ano, mes)).isoformat()
    referencia = renda_de_referencia(competencia)
    renda = referencia["usada"]
    comprometidos = _comprometido_do_mes(inicio, fim)
    gastos_do_mes = {row["id"]: round(float(row["total"]), 2) for row in db.query(
        "SELECT c.id, SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS total"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " JOIN conta c ON c.id = p.conta_id"
        " WHERE c.tipo='DESPESA' AND l.data BETWEEN ? AND ? GROUP BY c.id", (inicio, fim))}

    anteriores = [m for m in meses_do_historico() if m < competencia][-meses:]
    linhas = []
    for conta in db.query("SELECT * FROM conta WHERE tipo='DESPESA' AND aceita_lancamento=1"
                          " AND ativo=1 ORDER BY codigo"):
        gastos = []
        for anterior in anteriores:
            ano_a, mes_a = (int(p) for p in anterior.split("-"))
            row = db.query_one(
                "SELECT COALESCE(SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END),0)"
                " AS t FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
                " WHERE p.conta_id = ? AND l.data BETWEEN ? AND ?",
                (conta["id"], f"{anterior}-01",
                 date(ano_a, mes_a, _ultimo_dia(ano_a, mes_a)).isoformat()))
            gastos.append(round(float(row["t"]), 2))

        com_gasto = [g for g in gastos if g > CENTAVO]
        fixo = comprometidos.get(conta["id"], 0.0)
        if not com_gasto and fixo <= CENTAVO:
            continue
        minimo = min(com_gasto) if com_gasto else 0.0
        tipico = (round(sum(com_gasto) / len(com_gasto), 2) if com_gasto else 0.0)
        linhas.append({
            "conta_id": conta["id"],
            "nome": conta["nome"],
            "fixo": fixo,
            "minimo": round(minimo, 2),
            "tipico": tipico,
            "gasto": gastos_do_mes.get(conta["id"], 0.0),
            # O que dá para cortar é só a parte variável acima do contratado.
            "variavel": round(max(minimo - fixo, 0.0), 2),
            "teto_atual": teto_da_categoria(conta["id"], competencia)[0],
        })

    total_fixo = round(sum(l["fixo"] for l in linhas), 2)
    total_variavel = round(sum(l["variavel"] for l in linhas), 2)
    # Sobra desejada: uma folga da renda que não deveria ser gasta.
    alvo_gasto = round(max(renda * (1 - folga_pct / 100), 0.0), 2) if renda > CENTAVO else 0.0
    disponivel_variavel = round(max(alvo_gasto - total_fixo, 0.0), 2)

    if renda <= CENTAVO or total_variavel <= CENTAVO:
        fator = 1.0
    elif total_variavel > disponivel_variavel:
        fator = round(disponivel_variavel / total_variavel, 4)      # nem o mínimo cabe
    else:
        fator = 1.0

    for linha in linhas:
        sugerido = round(linha["fixo"] + linha["variavel"] * fator, 2)
        linha["sugerido"] = sugerido
        linha["percentual_renda"] = (round(sugerido / renda * 100, 1)
                                     if renda > CENTAVO else 0.0)
        linha["corte"] = round(linha["teto_atual"] - sugerido, 2) if linha["teto_atual"] else 0.0
        # O que já passou do que o plano reserva, em dinheiro e em fatia da
        # renda. A fatia é o que compara categorias de tamanhos diferentes:
        # cem reais a mais pesam de um jeito em quem ganha mil e de outro em
        # quem ganha dez mil.
        excedeu = round(max(linha["gasto"] - sugerido, 0.0), 2)
        linha["excesso"] = excedeu
        linha["percentual_gasto_renda"] = (round(linha["gasto"] / renda * 100, 1)
                                           if renda > CENTAVO else 0.0)
        linha["percentual_excesso_renda"] = (round(excedeu / renda * 100, 1)
                                             if renda > CENTAVO else 0.0)
        linha["extrapolou"] = excedeu > CENTAVO

    linhas.sort(key=lambda l: -l["sugerido"])
    total_sugerido = round(sum(l["sugerido"] for l in linhas), 2)
    extrapoladas = sorted((l for l in linhas if l["extrapolou"]),
                          key=lambda l: -l["excesso"])
    return {
        "competencia": competencia,
        "renda": renda,
        "renda_referencia": referencia,
        "categorias": linhas,
        "extrapoladas": extrapoladas,
        "total_extrapolado": round(sum(l["excesso"] for l in extrapoladas), 2),
        "percentual_extrapolado": (round(sum(l["excesso"] for l in extrapoladas)
                                         / renda * 100, 1) if renda > CENTAVO else 0.0),
        "total_gasto": round(sum(l["gasto"] for l in linhas), 2),
        "total_fixo": total_fixo,
        "total_sugerido": total_sugerido,
        "sobra": round(renda - total_sugerido, 2),
        "percentual_da_renda": (round(total_sugerido / renda * 100, 1)
                                if renda > CENTAVO else 0.0),
        "aperta": fator < 1.0,          # nem gastando o mínimo histórico cabe
        "fator": fator,
    }


def aplicar_plano_sugerido(competencia: str | None = None, so_este_mes: bool = False,
                           meses: int = MESES_BASE_ORCAMENTO) -> int:
    """Grava os tetos do plano. Sem ``so_este_mes``, valem para todos os meses."""
    plano = plano_sugerido(competencia, meses)
    alvo = (competencia or mes_atual()) if so_este_mes else ""
    for linha in plano["categorias"]:
        definir_orcamento(linha["conta_id"], linha["sugerido"], alvo)
    return len(plano["categorias"])


def controle_de_gastos(competencia: str | None = None) -> dict:
    """O mês contra o orçamento que vale para cada categoria.

    Junta num lugar só as duas metades que a tela precisa mostrar e que, se
    ficassem separadas, divergiriam: o acompanhamento do mês e o orçamento
    montado pelo histórico.

    O teto em vigor é o que a pessoa definiu; onde ela não definiu nada, vale o
    que o histórico propõe. Sem isso, categoria sem teto não tinha régua
    nenhuma — e é exatamente ali que o gasto cresce sem ninguém notar.
    """
    competencia = competencia or mes_atual()
    plano = plano_sugerido(competencia)
    proposto = {l["conta_id"]: l for l in plano["categorias"]}
    renda = plano["renda"]

    categorias = []
    for linha in orcamento_do_mes(competencia):
        sugestao = proposto.get(linha["conta_id"])
        sugerido = sugestao["sugerido"] if sugestao else 0.0
        if linha["teto"] > CENTAVO:
            limite, origem = linha["teto"], "teto"
        elif sugerido > CENTAVO:
            limite, origem = sugerido, "historico"
        else:
            limite, origem = 0.0, "nenhum"
        gasto = linha["gasto"]
        excesso = round(max(gasto - limite, 0.0), 2) if limite > CENTAVO else 0.0
        categorias.append({
            **linha,
            "limite": limite,
            "origem_do_limite": origem,
            "sugerido": sugerido,
            "excesso": excesso,
            "extrapolou": excesso > CENTAVO,
            "percentual_gasto_renda": (round(gasto / renda * 100, 1)
                                       if renda > CENTAVO else 0.0),
            "percentual_excesso_renda": (round(excesso / renda * 100, 1)
                                         if renda > CENTAVO else 0.0),
        })

    extrapoladas = sorted((c for c in categorias if c["extrapolou"]),
                          key=lambda c: -c["excesso"])
    total = round(sum(c["excesso"] for c in extrapoladas), 2)
    return {
        "competencia": competencia,
        "renda": renda,
        "renda_referencia": plano["renda_referencia"],
        "categorias": categorias,
        "extrapoladas": extrapoladas,
        "total_extrapolado": total,
        "percentual_extrapolado": (round(total / renda * 100, 1)
                                   if renda > CENTAVO else 0.0),
        "gasto_total": round(sum(c["gasto"] for c in categorias), 2),
        "percentual_gasto": (round(sum(c["gasto"] for c in categorias) / renda * 100, 1)
                             if renda > CENTAVO else 0.0),
        "plano": plano,
    }


def sugerir_orcamento(conta_id: int, meses: int = MESES_BASE_ORCAMENTO,
                      metodo: str = "mediana") -> float:
    """Teto sugerido para a categoria, a partir dos meses fechados mais recentes.

    A mediana é quem manda: a média sozinha é distorcida por um mês atípico, e
    um teto nascido de um mês atípico não é teto, é desculpa.
    """
    historico = _historico_da_categoria(conta_id, mes_atual(), meses)
    valor = historico["media"] if metodo == "media" else historico["mediana"]
    return round(max(valor, 0.0), 2)


# --------------------------------------------------------------------------- #
# Metas de poupança
# --------------------------------------------------------------------------- #
def salvar_meta(meta_id: int | None, nome: str, valor_alvo: float, data_alvo: str | None,
                conta_id: int | None, observacao: str = "") -> int:
    nome = nome.strip()
    if not nome:
        raise RegraNegocioError("Dê um nome para o objetivo (ex.: Viagem, Reserva de emergência).")
    if valor_alvo <= 0:
        raise RegraNegocioError("O valor do objetivo deve ser maior que zero.")
    if meta_id:
        db.execute("UPDATE meta SET nome=?, valor_alvo=?, data_alvo=?, conta_id=?, observacao=?"
                   " WHERE id=?",
                   (nome, valor_alvo, data_alvo, conta_id, observacao, meta_id))
        return meta_id
    base = saldo_conta(conta_id) if conta_id else 0.0
    return db.execute(
        "INSERT INTO meta (nome, valor_alvo, data_alvo, conta_id, valor_base, observacao,"
        " criada_em) VALUES (?,?,?,?,?,?,?)",
        (nome, valor_alvo, data_alvo, conta_id, base, observacao,
         datetime.now().isoformat(timespec="seconds")))


def listar_metas() -> list[dict]:
    hoje = date.today()
    saida = []
    for meta in db.query("SELECT * FROM meta ORDER BY concluida, data_alvo IS NULL, data_alvo"):
        if meta["conta_id"]:
            guardado = round(saldo_conta(meta["conta_id"]) - float(meta["valor_base"]), 2)
        else:
            guardado = 0.0
        guardado = max(guardado, 0.0)
        alvo = float(meta["valor_alvo"])
        falta = round(max(alvo - guardado, 0.0), 2)
        meses_restantes = 0
        if meta["data_alvo"]:
            alvo_data = date.fromisoformat(meta["data_alvo"])
            meses_restantes = max((alvo_data.year - hoje.year) * 12
                                  + alvo_data.month - hoje.month, 0)
        saida.append({
            "id": meta["id"],
            "nome": meta["nome"],
            "valor_alvo": alvo,
            "data_alvo": meta["data_alvo"],
            "conta_id": meta["conta_id"],
            "guardado": guardado,
            "falta": falta,
            "percentual": round(guardado / alvo * 100, 1) if alvo else 0.0,
            "concluida": bool(meta["concluida"]) or falta <= CENTAVO,
            "meses_restantes": meses_restantes,
            "por_mes": round(falta / meses_restantes, 2) if meses_restantes else falta,
            "atrasada": bool(meta["data_alvo"] and date.fromisoformat(meta["data_alvo"]) < hoje
                             and falta > CENTAVO),
        })
    return saida


def excluir_meta(meta_id: int) -> None:
    db.execute("DELETE FROM meta WHERE id = ?", (meta_id,))
