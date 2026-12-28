"""Contas para planejar aportes: o mês, o comparativo do dia e o longo prazo.

Tudo aqui é cálculo sobre os números de quem usa e as taxas públicas do dia
(app.mercado). Não é recomendação de investimento: a ferramenta mostra quanto
cada opção renderia líquido no prazo escolhido, e a decisão é de quem aplica.
"""
from __future__ import annotations

from datetime import date

from app import db, services

# Imposto de renda regressivo da renda fixa: alíquota pelo tempo de cada aporte.
TABELA_IR = ((180, 0.225), (360, 0.20), (720, 0.175), (None, 0.15))
CUSTODIA_TESOURO_PCT = 0.20          # B3, % ao ano sobre o saldo (confira a vigente)
PADROES = {"plano_meses_reserva": "6", "plano_margem_pct": "10",
           "plano_aporte": "500", "plano_anos": "5", "plano_inicial": "0",
           "plano_cdb_pct_cdi": "100", "plano_lci_pct_cdi": "90",
           "plano_meta_valor": "50000", "plano_meta_anos": "5", "plano_meta_taxa": "10"}


def parametro(chave: str) -> float:
    bruto = db.get_config(chave, PADROES[chave]) or PADROES[chave]
    try:
        return float(str(bruto).replace(",", "."))
    except ValueError:
        return float(PADROES[chave])


def definir_parametro(chave: str, valor: float) -> None:
    if chave not in PADROES:
        raise services.RegraNegocioError(f"Parâmetro desconhecido: {chave}")
    db.set_config(chave, f"{float(valor):g}")


def aliquota_ir(dias: int) -> float:
    for limite, aliquota in TABELA_IR:
        if limite is None or dias <= limite:
            return aliquota
    return TABELA_IR[-1][1]


# --------------------------------------------------------------------------- #
# Simulação
# --------------------------------------------------------------------------- #
def simular(aporte_mensal: float, meses: int, taxa_anual_pct: float, ir: str = "regressivo",
            custodia_anual_pct: float = 0.0, valor_inicial: float = 0.0,
            inflacao_anual_pct: float = 0.0) -> dict:
    """Aporte no começo de cada mês, juros compostos mensais equivalentes.

    O imposto é calculado aporte a aporte, pelo tempo que cada um ficou
    aplicado — é assim que a Receita cobra, e o aporte do último mês paga
    22,5% sobre o pouco que rendeu. A custódia sai todo mês do saldo.
    """
    if meses < 1:
        raise services.RegraNegocioError("O prazo deve ter pelo menos 1 mês.")
    if aporte_mensal < 0 or valor_inicial < 0:
        raise services.RegraNegocioError("Valores não podem ser negativos.")
    taxa_m = (1 + taxa_anual_pct / 100) ** (1 / 12) - 1
    custodia_m = custodia_anual_pct / 100 / 12
    lotes: list[list[float]] = []            # [aplicado, saldo, mês de entrada]
    if valor_inicial > 0:
        lotes.append([valor_inicial, valor_inicial, 0])
    custodia_total = 0.0
    por_ano = []
    for mes in range(meses):
        if aporte_mensal > 0:
            lotes.append([aporte_mensal, aporte_mensal, mes])
        for lote in lotes:
            lote[1] *= 1 + taxa_m
            cobrado = lote[1] * custodia_m
            lote[1] -= cobrado
            custodia_total += cobrado
        if (mes + 1) % 12 == 0 or mes + 1 == meses:
            por_ano.append({"mes": mes + 1,
                            "aportado": round(sum(l[0] for l in lotes), 2),
                            "saldo": round(sum(l[1] for l in lotes), 2)})
    aportado = sum(l[0] for l in lotes)
    bruto = sum(l[1] for l in lotes)
    imposto = 0.0
    if ir == "regressivo":
        for aplicado, saldo, entrada in lotes:
            ganho = saldo - aplicado
            if ganho > 0:
                imposto += ganho * aliquota_ir((meses - entrada) * 30)
    liquido = bruto - imposto
    real = liquido / (1 + inflacao_anual_pct / 100) ** (meses / 12)
    return {
        "aportado": round(aportado, 2),
        "bruto": round(bruto, 2),
        "imposto": round(imposto, 2),
        "custodia": round(custodia_total, 2),
        "liquido": round(liquido, 2),
        "ganho_liquido": round(liquido - aportado, 2),
        "liquido_hoje": round(real, 2),
        "por_ano": por_ano,
    }


