"""Previsão de saldo, fluxo de caixa, poupança do mês e painel."""
from __future__ import annotations

from datetime import date
from datetime import timedelta
from app import db
from app.servicos.relatorios import (balanco, dre)
from app.servicos.orcamento import (listar_metas, resumo_orcamento)
from app.services import (CENTAVO, GRUPO_DO_FLUXO, RegraNegocioError, _dia_anterior, _fim_do_mes, _ultimo_dia, encargos_do_titulo, grupo_da_conta, hoje_iso, listar_carteiras, listar_dividas, mes_atual, mes_nome, meses_de_compromisso, meses_do_historico, moeda, para_br, primeiro_dia_mes, resumo_investimentos, saldo_conta, somar_meses, total_disponivel, ultimo_dia_mes)


# --------------------------------------------------------------------------- #
# Previsão de saldo
# --------------------------------------------------------------------------- #
def previsao_saldo(dias: int = 90) -> dict:
    """Projeta o dinheiro disponível dia a dia somando o que já está agendado.

    Considera: saldo de hoje das carteiras, contas a pagar e a receber em aberto,
    contas fixas ainda não geradas e parcelas de compras já lançadas no futuro.
    """
    hoje = date.fromisoformat(hoje_iso())
    fim = hoje + timedelta(days=dias)
    saldo_de_hoje = total_disponivel()["tem"]
    saldo = saldo_de_hoje

    eventos: dict[str, list[dict]] = {}

    def agendar(data_iso: str, descricao: str, valor: float, tipo: str) -> None:
        # Hoje entra. A comparação era estrita, e com ela a conta que vence
        # hoje e todas as atrasadas — que são trazidas para hoje — ficavam de
        # fora: a previsão mostrava um fundo de poço melhor do que o real
        # justamente para quem já estava devendo.
        if not hoje.isoformat() <= data_iso <= fim.isoformat():
            return
        eventos.setdefault(data_iso, []).append(
            {"descricao": descricao, "valor": valor, "tipo": tipo})

    for titulo in db.query(
            "SELECT * FROM titulo WHERE status='ABERTO' AND vencimento <= ?"
            " ORDER BY vencimento, id", (fim.isoformat(),)):
        encargos = encargos_do_titulo(titulo)
        valor = encargos["valor_atualizado"]
        atrasada = titulo["vencimento"] < hoje.isoformat()
        data = max(titulo["vencimento"], hoje.isoformat())
        descricao = titulo["descricao"]
        if atrasada:
            descricao += f" (atrasada desde {para_br(titulo['vencimento'])})"
        if titulo["tipo"] == "PAGAR":
            agendar(data, descricao, -valor, "conta")
        else:
            agendar(data, descricao, valor, "recebimento")

    # Parcelas de cartão não entram direto: elas aumentam a dívida do cartão e
    # saem do bolso quando a fatura vence — momento já coberto pelos títulos acima.

    # A primeira linha é sempre o saldo de hoje, antes de qualquer conta: é o
    # ponto de partida que a pessoa confere com o que vê nas outras telas.
    linhas = [{"data": hoje.isoformat(), "saldo": saldo, "eventos": []}]
    menor, menor_data = saldo, hoje.isoformat()
    atual = hoje
    while atual <= fim:
        chave = atual.isoformat()
        do_dia = eventos.get(chave, [])
        saldo = round(saldo + sum(e["valor"] for e in do_dia), 2)
        if saldo < menor:
            menor, menor_data = saldo, chave
        if do_dia or (atual == fim and atual != hoje):
            linhas.append({"data": chave, "saldo": saldo, "eventos": do_dia})
        atual += timedelta(days=1)

    return {
        "hoje": saldo_de_hoje,
        "final": saldo,
        "menor_saldo": menor,
        "menor_data": menor_data,
        "negativa": menor < 0,
        "linhas": linhas,
    }