def aporte_necessario(meta: float, meses: int, taxa_anual_pct: float,
                      valor_inicial: float = 0.0) -> float:
    """Quanto aportar por mês (no começo do mês) para chegar à meta, antes do IR."""
    if meses < 1:
        raise services.RegraNegocioError("O prazo deve ter pelo menos 1 mês.")
    i = (1 + taxa_anual_pct / 100) ** (1 / 12) - 1
    if abs(i) < 1e-12:
        return round(max(0.0, (meta - valor_inicial) / meses), 2)
    fator = (1 + i) ** meses
    falta = meta - valor_inicial * fator
    return round(max(0.0, falta / (((fator - 1) / i) * (1 + i))), 2)


# --------------------------------------------------------------------------- #
# Comparativo do dia
# --------------------------------------------------------------------------- #
def _taxa_bruta(titulo: dict, indices: dict) -> float:
    tipo = titulo["tipo"]
    if "Selic" in tipo:
        return ((1 + indices["selic"] / 100) * (1 + titulo["taxa"] / 100) - 1) * 100
    if "Prefixado" in tipo:
        return titulo["taxa"]
    # IPCA+, Educa+, Renda+: inflação dos últimos 12 meses mantida.
    return ((1 + indices["ipca_12m"] / 100) * (1 + titulo["taxa"] / 100) - 1) * 100


def _poupanca_anual(selic: float) -> float:
    # Regra vigente: Selic acima de 8,5% → 0,5% ao mês (+TR); senão 70% da Selic.
    if selic > 8.5:
        return ((1.005 ** 12) - 1) * 100
    return selic * 0.7


def comparativo(dados_mercado: dict, aporte_mensal: float, meses: int,
                valor_inicial: float = 0.0, cdb_pct_cdi: float = 100.0,
                lci_pct_cdi: float = 90.0, hoje: str | None = None) -> list[dict]:
    """Cada opção, com o valor líquido estimado no prazo — ordenadas por ele.

    Do Tesouro entra, por tipo, o título que vence mais perto do fim do prazo
    (sem passar dele, se houver). Educa+ e Renda+ ficam de fora: pagam em
    parcelas depois do vencimento, e esta conta não os representa.
    """
    hoje = hoje or date.today().isoformat()
    indices = dados_mercado["indices"]
    fim = services.somar_meses(date.fromisoformat(hoje), meses).isoformat()
    inflacao = indices.get("ipca_12m", 0.0)
    linhas = []

    por_tipo: dict[str, list[dict]] = {}
    for titulo in dados_mercado["tesouro"]["titulos"]:
        if "Educa+" in titulo["tipo"] or "Renda+" in titulo["tipo"]:
            continue
        por_tipo.setdefault(titulo["tipo"], []).append(titulo)
    for tipo, titulos in por_tipo.items():
        antes = [t for t in titulos if t["vencimento"] <= fim]
        depois = [t for t in titulos if t["vencimento"] > fim]
        escolhido = (min(depois, key=lambda t: t["vencimento"]) if depois
                     else max(antes, key=lambda t: t["vencimento"]))
        avisos = []
        if escolhido["vencimento"] < fim:
            avisos.append("vence antes do seu prazo")
        elif "Selic" not in tipo and escolhido["vencimento"] > fim:
            avisos.append("vender antes do vencimento pode dar perda ou ganho")
        if "Juros Semestrais" in tipo:
            avisos.append("paga juros a cada 6 meses (estimativa reinvestindo)")
        if "Selic" in tipo:
            avisos.append("resgate em 1 dia útil")
        taxa = _taxa_bruta(escolhido, indices)
        resultado = simular(aporte_mensal, meses, taxa, "regressivo",
                            CUSTODIA_TESOURO_PCT, valor_inicial, inflacao)
        linhas.append({"opcao": f"{tipo} {escolhido['vencimento'][:4]}",
                       "como_rende": _descricao_taxa(escolhido, indices),
                       "taxa_bruta": round(taxa, 2), "ir": "regressivo",
                       "avisos": avisos, **resultado})

    cdi = indices["cdi"]
    for nome, pct, ir, aviso in (
            (f"CDB {cdb_pct_cdi:g}% do CDI", cdb_pct_cdi, "regressivo",
             "garantia do FGC até R$ 250 mil por instituição"),
            (f"LCI/LCA {lci_pct_cdi:g}% do CDI", lci_pct_cdi, "isento",
             "isento de IR; costuma ter carência; FGC")):
        taxa = cdi * pct / 100
        resultado = simular(aporte_mensal, meses, taxa, ir, 0.0, valor_inicial, inflacao)
        linhas.append({"opcao": nome, "como_rende": f"{pct:g}% do CDI ({cdi:.2f}% a.a.)",
                       "taxa_bruta": round(taxa, 2), "ir": ir,
                       "avisos": [aviso, "% do CDI que você informou"], **resultado})

    taxa = _poupanca_anual(indices["selic"])
    resultado = simular(aporte_mensal, meses, taxa, "isento", 0.0, valor_inicial, inflacao)
    linhas.append({"opcao": "Poupança", "como_rende": f"{taxa:.2f}% a.a. (sem TR)",
                   "taxa_bruta": round(taxa, 2), "ir": "isento",
                   "avisos": ["isenta de IR; liquidez diária"], **resultado})

    linhas.sort(key=lambda l: l["liquido"], reverse=True)
    return linhas


def _descricao_taxa(titulo: dict, indices: dict) -> str:
    if "Selic" in titulo["tipo"]:
        return f"Selic ({indices['selic']:.2f}%) + {titulo['taxa']:.2f}%"
    if "Prefixado" in titulo["tipo"]:
        return f"{titulo['taxa']:.2f}% a.a. fixos"
    return f"IPCA ({indices['ipca_12m']:.2f}% em 12m) + {titulo['taxa']:.2f}%"


# --------------------------------------------------------------------------- #
# Este mês
# --------------------------------------------------------------------------- #
def gasto_medio_mensal(meses: int = 3) -> float:
    """Média do que se gastou nos últimos meses fechados."""
    atual = services.mes_atual()
    fechados = [m for m in services.fluxo_mensal(meses + 1) if m["mes"] < atual][-meses:]
    if not fechados:
        return 0.0
    return round(sum(m["despesa"] for m in fechados) / len(fechados), 2)


def situacao_do_mes() -> dict:
    """Quanto da sobra prevista fica livre, e a lista de conferência.

    As regras são as de quem usa: quantos meses de reserva e qual margem de
    segurança deixar na conta. A ferramenta só faz a conta.
    """
    resumo = services.resumo_dashboard()
    previsto = float(resumo["previsao"]["previsto"])
    atrasadas = float(resumo["vencidos_pagar"] or 0.0)
    investido = float(resumo["investido"] or 0.0)
    gasto = gasto_medio_mensal()
    meses_reserva = parametro("plano_meses_reserva")
    margem = round(gasto * parametro("plano_margem_pct") / 100, 2)
    meta_reserva = round(gasto * meses_reserva, 2)
    livre = round(max(0.0, previsto - margem), 2) if atrasadas <= 0.005 else 0.0
    conferencia = [
        {"ok": atrasadas <= 0.005,
         "texto": "Nenhuma conta atrasada" if atrasadas <= 0.005
         else f"Há {services.moeda(atrasadas)} em contas atrasadas: juros de atraso"
              " costumam custar mais do que qualquer aplicação rende."},
        {"ok": previsto > margem,
         "texto": (f"A previsão do fim do mês ({services.moeda(previsto)}) cobre a margem"
                   f" de segurança ({services.moeda(margem)})") if previsto > margem
         else (f"A previsão do fim do mês ({services.moeda(previsto)}) não cobre a margem"
               f" de segurança ({services.moeda(margem)})")},
        {"ok": investido >= meta_reserva and meta_reserva > 0,
         "texto": (f"Aplicado hoje: {services.moeda(investido)} de uma reserva de"
                   f" {services.moeda(meta_reserva)} ({meses_reserva:g} meses de gasto)")},
    ]
    return {"previsto": previsto, "atrasadas": atrasadas, "investido": investido,
            "gasto_medio": gasto, "meses_reserva": meses_reserva, "margem": margem,
            "meta_reserva": meta_reserva, "livre": livre, "conferencia": conferencia,
            "falta_reserva": round(max(0.0, meta_reserva - investido), 2)}