def previsao_por_conta(ate: str | None = None) -> dict:
    """Projeta o saldo de cada conta de dinheiro até a data informada.

    Cada título é descontado da conta em que ele foi marcado para sair — o que
    sai do C6 não some do Nubank. Títulos sem conta definida ficam separados,
    porque não dá para saber de onde vai sair o dinheiro.
    """
    ate = ate or ultimo_dia_mes()
    hoje = hoje_iso()

    contas = []
    por_conta: dict[int, dict] = {}
    for conta in listar_carteiras():
        if grupo_da_conta(conta) != "disponivel":
            continue
        linha = {
            "id": conta["id"],
            "nome": conta["nome"],
            "saldo_hoje": saldo_conta(conta["id"], ate=hoje),
            "a_pagar": 0.0,
            "a_receber": 0.0,
        }
        contas.append(linha)
        por_conta[conta["id"]] = linha

    sem_conta = {"a_pagar": 0.0, "a_receber": 0.0}
    for titulo in db.query(
            "SELECT * FROM titulo WHERE status='ABERTO' AND vencimento <= ?", (ate,)):
        encargos = encargos_do_titulo(titulo)
        valor = encargos["valor_atualizado"]
        destino = por_conta.get(titulo["conta_pagamento_id"])
        if destino is None:
            # Conta não escolhida, ou escolhida uma que não é dinheiro (cartão,
            # crédito de loja): não mexe no dinheiro disponível.
            if titulo["conta_pagamento_id"] is None:
                sem_conta["a_pagar" if titulo["tipo"] == "PAGAR" else "a_receber"] += valor
            continue
        destino["a_pagar" if titulo["tipo"] == "PAGAR" else "a_receber"] += valor

    for linha in contas:
        linha["a_pagar"] = round(linha["a_pagar"], 2)
        linha["a_receber"] = round(linha["a_receber"], 2)
        linha["previsto"] = round(linha["saldo_hoje"] + linha["a_receber"] - linha["a_pagar"], 2)
        linha["negativa"] = linha["previsto"] < -CENTAVO
    contas.sort(key=lambda c: -c["previsto"])

    return {
        "ate": ate,
        "contas": contas,
        "saldo_hoje": round(sum(c["saldo_hoje"] for c in contas), 2),
        "previsto": round(sum(c["previsto"] for c in contas), 2),
        "a_pagar": round(sum(c["a_pagar"] for c in contas), 2),
        "a_receber": round(sum(c["a_receber"] for c in contas), 2),
        "sem_conta_pagar": round(sem_conta["a_pagar"], 2),
        "sem_conta_receber": round(sem_conta["a_receber"], 2),
        "contas_negativas": [c for c in contas if c["negativa"]],
    }


def caixa_para_as_contas(titulos: list) -> dict:
    """O dinheiro em conta cobre exatamente estas contas?

    Recebe as linhas que a tela está mostrando, em vez de fazer uma consulta
    própria: dois números para a mesma coisa na mesma tela confundem mais do
    que ajudam.

    Nem toda conta a pagar sai do banco. As que vão para o cartão entram na
    fatura e saem quando ela vencer; as que ainda não têm conta escolhida vão
    sair de algum lugar e por isso contam. A separação é dita na tela — some
    com ela e o total nunca bate com a lista de cima.
    """
    contas_de_dinheiro = {c["id"]: c for c in listar_carteiras()
                          if grupo_da_conta(c) == GRUPO_DO_FLUXO}

    do_dinheiro = no_cartao = sem_conta = a_receber = 0.0
    por_conta: dict[int, float] = {}
    for titulo in titulos:
        if titulo["status"] != "ABERTO":
            continue
        valor = round(float(titulo["valor_atualizado"]
                            if "valor_atualizado" in titulo.keys()
                            and titulo["valor_atualizado"] else titulo["valor"]), 2)
        if titulo["tipo"] == "RECEBER":
            a_receber += valor
            continue
        conta = titulo["conta_pagamento_id"]
        if conta in contas_de_dinheiro:
            do_dinheiro += valor
            por_conta[conta] = round(por_conta.get(conta, 0.0) + valor, 2)
        elif conta:
            no_cartao += valor
        else:
            sem_conta += valor

    tem = total_disponivel()["tem"]
    sai_do_dinheiro = round(do_dinheiro + sem_conta, 2)
    depois_de_pagar = round(tem - sai_do_dinheiro, 2)
    com_recebimentos = round(depois_de_pagar + a_receber, 2)

    negativas = []
    for conta_id, devido in por_conta.items():
        saldo = saldo_conta(conta_id)
        if round(saldo - devido, 2) < -CENTAVO:
            negativas.append({"id": conta_id,
                              "nome": contas_de_dinheiro[conta_id]["nome"],
                              "saldo": saldo,
                              "devido": devido,
                              "fica": round(saldo - devido, 2)})
    negativas.sort(key=lambda c: c["fica"])

    return {
        "tem": tem,
        "a_pagar": round(do_dinheiro + no_cartao + sem_conta, 2),
        "sai_do_dinheiro": sai_do_dinheiro,
        "no_cartao": round(no_cartao, 2),
        "sem_conta": round(sem_conta, 2),
        "a_receber": round(a_receber, 2),
        "depois_de_pagar": depois_de_pagar,
        "com_recebimentos": com_recebimentos,
        "cobre": depois_de_pagar >= -CENTAVO,
        "cobre_com_recebimentos": com_recebimentos >= -CENTAVO,
        "falta": round(max(0.0, -depois_de_pagar), 2),
        "falta_com_recebimentos": round(max(0.0, -com_recebimentos), 2),
        "contas_negativas": negativas,
    }