# --------------------------------------------------------------------------- #
# Longo prazo
# --------------------------------------------------------------------------- #
def aportes_por_mes(meses: int = 12) -> list[dict]:
    """Quanto entrou de fato nas aplicações por mês (aportes − resgates).

    Rendimento não conta como aporte: é o dinheiro trabalhando, não o
    esforço de guardar.
    """
    rendimento = db.query_one("SELECT id FROM conta WHERE codigo = ?",
                              (services.CONTA_RENDIMENTO,))
    ids = [c["id"] for c in db.query("SELECT * FROM conta WHERE tipo='ATIVO'"
                                     " AND aceita_lancamento=1")
           if services.eh_investimento(c)]
    atual = date.fromisoformat(services.primeiro_dia_mes())
    competencias = [services.somar_meses(atual, -n).strftime("%Y-%m")
                    for n in range(meses - 1, -1, -1)]
    totais = {m: 0.0 for m in competencias}
    if ids:
        marcas = ",".join("?" * len(ids))
        linhas = db.query(
            "SELECT substr(l.data,1,7) AS mes,"
            " SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE -p.valor END) AS liquido"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            f" WHERE p.conta_id IN ({marcas}) AND substr(l.data,1,7) >= ?"
            "   AND NOT EXISTS (SELECT 1 FROM partida r WHERE r.lancamento_id = l.id"
            "                   AND r.conta_id = ?)"
            " GROUP BY mes",
            (*ids, competencias[0], rendimento["id"] if rendimento else -1))
        for linha in linhas:
            if linha["mes"] in totais:
                totais[linha["mes"]] = round(float(linha["liquido"] or 0.0), 2)
    return [{"mes": m, "liquido": totais[m]} for m in competencias]


def longo_prazo() -> dict:
    historico = aportes_por_mes(12)
    media = round(sum(h["liquido"] for h in historico) / len(historico), 2)
    meta = parametro("plano_meta_valor")
    meses = int(round(parametro("plano_meta_anos") * 12))
    taxa = parametro("plano_meta_taxa")
    investido = float(services.resumo_investimentos()["total"])
    necessario = aporte_necessario(meta, meses, taxa, investido)
    no_ritmo = simular(max(media, 0.0), meses, taxa, "isento", 0.0, investido)["bruto"]
    return {"historico": historico, "media": media, "meta": meta, "meses": meses,
            "taxa": taxa, "investido": investido, "necessario": necessario,
            "no_ritmo_atual": no_ritmo,
            "chega": no_ritmo >= meta}


# --------------------------------------------------------------------------- #
# Tipos de investimento e a simulação com base no que se ganha
# --------------------------------------------------------------------------- #
# Informação geral sobre cada tipo — o que é, como sai, para que costuma
# servir. Não é recomendação: cada linha diz também o cuidado que o tipo pede.
CATEGORIAS = {
    "tesouro_selic": {
        "nome": "Tesouro Selic", "protecao": "Governo Federal",
        "ir": "Sim (regressivo)", "liquidez": "Diária (D+0/D+1)", "rapido": True,
        "ideal": "Reserva de emergência",
        "por_que": "Acompanha a Selic, quase não oscila e pode ser resgatado em 1 dia útil"
                   " sem perder o que rendeu — por isso costuma ser usado para o dinheiro"
                   " que pode ser preciso a qualquer hora.",
        "cuidado": "Tem IR (maior nos primeiros 6 meses) e custódia da B3 sobre o saldo.",
    },
    "cdb": {
        "nome": "CDB (% do CDI)", "protecao": "FGC (até R$ 250 mil)",
        "ir": "Sim (regressivo)", "liquidez": "Diária ou no vencimento", "rapido": True,
        "ideal": "Reserva ou médio prazo",
        "por_que": "Rende perto do CDI e, com liquidez diária, serve de reserva; os de"
                   " prazo fixo costumam pagar mais em troca de deixar o dinheiro parado.",
        "cuidado": "Confira se é de liquidez diária ou só no vencimento, e o % do CDI.",
    },
    "lci_lca": {
        "nome": "LCI / LCA", "protecao": "FGC (até R$ 250 mil)",
        "ir": "Isento", "liquidez": "Após carência / vencimento", "rapido": False,
        "ideal": "Médio e longo prazo",
        "por_que": "Sem IR: um % do CDI menor que o do CDB pode render o mesmo ou mais no"
                   " fim. Bom para dinheiro que pode ficar o prazo inteiro.",
        "cuidado": "Tem carência: antes dela o dinheiro não sai.",
    },
    "tesouro_ipca": {
        "nome": "Tesouro IPCA+", "protecao": "Governo Federal",
        "ir": "Sim (regressivo)", "liquidez": "No vencimento (melhor)", "rapido": False,
        "ideal": "Longo prazo / aposentadoria",
        "por_que": "Paga a inflação mais uma taxa fixa: protege o poder de compra por anos."
                   " Levado até o vencimento, rende exatamente a taxa contratada.",
        "cuidado": "Vendido antes do vencimento, o preço varia — pode dar perda ou ganho.",
    },
    "poupanca": {
        "nome": "Poupança", "protecao": "FGC (até R$ 250 mil)",
        "ir": "Isento", "liquidez": "Diária (aniversário)", "rapido": True,
        "ideal": "Valores pequenos / curto prazo",
        "por_que": "Simples, isenta e de saque a qualquer hora — prática para quantias"
                   " pequenas e de curto prazo.",
        "cuidado": "Rende menos que as outras com a Selic alta; tirar antes do aniversário"
                   " perde o rendimento do mês.",
    },
}


def _titulo_para_o_prazo(titulos: list[dict], tipo: str, fim: str) -> dict | None:
    candidatos = [t for t in titulos if t["tipo"] == tipo]
    if not candidatos:
        return None
    depois = [t for t in candidatos if t["vencimento"] >= fim]
    return (min(depois, key=lambda t: t["vencimento"]) if depois
            else max(candidatos, key=lambda t: t["vencimento"]))


def taxas_das_categorias(dados_mercado: dict, meses: int, cdb_pct_cdi: float = 100.0,
                         lci_pct_cdi: float = 90.0, hoje: str | None = None) -> dict:
    """A taxa bruta estimada ao ano de cada tipo, com as taxas do dia."""
    hoje = hoje or date.today().isoformat()
    indices = dados_mercado["indices"]
    titulos = dados_mercado["tesouro"]["titulos"]
    fim = services.somar_meses(date.fromisoformat(hoje), meses).isoformat()
    selic = _titulo_para_o_prazo(titulos, "Tesouro Selic", fim)
    ipca = _titulo_para_o_prazo(titulos, "Tesouro IPCA+", fim)
    taxas = {
        "tesouro_selic": (_taxa_bruta(selic, indices) if selic else indices["selic"]),
        "cdb": indices["cdi"] * cdb_pct_cdi / 100,
        "lci_lca": indices["cdi"] * lci_pct_cdi / 100,
        "tesouro_ipca": (_taxa_bruta(ipca, indices) if ipca
                         else indices["ipca_12m"] + 6.0),
        "poupanca": _poupanca_anual(indices["selic"]),
    }
    detalhes = {
        "tesouro_selic": (_descricao_taxa(selic, indices) if selic else "Selic"),
        "cdb": f"{cdb_pct_cdi:g}% do CDI",
        "lci_lca": f"{lci_pct_cdi:g}% do CDI, sem IR",
        "tesouro_ipca": (f"{_descricao_taxa(ipca, indices)} · vence"
                         f" {ipca['vencimento'][:4]}" if ipca else "IPCA + taxa"),
        "poupanca": "regra da poupança (sem TR)",
    }
    return {"taxas": {k: round(v, 2) for k, v in taxas.items()}, "detalhes": detalhes}