def contas_para_pagamento(titulos: list) -> dict:
    """Conta a conta: quanto tem, quanto sai, quanto entra e como fica.

    O total do rodapé responde "dá para pagar?". Esta visão responde a pergunta
    seguinte, que é a que trava o Pix na hora: *desta* conta, dá? O dinheiro
    pode existir e estar no lugar errado.

    Só entram as contas marcadas como dinheiro disponível (em Minhas Contas),
    porque são elas que o usuário escolheu para valer como saldo.
    """
    carteiras = {c["id"]: c for c in listar_carteiras()
                 if grupo_da_conta(c) == GRUPO_DO_FLUXO}

    movimento: dict[int, dict] = {}
    fora = {"no_cartao": 0.0, "sem_conta": 0.0, "a_receber_sem_conta": 0.0}
    for titulo in titulos:
        if titulo["status"] != "ABERTO":
            continue
        chaves = titulo.keys()
        valor = round(float(titulo["valor_atualizado"]
                            if "valor_atualizado" in chaves
                            and titulo["valor_atualizado"] else titulo["valor"]), 2)
        conta = titulo["conta_pagamento_id"]
        recebe = titulo["tipo"] == "RECEBER"
        if conta not in carteiras:
            if recebe:
                fora["a_receber_sem_conta"] += valor
            elif conta:
                fora["no_cartao"] += valor
            else:
                fora["sem_conta"] += valor
            continue
        linha = movimento.setdefault(conta, {"sai": 0.0, "entra": 0.0, "quantas": 0})
        linha["entra" if recebe else "sai"] += valor
        linha["quantas"] += 1

    linhas = []
    for conta_id, conta in carteiras.items():
        dados = movimento.get(conta_id, {"sai": 0.0, "entra": 0.0, "quantas": 0})
        saldo = saldo_conta(conta_id)
        sai, entra = round(dados["sai"], 2), round(dados["entra"], 2)
        fica = round(saldo - sai, 2)
        fica_com_entradas = round(fica + entra, 2)
        linhas.append({
            "id": conta_id,
            "nome": conta["nome"],
            "instituicao": conta["instituicao"] or "",
            "saldo": saldo,
            "sai": sai,
            "entra": entra,
            "quantas": dados["quantas"],
            "fica": fica,
            "fica_com_entradas": fica_com_entradas,
            "cobre": fica >= -CENTAVO,
            "falta": round(max(0.0, -fica), 2),
            "usada": dados["quantas"] > 0,
        })
    # Quem tem conta a pagar aparece primeiro, e dentro disso quem está pior.
    linhas.sort(key=lambda c: (not c["usada"], c["fica"]))

    usadas = [c for c in linhas if c["usada"]]
    return {
        "contas": linhas,
        "usadas": usadas,
        "faltando": [c for c in usadas if not c["cobre"]],
        "tem": round(sum(c["saldo"] for c in linhas), 2),
        "sai": round(sum(c["sai"] for c in linhas), 2),
        "entra": round(sum(c["entra"] for c in linhas), 2),
        "fica": round(sum(c["fica"] for c in linhas), 2),
        "no_cartao": round(fora["no_cartao"], 2),
        "sem_conta": round(fora["sem_conta"], 2),
        "a_receber_sem_conta": round(fora["a_receber_sem_conta"], 2),
    }


def recado_por_conta(resumo: dict) -> str:
    """Resume a situação conta a conta em uma frase."""
    if not resumo["usadas"]:
        return ("Nenhuma conta a pagar está apontando para uma conta de dinheiro."
                if resumo["sem_conta"] > CENTAVO or resumo["no_cartao"] > CENTAVO
                else "Nada a pagar pelas suas contas de dinheiro.")
    if not resumo["faltando"]:
        return (f"Todas as {len(resumo['usadas'])} conta(s) usadas têm saldo para o que"
                f" sai delas. Depois de pagar sobram {moeda(resumo['fica'])} no total.")
    nomes = ", ".join(c["nome"] for c in resumo["faltando"][:3])
    total = moeda(round(sum(c["falta"] for c in resumo["faltando"]), 2))
    return (f"Falta saldo em {len(resumo['faltando'])} conta(s) — {nomes} —"
            f" somando {total}. O dinheiro pode existir noutra conta: aí é caso de"
            " transferir antes de pagar.")


def recado_do_caixa(caixa: dict) -> str:
    """A frase que resume a situação, pronta para a tela."""
    if caixa["sai_do_dinheiro"] <= CENTAVO:
        if caixa["no_cartao"] > CENTAVO:
            return (f"Nada sai das suas contas por aqui:"
                    f" {moeda(caixa['no_cartao'])} vão para o cartão.")
        return f"Nada a pagar por aqui. Você tem {moeda(caixa['tem'])} em conta."
    if caixa["cobre"]:
        return (f"O dinheiro que você tem cobre: sobram"
                f" {moeda(caixa['depois_de_pagar'])} depois de pagar tudo.")
    if caixa["cobre_com_recebimentos"]:
        return (f"Faltam {moeda(caixa['falta'])} hoje, mas o que ainda entra cobre:"
                f" sobrariam {moeda(caixa['com_recebimentos'])}.")
    return (f"Faltam {moeda(caixa['falta_com_recebimentos'])} para pagar tudo,"
            " mesmo contando o que ainda entra.")


def previsao_mensal(meses: int | None = None) -> list[dict]:
    """Resumo mês a mês do que já está agendado para o futuro.

    Sem ``meses``, vai até o último compromisso cadastrado: cortar em seis
    escondia justamente as parcelas mais distantes.
    """
    meses = meses or meses_de_compromisso()
    hoje = date.fromisoformat(hoje_iso())
    saldo = total_disponivel()["tem"]
    saida = []
    for indice in range(meses):
        referencia = somar_meses(hoje.replace(day=1), indice)
        competencia = referencia.strftime("%Y-%m")
        ano, mes = referencia.year, referencia.month
        # O primeiro mês carrega tudo o que ficou para trás: conta atrasada
        # continua sendo conta a pagar, e é agora que ela pesa.
        inicio = "0001-01-01" if indice == 0 else f"{competencia}-01"
        fim = date(ano, mes, _ultimo_dia(ano, mes)).isoformat()

        # Com multa e juros, como na previsão dia a dia: as duas tabelas ficam
        # lado a lado na tela e precisam chegar ao mesmo saldo.
        pagar = receber = 0.0
        for titulo in db.query(
                "SELECT * FROM titulo WHERE status='ABERTO' AND vencimento BETWEEN ? AND ?",
                (inicio, fim)):
            valor = encargos_do_titulo(titulo)["valor_atualizado"]
            if titulo["tipo"] == "PAGAR":
                pagar += valor
            else:
                receber += valor
        pagar, receber = round(pagar, 2), round(receber, 2)
        saldo = round(saldo + receber - pagar, 2)
        saida.append({"mes": competencia, "nome": mes_nome(competencia),
                      "pagar": pagar, "receber": receber,
                      "resultado": round(receber - pagar, 2), "saldo_projetado": saldo})
    return saida


# --------------------------------------------------------------------------- #
# Fluxo de caixa do período
# --------------------------------------------------------------------------- #

# Como cada movimento é apresentado, conforme a conta do outro lado.
ROTULOS_DO_FLUXO = {
    "gastos": "em gastos",
    "dividas": "em dívidas",
    "aplicado": "aplicado",
    "recebimentos": "recebido",
    "resgatado": "resgatado",
    "emprestado": "emprestado",
    "ajustes": "em acertos",
}


def contas_de_dinheiro() -> list[int]:
    """As contas que somam em 'dinheiro que você tem hoje'."""
    return [c["id"] for c in listar_carteiras()
            if grupo_da_conta(c) == GRUPO_DO_FLUXO]