def simular_distribuicao(dados_mercado: dict, aporte_mensal: float, meses: int,
                         distribuicao: dict[str, float], cdb_pct_cdi: float = 100.0,
                         lci_pct_cdi: float = 90.0, hoje: str | None = None) -> dict:
    """O aporte dividido entre os tipos, e onde cada parte chega no prazo.

    ``distribuicao`` é o % de cada tipo (soma 100). O resultado separa o que
    pode sair rápido (liquidez diária) do que fica para o prazo (carência ou
    vencimento) — é essa a pergunta "quanto eu consigo tirar se precisar".
    """
    total_pct = round(sum(distribuicao.values()), 2)
    if abs(total_pct - 100) > 0.01:
        raise services.RegraNegocioError(
            f"A distribuição precisa somar 100% (está em {total_pct:g}%).")
    if any(v < 0 for v in distribuicao.values()):
        raise services.RegraNegocioError("Nenhuma parte pode ser negativa.")
    taxas = taxas_das_categorias(dados_mercado, meses, cdb_pct_cdi, lci_pct_cdi, hoje)
    inflacao = dados_mercado["indices"].get("ipca_12m", 0.0)
    linhas = []
    for chave, info in CATEGORIAS.items():
        pct = float(distribuicao.get(chave, 0.0))
        aporte = round(aporte_mensal * pct / 100, 2)
        isento = info["ir"] == "Isento"
        custodia = CUSTODIA_TESOURO_PCT if chave.startswith("tesouro") else 0.0
        resultado = (simular(aporte, meses, taxas["taxas"][chave],
                             "isento" if isento else "regressivo", custodia, 0.0, inflacao)
                     if aporte > 0 else
                     {"aportado": 0.0, "liquido": 0.0, "imposto": 0.0, "liquido_hoje": 0.0,
                      "ganho_liquido": 0.0})
        linhas.append({"chave": chave, "nome": info["nome"], "pct": pct, "aporte": aporte,
                       "taxa": taxas["taxas"][chave], "como_rende": taxas["detalhes"][chave],
                       "liquidez": info["liquidez"], "rapido": info["rapido"], **resultado})
    rapido = round(sum(l["liquido"] for l in linhas if l["rapido"]), 2)
    prazo = round(sum(l["liquido"] for l in linhas if not l["rapido"]), 2)
    total = round(rapido + prazo, 2)
    return {
        "linhas": linhas,
        "aportado": round(sum(l["aportado"] for l in linhas), 2),
        "liquido": total,
        "ganho": round(total - sum(l["aportado"] for l in linhas), 2),
        "liquido_hoje": round(sum(l["liquido_hoje"] for l in linhas), 2),
        "pode_tirar_rapido": rapido,
        "fica_para_o_prazo": prazo,
        "pct_rapido": round(rapido / total * 100, 1) if total > 0 else 0.0,
    }


def renda_para_investir(competencia: str | None = None) -> dict:
    """Quanto entra por mês (renda de referência) e a fatia para investir."""
    renda = float(services.renda_de_referencia(competencia).get("usada") or 0.0)
    pct = float(services.percentual_de_poupanca())
    return {"renda": round(renda, 2), "pct": pct, "aporte": round(renda * pct / 100, 2)}