def _classificar_movimento(tipos: dict[str, float], entrada: bool) -> str:
    """Em que caixinha o movimento entra, pela conta do outro lado."""
    if not tipos:
        return "ajustes"
    dominante = max(tipos, key=lambda t: abs(tipos[t]))
    if dominante == "DESPESA":
        return "gastos"
    if dominante == "RECEITA":
        return "recebimentos"
    if dominante == "PASSIVO":
        return "emprestado" if entrada else "dividas"
    if dominante == "ATIVO":
        return "resgatado" if entrada else "aplicado"
    return "ajustes"


def fluxo_de_caixa(desde: str, ate: str) -> dict:
    """Quanto dinheiro entrou e saiu das contas no período, e por quê.

    Transferência entre duas contas de dinheiro não conta como entrada nem como
    saída: o dinheiro só mudou de lugar. Por isso cada lançamento é medido pelo
    efeito líquido que teve sobre o conjunto das contas.
    """
    vazio = {
        "entrou": 0.0, "saiu": 0.0, "sobrou": 0.0,
        "saldo_inicial": 0.0, "saldo_final": 0.0,
        "entradas": {}, "saidas": {},
        "receitas_fora": 0.0, "despesas_fora": 0.0,
    }
    contas = contas_de_dinheiro()
    if not contas:
        return vazio
    marcadores = ",".join("?" * len(contas))

    saldo_inicial = round(
        sum(saldo_conta(conta, ate=_dia_anterior(desde)) for conta in contas), 2)

    efeitos = {
        linha["id"]: round(float(linha["efeito"]), 2)
        for linha in db.query(
            "SELECT l.id, SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS efeito"
            " FROM lancamento l JOIN partida p ON p.lancamento_id = l.id"
            f" WHERE p.conta_id IN ({marcadores}) AND l.data BETWEEN ? AND ?"
            " GROUP BY l.id", tuple(contas) + (desde, ate))
    }

    contrapartidas: dict[int, dict[str, float]] = {}
    for linha in db.query(
            "SELECT p.lancamento_id AS id, c.tipo,"
            " SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS valor"
            " FROM partida p JOIN conta c ON c.id = p.conta_id"
            " JOIN lancamento l ON l.id = p.lancamento_id"
            f" WHERE p.conta_id NOT IN ({marcadores}) AND l.data BETWEEN ? AND ?"
            " GROUP BY p.lancamento_id, c.tipo", tuple(contas) + (desde, ate)):
        if linha["id"] in efeitos:
            contrapartidas.setdefault(linha["id"], {})[linha["tipo"]] = float(linha["valor"])

    entrou = saiu = 0.0
    entradas: dict[str, float] = {}
    saidas: dict[str, float] = {}
    for lancamento_id, efeito in efeitos.items():
        if abs(efeito) <= CENTAVO:
            continue                       # transferência entre contas de dinheiro
        caixa = _classificar_movimento(contrapartidas.get(lancamento_id, {}), efeito > 0)
        if efeito > 0:
            entrou += efeito
            entradas[caixa] = round(entradas.get(caixa, 0.0) + efeito, 2)
        else:
            saiu += -efeito
            saidas[caixa] = round(saidas.get(caixa, 0.0) - efeito, 2)

    entrou, saiu = round(entrou, 2), round(saiu, 2)

    # O que aconteceu longe das contas de dinheiro: gasto pago com saldo de
    # loja, rendimento que ficou dentro da aplicação. Fica visível para o
    # painel poder explicar por que a DRE e o caixa não dão o mesmo número.
    fora = db.query_one(
        "SELECT"
        " COALESCE(SUM(CASE WHEN c.tipo='RECEITA' THEN p.valor ELSE 0 END),0) AS receitas,"
        " COALESCE(SUM(CASE WHEN c.tipo='DESPESA' THEN p.valor ELSE 0 END),0) AS despesas"
        " FROM partida p JOIN conta c ON c.id = p.conta_id"
        " JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE l.data BETWEEN ? AND ? AND c.tipo IN ('RECEITA','DESPESA')"
        "   AND p.tipo = (CASE WHEN c.tipo='RECEITA' THEN 'C' ELSE 'D' END)"
        "   AND NOT EXISTS (SELECT 1 FROM partida q WHERE q.lancamento_id = l.id"
        f"                  AND q.conta_id IN ({marcadores}))",
        (desde, ate) + tuple(contas))

    return {
        "entrou": entrou,
        "saiu": saiu,
        "sobrou": round(entrou - saiu, 2),
        "saldo_inicial": saldo_inicial,
        "saldo_final": round(saldo_inicial + entrou - saiu, 2),
        "entradas": entradas,
        "saidas": saidas,
        "receitas_fora": round(float(fora["receitas"]), 2),
        "despesas_fora": round(float(fora["despesas"]), 2),
    }


def detalhe_do_fluxo(parcelas: dict[str, float], limite: int = 3) -> str:
    """Resume as caixinhas em uma linha: '1.916,26 em gastos · 440,00 em dívidas'."""
    maiores = sorted(parcelas.items(), key=lambda item: -item[1])[:limite]
    return "  ·  ".join(
        f"{moeda(valor)} {ROTULOS_DO_FLUXO.get(caixa, caixa)}"
        for caixa, valor in maiores if valor > CENTAVO)


# --------------------------------------------------------------------------- #
# Meta de poupança do mês
# --------------------------------------------------------------------------- #
# Guardar não é o que sobra depois de gastar: é uma fatia do que entrou, posta
# de lado. A meta nasce do que você recebeu no próprio mês — recebeu menos,
# guarda menos; recebeu mais, guarda mais — e o medidor diz, antes de o mês
# acabar, se o ritmo de gasto está comendo a poupança.
PCT_POUPANCA_PADRAO = 10.0


def percentual_de_poupanca() -> float:
    """Quanto do que entra deveria ficar guardado, em %."""
    try:
        valor = float(db.get_config("meta_poupanca_pct", str(PCT_POUPANCA_PADRAO)))
    except ValueError:
        return PCT_POUPANCA_PADRAO
    return max(0.0, min(100.0, round(valor, 1)))


def definir_percentual_de_poupanca(percentual: float) -> None:
    if percentual < 0 or percentual > 100:
        raise RegraNegocioError("A meta de poupança vai de 0% a 100% do que você recebe.")
    db.set_config("meta_poupanca_pct", f"{round(float(percentual), 1)}")


def total_guardado(ate: str | None = None) -> float:
    """Quanto existe hoje nas contas de poupança e investimento."""
    ate = ate or hoje_iso()
    return round(sum(saldo_conta(conta["id"], ate=ate) for conta in listar_carteiras()
                     if grupo_da_conta(conta) == "investimento"), 2)


def _periodo_da_competencia(competencia: str) -> tuple[str, str]:
    """Do dia 1 até o fim do mês — ou até hoje, se o mês ainda está correndo."""
    inicio = f"{competencia}-01"
    fim = _fim_do_mes(competencia)
    hoje = hoje_iso()
    return inicio, min(fim, hoje) if competencia == mes_atual() else fim


def meta_de_poupanca(competencia: str | None = None) -> dict:
    """O medidor: quanto deveria ter sido guardado e quanto foi de fato."""
    competencia = competencia or mes_atual()
    inicio, fim = _periodo_da_competencia(competencia)
    fluxo = fluxo_de_caixa(inicio, fim)

    recebido = round(fluxo["entradas"].get("recebimentos", 0.0), 2)
    gastou = round(fluxo["saidas"].get("gastos", 0.0), 2)
    aplicou = round(fluxo["saidas"].get("aplicado", 0.0), 2)
    resgatou = round(fluxo["entradas"].get("resgatado", 0.0), 2)
    guardado = round(aplicou - resgatou, 2)

    percentual_meta = percentual_de_poupanca()
    alvo = round(recebido * percentual_meta / 100, 2)
    atingido = round(guardado / alvo * 100, 1) if alvo > CENTAVO else 0.0
    do_que_entrou = round(guardado / recebido * 100, 1) if recebido > CENTAVO else 0.0

    if recebido <= CENTAVO:
        situacao = "sem_renda"
    elif guardado >= alvo - CENTAVO:
        situacao = "em_dia"
    elif guardado > CENTAVO:
        situacao = "parcial"
    else:
        situacao = "nada"

    return {
        "competencia": competencia,
        "nome": mes_nome(competencia),
        "em_curso": competencia == mes_atual(),
        "percentual_meta": percentual_meta,
        "recebido": recebido,
        "gastou": gastou,
        "aplicou": aplicou,
        "resgatou": resgatou,
        "guardado": guardado,
        "alvo": alvo,
        "falta": round(max(0.0, alvo - guardado), 2),
        "atingido": atingido,
        "do_que_entrou": do_que_entrou,
        "situacao": situacao,
        "sobrou_em_conta": fluxo["sobrou"],
        "total_guardado": total_guardado(fim),
    }


# Uma frase por situação, para a tela não ter de montar texto.
RECADOS_DA_POUPANCA = {
    "sem_renda": "Nada entrou neste mês ainda — a meta aparece quando o dinheiro cair.",
    "em_dia": "Você guardou o que se propôs a guardar.",
    "parcial": "Você guardou, mas menos do que o combinado.",
    "nada": "Nada foi guardado: está gastando tudo o que recebe.",
}


def recado_da_poupanca(meta: dict) -> str:
    """O aviso em uma frase, já com os números no meio."""
    base = RECADOS_DA_POUPANCA[meta["situacao"]]
    if meta["situacao"] in ("sem_renda", "em_dia"):
        return base
    quando = "até agora" if meta["em_curso"] else "no mês"
    return (f"{base} Dos {moeda(meta['recebido'])} que entraram {quando}, a meta era guardar"
            f" {moeda(meta['alvo'])} ({meta['percentual_meta']:.0f}%) e ficaram"
            f" {moeda(meta['guardado'])}. Faltam {moeda(meta['falta'])}.")


def historico_poupanca(meses: int = 6) -> list[dict]:
    """O medidor dos últimos meses, para ver se o hábito se sustenta."""
    todos = meses_do_historico()
    return [meta_de_poupanca(competencia) for competencia in todos[-meses:]]


def resumo_poupanca(meses: int = 6) -> dict:
    """Quantos dos últimos meses bateram a meta, e o quanto se guarda em média."""
    historico = [m for m in historico_poupanca(meses) if m["recebido"] > CENTAVO]
    if not historico:
        return {"meses": 0, "em_dia": 0, "media_guardado": 0.0, "media_pct": 0.0,
                "historico": []}
    return {
        "meses": len(historico),
        "em_dia": sum(1 for m in historico if m["situacao"] == "em_dia"),
        "media_guardado": round(sum(m["guardado"] for m in historico) / len(historico), 2),
        "media_pct": round(sum(m["do_que_entrou"] for m in historico) / len(historico), 1),
        "historico": historico,
    }


# --------------------------------------------------------------------------- #
# Painel
# --------------------------------------------------------------------------- #
def resumo_dashboard() -> dict:
    inicio, fim = primeiro_dia_mes(), ultimo_dia_mes()
    hoje = hoje_iso()
    # O painel fala do mês corrente: tudo o que vence até o fim dele, incluindo
    # o que já está atrasado. Somar "30 dias corridos" trazia contas do mês seguinte.
    limite = fim

    carteiras = total_disponivel(hoje)
    disponivel = carteiras["tem"]

    mes = dre(inicio, fim)
    bal = balanco(hoje)

    def somar(tipo: str, **filtros: str) -> float:
        clausulas = ["tipo = ?", "status = 'ABERTO'"]
        params: list = [tipo]
        if "ate" in filtros:
            clausulas.append("vencimento <= ?")
            params.append(filtros["ate"])
        if "desde" in filtros:
            clausulas.append("vencimento >= ?")
            params.append(filtros["desde"])
        row = db.query_one(
            f"SELECT COALESCE(SUM(valor),0) AS t FROM titulo WHERE {' AND '.join(clausulas)}",
            tuple(params),
        )
        return round(float(row["t"]), 2)

    anterior_ref = date.fromisoformat(inicio) - timedelta(days=1)
    inicio_anterior = primeiro_dia_mes(anterior_ref)
    fim_anterior = ultimo_dia_mes(anterior_ref)
    mes_anterior = dre(inicio_anterior, fim_anterior)

    # O painel fala de dinheiro: o que entrou e saiu das contas até hoje. O
    # resultado da DRE continua ali embaixo, para quem quiser os dois retratos.
    fluxo = fluxo_de_caixa(inicio, hoje)
    fluxo_anterior = fluxo_de_caixa(inicio_anterior, fim_anterior)

    def variacao(atual: float, passado: float) -> float | None:
        if abs(passado) < CENTAVO:
            return None
        return round((atual - passado) / abs(passado) * 100, 1)

    orcamento = resumo_orcamento()
    metas = listar_metas()
    metas_abertas = [m for m in metas if not m["concluida"]]

    # Detalhe conta a conta, para o painel mostrar de onde vem cada saldo.
    contas_detalhe: list[dict] = []
    for conta in listar_carteiras():
        saldo = saldo_conta(conta["id"], ate=hoje)
        grupo = grupo_da_conta(conta)
        if abs(saldo) < CENTAVO:
            # Conta zerada só aparece se tiver sido usada alguma vez.
            usada = db.query_one(
                "SELECT 1 AS x FROM partida WHERE conta_id = ? LIMIT 1", (conta["id"],))
            if not usada:
                continue
        contas_detalhe.append({
            "id": conta["id"],
            "nome": conta["nome"],
            "instituicao": conta["instituicao"] or "",
            "tipo": conta["observacao"] or "",
            "grupo": grupo,
            "saldo": round(saldo, 2),
        })
    contas_detalhe.sort(key=lambda c: (c["grupo"] != "disponivel", -c["saldo"]))

    dividas = listar_dividas()
    investimentos = resumo_investimentos()
    previsao = previsao_por_conta(fim)
    # O saldo previsto de cada conta entra na própria linha da conta.
    previstos = {c["id"]: c for c in previsao["contas"]}
    for linha in contas_detalhe:
        projecao = previstos.get(linha["id"])
        linha["previsto"] = projecao["previsto"] if projecao else None
        linha["a_pagar"] = projecao["a_pagar"] if projecao else 0.0

    return {
        "disponivel": round(disponivel, 2),
        "investido": carteiras["investido"],
        "outros_saldos": carteiras["outros"],
        "divida_cartoes": carteiras["deve"],
        "contas": contas_detalhe,
        "dividas": dividas,
        "total_dividas": round(sum(d["saldo"] for d in dividas), 2),
        "investimentos": investimentos,
        "metas": metas,
        "poupanca": meta_de_poupanca(),
        "previsao": previsao,
        "saldo_previsto_fim_mes": previsao["previsto"],
        "orcamento_restante": orcamento["restante"],
        "receitas_mes_anterior": mes_anterior["total_receitas"],
        "despesas_mes_anterior": mes_anterior["total_despesas"],
        "resultado_mes_anterior": mes_anterior["resultado"],
        "var_receitas": variacao(fluxo["entrou"], fluxo_anterior["entrou"]),
        "var_despesas": variacao(fluxo["saiu"], fluxo_anterior["saiu"]),
        "var_resultado": variacao(fluxo["sobrou"], fluxo_anterior["sobrou"]),
        "orcamento_previsto": orcamento["previsto"],
        "orcamento_gasto": orcamento["gasto"],
        "orcamento_percentual": orcamento["percentual"],
        "categorias_estouradas": len(orcamento["estouradas"]),
        "metas_abertas": len(metas_abertas),
        # Caixa: é o que o painel mostra, porque fecha com o saldo das contas.
        "fluxo": fluxo,
        "entrou_mes": fluxo["entrou"],
        "saiu_mes": fluxo["saiu"],
        "sobrou_mes": fluxo["sobrou"],
        "saldo_inicio_mes": fluxo["saldo_inicial"],
        # Competência: ganhos e gastos do mês, independentemente de quando o
        # dinheiro circulou. Responde "ganhei mais do que gastei?".
        "receitas_mes": mes["total_receitas"],
        "despesas_mes": mes["total_despesas"],
        "resultado_mes": mes["resultado"],
        "a_pagar_30": somar("PAGAR", ate=limite),
        "a_receber_30": somar("RECEBER", ate=limite),
        "vencidos_pagar": somar("PAGAR", ate=_dia_anterior(hoje)),
        "vencidos_receber": somar("RECEBER", ate=_dia_anterior(hoje)),
        "patrimonio_liquido": bal["total_pl"],
        "total_ativo": bal["total_ativo"],
        "total_passivo": bal["total_passivo"],
        "qtd_lancamentos": int(db.query_one("SELECT COUNT(*) AS c FROM lancamento")["c"]),
    }


def proximos_vencimentos(dias: int = 30, limite: int = 15) -> list[db.sqlite3.Row]:
    fim = (date.today() + timedelta(days=dias)).isoformat()
    return db.query(
        "SELECT t.*, cp.nome AS conta_pagamento_nome FROM titulo t"
        " LEFT JOIN conta cp ON cp.id = t.conta_pagamento_id"
        " WHERE t.status='ABERTO' AND t.vencimento <= ?"
        " ORDER BY t.vencimento LIMIT ?",
        (fim, limite),
    )
