"""Regras de negócio: plano de contas, lançamentos por partidas dobradas,
títulos a pagar/receber e apuração de relatórios contábeis."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from app import config, db

TIPOS_CONTA = ("ATIVO", "PASSIVO", "PATRIMONIO", "RECEITA", "DESPESA")
ROTULO_TIPO = {
    "ATIVO": "Ativo",
    "PASSIVO": "Passivo",
    "PATRIMONIO": "Patrimônio Líquido",
    "RECEITA": "Receita",
    "DESPESA": "Despesa",
}
NATUREZA_PADRAO = {"ATIVO": "D", "DESPESA": "D", "PASSIVO": "C", "PATRIMONIO": "C", "RECEITA": "C"}
CENTAVO = 0.005


class RegraNegocioError(Exception):
    """Violação de regra de negócio — mensagem exibida ao usuário."""


# --------------------------------------------------------------------------- #
# Utilidades
# --------------------------------------------------------------------------- #
def hoje_iso() -> str:
    return date.today().isoformat()


def para_iso(texto: str) -> str:
    """Converte 'dd/mm/aaaa' (ou já ISO) em 'aaaa-mm-dd'."""
    texto = (texto or "").strip()
    if not texto:
        raise RegraNegocioError("Informe uma data.")
    for formato in ("%d/%m/%Y", "%Y-%m-%d", "%d/%m/%y"):
        try:
            return datetime.strptime(texto, formato).date().isoformat()
        except ValueError:
            continue
    raise RegraNegocioError(f"Data inválida: {texto!r}. Use dd/mm/aaaa.")


def para_br(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return iso


def moeda(valor: float | None) -> str:
    valor = float(valor or 0.0)
    texto = f"{abs(valor):,.2f}".replace(",", " ").replace(".", ",").replace(" ", ".")
    return f"-{texto}" if valor < 0 else texto


def para_float(texto: str) -> float:
    """Aceita '1.234,56', '1234.56' ou '1234,56'."""
    bruto = (texto or "").strip().replace("R$", "").replace(" ", "")
    if not bruto:
        raise RegraNegocioError("Informe um valor.")
    if "," in bruto:
        bruto = bruto.replace(".", "").replace(",", ".")
    try:
        return round(float(bruto), 2)
    except ValueError as exc:
        raise RegraNegocioError(f"Valor inválido: {texto!r}") from exc


def primeiro_dia_mes(referencia: date | None = None) -> str:
    ref = referencia or date.today()
    return ref.replace(day=1).isoformat()


def ultimo_dia_mes(referencia: date | None = None) -> str:
    ref = referencia or date.today()
    proximo = (ref.replace(day=28) + timedelta(days=4)).replace(day=1)
    return (proximo - timedelta(days=1)).isoformat()


# --------------------------------------------------------------------------- #
# Plano de contas
# --------------------------------------------------------------------------- #
def listar_contas(apenas_ativas: bool = False, apenas_analiticas: bool = False) -> list[db.sqlite3.Row]:
    filtros = []
    if apenas_ativas:
        filtros.append("ativo = 1")
    if apenas_analiticas:
        filtros.append("aceita_lancamento = 1")
    where = f"WHERE {' AND '.join(filtros)}" if filtros else ""
    return db.query(f"SELECT * FROM conta {where} ORDER BY codigo")


def obter_conta(conta_id: int) -> db.sqlite3.Row | None:
    return db.query_one("SELECT * FROM conta WHERE id = ?", (conta_id,))


def salvar_conta(
    conta_id: int | None,
    codigo: str,
    nome: str,
    tipo: str,
    natureza: str,
    aceita_lancamento: bool,
    ativo: bool,
    observacao: str = "",
) -> int:
    codigo, nome = codigo.strip(), nome.strip()
    if not codigo:
        raise RegraNegocioError("O código da conta é obrigatório.")
    if not nome:
        raise RegraNegocioError("O nome da conta é obrigatório.")
    if tipo not in TIPOS_CONTA:
        raise RegraNegocioError("Tipo de conta inválido.")
    if natureza not in ("D", "C"):
        raise RegraNegocioError("Natureza deve ser Devedora (D) ou Credora (C).")

    duplicada = db.query_one(
        "SELECT id FROM conta WHERE codigo = ? AND id IS NOT ?", (codigo, conta_id)
    )
    if duplicada:
        raise RegraNegocioError(f"Já existe uma conta com o código {codigo}.")

    pai_codigo = codigo.rsplit(".", 1)[0] if "." in codigo else None
    pai = db.query_one("SELECT id, tipo, nome, codigo FROM conta WHERE codigo = ?",
                       (pai_codigo,)) if pai_codigo else None
    pai_id = pai["id"] if pai else None

    # O código define onde a conta entra na árvore. Um gasto pendurado no grupo
    # do patrimônio (3.x) é contado como patrimônio no balanço e como despesa no
    # resultado — e o balanço deixa de fechar.
    if pai is not None and pai["tipo"] != tipo:
        raise RegraNegocioError(
            f"O código {codigo} coloca esta conta dentro de '{pai['nome']}'"
            f" ({pai['codigo']}), que é do tipo {ROTULO_TIPO.get(pai['tipo'], pai['tipo'])}."
            f" Uma conta do tipo {ROTULO_TIPO.get(tipo, tipo)} precisa de um código"
            f" do grupo certo — veja os códigos já usados na lista.")

    if conta_id and not aceita_lancamento and _tem_partidas(conta_id):
        raise RegraNegocioError("A conta possui lançamentos e não pode virar sintética.")

    if conta_id:
        db.execute(
            "UPDATE conta SET codigo=?, nome=?, tipo=?, natureza=?, pai_id=?,"
            " aceita_lancamento=?, ativo=?, observacao=? WHERE id=?",
            (codigo, nome, tipo, natureza, pai_id, int(aceita_lancamento), int(ativo), observacao, conta_id),
        )
        # Reencadeia filhos caso o código tenha mudado.
        db.execute("UPDATE conta SET pai_id = ? WHERE codigo LIKE ? AND id <> ?",
                   (conta_id, f"{codigo}.%", conta_id))
        return conta_id

    return db.execute(
        "INSERT INTO conta (codigo, nome, tipo, natureza, pai_id, aceita_lancamento, ativo, observacao)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (codigo, nome, tipo, natureza, pai_id, int(aceita_lancamento), int(ativo), observacao),
    )


def excluir_conta(conta_id: int) -> None:
    if _tem_partidas(conta_id):
        raise RegraNegocioError("Conta com lançamentos não pode ser excluída. Inative-a.")
    if db.query_one("SELECT 1 FROM conta WHERE pai_id = ?", (conta_id,)):
        raise RegraNegocioError("Conta possui subcontas. Exclua-as primeiro.")
    if db.query_one("SELECT 1 FROM titulo WHERE conta_id = ?", (conta_id,)):
        raise RegraNegocioError("Conta vinculada a títulos financeiros.")
    db.execute("DELETE FROM conta WHERE id = ?", (conta_id,))


def _tem_partidas(conta_id: int) -> bool:
    return db.query_one("SELECT 1 FROM partida WHERE conta_id = ?", (conta_id,)) is not None


def saldo_conta(conta_id: int, ate: str | None = None, desde: str | None = None,
                ignorar_lancamento: int | None = None) -> float:
    """Saldo na natureza da conta (positivo = saldo normal).

    ``ignorar_lancamento`` deixa de fora um lançamento específico — serve para
    conferir o saldo ao corrigir um registro que já existe, sem contá-lo duas vezes.
    """
    conta = obter_conta(conta_id)
    if conta is None:
        return 0.0
    filtros, params = ["p.conta_id = ?"], [conta_id]
    if desde:
        filtros.append("l.data >= ?")
        params.append(desde)
    if ate:
        filtros.append("l.data <= ?")
        params.append(ate)
    if ignorar_lancamento:
        filtros.append("l.id <> ?")
        params.append(ignorar_lancamento)
    row = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN p.tipo='D' THEN p.valor ELSE 0 END),0) AS d,"
        "       COALESCE(SUM(CASE WHEN p.tipo='C' THEN p.valor ELSE 0 END),0) AS c"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        f" WHERE {' AND '.join(filtros)}",
        tuple(params),
    )
    debito, credito = float(row["d"]), float(row["c"])
    return round(debito - credito if conta["natureza"] == "D" else credito - debito, 2)


def saldo_com_filhos(conta_id: int, ate: str | None = None) -> float:
    conta = obter_conta(conta_id)
    if conta is None:
        return 0.0
    total = saldo_conta(conta_id, ate)
    for filho in db.query("SELECT id FROM conta WHERE pai_id = ?", (conta_id,)):
        total += saldo_com_filhos(filho["id"], ate)
    return round(total, 2)


# --------------------------------------------------------------------------- #
# Carteiras — onde o dinheiro fica de fato
# --------------------------------------------------------------------------- #
CODIGO_PRE_PAGO = "1.1.07"        # Cartão Pré-pago, no plano de contas padrão
CODIGO_CARTAO_CREDITO = "2.1.01"  # Cartão de Crédito, no plano de contas padrão

# rótulo -> (tipo contábil, natureza, prefixo do código, negativo é normal?)
TIPOS_CARTEIRA: dict[str, tuple[str, str, str, bool]] = {
    "Conta corrente": ("ATIVO", "D", "1.1", False),
    "Poupança": ("ATIVO", "D", "1.1", False),
    "Dinheiro em espécie": ("ATIVO", "D", "1.1", False),
    "Carteira digital (Pix, PicPay, Mercado Pago)": ("ATIVO", "D", "1.1", False),
    "Cartão pré-pago (você carrega antes de usar)": ("ATIVO", "D", "1.1", False),
    "Vale alimentação / refeição": ("ATIVO", "D", "1.1", False),
    "Investimento": ("ATIVO", "D", "1.1", False),
    "Cartão de crédito (você paga a fatura depois)": ("PASSIVO", "C", "2.1", True),
}


def listar_carteiras(apenas_ativas: bool = True) -> list[db.sqlite3.Row]:
    where = "AND ativo = 1" if apenas_ativas else ""
    return db.query(f"SELECT * FROM conta WHERE eh_carteira = 1 {where} ORDER BY tipo, codigo")


def resumo_carteiras(desde: str | None = None, ate: str | None = None) -> list[dict]:
    """Saldo atual de cada conta de dinheiro e a movimentação do período."""
    hoje = hoje_iso()
    desde = desde or primeiro_dia_mes()
    ate = ate or ultimo_dia_mes()
    linhas = []
    for conta in listar_carteiras():
        movimento = db.query_one(
            "SELECT COALESCE(SUM(CASE WHEN p.tipo='D' THEN p.valor END),0) AS d,"
            "       COALESCE(SUM(CASE WHEN p.tipo='C' THEN p.valor END),0) AS c"
            " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE p.conta_id = ? AND l.data BETWEEN ? AND ?",
            (conta["id"], desde, ate))
        entrou = float(movimento["d"]) if conta["natureza"] == "D" else float(movimento["c"])
        saiu = float(movimento["c"]) if conta["natureza"] == "D" else float(movimento["d"])
        ultimo = db.query_one(
            "SELECT MAX(l.data) AS d FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE p.conta_id = ?", (conta["id"],))
        linhas.append({
            "id": conta["id"],
            "codigo": conta["codigo"],
            "nome": conta["nome"],
            "instituicao": conta["instituicao"],
            "divida": conta["tipo"] == "PASSIVO",
            "saldo": saldo_conta(conta["id"], ate=hoje),
            "entrou": round(entrou, 2),
            "saiu": round(saiu, 2),
            "ultimo_movimento": ultimo["d"] if ultimo else None,
            "grupo": grupo_da_conta(conta),
        })
    return linhas


def grupo_da_conta(conta: db.sqlite3.Row) -> str:
    """Em que bolso a conta entra: dinheiro, investimento, outro saldo ou dívida."""
    if conta["tipo"] == "PASSIVO":
        return "divida"
    if eh_investimento(conta):
        return "investimento"
    return "disponivel" if conta["entra_no_disponivel"] else "outro"


def total_disponivel(ate: str | None = None) -> dict:
    """Quanto você tem para usar, quanto está aplicado e quanto deve em cartões.

    Só entra em ``tem`` o que está nas contas marcadas como dinheiro. Saldos que
    não são dinheiro livre (crédito de loja, vale) vão para ``outros``, e
    aplicações vão para ``investido``.
    """
    ate = ate or hoje_iso()
    tem = deve = investido = outros = 0.0
    for conta in listar_carteiras():
        saldo = saldo_conta(conta["id"], ate=ate)
        grupo = grupo_da_conta(conta)
        if grupo == "divida":
            deve += saldo
        elif grupo == "investimento":
            investido += saldo
        elif grupo == "outro":
            outros += saldo
        else:
            tem += saldo
    return {
        "tem": round(tem, 2),
        "investido": round(investido, 2),
        "outros": round(outros, 2),
        "deve": round(deve, 2),
        "liquido": round(tem - deve, 2),
        "com_investimentos": round(tem + investido + outros - deve, 2),
    }


def renomear_carteira(conta_id: int, nome: str, instituicao: str = "") -> None:
    """Muda o nome e o banco/bandeira da conta, sem tocar no histórico."""
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Conta não encontrada.")
    nome = nome.strip()
    if not nome:
        raise RegraNegocioError("Dê um nome para a conta.")
    db.execute("UPDATE conta SET nome = ?, instituicao = ? WHERE id = ?",
               (nome, instituicao.strip(), conta_id))


def definir_conta_dinheiro(conta_id: int, entra: bool) -> None:
    """Marca (ou desmarca) a conta como dinheiro disponível para gastar."""
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Conta não encontrada.")
    if conta["tipo"] == "PASSIVO":
        raise RegraNegocioError(
            "Cartão e dívida nunca somam no dinheiro disponível — eles aparecem"
            " no que você deve.")
    db.execute("UPDATE conta SET entra_no_disponivel = ? WHERE id = ?",
               (1 if entra else 0, conta_id))


def definir_conta_ativa(conta_id: int, ativa: bool) -> None:
    """Liga ou desliga uma conta sem apagar nada.

    Desativada, ela some dos seletores e das somas; o saldo e o histórico
    continuam guardados, e reativar devolve tudo. É o caminho para a conta que
    acabou mas cujo passado ainda explica os números de antes.
    """
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Conta não encontrada.")
    db.execute("UPDATE conta SET ativo = ? WHERE id = ?", (1 if ativa else 0, conta_id))


def criar_carteira(nome: str, rotulo_tipo: str, instituicao: str = "",
                   saldo_inicial: float = 0.0, data_saldo: str | None = None,
                   conta_origem_id: int | None = None) -> int:
    """Cria a conta de dinheiro e, se informado, registra o saldo que ela já tem.

    Quando ``conta_origem_id`` é informado, o valor sai dessa conta (é uma
    aplicação de dinheiro que você já tinha); sem ela, entra como saldo que já
    existia antes de o sistema começar a acompanhar.
    """
    nome = nome.strip()
    if not nome:
        raise RegraNegocioError("Dê um nome para a conta (ex.: Nubank, Caixa, Vale refeição).")
    if rotulo_tipo not in TIPOS_CARTEIRA:
        raise RegraNegocioError("Escolha o tipo da conta.")
    tipo, natureza, prefixo, _ = TIPOS_CARTEIRA[rotulo_tipo]

    codigo = _proximo_codigo_livre(prefixo)
    pai = db.query_one("SELECT id FROM conta WHERE codigo = ?", (prefixo,))
    conta_id = db.execute(
        "INSERT INTO conta (codigo, nome, tipo, natureza, pai_id, aceita_lancamento, ativo,"
        " observacao, eh_carteira, instituicao) VALUES (?,?,?,?,?,1,1,?,1,?)",
        (codigo, nome, tipo, natureza, pai["id"] if pai else None, rotulo_tipo,
         instituicao.strip()))

    if abs(saldo_inicial) > CENTAVO:
        if conta_origem_id:
            transferir(conta_origem_id, conta_id, saldo_inicial,
                       data_saldo or hoje_iso(), f"Aplicação — {nome}")
        else:
            registrar_saldo_inicial(conta_id, saldo_inicial, data_saldo or hoje_iso())
    return conta_id


def _proximo_codigo_livre(prefixo: str) -> str:
    usados = []
    for conta in db.query("SELECT codigo FROM conta WHERE codigo LIKE ?", (f"{prefixo}.%",)):
        sufixo = conta["codigo"][len(prefixo) + 1:]
        if sufixo.isdigit():
            usados.append(int(sufixo))
    return f"{prefixo}.{max(usados, default=0) + 1:02d}"


def conta_patrimonio_inicial() -> int:
    conta = db.query_one("SELECT id FROM conta WHERE codigo = '3.1'")
    if conta is None:
        raise RegraNegocioError("A conta 3.1 (Patrimônio Inicial) não existe no plano de contas.")
    return conta["id"]


def registrar_saldo_inicial(conta_id: int, valor: float, data_iso: str | None = None) -> int:
    """Lança contra o patrimônio inicial o saldo que a conta já possuía."""
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Conta não encontrada.")
    if valor <= 0:
        raise RegraNegocioError("O saldo informado deve ser maior que zero.")
    patrimonio = conta_patrimonio_inicial()
    data_iso = data_iso or hoje_iso()
    if conta["tipo"] == "ATIVO":
        partidas = [Partida(conta_id, "D", valor), Partida(patrimonio, "C", valor)]
    else:
        partidas = [Partida(patrimonio, "D", valor), Partida(conta_id, "C", valor)]
    return salvar_lancamento(None, data_iso, f"Saldo inicial — {conta['nome']}", partidas)


def ajustar_saldo(conta_id: int, saldo_real: float, data_iso: str | None = None,
                  motivo: str = "") -> int | None:
    """Acerta a conta pelo extrato real, lançando apenas a diferença.

    Devolve o id do lançamento criado ou None quando já estava correto.

    A diferença vai sempre para o Patrimônio Inicial, nunca para receita ou
    despesa: acertar um saldo é dizer que a anotação estava errada, não que se
    ganhou ou se gastou alguma coisa naquele mês. Enquanto ia para "Reembolsos"
    e "Despesas Diversas", um acerto de 3.863,71 numa dívida entrava no mês
    como se fosse dinheiro recebido, e os pequenos acertos de banco inchavam o
    que a pessoa achava ter ganhado.
    """
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Conta não encontrada.")
    data_iso = data_iso or hoje_iso()
    atual = saldo_conta(conta_id, ate=data_iso)
    diferenca = round(saldo_real - atual, 2)
    if abs(diferenca) < CENTAVO:
        return None

    patrimonio = conta_patrimonio_inicial()
    ajuste = ganho = {"id": patrimonio}

    historico = motivo.strip() or f"Acerto de saldo — {conta['nome']}"
    valor = abs(diferenca)
    aumentar = diferenca > 0  # diferença já está na natureza da conta

    # O lado do lançamento continua seguindo a natureza da conta; só a
    # contrapartida deixou de ser receita ou despesa.
    if conta["natureza"] == "D":
        partidas = ([Partida(conta_id, "D", valor), Partida(ganho["id"], "C", valor)]
                    if aumentar
                    else [Partida(ajuste["id"], "D", valor), Partida(conta_id, "C", valor)])
    else:
        partidas = ([Partida(ajuste["id"], "D", valor), Partida(conta_id, "C", valor)]
                    if aumentar
                    else [Partida(conta_id, "D", valor), Partida(ganho["id"], "C", valor)])
    return salvar_lancamento(None, data_iso, historico, partidas)


def transferir(origem_id: int, destino_id: int, valor: float, data_iso: str | None = None,
               descricao: str = "") -> int:
    if origem_id == destino_id:
        raise RegraNegocioError("As duas contas não podem ser a mesma.")
    if valor <= 0:
        raise RegraNegocioError("O valor deve ser maior que zero.")
    origem = obter_conta(origem_id)
    destino = obter_conta(destino_id)
    texto = descricao.strip() or f"Transferência — {origem['nome']} para {destino['nome']}"
    return salvar_lancamento(
        None, data_iso or hoje_iso(), texto,
        [Partida(destino_id, "D", valor), Partida(origem_id, "C", valor)])


def evolucao_carteira(conta_id: int, meses: int = 6) -> list[dict]:
    """Saldo da conta no fim de cada um dos últimos meses."""
    historico = meses_do_historico(meses)
    return [{"mes": m, "nome": mes_nome(m),
             "saldo": saldo_conta(conta_id, ate=_fim_do_mes(m))} for m in historico]


# --------------------------------------------------------------------------- #
# Faturas de cartão de crédito
# --------------------------------------------------------------------------- #
def configurar_cartao(conta_id: int, dia_fechamento: int | None, dia_vencimento: int | None,
                      juros_rotativo: float = 0.0) -> None:
    conta = obter_conta(conta_id)
    if conta is None or conta["tipo"] != "PASSIVO":
        raise RegraNegocioError("O ciclo de fatura só vale para cartões de crédito.")
    if dia_fechamento and not 1 <= dia_fechamento <= 31:
        raise RegraNegocioError("O dia de fechamento deve estar entre 1 e 31.")
    if dia_vencimento and not 1 <= dia_vencimento <= 31:
        raise RegraNegocioError("O dia de vencimento deve estar entre 1 e 31.")
    mudou = ((conta["dia_fechamento"], conta["dia_vencimento"])
             != (dia_fechamento, dia_vencimento))
    db.execute("UPDATE conta SET dia_fechamento=?, dia_vencimento=?, juros_rotativo=?"
               " WHERE id=?", (dia_fechamento, dia_vencimento, juros_rotativo, conta_id))
    if mudou and dia_fechamento:
        _refazer_faturas_em_aberto(conta_id)


def _refazer_faturas_em_aberto(cartao_id: int) -> int:
    """O ciclo mudou: as faturas ainda não pagas são refeitas com as datas novas.

    Faturas pagas (ou canceladas) são história e nunca são tocadas; só as que
    vêm depois da última paga são refeitas.
    """
    corte = db.query_one(
        "SELECT MAX(f.competencia) AS m FROM fatura f JOIN titulo t ON t.id = f.titulo_id"
        " WHERE f.conta_id = ? AND t.status IN ('QUITADO', 'CANCELADO')",
        (cartao_id,))["m"] or ""
    refeitas = 0
    with db.transaction() as conn:
        for f in conn.execute(
                "SELECT f.*, t.encargos_lancados FROM fatura f"
                " LEFT JOIN titulo t ON t.id = f.titulo_id"
                " WHERE f.conta_id = ? AND f.competencia > ?"
                " AND (t.id IS NULL OR t.status = 'ABERTO')"
                " ORDER BY f.competencia", (cartao_id, corte)).fetchall():
            if f["encargos_lancados"]:      # já tem multa/juros contabilizados: não mexe
                continue
            if float(f["encargos"]) > CENTAVO:
                alvos = conn.execute(
                    "SELECT id FROM lancamento WHERE documento = ? AND origem = 'ENCARGO'"
                    " AND id IN (SELECT lancamento_id FROM partida WHERE conta_id = ?)",
                    (f"ROT-{f['competencia']}", cartao_id)).fetchall()
                for alvo in alvos:
                    _apagar_lancamento(conn, alvo["id"], "fatura refeita")
            conn.execute("DELETE FROM fatura WHERE id = ?", (f["id"],))
            if f["titulo_id"]:
                conn.execute("DELETE FROM titulo WHERE id = ?", (f["titulo_id"],))
            refeitas += 1
    fechar_faturas()
    return refeitas


def cartoes_com_fatura() -> list[db.sqlite3.Row]:
    return db.query("SELECT * FROM conta WHERE tipo='PASSIVO' AND eh_carteira=1"
                    " AND dia_fechamento IS NOT NULL AND ativo=1 ORDER BY nome")


def listar_faturas(conta_id: int | None = None, limite: int = 24) -> list[db.sqlite3.Row]:
    where = "WHERE f.conta_id = ?" if conta_id else ""
    params = (conta_id, limite) if conta_id else (limite,)
    return db.query(
        "SELECT f.*, c.nome AS cartao, t.status AS status_titulo, t.valor_liquidado"
        " FROM fatura f JOIN conta c ON c.id = f.conta_id"
        f" LEFT JOIN titulo t ON t.id = f.titulo_id {where}"
        " ORDER BY f.competencia DESC LIMIT ?", params)


def fechar_faturas(hoje: str | None = None) -> int:
    """Mantém as faturas de cada cartão em dia com as compras.

    * A fatura do ciclo atual existe desde a primeira compra dele e recebe cada
      compra feita até o dia do fechamento — é a "fatura atual".
    * Chegado o fechamento, cobra o rotativo (se houver) e a fatura fica fechada.
    * Enquanto não for paga, uma compra com data dentro do período ainda
      atualiza o valor dela. Fatura paga é história e não muda mais.

    Devolve quantas faturas foram criadas.
    """
    global _faturas_em_sincronia
    if _faturas_em_sincronia:
        return 0
    _faturas_em_sincronia = True
    try:
        return _fechar_faturas(hoje)
    finally:
        _faturas_em_sincronia = False


def _fechar_faturas(hoje: str | None = None) -> int:
    hoje = hoje or hoje_iso()
    referencia = date.fromisoformat(hoje)
    criadas = 0

    for cartao in cartoes_com_fatura():
        dia = int(cartao["dia_fechamento"])
        ciclo = _primeiro_ciclo_pendente(cartao)
        # Sempre do mais antigo para o mais novo: cada fatura precisa da anterior
        # para saber o que rolou e cobrar o rotativo certo.
        for _ in range(120 if ciclo else 0):
            fechamento = _data_no_mes(ciclo, dia)
            inicio = _data_no_mes(somar_meses(fechamento.replace(day=1), -1), dia) \
                + timedelta(days=1)
            if inicio > referencia:
                break
            competencia = fechamento.strftime("%Y-%m")
            if not db.query_one("SELECT 1 FROM fatura WHERE conta_id=? AND competencia=?",
                                (cartao["id"], competencia)):
                if _criar_fatura(cartao, competencia, fechamento):
                    criadas += 1
            ciclo = somar_meses(ciclo, 1)
        _sincronizar_faturas(cartao, referencia)
    return criadas


def _vencimento_da_fatura(cartao: db.sqlite3.Row, fechamento: date) -> date:
    """Vence no mesmo mês se o dia de vencimento não vem antes do fechamento.

    Fecha e vence no mesmo dia (ex.: 15 e 15): as compras até o dia 15 entram
    na fatura e ela é cobrada no próprio dia 15.
    """
    dia_venc = int(cartao["dia_vencimento"] or cartao["dia_fechamento"])
    base = fechamento if dia_venc >= fechamento.day else somar_meses(fechamento, 1)
    return _data_no_mes(base, dia_venc)


def _valores_da_fatura(cartao: db.sqlite3.Row, competencia: str, fechamento: date) -> dict:
    """Compras, pagamentos e total da fatura, sempre recalculados do zero.

    O total é a dívida do cartão no fechamento, menos o que já está cobrado em
    faturas anteriores ainda não pagas — assim nenhum real aparece em duas
    contas a pagar ao mesmo tempo.
    """
    anterior = db.query_one(
        "SELECT * FROM fatura WHERE conta_id = ? AND competencia < ?"
        " ORDER BY competencia DESC LIMIT 1", (cartao["id"], competencia))
    inicio = (date.fromisoformat(anterior["fechamento"]) + timedelta(days=1)
              if anterior else date(1900, 1, 1))
    movimento = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN p.tipo='C' AND l.origem <> 'ENCARGO'"
        "                    THEN p.valor END),0) AS compras,"
        "       COALESCE(SUM(CASE WHEN p.tipo='D' THEN p.valor END),0) AS pagamentos"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE p.conta_id = ? AND l.data BETWEEN ? AND ?",
        (cartao["id"], inicio.isoformat(), fechamento.isoformat()))
    ja_cobrado = db.query_one(
        "SELECT COALESCE(SUM(valor),0) AS t FROM titulo"
        " WHERE conta_id = ? AND status = 'ABERTO' AND competencia < ?",
        (cartao["id"], competencia))["t"]
    total = round(saldo_conta(cartao["id"], ate=fechamento.isoformat()) - float(ja_cobrado), 2)
    return {
        "inicio": inicio.isoformat(),
        "compras": round(float(movimento["compras"]), 2),
        "pagamentos": round(float(movimento["pagamentos"]), 2),
        "saldo_anterior": round(float(anterior["total"]) if anterior else 0.0, 2),
        "total": max(total, 0.0),
    }


def _criar_fatura(cartao: db.sqlite3.Row, competencia: str, fechamento: date) -> bool:
    valores = _valores_da_fatura(cartao, competencia, fechamento)
    if valores["total"] <= CENTAVO and valores["compras"] <= CENTAVO:
        return False
    vencimento = _vencimento_da_fatura(cartao, fechamento)
    titulo_id = None
    if valores["total"] > CENTAVO:
        titulo_id = _criar_titulo_fatura(cartao, competencia, valores["total"],
                                         vencimento, fechamento)
    db.execute(
        "INSERT INTO fatura (conta_id, competencia, fechamento, vencimento, saldo_anterior,"
        " compras, pagamentos, encargos, total, titulo_id, criada_em, fechada)"
        " VALUES (?,?,?,?,?,?,?,0,?,?,?,0)",
        (cartao["id"], competencia, fechamento.isoformat(), vencimento.isoformat(),
         valores["saldo_anterior"], valores["compras"], valores["pagamentos"],
         valores["total"], titulo_id, datetime.now().isoformat(timespec="seconds")))
    return True


def _texto_fatura(fechamento: date, fechada: bool) -> str:
    if fechada:
        return f"Fatura fechada em {para_br(fechamento.isoformat())}"
    return (f"Fatura atual: recebe as compras até {para_br(fechamento.isoformat())}"
            " e o valor muda a cada compra")


def _criar_titulo_fatura(cartao: db.sqlite3.Row, competencia: str, total: float,
                         vencimento: date, fechamento: date) -> int:
    return db.execute(
        "INSERT INTO titulo (tipo, descricao, pessoa, valor, vencimento, competencia,"
        " conta_id, observacao, multa_pct, juros_mes_pct, conta_pagamento_id)"
        " VALUES ('PAGAR',?,?,?,?,?,?,?,?,?,?)",
        (f"Fatura {cartao['nome']} — {mes_nome(competencia)}", cartao["instituicao"],
         total, vencimento.isoformat(), competencia, cartao["id"],
         _texto_fatura(fechamento, False), 0.0, float(cartao["juros_rotativo"] or 0),
         # A fatura já nasce sabendo de qual conta sai o dinheiro: sem isso
         # ela ficaria de fora da previsão de saldo.
         cartao["conta_pagamento_id"]))


def _sincronizar_faturas(cartao: db.sqlite3.Row, referencia: date) -> None:
    """Atualiza valores das faturas não pagas e fecha as que chegaram ao dia."""
    for f in db.query(
            "SELECT f.*, t.status AS status_titulo, t.encargos_lancados FROM fatura f"
            " LEFT JOIN titulo t ON t.id = f.titulo_id"
            " WHERE f.conta_id = ? ORDER BY f.competencia", (cartao["id"],)):
        if f["titulo_id"] and f["status_titulo"] != "ABERTO":
            continue                                    # paga ou cancelada: é história
        fechamento = date.fromisoformat(f["fechamento"])
        fechada = bool(f["fechada"])
        encargos = float(f["encargos"])
        if not fechada and fechamento <= referencia:
            encargos = _cobrar_rotativo(cartao, f)
            fechada = True

        valores = _valores_da_fatura(cartao, f["competencia"], fechamento)
        titulo_id = f["titulo_id"]
        if valores["total"] > CENTAVO:
            if titulo_id:
                db.execute("UPDATE titulo SET valor = ?, observacao = ? WHERE id = ?",
                           (valores["total"], _texto_fatura(fechamento, fechada), titulo_id))
            else:
                titulo_id = _criar_titulo_fatura(
                    cartao, f["competencia"], valores["total"],
                    date.fromisoformat(f["vencimento"]), fechamento)
                if fechada:
                    db.execute("UPDATE titulo SET observacao = ? WHERE id = ?",
                               (_texto_fatura(fechamento, True), titulo_id))
        elif titulo_id and not f["encargos_lancados"]:
            db.execute("DELETE FROM titulo WHERE id = ?", (titulo_id,))
            titulo_id = None

        db.execute(
            "UPDATE fatura SET saldo_anterior = ?, compras = ?, pagamentos = ?, encargos = ?,"
            " total = ?, titulo_id = ?, fechada = ? WHERE id = ?",
            (valores["saldo_anterior"], valores["compras"], valores["pagamentos"], encargos,
             valores["total"], titulo_id, int(fechada), f["id"]))


def _cobrar_rotativo(cartao: db.sqlite3.Row, fatura: db.sqlite3.Row) -> float:
    """No fechamento: juros sobre o que ficou sem pagar da fatura anterior."""
    juros_pct = float(cartao["juros_rotativo"] or 0)
    if juros_pct <= 0:
        return 0.0
    anterior = db.query_one(
        "SELECT f.*, t.status, t.valor AS valor_titulo, t.valor_liquidado FROM fatura f"
        " JOIN titulo t ON t.id = f.titulo_id WHERE f.conta_id = ? AND f.competencia < ?"
        " ORDER BY f.competencia DESC LIMIT 1", (cartao["id"], fatura["competencia"]))
    if anterior is None or anterior["vencimento"] >= fatura["fechamento"]:
        return 0.0                                      # a anterior ainda nem venceu
    if anterior["status"] == "ABERTO":
        nao_pago = float(anterior["valor_titulo"])
    elif anterior["status"] == "QUITADO":
        nao_pago = float(anterior["total"]) - float(anterior["valor_liquidado"] or 0)
    else:
        nao_pago = 0.0
    encargos = round(nao_pago * juros_pct / 100, 2) if nao_pago > CENTAVO else 0.0
    if encargos > CENTAVO:
        salvar_lancamento(
            None, fatura["fechamento"], f"Juros do rotativo — {cartao['nome']}",
            [Partida(_conta_por_codigo(CONTA_ENCARGOS), "D", encargos),
             Partida(cartao["id"], "C", encargos)],
            documento=f"ROT-{fatura['competencia']}", origem="ENCARGO")
    return encargos


def fatura_da_data(cartao_id: int, data_iso: str) -> dict | None:
    """Em qual fatura cai uma compra feita nesta data."""
    cartao = obter_conta(cartao_id)
    if cartao is None or not cartao["dia_fechamento"]:
        return None
    dia = int(cartao["dia_fechamento"])
    compra = date.fromisoformat(data_iso)
    fechamento = _data_no_mes(compra, dia)
    if compra > fechamento:
        fechamento = _data_no_mes(somar_meses(compra.replace(day=1), 1), dia)
    competencia = fechamento.strftime("%Y-%m")
    existente = db.query_one(
        "SELECT t.status FROM fatura f JOIN titulo t ON t.id = f.titulo_id"
        " WHERE f.conta_id = ? AND f.competencia = ?", (cartao_id, competencia))
    return {
        "competencia": competencia,
        "nome": mes_nome(competencia),
        "fechamento": fechamento.isoformat(),
        "vencimento": _vencimento_da_fatura(cartao, fechamento).isoformat(),
        "ja_paga": bool(existente and existente["status"] == "QUITADO"),
    }


def registrar_compra_cartao(cartao_id: int, categoria_id: int, valor: float, data_iso: str,
                            descricao: str = "", parcelas: int = 1,
                            centro_custo_id: int | None = None) -> dict:
    """Compra no cartão de crédito: à vista entra inteira na fatura da data;
    parcelada, uma parcela em cada fatura. A fatura é atualizada na hora."""
    cartao = obter_conta(cartao_id)
    if cartao is None or cartao["tipo"] != "PASSIVO":
        raise RegraNegocioError("Escolha um cartão de crédito.")
    categoria = obter_conta(categoria_id) if categoria_id else None
    if categoria is None or categoria["tipo"] != "DESPESA":
        raise RegraNegocioError("Escolha a categoria do gasto.")
    if valor <= 0:
        raise RegraNegocioError("Informe o valor da compra.")
    if not 1 <= parcelas <= 48:
        raise RegraNegocioError("O número de parcelas deve estar entre 1 e 48.")
    descricao = descricao.strip() or categoria["nome"]

    if parcelas > 1:
        criar_compra_parcelada(descricao, cartao_id, categoria_id, valor, parcelas,
                               data_iso[:7], data_iso, centro_custo_id)
    else:
        # Origem própria: a compra é corrigida/removida na tela do cartão.
        salvar_lancamento(None, data_iso, descricao,
                          [Partida(categoria_id, "D", valor), Partida(cartao_id, "C", valor)],
                          centro_custo_id=centro_custo_id, origem=ORIGEM_COMPRA_CARTAO)
    fechar_faturas()
    return fatura_da_data(cartao_id, data_iso) or {}


ORIGEM_COMPRA_CARTAO = "CARTAO"
ORIGENS_COMPRA_EDITAVEL = ("MANUAL", ORIGEM_COMPRA_CARTAO)


def _fatura_paga_na_data(cartao_id: int, data_iso: str) -> bool:
    info = fatura_da_data(cartao_id, data_iso)
    return bool(info and info["ja_paga"])


MOTIVO_TRAVA = {
    "BAIXA": "Conta paga com o cartão em Contas a Pagar: corrija por lá"
             " (Desfazer pagamento).",
    "ENCARGO": "Juros do rotativo, calculados automaticamente.",
}


def listar_compras_cartao(cartao_id: int, competencia: str | None = None) -> list[dict]:
    """Tudo o que foi cobrado no cartão, com a fatura de cada item e se dá para corrigir.

    Aparecem também as contas pagas com o cartão em Contas a Pagar e os juros do
    rotativo — eles compõem a fatura, mas são corrigidos onde nasceram.
    """
    compras = []
    for lanc in db.query(
            "SELECT l.*, pc.valor AS valor_cartao, cp.parcelas AS total_parcelas,"
            " (SELECT GROUP_CONCAT(c.nome, ' + ') FROM partida q JOIN conta c ON c.id = q.conta_id"
            "   WHERE q.lancamento_id = l.id AND q.tipo = 'D') AS categoria,"
            " (SELECT q.conta_id FROM partida q JOIN conta c ON c.id = q.conta_id"
            "   WHERE q.lancamento_id = l.id AND q.tipo = 'D' AND c.tipo = 'DESPESA'"
            "   LIMIT 1) AS categoria_id,"
            " (SELECT COUNT(*) FROM partida q WHERE q.lancamento_id = l.id) AS n_partidas"
            " FROM lancamento l"
            " JOIN partida pc ON pc.lancamento_id = l.id AND pc.conta_id = ? AND pc.tipo = 'C'"
            " LEFT JOIN compra_parcelada cp ON cp.id = l.compra_id"
            " ORDER BY l.data DESC, l.id DESC", (cartao_id,)):
        info = fatura_da_data(cartao_id, lanc["data"])
        comp = info["competencia"] if info else lanc["data"][:7]
        if competencia and comp != competencia:
            continue
        paga = bool(info and info["ja_paga"])
        motivo = ""
        if paga:
            motivo = "Está numa fatura já paga: não pode mais ser alterada."
        elif lanc["origem"] in MOTIVO_TRAVA:
            motivo = MOTIVO_TRAVA[lanc["origem"]]
        elif lanc["origem"] not in ("MANUAL", "CARTAO", "PARCELA"):
            motivo = "Lançado em outra tela: corrija por lá."
        elif not lanc["compra_id"] and (lanc["n_partidas"] != 2 or not lanc["categoria_id"]):
            motivo = "Registro com várias contas: corrija em Entradas e Saídas."
        parcela = ""
        if lanc["compra_id"]:
            numero = lanc["historico"].rsplit("(", 1)[-1].split("/")[0] \
                if lanc["historico"].endswith(")") else "?"
            parcela = f"{numero}/{lanc['total_parcelas']}"
        compras.append({
            "id": lanc["id"],
            "data": lanc["data"],
            "descricao": lanc["historico"],
            "categoria_id": lanc["categoria_id"],
            "categoria": lanc["categoria"] or "—",
            "valor": round(float(lanc["valor_cartao"]), 2),
            "compra_id": lanc["compra_id"],
            "parcela": parcela,
            "competencia": comp,
            "fatura_vence": info["vencimento"] if info else None,
            "origem": lanc["origem"],
            "paga": paga,
            "editavel": not motivo,
            "motivo": motivo,
        })
    return compras


def _compra_do_cartao(lancamento_id: int) -> dict:
    """Confere que o registro é uma compra simples de cartão e devolve as partes."""
    lanc = db.query_one("SELECT * FROM lancamento WHERE id = ?", (lancamento_id,))
    if lanc is None:
        raise RegraNegocioError("Compra não encontrada.")
    partidas = db.query(
        "SELECT p.*, c.tipo AS tipo_conta FROM partida p JOIN conta c ON c.id = p.conta_id"
        " WHERE p.lancamento_id = ?", (lancamento_id,))
    credito = [p for p in partidas if p["tipo"] == "C" and p["tipo_conta"] == "PASSIVO"]
    debito = [p for p in partidas if p["tipo"] == "D" and p["tipo_conta"] == "DESPESA"]
    if len(partidas) != 2 or len(credito) != 1 or len(debito) != 1:
        raise RegraNegocioError("Este registro não é uma compra simples no cartão.")
    return {"lancamento": lanc, "cartao_id": credito[0]["conta_id"],
            "categoria_id": debito[0]["conta_id"]}


def editar_compra_cartao(lancamento_id: int, categoria_id: int, valor: float, data_iso: str,
                         descricao: str) -> dict:
    """Corrige uma compra à vista. A fatura (antiga e nova, se a data mudar) se ajusta."""
    compra = _compra_do_cartao(lancamento_id)
    lanc = compra["lancamento"]
    if lanc["compra_id"]:
        raise RegraNegocioError("Compra parcelada: corrija pela compra inteira.")
    if lanc["origem"] not in ORIGENS_COMPRA_EDITAVEL:
        raise RegraNegocioError("Este registro não pode ser corrigido por aqui.")
    cartao_id = compra["cartao_id"]
    if _fatura_paga_na_data(cartao_id, lanc["data"]):
        raise RegraNegocioError(
            "Esta compra está numa fatura já paga e não pode mais ser alterada."
            " Se foi lançada errado, registre um ajuste na fatura atual.")
    if _fatura_paga_na_data(cartao_id, data_iso):
        raise RegraNegocioError("A nova data cai numa fatura que já foi paga. Escolha outra data.")
    categoria = obter_conta(categoria_id) if categoria_id else None
    if categoria is None or categoria["tipo"] != "DESPESA":
        raise RegraNegocioError("Escolha a categoria do gasto.")
    if valor <= 0:
        raise RegraNegocioError("Informe o valor da compra.")
    descricao = descricao.strip() or categoria["nome"]

    _validar_data(data_iso)
    _garantir_periodo_aberto(lanc["data"], "alterado")
    _garantir_periodo_aberto(data_iso, "movido para esta data")
    with db.transaction() as conn:
        _registrar_historico(conn, lancamento_id, "ALTERADO", "compra do cartão corrigida")
        conn.execute("UPDATE lancamento SET data = ?, historico = ?, valor = ?,"
                     " alterado_em = ? WHERE id = ?",
                     (data_iso, descricao, round(valor, 2),
                      datetime.now().isoformat(timespec="seconds"), lancamento_id))
        conn.execute("UPDATE partida SET valor = ? WHERE lancamento_id = ?",
                     (round(valor, 2), lancamento_id))
        conn.execute("UPDATE partida SET conta_id = ? WHERE lancamento_id = ? AND tipo = 'D'",
                     (categoria_id, lancamento_id))
    fechar_faturas()
    return fatura_da_data(cartao_id, data_iso) or {}


def editar_compra_parcelada(compra_id: int, descricao: str, categoria_id: int,
                            novo_total: float | None = None) -> int:
    """Corrige descrição, categoria e (se informado) o valor total da compra parcelada.

    Parcelas em faturas já pagas não mudam. O valor segue a regra de
    `ajustar_compra_parcelada`: o que já foi faturado fica, o resto é redividido.
    Devolve quantas parcelas foram atualizadas.
    """
    compra = db.query_one("SELECT * FROM compra_parcelada WHERE id = ?", (compra_id,))
    if compra is None:
        raise RegraNegocioError("Compra parcelada não encontrada.")
    categoria = obter_conta(categoria_id) if categoria_id else None
    if categoria is None or categoria["tipo"] != "DESPESA":
        raise RegraNegocioError("Escolha a categoria do gasto.")
    descricao = descricao.strip() or categoria["nome"]

    abertas = [l for l in db.query("SELECT * FROM lancamento WHERE compra_id = ? ORDER BY data",
                                   (compra_id,))
               if not _fatura_paga_na_data(compra["cartao_id"], l["data"])]
    if not abertas:
        raise RegraNegocioError("Todas as parcelas estão em faturas já pagas.")

    with db.transaction() as conn:
        conn.execute("UPDATE compra_parcelada SET descricao = ?, categoria_id = ? WHERE id = ?",
                     (descricao, categoria_id, compra_id))
        for lanc in abertas:
            numero = lanc["historico"].rsplit("(", 1)[-1] if lanc["historico"].endswith(")") else ""
            _registrar_historico(conn, lanc["id"], "ALTERADO", "compra parcelada corrigida")
            conn.execute("UPDATE lancamento SET historico = ?, alterado_em = ? WHERE id = ?",
                         (f"{descricao} ({numero}" if numero else descricao,
                          datetime.now().isoformat(timespec="seconds"), lanc["id"]))
            conn.execute("UPDATE partida SET conta_id = ? WHERE lancamento_id = ? AND tipo = 'D'",
                         (categoria_id, lanc["id"]))

    if novo_total is not None and abs(novo_total - float(compra["valor_total"])) > CENTAVO:
        ajustar_compra_parcelada(compra_id, novo_total)
    fechar_faturas()
    return len(abertas)


def remover_compra_cartao(lancamento_id: int) -> dict:
    """Remove uma compra lançada errado. Parcelada: remove a compra inteira,
    menos as parcelas que já estão em faturas pagas."""
    lanc = db.query_one("SELECT * FROM lancamento WHERE id = ?", (lancamento_id,))
    if lanc is None:
        raise RegraNegocioError("Compra não encontrada.")

    if lanc["compra_id"]:
        compra = db.query_one("SELECT * FROM compra_parcelada WHERE id = ?", (lanc["compra_id"],))
        parcelas = db.query("SELECT * FROM lancamento WHERE compra_id = ?", (lanc["compra_id"],))
        remover = [p["id"] for p in parcelas
                   if not _fatura_paga_na_data(compra["cartao_id"], p["data"])]
        if not remover:
            raise RegraNegocioError("Todas as parcelas estão em faturas já pagas.")
        for parcela in parcelas:
            if parcela["id"] in remover:
                _garantir_periodo_aberto(parcela["data"], "apagado")
        with db.transaction() as conn:
            for parcela_id in remover:
                _apagar_lancamento(conn, parcela_id, "compra parcelada removida")
            if len(remover) == len(parcelas):
                conn.execute("DELETE FROM compra_parcelada WHERE id = ?", (compra["id"],))
        fechar_faturas()
        return {"removidas": len(remover), "mantidas": len(parcelas) - len(remover)}

    compra = _compra_do_cartao(lancamento_id)
    if lanc["origem"] not in ORIGENS_COMPRA_EDITAVEL:
        raise RegraNegocioError("Este registro não pode ser removido por aqui.")
    if _fatura_paga_na_data(compra["cartao_id"], lanc["data"]):
        raise RegraNegocioError(
            "Esta compra está numa fatura já paga e não pode mais ser removida.")
    _garantir_periodo_aberto(lanc["data"], "apagado")
    with db.transaction() as conn:
        _apagar_lancamento(conn, lancamento_id, "compra do cartão removida")
    fechar_faturas()
    return {"removidas": 1, "mantidas": 0}


def descontar_faturas_da_garantia(hoje: str | None = None) -> list[dict]:
    """Cartão com saldo em garantia: fatura não paga é descontada da garantia.

    Vale no dia seguinte ao vencimento — o dia do vencimento ainda é seu para
    pagar pela conta de sempre. O desconto leva a data do vencimento. Se a
    garantia não cobrir tudo, desconta o que houver e o resto fica em aberto.
    """
    hoje = hoje or hoje_iso()
    fechar_faturas(hoje)
    descontos = []
    for cartao in cartoes_com_fatura():
        garantia_id = cartao["conta_garantia_id"]
        if not garantia_id:
            continue
        for f in db.query(
                "SELECT f.competencia, t.id AS titulo_id, t.valor, t.vencimento FROM fatura f"
                " JOIN titulo t ON t.id = f.titulo_id WHERE f.conta_id = ?"
                " AND t.status = 'ABERTO' AND t.vencimento < ? ORDER BY t.vencimento",
                (cartao["id"], hoje)):
            disponivel = round(saldo_conta(garantia_id), 2)
            if disponivel <= CENTAVO:
                continue
            valor = float(f["valor"])
            pago = round(min(valor, disponivel), 2)
            baixar_titulo(f["titulo_id"], f["vencimento"], pago, garantia_id,
                          saldo_em_aberto=pago < valor - CENTAVO)
            descontos.append({"cartao": cartao["nome"], "competencia": f["competencia"],
                              "valor": pago, "faltou": round(valor - pago, 2),
                              "garantia": obter_conta(garantia_id)["nome"]})
    if descontos:
        fechar_faturas(hoje)
    return descontos


def _primeiro_ciclo_pendente(cartao: db.sqlite3.Row) -> date | None:
    """Mês a partir do qual ainda há faturas a fechar."""
    ultima = db.query_one("SELECT MAX(competencia) AS m FROM fatura WHERE conta_id = ?",
                          (cartao["id"],))
    if ultima and ultima["m"]:
        return date.fromisoformat(f"{_mes_seguinte(ultima['m'])}-01")
    primeiro = db.query_one(
        "SELECT MIN(l.data) AS d FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE p.conta_id = ?", (cartao["id"],))
    if primeiro is None or not primeiro["d"]:
        return None
    return date.fromisoformat(primeiro["d"][:8] + "01")


def _data_no_mes(referencia: date, dia: int) -> date:
    return date(referencia.year, referencia.month,
                min(dia, _ultimo_dia(referencia.year, referencia.month)))



def resumo_fatura_aberta(conta_id: int, hoje: str | None = None) -> dict:
    """Quanto já está lançado no ciclo que ainda não fechou."""
    hoje = hoje or hoje_iso()
    cartao = obter_conta(conta_id)
    ultima = db.query_one(
        "SELECT * FROM fatura WHERE conta_id=? AND fechada=1"
        " ORDER BY competencia DESC LIMIT 1", (conta_id,))
    inicio = (date.fromisoformat(ultima["fechamento"]) + timedelta(days=1)
              if ultima else date(1900, 1, 1))
    movimento = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN p.tipo='C' THEN p.valor END),0) AS compras"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE p.conta_id = ? AND l.data BETWEEN ? AND ?",
        (conta_id, inicio.isoformat(), hoje))
    proximo_fechamento = None
    if cartao and cartao["dia_fechamento"]:
        referencia = date.fromisoformat(hoje)
        proximo = _data_no_mes(referencia, int(cartao["dia_fechamento"]))
        if proximo < referencia:
            proximo = _data_no_mes(somar_meses(referencia, 1), int(cartao["dia_fechamento"]))
        proximo_fechamento = proximo.isoformat()
    return {
        "compras": round(float(movimento["compras"]), 2),
        "desde": inicio.isoformat() if ultima else None,
        "proximo_fechamento": proximo_fechamento,
        "saldo_total": saldo_conta(conta_id, ate=hoje),
    }


# --------------------------------------------------------------------------- #
# Empréstimos e financiamentos
# --------------------------------------------------------------------------- #
def tabela_price(valor: float, juros_mes_pct: float, parcelas: int) -> list[dict]:
    """Plano de amortização: parcela fixa, juros sobre o saldo devedor."""
    if parcelas <= 0:
        raise RegraNegocioError("Informe o número de parcelas.")
    taxa = juros_mes_pct / 100
    if taxa > 0:
        fator = (1 + taxa) ** parcelas
        parcela = valor * taxa * fator / (fator - 1)
    else:
        parcela = valor / parcelas

    plano, saldo = [], valor
    for numero in range(1, parcelas + 1):
        juros = round(saldo * taxa, 2)
        if numero == parcelas:
            amortizacao = round(saldo, 2)
            total = round(amortizacao + juros, 2)
        else:
            total = round(parcela, 2)
            amortizacao = round(total - juros, 2)
        saldo = round(saldo - amortizacao, 2)
        plano.append({"numero": numero, "juros": juros, "amortizacao": amortizacao,
                      "total": total, "saldo_depois": max(saldo, 0.0)})
    return plano


def criar_emprestimo(
    descricao: str,
    credor: str,
    valor: float,
    juros_mes_pct: float,
    parcelas: int,
    primeira_parcela: str,
    dia_vencimento: int,
    conta_recebimento_id: int | None = None,
    data_contratacao: str | None = None,
    centro_custo_id: int | None = None,
    observacao: str = "",
) -> int:
    """Cadastra o empréstimo, cria a conta da dívida e gera todas as parcelas."""
    descricao = descricao.strip()
    if not descricao:
        raise RegraNegocioError("Descreva o empréstimo (ex.: Empréstimo do carro).")
    if valor <= 0:
        raise RegraNegocioError("O valor contratado deve ser maior que zero.")
    if not 1 <= dia_vencimento <= 31:
        raise RegraNegocioError("O dia de vencimento deve estar entre 1 e 31.")

    prefixo = "2.1" if parcelas <= 12 else "2.2"
    codigo = _proximo_codigo_livre(prefixo)
    pai = db.query_one("SELECT id FROM conta WHERE codigo = ?", (prefixo,))
    conta_id = db.execute(
        "INSERT INTO conta (codigo, nome, tipo, natureza, pai_id, aceita_lancamento, ativo,"
        " observacao, eh_carteira, instituicao) VALUES (?,?,'PASSIVO','C',?,1,1,?,1,?)",
        (codigo, descricao, pai["id"] if pai else None, "Empréstimo / financiamento",
         credor.strip()))

    plano = tabela_price(valor, juros_mes_pct, parcelas)
    total_parcela = plano[0]["total"]
    emprestimo_id = db.execute(
        "INSERT INTO emprestimo (descricao, credor, valor_contratado, juros_mes_pct, parcelas,"
        " valor_parcela, primeira_parcela, dia_vencimento, conta_id, centro_custo_id,"
        " observacao, criado_em) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (descricao, credor.strip(), valor, juros_mes_pct, parcelas, total_parcela,
         primeira_parcela, dia_vencimento, conta_id, centro_custo_id, observacao,
         datetime.now().isoformat(timespec="seconds")))

    # Dinheiro recebido: entra na carteira e cria a dívida.
    if conta_recebimento_id:
        salvar_lancamento(
            None, data_contratacao or hoje_iso(),
            f"Empréstimo recebido — {descricao}",
            [Partida(conta_recebimento_id, "D", valor), Partida(conta_id, "C", valor)])

    base = date.fromisoformat(f"{primeira_parcela}-01")
    for item in plano:
        vencimento = _data_no_mes(somar_meses(base, item["numero"] - 1), dia_vencimento)
        competencia = vencimento.strftime("%Y-%m")
        titulo_id = db.execute(
            "INSERT INTO titulo (tipo, descricao, pessoa, valor, vencimento, competencia,"
            " conta_id, centro_custo_id, observacao, multa_pct, juros_mes_pct, juros_embutido)"
            " VALUES ('PAGAR',?,?,?,?,?,?,?,?,?,?,?)",
            (f"{descricao} — parcela {item['numero']}/{parcelas}", credor.strip(),
             item["total"], vencimento.isoformat(), competencia, conta_id, centro_custo_id,
             "Parcela de empréstimo",
             float(db.get_config("multa_padrao", "0") or 0),
             float(db.get_config("juros_padrao", "0") or 0),
             item["juros"]))
        db.execute(
            "INSERT INTO emprestimo_parcela (emprestimo_id, numero, competencia, vencimento,"
            " juros, amortizacao, total, saldo_depois, titulo_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (emprestimo_id, item["numero"], competencia, vencimento.isoformat(),
             item["juros"], item["amortizacao"], item["total"], item["saldo_depois"], titulo_id))
    return emprestimo_id


def listar_dividas(incluir_quitadas: bool = False) -> list[dict]:
    """Todas as dívidas ativas — com ou sem parcelas cadastradas.

    Junta os empréstimos criados com plano de parcelas e as dívidas registradas
    apenas pelo saldo devedor (cartão, financiamento, empréstimo já em curso).
    """
    emprestimos = {e["conta_id"]: e for e in db.query("SELECT * FROM emprestimo")}
    saida = []
    # Dívida quitada tem a conta desativada: ela só volta com incluir_quitadas.
    filtro_ativo = "" if incluir_quitadas else " AND ativo=1"
    for conta in db.query("SELECT * FROM conta WHERE tipo='PASSIVO' AND aceita_lancamento=1"
                          f"{filtro_ativo} ORDER BY codigo"):
        # A provisão de multa e juros é conta interna do sistema, não uma dívida
        # que o usuário contraiu — ela não entra na lista.
        if conta["codigo"] == CONTA_PROVISAO:
            continue
        saldo = saldo_conta(conta["id"])
        if abs(saldo) < CENTAVO and not incluir_quitadas:
            continue

        emprestimo = emprestimos.get(conta["id"])
        parcelas = pagas = 0
        valor_parcela = juros = 0.0
        proxima = None
        if emprestimo:
            linhas = db.query(
                "SELECT p.*, t.status, t.vencimento FROM emprestimo_parcela p"
                " LEFT JOIN titulo t ON t.id = p.titulo_id WHERE p.emprestimo_id = ?"
                " ORDER BY p.numero", (emprestimo["id"],))
            parcelas = len(linhas)
            pagas = sum(1 for linha in linhas if linha["status"] == "QUITADO")
            valor_parcela = float(emprestimo["valor_parcela"])
            juros = float(emprestimo["juros_mes_pct"])
            aberta = next((linha for linha in linhas if linha["status"] == "ABERTO"), None)
            proxima = aberta["vencimento"] if aberta else None
        else:
            # Sem plano de parcelas: procura títulos em aberto ligados à conta.
            aberto = db.query_one(
                "SELECT vencimento, valor FROM titulo WHERE conta_id=? AND status='ABERTO'"
                " ORDER BY vencimento LIMIT 1", (conta["id"],))
            if aberto:
                proxima = aberto["vencimento"]
                valor_parcela = float(aberto["valor"])

        # Só conta como pago o que saiu de uma conta de dinheiro. Correção do
        # valor da dívida e baixa sem pagamento também debitam a conta, mas não
        # são pagamento — antes entravam aqui e inflavam o "já pago".
        pago_total = db.query_one(
            "SELECT COALESCE(SUM(p.valor),0) t FROM partida p"
            " JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE p.conta_id = ? AND p.tipo = 'D'"
            " AND EXISTS (SELECT 1 FROM partida c JOIN conta a ON a.id = c.conta_id"
            "             WHERE c.lancamento_id = l.id AND c.tipo = 'C'"
            "               AND a.tipo = 'ATIVO' AND a.eh_carteira = 1)",
            (conta["id"],))["t"]
        tomado = db.query_one(
            "SELECT COALESCE(SUM(p.valor),0) t FROM partida p WHERE p.conta_id=? AND p.tipo='C'",
            (conta["id"],))["t"]

        saida.append({
            "conta_id": conta["id"],
            "codigo": conta["codigo"],
            "nome": conta["nome"],
            "credor": conta["instituicao"] or (emprestimo["credor"] if emprestimo else ""),
            "saldo": saldo,
            "tomado": round(float(tomado), 2),
            "pago": round(float(pago_total), 2),
            "emprestimo_id": emprestimo["id"] if emprestimo else None,
            "parcelas": parcelas,
            "pagas": pagas,
            "valor_parcela": valor_parcela,
            "juros_mes_pct": juros,
            "proxima": proxima,
            "eh_cartao": bool(conta["dia_fechamento"]),
        })
    return saida


def resumo_dividas() -> dict:
    itens = listar_dividas()
    return {
        "total": round(sum(i["saldo"] for i in itens), 2),
        "quantidade": len(itens),
        "parcela_mensal": round(sum(i["valor_parcela"] for i in itens
                                    if i["parcelas"] and i["pagas"] < i["parcelas"]), 2),
    }


def criar_divida(nome: str, credor: str, saldo_devedor: float, data_iso: str | None = None,
                 observacao: str = "") -> int:
    """Registra uma dívida que já existe, pelo saldo devedor atual.

    Não cria dinheiro em conta nenhuma: a contrapartida é o patrimônio, do mesmo
    jeito que o saldo inicial de uma conta.
    """
    nome = nome.strip()
    if not nome:
        raise RegraNegocioError("Dê um nome para a dívida (ex.: Financiamento do carro).")
    if saldo_devedor <= 0:
        raise RegraNegocioError("Informe quanto você ainda deve.")

    codigo = _proximo_codigo_livre("2.1")
    pai = db.query_one("SELECT id FROM conta WHERE codigo = '2.1'")
    conta_id = db.execute(
        "INSERT INTO conta (codigo, nome, tipo, natureza, pai_id, aceita_lancamento, ativo,"
        " observacao, eh_carteira, instituicao) VALUES (?,?,'PASSIVO','C',?,1,1,?,0,?)",
        (codigo, nome, pai["id"] if pai else None,
         observacao or "Dívida registrada pelo saldo devedor", credor.strip()))
    salvar_lancamento(
        None, data_iso or hoje_iso(), f"Saldo devedor — {nome}",
        [Partida(conta_patrimonio_inicial(), "D", saldo_devedor),
         Partida(conta_id, "C", saldo_devedor)], documento="SALDO-INICIAL")
    return conta_id


def pagar_divida(conta_divida_id: int, valor: float, conta_dinheiro_id: int,
                 data_iso: str | None = None, juros: float = 0.0,
                 descricao: str = "") -> int:
    """Abate a dívida. A parte de juros, se houver, vira despesa financeira."""
    divida = obter_conta(conta_divida_id)
    if divida is None or divida["tipo"] != "PASSIVO":
        raise RegraNegocioError("Escolha uma dívida válida.")
    if valor <= 0:
        raise RegraNegocioError("O valor pago deve ser maior que zero.")
    if juros < 0 or juros > valor:
        raise RegraNegocioError("Os juros não podem ser maiores que o valor pago.")

    # Pagar mais do que se deve deixaria a dívida negativa — o que sobra não é
    # dívida, é crédito com o credor, e isso se resolve fora daqui.
    saldo = saldo_conta(conta_divida_id, ate=data_iso or hoje_iso())
    if round(valor - juros, 2) > round(saldo, 2) + CENTAVO:
        raise RegraNegocioError(
            f"Você deve {moeda(saldo)} nesta dívida e está pagando"
            f" {moeda(round(valor - juros, 2))} de abatimento."
            " Ajuste o valor ou use 'Quitar dívida' para encerrar de uma vez.")

    amortizacao = round(valor - juros, 2)
    partidas = []
    if amortizacao > CENTAVO:
        partidas.append(Partida(conta_divida_id, "D", amortizacao))
    if juros > CENTAVO:
        partidas.append(Partida(_conta_por_codigo(CONTA_ENCARGOS), "D", round(juros, 2)))
    partidas.append(Partida(conta_dinheiro_id, "C", round(valor, 2)))
    texto = descricao.strip() or f"Pagamento — {divida['nome']}"
    return salvar_lancamento(None, data_iso or hoje_iso(), texto, partidas)


def extrato_da_divida(conta_divida_id: int) -> list[dict]:
    """Tudo o que mexeu nesta dívida, com o saldo depois de cada movimento.

    Separa o que é pagamento (saiu dinheiro de uma conta sua) do que é só
    correção de valor — os dois diminuem a dívida, mas significam coisas
    diferentes.
    """
    linhas = db.query(
        "SELECT p.id, p.tipo, p.valor, l.id AS lancamento_id, l.data, l.historico,"
        " l.documento,"
        " (SELECT c2.nome FROM partida p2 JOIN conta c2 ON c2.id = p2.conta_id"
        "   WHERE p2.lancamento_id = l.id AND p2.tipo = 'C' AND c2.tipo = 'ATIVO'"
        "     AND c2.eh_carteira = 1 LIMIT 1) AS conta_dinheiro"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE p.conta_id = ? ORDER BY l.data, l.id, p.id", (conta_divida_id,))

    saida, saldo = [], 0.0
    for linha in linhas:
        valor = round(float(linha["valor"]), 2)
        if linha["tipo"] == "C":                      # dívida aumentou
            saldo = round(saldo + valor, 2)
            tipo = ("Dívida registrada" if linha["documento"] == "SALDO-INICIAL"
                    else "Aumentou o valor")
        else:                                         # dívida diminuiu
            saldo = round(saldo - valor, 2)
            tipo = "Pagamento" if linha["conta_dinheiro"] else "Correção do valor"
        saida.append({
            "lancamento_id": linha["lancamento_id"],
            "data": linha["data"],
            "historico": linha["historico"],
            "tipo": tipo,
            "valor": valor,
            "aumentou": linha["tipo"] == "C",
            "conta_dinheiro": linha["conta_dinheiro"] or "",
            "saldo_depois": saldo,
        })
    saida.reverse()          # mais recente primeiro
    return saida


def alterar_valor_divida(conta_divida_id: int, saldo_real: float,
                         data_iso: str | None = None) -> int | None:
    """Corrige quanto você deve — isto não é pagamento.

    Serve quando o credor informa outro saldo (juros, correção, renegociação).
    Zerar a dívida por aqui não é aceito: dívida que acabou se encerra em
    :func:`quitar_divida`, que registra como ela terminou.
    """
    divida = obter_conta(conta_divida_id)
    if divida is None or divida["tipo"] != "PASSIVO":
        raise RegraNegocioError("Escolha uma dívida válida.")
    if saldo_real < 0:
        raise RegraNegocioError("O valor da dívida não pode ser negativo.")
    if saldo_real < CENTAVO:
        raise RegraNegocioError(
            "Para encerrar a dívida use 'Quitar dívida' — assim ela entra no histórico"
            " como paga. Alterar o valor serve só para corrigir quanto você deve.")
    return ajustar_saldo(conta_divida_id, saldo_real, data_iso,
                         motivo=f"Correção do valor da dívida — {divida['nome']}")


# Mantido para não quebrar chamadas antigas; o nome novo diz melhor o que faz.
ajustar_saldo_divida = alterar_valor_divida


DOCUMENTO_QUITACAO = "QUITACAO"

FORMAS_QUITACAO = {
    "PAGAMENTO": "Paguei o que faltava",
    "PERDAO": "Perdoada / baixada sem pagar",
}


def quitar_divida(conta_divida_id: int, forma: str = "PAGAMENTO",
                  conta_dinheiro_id: int | None = None, data_iso: str | None = None,
                  juros: float = 0.0, observacao: str = "",
                  valor_pago: float | None = None,
                  aceitar_desconto: bool = False) -> dict:
    """Encerra a dívida: zera o saldo e guarda a linha no histórico.

    Pagar menos do que se deve **não quita nada** — isso é pagamento parcial, e
    o caminho é :func:`pagar_divida`. Só com ``aceitar_desconto`` a dívida é
    encerrada por um valor menor, porque aí houve acordo: o credor abriu mão do
    resto. Com ``forma`` PERDAO nada sai do bolso.
    """
    if forma not in FORMAS_QUITACAO:
        raise RegraNegocioError("Escolha como a dívida foi encerrada.")
    divida = obter_conta(conta_divida_id)
    if divida is None or divida["tipo"] != "PASSIVO":
        raise RegraNegocioError("Escolha uma dívida válida.")

    data_iso = data_iso or hoje_iso()
    saldo = saldo_conta(conta_divida_id, ate=data_iso)
    if saldo < CENTAVO:
        raise RegraNegocioError("Esta dívida já está zerada.")

    desconto = 0.0
    if forma == "PAGAMENTO":
        if conta_dinheiro_id is None:
            raise RegraNegocioError("Escolha de qual conta saiu o dinheiro.")
        pago = round(saldo if valor_pago is None else valor_pago, 2)
        if pago <= 0:
            raise RegraNegocioError("Informe quanto foi pago na quitação.")
        if pago > saldo + CENTAVO:
            raise RegraNegocioError(
                f"Você deve {moeda(saldo)} nesta dívida e está pagando {moeda(pago)}."
                " Ajuste o valor.")
        desconto = round(saldo - pago, 2)
        if desconto > CENTAVO and not aceitar_desconto:
            raise RegraNegocioError(
                f"Pagar {moeda(pago)} não quita esta dívida: ainda ficariam"
                f" {moeda(desconto)} a pagar." + '\\n\\n' +
                "Use 'Pagar uma parte' para registrar o que você pagou, ou"
                " confirme que o resto foi perdoado em um acordo.")
        lancamento_id = pagar_divida(conta_divida_id, pago, conta_dinheiro_id, data_iso,
                                     juros=juros,
                                     descricao=f"Quitação — {divida['nome']}")
        # Marca de origem: é por ela que o "reabrir" sabe o que pode apagar.
        db.execute("UPDATE lancamento SET documento = ? WHERE id = ?",
                   (DOCUMENTO_QUITACAO, lancamento_id))
        if desconto > CENTAVO:
            # O que o credor abriu mão não é pagamento: entra como ganho.
            ajuste = ajustar_saldo(conta_divida_id, 0.0, data_iso,
                                   motivo=f"Desconto na quitação — {divida['nome']}")
            if ajuste:
                db.execute("UPDATE lancamento SET documento = ? WHERE id = ?",
                           (DOCUMENTO_QUITACAO, ajuste))
    else:
        conta_dinheiro_id = None
        pago = 0.0
        desconto = round(saldo, 2)
        lancamento_id = ajustar_saldo(conta_divida_id, 0.0, data_iso,
                                      motivo=f"Dívida baixada sem pagamento — {divida['nome']}")
        if lancamento_id:
            db.execute("UPDATE lancamento SET documento = ? WHERE id = ?",
                       (DOCUMENTO_QUITACAO, lancamento_id))

    anotacao = observacao.strip()
    if desconto > CENTAVO:
        aviso = (f"Pagos {moeda(round(saldo - desconto, 2))} de {moeda(saldo)}"
                 f" — desconto de {moeda(desconto)}.")
        anotacao = (anotacao + chr(10) + aviso).strip()
    quitacao_id = db.execute(
        "INSERT INTO divida_quitacao (conta_id, nome, credor, data, valor, forma,"
        " conta_dinheiro_id, lancamento_id, observacao, criado_em, valor_pago, desconto)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (conta_divida_id, divida["nome"], divida["instituicao"] or "", data_iso,
         round(saldo, 2), forma, conta_dinheiro_id, lancamento_id, anotacao,
         datetime.now().isoformat(timespec="seconds"), round(pago, 2), round(desconto, 2)))
    # Zerada e fora da lista de dívidas ativas; o histórico guarda a memória.
    db.execute("UPDATE conta SET ativo = 0 WHERE id = ?", (conta_divida_id,))
    return {"id": quitacao_id, "valor": round(saldo, 2), "pago": round(saldo - desconto, 2),
            "desconto": desconto, "forma": forma, "lancamento_id": lancamento_id}


def listar_dividas_quitadas(texto: str = "") -> list[dict]:
    """Histórico das dívidas já encerradas, da mais recente para a mais antiga."""
    filtros, params = ["1=1"], []
    if texto.strip():
        filtros.append("(sem_acento(q.nome) LIKE sem_acento(?)"
                       " OR sem_acento(q.credor) LIKE sem_acento(?))")
        params += [f"%{texto.strip()}%", f"%{texto.strip()}%"]
    linhas = db.query(
        "SELECT q.*, c.nome AS conta_dinheiro_nome FROM divida_quitacao q"
        " LEFT JOIN conta c ON c.id = q.conta_dinheiro_id"
        f" WHERE {' AND '.join(filtros)} ORDER BY q.data DESC, q.id DESC", tuple(params))
    saida = []
    for linha in linhas:
        item = dict(linha)
        item["forma_texto"] = FORMAS_QUITACAO.get(linha["forma"], linha["forma"])
        pago = linha["valor_pago"]
        item["valor_pago"] = round(float(pago if pago is not None else linha["valor"]), 2)
        item["desconto"] = round(float(linha["desconto"] or 0), 2)
        saida.append(item)
    return saida


def desfazer_quitacao(quitacao_id: int) -> None:
    """Volta atrás: a dívida reabre com o valor que tinha e sai do histórico.

    Só apaga o lançamento que a própria quitação criou — reconhecido pelo
    documento. Sem essa conferência, um id reaproveitado levava embora um
    registro do usuário que nada tinha a ver com a dívida.
    """
    quitacao = db.query_one("SELECT * FROM divida_quitacao WHERE id = ?", (quitacao_id,))
    if quitacao is None:
        raise RegraNegocioError("Quitação não encontrada.")
    # Quitação com desconto cria dois lançamentos (o pagamento e a baixa do que
    # foi perdoado): os dois precisam sair, senão a dívida volta pela metade.
    nossos = [l["id"] for l in db.query(
        "SELECT l.id FROM lancamento l WHERE l.documento = ? AND l.data = ?"
        " AND EXISTS (SELECT 1 FROM partida p WHERE p.lancamento_id = l.id"
        "             AND p.conta_id = ?)",
        (DOCUMENTO_QUITACAO, quitacao["data"], quitacao["conta_id"]))]
    _garantir_periodo_aberto(quitacao["data"], "desfeito")
    with db.transaction() as conn:
        for lancamento_id in nossos:
            _apagar_lancamento(conn, lancamento_id, "quitação desfeita")
        conn.execute("UPDATE conta SET ativo = 1 WHERE id = ?", (quitacao["conta_id"],))
        conn.execute("DELETE FROM divida_quitacao WHERE id = ?", (quitacao_id,))


def limpar_quitacoes_incoerentes() -> int:
    """Tira do histórico as quitações de dívidas que voltaram a existir.

    Acontece quando o lançamento da quitação é desfeito por outro caminho: a
    dívida reaparece com saldo, mas o histórico continuava jurando que ela foi
    encerrada. Nenhum lançamento é tocado aqui.
    """
    removidas = 0
    for quitacao in db.query("SELECT * FROM divida_quitacao"):
        conta = obter_conta(quitacao["conta_id"])
        if conta is None:
            continue
        voltou = conta["ativo"] and saldo_conta(quitacao["conta_id"]) > CENTAVO
        if voltou:
            db.execute("DELETE FROM divida_quitacao WHERE id = ?", (quitacao["id"],))
            removidas += 1
    return removidas


def listar_emprestimos() -> list[dict]:
    saida = []
    for emp in db.query("SELECT * FROM emprestimo ORDER BY criado_em DESC"):
        parcelas = db.query(
            "SELECT p.*, t.status FROM emprestimo_parcela p"
            " LEFT JOIN titulo t ON t.id = p.titulo_id"
            " WHERE p.emprestimo_id = ? ORDER BY p.numero", (emp["id"],))
        pagas = [p for p in parcelas if p["status"] == "QUITADO"]
        proxima = next((p for p in parcelas if p["status"] == "ABERTO"), None)
        saida.append({
            "id": emp["id"],
            "descricao": emp["descricao"],
            "credor": emp["credor"],
            "valor_contratado": float(emp["valor_contratado"]),
            "juros_mes_pct": float(emp["juros_mes_pct"]),
            "parcelas": int(emp["parcelas"]),
            "valor_parcela": float(emp["valor_parcela"]),
            "pagas": len(pagas),
            "saldo_devedor": saldo_conta(emp["conta_id"]),
            "total_a_pagar": round(sum(float(p["total"]) for p in parcelas), 2),
            "juros_totais": round(sum(float(p["juros"]) for p in parcelas), 2),
            "proxima": dict(proxima) if proxima else None,
            "conta_id": emp["conta_id"],
        })
    return saida


def parcelas_do_emprestimo(emprestimo_id: int) -> list[db.sqlite3.Row]:
    return db.query(
        "SELECT p.*, t.status, t.liquidado_em, t.valor_liquidado FROM emprestimo_parcela p"
        " LEFT JOIN titulo t ON t.id = p.titulo_id"
        " WHERE p.emprestimo_id = ? ORDER BY p.numero", (emprestimo_id,))


def excluir_conta_com_lancamentos(conta_id: int) -> None:
    """Remove uma conta de dívida e tudo que foi lançado nela.

    Só permitido quando os lançamentos são exclusivos dessa conta — ou seja,
    quando apagá-los não desfaz movimento de dinheiro em outra conta real.
    """
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Conta não encontrada.")
    if conta["tipo"] != "PASSIVO":
        raise RegraNegocioError("Só dívidas podem ser removidas por aqui.")

    lancamentos = db.query(
        "SELECT DISTINCT l.id FROM lancamento l JOIN partida p ON p.lancamento_id = l.id"
        " WHERE p.conta_id = ?", (conta_id,))
    for lanc in lancamentos:
        toca_carteira = db.query_one(
            "SELECT 1 FROM partida p JOIN conta c ON c.id = p.conta_id"
            " WHERE p.lancamento_id = ? AND c.eh_carteira = 1 AND c.tipo = 'ATIVO'",
            (lanc["id"],))
        if toca_carteira:
            raise RegraNegocioError(
                "Esta dívida tem lançamentos ligados a contas de dinheiro.\n"
                "Apague ou corrija esses lançamentos antes, em Entradas e Saídas.")

    if db.query_one("SELECT 1 FROM titulo WHERE conta_id = ?", (conta_id,)):
        raise RegraNegocioError("Existem contas a pagar ligadas a esta dívida.")

    with db.transaction() as conn:
        for lanc in lancamentos:
            _apagar_lancamento(conn, lanc["id"], "conta excluída com os registros dela")
        conn.execute("DELETE FROM conta WHERE id = ?", (conta_id,))


def excluir_emprestimo(emprestimo_id: int) -> None:
    """Só permite apagar enquanto nenhuma parcela tiver sido paga."""
    pagas = db.query_one(
        "SELECT COUNT(*) AS c FROM emprestimo_parcela p JOIN titulo t ON t.id = p.titulo_id"
        " WHERE p.emprestimo_id = ? AND t.status = 'QUITADO'", (emprestimo_id,))
    if pagas and pagas["c"]:
        raise RegraNegocioError(
            "Este empréstimo já tem parcelas pagas e não pode ser apagado.\n"
            "Desfaça os pagamentos antes, na tela Contas a Pagar.")
    emp = db.query_one("SELECT * FROM emprestimo WHERE id = ?", (emprestimo_id,))
    if emp is None:
        return
    with db.transaction() as conn:
        conn.execute(
            "DELETE FROM titulo WHERE id IN (SELECT titulo_id FROM emprestimo_parcela"
            " WHERE emprestimo_id = ? AND titulo_id IS NOT NULL)", (emprestimo_id,))
        conn.execute("DELETE FROM emprestimo WHERE id = ?", (emprestimo_id,))
    if abs(saldo_conta(emp["conta_id"])) < CENTAVO and not _tem_partidas(emp["conta_id"]):
        db.execute("DELETE FROM conta WHERE id = ?", (emp["conta_id"],))


# --------------------------------------------------------------------------- #
# Investimentos
# --------------------------------------------------------------------------- #
CONTA_RENDIMENTO = "4.2.01"      # Rendimentos de Investimentos


def eh_investimento(conta: db.sqlite3.Row) -> bool:
    return (conta["tipo"] == "ATIVO"
            and (conta["codigo"] == "1.1.05"
                 or "investimento" in (conta["observacao"] or "").lower()))


# Vieram da carga inicial, não de uma escolha de ninguém: sem movimento, não
# fazem parte da lista de aplicações de quem usa o programa.
CONTAS_GENERICAS_DE_INVESTIMENTO = ("1.1.05", "1.2.01")


def listar_investimentos(incluir_inativas: bool = False) -> list[dict]:
    """Cada aplicação com aportes, resgates, rendimento e rentabilidade.

    Por padrão só as ativas, porque são elas que somam no patrimônio. A tela de
    Investimentos pede as inativas à parte: a aplicação encerrada não some do
    mundo, e quem a desativou precisa conseguir achá-la para reativar.
    """
    conta_rendimento = db.query_one("SELECT id FROM conta WHERE codigo = ?",
                                    (CONTA_RENDIMENTO,))
    filtro_ativo = "" if incluir_inativas else " AND ativo=1"
    saida = []
    for conta in db.query("SELECT * FROM conta WHERE tipo='ATIVO' AND aceita_lancamento=1"
                          f"{filtro_ativo} ORDER BY codigo"):
        if not eh_investimento(conta):
            continue

        rendimento = 0.0
        if conta_rendimento:
            row = db.query_one(
                "SELECT COALESCE(SUM(p.valor),0) t FROM partida p"
                " WHERE p.conta_id = ? AND p.tipo='D' AND EXISTS ("
                "   SELECT 1 FROM partida r WHERE r.lancamento_id = p.lancamento_id"
                "   AND r.conta_id = ? AND r.tipo='C')", (conta["id"], conta_rendimento["id"]))
            rendimento = round(float(row["t"]), 2)

        entradas = db.query_one(
            "SELECT COALESCE(SUM(p.valor),0) t FROM partida p WHERE p.conta_id=? AND p.tipo='D'",
            (conta["id"],))["t"]
        saidas = db.query_one(
            "SELECT COALESCE(SUM(p.valor),0) t FROM partida p WHERE p.conta_id=? AND p.tipo='C'",
            (conta["id"],))["t"]
        aportes = round(float(entradas) - rendimento, 2)
        resgates = round(float(saidas), 2)
        saldo = saldo_conta(conta["id"])
        aplicado = round(aportes - resgates, 2)
        ultimo = db.query_one(
            "SELECT MAX(l.data) d FROM partida p JOIN lancamento l ON l.id=p.lancamento_id"
            " WHERE p.conta_id=?", (conta["id"],))
        # As contas genéricas do plano padrão só aparecem se forem usadas de
        # fato. Uma aplicação criada pelo usuário aparece sempre, mesmo zerada:
        # conta que existe e não se vê é conta que não dá para encerrar.
        if (conta["codigo"] in CONTAS_GENERICAS_DE_INVESTIMENTO
                and abs(saldo) < CENTAVO and ultimo["d"] is None):
            continue

        saida.append({
            "id": conta["id"],
            "codigo": conta["codigo"],
            "nome": conta["nome"],
            "instituicao": conta["instituicao"],
            "aportes": aportes,
            "resgates": resgates,
            "aplicado": aplicado,
            "rendimento": rendimento,
            "saldo": saldo,
            "rentabilidade": round(rendimento / aportes * 100, 2) if aportes > CENTAVO else 0.0,
            "ultimo_movimento": ultimo["d"] if ultimo else None,
            "ativa": bool(conta["ativo"]),
        })
    return saida


def resumo_investimentos() -> dict:
    itens = listar_investimentos()
    total = round(sum(i["saldo"] for i in itens), 2)
    rendimento = round(sum(i["rendimento"] for i in itens), 2)
    aportes = round(sum(i["aportes"] for i in itens), 2)
    return {
        "total": total,
        "rendimento": rendimento,
        "aportes": aportes,
        "resgates": round(sum(i["resgates"] for i in itens), 2),
        "rentabilidade": round(rendimento / aportes * 100, 2) if aportes > CENTAVO else 0.0,
        "quantidade": len(itens),
    }


def registrar_rendimento(conta_id: int, valor: float, data_iso: str | None = None,
                         descricao: str = "") -> int:
    """Lança o rendimento do período: aumenta a aplicação e entra como receita."""
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Aplicação não encontrada.")
    if abs(valor) < CENTAVO:
        raise RegraNegocioError("Informe o valor do rendimento.")
    rendimento = db.query_one("SELECT id FROM conta WHERE codigo = ?", (CONTA_RENDIMENTO,))
    if rendimento is None:
        raise RegraNegocioError(f"A conta {CONTA_RENDIMENTO} não existe no plano de contas.")

    texto = descricao.strip() or f"Rendimento — {conta['nome']}"
    if valor > 0:
        partidas = [Partida(conta_id, "D", valor), Partida(rendimento["id"], "C", valor)]
    else:  # prejuízo: devolve parte do rendimento
        partidas = [Partida(rendimento["id"], "D", abs(valor)),
                    Partida(conta_id, "C", abs(valor))]
    return salvar_lancamento(None, data_iso or hoje_iso(), texto, partidas)


def marcar_como_investimento(conta_id: int, sim: bool = True) -> None:
    conta = obter_conta(conta_id)
    if conta is None:
        raise RegraNegocioError("Conta não encontrada.")
    if conta["tipo"] != "ATIVO":
        raise RegraNegocioError("Só contas de dinheiro podem ser marcadas como aplicação.")
    observacao = "Investimento" if sim else ""
    db.execute("UPDATE conta SET observacao=?, eh_carteira=1 WHERE id=?", (observacao, conta_id))


def evolucao_investimentos(meses: int = 12) -> list[dict]:
    """Saldo total aplicado no fim de cada mês."""
    historico = meses_do_historico(meses)
    contas = [i["id"] for i in listar_investimentos()]
    saida = []
    for competencia in historico:
        fim = _fim_do_mes(competencia)
        total = round(sum(saldo_conta(cid, ate=fim) for cid in contas), 2)
        saida.append({"mes": competencia, "nome": mes_nome(competencia), "saldo": total})
    return saida


# --------------------------------------------------------------------------- #
# Centros de custo
# --------------------------------------------------------------------------- #
def listar_centros(apenas_ativos: bool = False) -> list[db.sqlite3.Row]:
    where = "WHERE ativo = 1" if apenas_ativos else ""
    return db.query(f"SELECT * FROM centro_custo {where} ORDER BY nome")


def salvar_centro(centro_id: int | None, nome: str, ativo: bool = True) -> int:
    nome = nome.strip()
    if not nome:
        raise RegraNegocioError("Informe o nome do centro de custo.")
    if db.query_one("SELECT 1 FROM centro_custo WHERE nome = ? AND id IS NOT ?", (nome, centro_id)):
        raise RegraNegocioError(f"O centro de custo {nome!r} já existe.")
    if centro_id:
        db.execute("UPDATE centro_custo SET nome=?, ativo=? WHERE id=?", (nome, int(ativo), centro_id))
        return centro_id
    return db.execute("INSERT INTO centro_custo (nome, ativo) VALUES (?,?)", (nome, int(ativo)))


def excluir_centro(centro_id: int) -> None:
    if db.query_one("SELECT 1 FROM lancamento WHERE centro_custo_id = ?", (centro_id,)):
        raise RegraNegocioError("Centro de custo em uso por lançamentos. Inative-o.")
    db.execute("DELETE FROM centro_custo WHERE id = ?", (centro_id,))


# --------------------------------------------------------------------------- #
# Lançamentos (partidas dobradas)
# --------------------------------------------------------------------------- #
@dataclass
class Partida:
    conta_id: int
    tipo: str  # 'D' ou 'C'
    valor: float


def validar_partidas(partidas: list[Partida]) -> float:
    if len(partidas) < 2:
        raise RegraNegocioError("Um lançamento exige ao menos um débito e um crédito.")
    debitos = round(sum(p.valor for p in partidas if p.tipo == "D"), 2)
    creditos = round(sum(p.valor for p in partidas if p.tipo == "C"), 2)
    if debitos <= 0 or creditos <= 0:
        raise RegraNegocioError("Informe pelo menos um débito e um crédito.")
    if abs(debitos - creditos) > CENTAVO:
        raise RegraNegocioError(
            f"Partidas desbalanceadas: débitos {moeda(debitos)} × créditos {moeda(creditos)}."
        )
    for p in partidas:
        conta = obter_conta(p.conta_id)
        if conta is None:
            raise RegraNegocioError("Conta inexistente em uma das partidas.")
        if not conta["aceita_lancamento"]:
            raise RegraNegocioError(f"A conta {conta['codigo']} é sintética e não aceita lançamentos.")
        if not conta["ativo"]:
            raise RegraNegocioError(f"A conta {conta['codigo']} está inativa.")
        if p.valor <= 0:
            raise RegraNegocioError("Valores das partidas devem ser positivos.")
    return debitos


def bloqueia_saldo_negativo() -> bool:
    """Trabalhar dentro do saldo é o padrão; dá para desligar em Ajustes."""
    return db.get_config("bloquear_saldo_negativo", "1") == "1"


# Registros que apenas retratam o que já aconteceu — eles não podem ser barrados
# por saldo, senão não dá nem para informar quanto a conta tinha.
DOCUMENTOS_SEM_TRAVA = ("SALDO-INICIAL", "IMPORTADO", "UNIFICACAO", "ACERTO-DIVIDAS")


def saldo_apos_lancamento(conta_id: int, data_iso: str, saida: float,
                          ignorar_lancamento: int | None = None) -> float:
    """Como a conta fica depois de tirar ``saida`` dela, naquela data."""
    saldo = saldo_conta(conta_id, ate=data_iso, ignorar_lancamento=ignorar_lancamento)
    return round(saldo - saida, 2)


def _validar_saldo(partidas: list[Partida], data_iso: str, documento: str,
                   lancamento_id: int | None = None) -> None:
    """Recusa tirar de uma conta de dinheiro mais do que há nela.

    Vale só para carteiras (banco, dinheiro em mãos, poupança): cartão de
    crédito e dívidas continuam podendo crescer, que é a natureza deles.
    """
    if not bloqueia_saldo_negativo() or documento in DOCUMENTOS_SEM_TRAVA:
        return
    saidas: dict[int, float] = {}
    for partida in partidas:
        if partida.tipo != "C":
            continue
        conta = obter_conta(partida.conta_id)
        if conta is None or conta["tipo"] != "ATIVO" or not conta["eh_carteira"]:
            continue
        saidas[partida.conta_id] = round(saidas.get(partida.conta_id, 0.0)
                                         + partida.valor, 2)
    for conta_id, valor in saidas.items():
        depois = saldo_apos_lancamento(conta_id, data_iso, valor,
                                       ignorar_lancamento=lancamento_id)
        if depois < -CENTAVO:
            conta = obter_conta(conta_id)
            disponivel = round(valor + depois, 2)
            raise RegraNegocioError(
                f"{conta['nome']} tem {moeda(disponivel)} em {para_br(data_iso)} e você"
                f" está tirando {moeda(valor)}."
                f" Faltam {moeda(abs(depois))}.\n\nUse outra conta, ajuste o valor ou"
                " registre antes o dinheiro que entrou.")


# --------------------------------------------------------------------------- #
# Fechamento de competência
# --------------------------------------------------------------------------- #
# Um mês fechado é um mês que já virou relatório: o balanço e a DRE daquele
# período precisam continuar reproduzíveis amanhã. Enquanto o mês está fechado,
# nada entra, sai ou muda de valor dentro dele.
def competencia_fechada() -> str:
    """Último mês fechado (``AAAA-MM``), ou ``''`` quando nada está fechado."""
    return db.get_config("fechamento_ate", "")


def competencia_valida(texto: str) -> bool:
    if len(texto) != 7 or texto[4] != "-":
        return False
    try:
        ano, mes = int(texto[:4]), int(texto[5:])
    except ValueError:
        return False
    return 1900 <= ano <= 2999 and 1 <= mes <= 12


def fechar_competencia(competencia: str) -> dict:
    """Trava todos os registros até o fim do mês informado."""
    competencia = (competencia or "").strip()
    if not competencia_valida(competencia):
        raise RegraNegocioError("Informe o mês no formato AAAA-MM.")
    if competencia >= mes_atual():
        raise RegraNegocioError(
            "Este mês ainda não terminou. Só dá para fechar um mês que já passou.")
    atual = competencia_fechada()
    if atual and competencia <= atual:
        raise RegraNegocioError(f"A competência já está fechada até {mes_nome(atual)}.")
    db.set_config("fechamento_ate", competencia)
    return resumo_fechamento()


def reabrir_competencia(competencia: str = "") -> dict:
    """Volta o fecho para o mês informado. Sem mês, destrava tudo."""
    competencia = (competencia or "").strip()
    if competencia and not competencia_valida(competencia):
        raise RegraNegocioError("Informe o mês no formato AAAA-MM.")
    atual = competencia_fechada()
    if not atual:
        raise RegraNegocioError("Não há competência fechada para reabrir.")
    if competencia and competencia >= atual:
        raise RegraNegocioError(
            f"Reabrir serve para andar para trás. Hoje está fechado até {mes_nome(atual)}.")
    db.set_config("fechamento_ate", competencia)
    return resumo_fechamento()


def periodo_fechado(data_iso: str) -> bool:
    fechado = competencia_fechada()
    return bool(fechado) and bool(data_iso) and data_iso[:7] <= fechado


def resumo_fechamento() -> dict:
    """O que está travado hoje e o que o próximo fecho alcançaria."""
    fechado = competencia_fechada()
    primeiro = primeiro_mes_registrado()
    ultimo_fechavel = _mes_anterior(mes_atual())
    proximo = _mes_seguinte(fechado) if fechado else (primeiro or "")
    if not proximo or proximo > ultimo_fechavel:
        proximo = ""
    travados = 0
    if fechado:
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM lancamento WHERE substr(data,1,7) <= ?", (fechado,))
        travados = int(row["n"]) if row else 0
    return {
        "fechado_ate": fechado,
        "nome_fechado": mes_nome(fechado) if fechado else "",
        "proximo": proximo,
        "nome_proximo": mes_nome(proximo) if proximo else "",
        "lancamentos_travados": travados,
        "primeiro_mes": primeiro or "",
        "ultimo_fechavel": ultimo_fechavel,
    }


def _garantir_periodo_aberto(data_iso: str, acao: str) -> None:
    if not periodo_fechado(data_iso):
        return
    raise RegraNegocioError(
        f"{mes_nome(data_iso[:7]).capitalize()} está fechado: este registro não pode mais"
        f" ser {acao}.\n\nSe precisar mesmo mexer, vá em Ajustes, seção 'Fechamento de"
        " competência', e reabra o período."
    )


# --------------------------------------------------------------------------- #
# Datas aceitas em um lançamento
# --------------------------------------------------------------------------- #
# Um erro de digitação no ano (2062 em vez de 2026) entrava sem aviso e
# estragava silenciosamente toda a previsão. Dez anos à frente cobrem qualquer
# financiamento longo e ainda barram o dedo escorregado.
DATA_MINIMA = "1990-01-01"
ANOS_FUTURO_PERMITIDOS = 10


def limite_de_data() -> str:
    return date(date.today().year + ANOS_FUTURO_PERMITIDOS, 12, 31).isoformat()


def _validar_data(data_iso: str) -> None:
    try:
        date.fromisoformat(data_iso)
    except (ValueError, TypeError):
        raise RegraNegocioError("Data inválida. Use o formato dd/mm/aaaa.") from None
    if data_iso < DATA_MINIMA:
        raise RegraNegocioError(
            f"A data {para_br(data_iso)} é anterior a {para_br(DATA_MINIMA)}."
            " Confira o ano que você digitou.")
    limite = limite_de_data()
    if data_iso > limite:
        raise RegraNegocioError(
            f"A data {para_br(data_iso)} está longe demais no futuro — o limite é"
            f" {para_br(limite)}. Confira o ano que você digitou.")


# --------------------------------------------------------------------------- #
# Trilha de alteração
# --------------------------------------------------------------------------- #
# Cada mudança guarda o estado que o lançamento tinha ANTES dela. Somado à
# linha atual do banco, isso reconstrói a história inteira do registro — e
# responde à pergunta que antes não tinha resposta: "esse valor mudou?".
def _resumo_partidas(conn, lancamento_id: int) -> str:
    linhas = conn.execute(
        "SELECT c.codigo, c.nome, p.tipo, p.valor FROM partida p"
        " JOIN conta c ON c.id = p.conta_id WHERE p.lancamento_id = ?"
        " ORDER BY p.tipo DESC, p.id", (lancamento_id,)).fetchall()
    return " | ".join(
        f"{l['tipo']} {l['codigo']} {l['nome']} {moeda(l['valor'])}" for l in linhas)


def _registrar_historico(conn, lancamento_id: int, acao: str, motivo: str = "") -> None:
    """Fotografa o lançamento como ele está agora, antes de mudar ou de sair."""
    lanc = conn.execute("SELECT * FROM lancamento WHERE id = ?", (lancamento_id,)).fetchone()
    if lanc is None:
        return
    conn.execute(
        "INSERT INTO lancamento_historico (lancamento_id, acao, quando, data, historico,"
        " documento, valor, partidas, motivo) VALUES (?,?,?,?,?,?,?,?,?)",
        (lancamento_id, acao, datetime.now().isoformat(timespec="seconds"), lanc["data"],
         lanc["historico"], lanc["documento"], float(lanc["valor"]),
         _resumo_partidas(conn, lancamento_id), motivo))


def _apagar_lancamento(conn, lancamento_id: int, motivo: str = "") -> None:
    """Exclui deixando na trilha o que havia ali."""
    _registrar_historico(conn, lancamento_id, "EXCLUIDO", motivo)
    conn.execute("DELETE FROM lancamento WHERE id = ?", (lancamento_id,))


ACOES_ALTERACAO = {"CRIADO": "Criado", "ALTERADO": "Alterado", "EXCLUIDO": "Apagado"}


def listar_alteracoes(desde: str | None = None, ate: str | None = None,
                      texto: str = "", acao: str = "",
                      lancamento_id: int | None = None) -> list[dict]:
    """A trilha, do mais recente para o mais antigo."""
    filtros, params = ["1=1"], []
    if desde:
        filtros.append("h.quando >= ?")
        params.append(desde)
    if ate:
        filtros.append("h.quando <= ?")
        params.append(ate + "T23:59:59")
    if texto:
        filtros.append("(h.historico LIKE ? OR h.partidas LIKE ? OR h.motivo LIKE ?)")
        params += [f"%{texto}%"] * 3
    if acao:
        filtros.append("h.acao = ?")
        params.append(acao)
    if lancamento_id:
        filtros.append("h.lancamento_id = ?")
        params.append(lancamento_id)
    linhas = db.query(
        "SELECT h.*, (SELECT 1 FROM lancamento l WHERE l.id = h.lancamento_id) AS existe"
        f" FROM lancamento_historico h WHERE {' AND '.join(filtros)}"
        " ORDER BY h.quando DESC, h.id DESC", tuple(params))
    return [{
        "id": l["id"],
        "lancamento_id": l["lancamento_id"],
        "acao": l["acao"],
        "rotulo": ACOES_ALTERACAO.get(l["acao"], l["acao"]),
        "quando": l["quando"],
        "data": l["data"],
        "historico": l["historico"],
        "documento": l["documento"],
        "valor": float(l["valor"]),
        "partidas": l["partidas"],
        "motivo": l["motivo"],
        "ainda_existe": bool(l["existe"]),
    } for l in linhas]


def resumo_alteracoes() -> dict:
    row = db.query_one(
        "SELECT COUNT(*) AS n,"
        " SUM(CASE WHEN acao='ALTERADO' THEN 1 ELSE 0 END) AS alterados,"
        " SUM(CASE WHEN acao='EXCLUIDO' THEN 1 ELSE 0 END) AS excluidos,"
        " MAX(quando) AS ultima FROM lancamento_historico")
    return {
        "total": int(row["n"] or 0),
        "alterados": int(row["alterados"] or 0),
        "excluidos": int(row["excluidos"] or 0),
        "ultima": row["ultima"] or "",
    }


def salvar_lancamento(
    lancamento_id: int | None,
    data_iso: str,
    historico: str,
    partidas: list[Partida],
    documento: str = "",
    centro_custo_id: int | None = None,
    origem: str = "MANUAL",
    atualizar_faturas: bool = True,
) -> int:
    historico = historico.strip()
    if not historico:
        raise RegraNegocioError("Escreva uma descrição para este registro.")
    _validar_data(data_iso)
    total = validar_partidas(partidas)
    _validar_saldo(partidas, data_iso, documento, lancamento_id)
    _garantir_periodo_aberto(data_iso, "registrado nesta data")
    if lancamento_id:
        _garantir_edicao_permitida(lancamento_id, "alterado")
        antigo = db.query_one("SELECT data FROM lancamento WHERE id = ?", (lancamento_id,))
        if antigo is not None:
            # Tirar um registro de dentro de um mês fechado é mexer naquele mês.
            _garantir_periodo_aberto(antigo["data"], "alterado")

    era_edicao = lancamento_id is not None
    with db.transaction() as conn:
        if lancamento_id:
            _registrar_historico(conn, lancamento_id, "ALTERADO", "corrigido na tela")
            conn.execute(
                "UPDATE lancamento SET data=?, historico=?, documento=?, centro_custo_id=?,"
                " valor=?, alterado_em=? WHERE id=?",
                (data_iso, historico, documento, centro_custo_id, total,
                 datetime.now().isoformat(timespec="seconds"), lancamento_id),
            )
            conn.execute("DELETE FROM partida WHERE lancamento_id = ?", (lancamento_id,))
        else:
            # Com a conferência automática ligada, o registro já nasce conferido:
            # o usuário não precisa marcar um a um.
            conferido = 1 if (conferencia_automatica() and data_iso <= hoje_iso()) else 0
            cur = conn.execute(
                "INSERT INTO lancamento (data, historico, documento, centro_custo_id, valor,"
                " criado_em, origem, conferido) VALUES (?,?,?,?,?,?,?,?)",
                (data_iso, historico, documento, centro_custo_id, total,
                 datetime.now().isoformat(timespec="seconds"), origem, conferido),
            )
            lancamento_id = int(cur.lastrowid)
        conn.executemany(
            "INSERT INTO partida (lancamento_id, conta_id, tipo, valor) VALUES (?,?,?,?)",
            [(lancamento_id, p.conta_id, p.tipo, p.valor) for p in partidas],
        )
        if not era_edicao:
            _registrar_historico(conn, lancamento_id, "CRIADO", f"origem {origem.lower()}")
    if atualizar_faturas:
        _atualizar_faturas_se_cartao(p.conta_id for p in partidas)
    return lancamento_id


_faturas_em_sincronia = False


def _atualizar_faturas_se_cartao(conta_ids) -> None:
    """Movimento em cartão com ciclo de fatura: a fatura se atualiza na hora.

    Protegido contra reentrada — o próprio fechamento lança os juros do
    rotativo, e isso não pode disparar outro fechamento no meio.
    """
    if _faturas_em_sincronia:
        return
    ids = tuple(set(conta_ids))
    if not ids:
        return
    marcadores = ",".join("?" * len(ids))
    if db.query_one(f"SELECT 1 FROM conta WHERE id IN ({marcadores}) AND tipo = 'PASSIVO'"
                    " AND dia_fechamento IS NOT NULL LIMIT 1", ids):
        fechar_faturas()


def _garantir_edicao_permitida(lancamento_id: int, acao: str) -> None:
    """Um registro só pode ser mexido na tela em que foi criado."""
    lanc = db.query_one("SELECT origem FROM lancamento WHERE id = ?", (lancamento_id,))
    if lanc is None:
        raise RegraNegocioError("Registro não encontrado.")
    if lanc["origem"] != "MANUAL":
        raise RegraNegocioError(
            f"Este registro nasceu do pagamento de uma conta e não pode ser {acao} aqui.\n\n"
            "Vá até a tela 'Contas a Pagar e Receber', selecione a conta correspondente e"
            " clique em 'Desfazer pagamento'."
        )
    if db.query_one("SELECT id FROM titulo WHERE lancamento_id = ?", (lancamento_id,)):
        raise RegraNegocioError(
            f"Este registro está ligado a uma conta a pagar/receber e não pode ser {acao} aqui."
        )


def excluir_lancamento(lancamento_id: int) -> None:
    _garantir_edicao_permitida(lancamento_id, "apagado")
    lanc = db.query_one("SELECT data FROM lancamento WHERE id = ?", (lancamento_id,))
    if lanc is not None:
        _garantir_periodo_aberto(lanc["data"], "apagado")
    contas = [p["conta_id"] for p in db.query(
        "SELECT conta_id FROM partida WHERE lancamento_id = ?", (lancamento_id,))]
    with db.transaction() as conn:
        _apagar_lancamento(conn, lancamento_id, "apagado na tela")
    _atualizar_faturas_se_cartao(contas)


MESES_PARA_SUGERIR_REAJUSTE = 3


def sugestoes_de_reajuste_de_renda(meses: int = MESES_PARA_SUGERIR_REAJUSTE) -> list[dict]:
    """Rendas fixas que, mês após mês, entram com valor diferente do previsto.

    Um mês diferente é desconto, falta, hora extra — fica só no mês. Mas
    ``meses`` seguidos do mesmo lado do previsto, e parecidos entre si, são o
    salário novo: a projeção inteira (orçamento, sobra, renda de referência)
    está sendo feita sobre um número que não entra mais.
    """
    saida = []
    for rec in db.query("SELECT * FROM recorrencia WHERE tipo = 'RECEBER' AND ativo = 1"):
        previsto = round(float(rec["valor"]), 2)
        if previsto <= 0:
            continue
        pagos = db.query(
            "SELECT competencia, valor_liquidado FROM titulo"
            " WHERE recorrencia_id = ? AND status = 'QUITADO' AND valor_liquidado IS NOT NULL"
            " ORDER BY competencia DESC LIMIT ?", (rec["id"], meses))
        if len(pagos) < meses:
            continue
        valores = [round(float(p["valor_liquidado"]), 2) for p in pagos]
        diferentes = all(abs(v - previsto) / previsto > 0.02 for v in valores)
        mesmo_lado = all(v < previsto for v in valores) or all(v > previsto for v in valores)
        ordenados = sorted(valores)
        mediana = ordenados[len(ordenados) // 2] if len(ordenados) % 2 else round(
            (ordenados[len(ordenados) // 2 - 1] + ordenados[len(ordenados) // 2]) / 2, 2)
        parecidos = (max(valores) - min(valores)) <= 0.10 * mediana
        if not (diferentes and mesmo_lado and parecidos):
            continue
        if db.get_config(f"reajuste_renda_ignorado_{rec['id']}", "") == f"{mediana:.2f}":
            continue
        proximo = db.query_one(
            "SELECT competencia FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
            " ORDER BY competencia LIMIT 1", (rec["id"],))
        saida.append({
            "recorrencia_id": rec["id"],
            "descricao": rec["descricao"],
            "previsto": previsto,
            "sugerido": mediana,
            "meses": [p["competencia"] for p in reversed(pagos)],
            "valores": list(reversed(valores)),
            "a_partir_de": proximo["competencia"] if proximo else _mes_seguinte(mes_atual()),
        })
    return saida


def ignorar_reajuste_de_renda(recorrencia_id: int, sugerido: float) -> None:
    """'Não, o previsto está certo': cala a sugestão até os valores mudarem."""
    db.set_config(f"reajuste_renda_ignorado_{recorrencia_id}", f"{sugerido:.2f}")


def mudar_categoria(lancamento_id: int, categoria_id: int, aprender: bool = False) -> bool:
    """Troca a categoria de um registro, mantendo o resto como está.

    Devolve False quando já estava nessa categoria. Recusa o que não é um
    gasto ou recebimento simples (uma categoria só) e a troca de gasto por
    recebimento: isso mudaria o sentido do dinheiro, não só a classificação.
    Com ``aprender``, a próxima importação parecida já vem nesta categoria.
    """
    lanc = db.query_one("SELECT * FROM lancamento WHERE id = ?", (lancamento_id,))
    if lanc is None:
        raise RegraNegocioError("Registro não encontrado.")
    nova = obter_conta(categoria_id)
    if nova is None or nova["tipo"] not in ("DESPESA", "RECEITA") \
            or not nova["aceita_lancamento"]:
        raise RegraNegocioError("Escolha uma categoria de gasto ou de recebimento.")
    partidas = db.query(
        "SELECT p.conta_id, p.tipo, p.valor, c.tipo AS tipo_conta FROM partida p"
        " JOIN conta c ON c.id = p.conta_id WHERE p.lancamento_id = ? ORDER BY p.id",
        (lancamento_id,))
    de_categoria = [p for p in partidas if p["tipo_conta"] in ("DESPESA", "RECEITA")]
    if len(de_categoria) != 1:
        raise RegraNegocioError("Não é um gasto ou recebimento de uma categoria só:"
                                " corrija este registro abrindo-o.")
    atual = de_categoria[0]
    if atual["tipo_conta"] != nova["tipo"]:
        raise RegraNegocioError(
            "É um gasto e a categoria escolhida é de recebimento (ou o contrário).")
    if atual["conta_id"] == categoria_id:
        return False
    novas = [Partida(categoria_id if p is atual else p["conta_id"], p["tipo"],
                     float(p["valor"])) for p in partidas]
    salvar_lancamento(lancamento_id, lanc["data"], lanc["historico"], novas,
                      documento=lanc["documento"] or "",
                      centro_custo_id=lanc["centro_custo_id"])
    if aprender:
        from app import importacao
        importacao.aprender_categoria(lanc["historico"], categoria_id)
    return True


def descricoes_usadas(categoria_id: int, limite: int = 15) -> list[str]:
    """As descrições já usadas nesta categoria, das mais usadas às menos.

    Serve de sugestão no campo Descrição: é ali que fica onde foi o gasto (a
    loja, o app, a pessoa). Ficam de fora as que são só o nome da categoria —
    elas não dizem nada além do que a categoria já diz.
    """
    conta = obter_conta(categoria_id)
    if conta is None:
        return []
    linhas = db.query(
        "SELECT TRIM(l.historico) AS texto, COUNT(*) AS usos, MAX(l.data) AS ultima"
        " FROM lancamento l JOIN partida p ON p.lancamento_id = l.id"
        " WHERE p.conta_id = ? AND TRIM(l.historico) <> '' AND TRIM(l.historico) <> ?"
        "   AND l.origem = 'MANUAL'"
        " GROUP BY TRIM(l.historico) ORDER BY usos DESC, ultima DESC LIMIT ?",
        (categoria_id, conta["nome"].strip(), limite))
    return [l["texto"] for l in linhas]


def titulo_do_lancamento(lancamento_id: int):
    """A conta a pagar/receber cujo pagamento gerou este registro, se houver."""
    return db.query_one("SELECT * FROM titulo WHERE lancamento_id = ?", (lancamento_id,))


def apagar_registro(lancamento_id: int, tambem_a_conta: bool = False) -> dict:
    """Apaga um registro de Entradas e Saídas, venha de onde vier.

    O registro que nasceu do pagamento de uma conta não fica órfão: apagá-lo é
    desfazer o pagamento — o dinheiro volta e a conta volta para Em aberto. Com
    ``tambem_a_conta``, a conta é apagada junto (registrada por engano).

    Continuam recusados só os casos em que apagar quebraria outra coisa: a
    parcela de uma compra parcelada (o total da compra ficaria errado), os juros
    calculados pela ferramenta e o que está numa fatura de cartão já paga.
    """
    lanc = db.query_one("SELECT * FROM lancamento WHERE id = ?", (lancamento_id,))
    if lanc is None:
        raise RegraNegocioError("Registro não encontrado.")
    _garantir_periodo_aberto(lanc["data"], "apagado")

    titulo = titulo_do_lancamento(lancamento_id)
    if titulo is not None:
        estornar_titulo(titulo["id"])
        if tambem_a_conta:
            excluir_titulo(titulo["id"])
        return {"tipo": "pagamento", "titulo_id": titulo["id"],
                "descricao": titulo["descricao"], "conta_apagada": tambem_a_conta}

    if lanc["origem"] == "ENCARGO":
        raise RegraNegocioError(
            "Estes são juros calculados pela ferramenta: somem sozinhos quando a conta"
            " ou a fatura que os gerou é paga, desfeita ou apagada.")
    if lanc["origem"] == "PARCELA" or lanc["compra_id"]:
        raise RegraNegocioError(
            "Esta é uma parcela de uma compra parcelada. Apagá-la sozinha deixaria o"
            " total da compra errado: apague ou ajuste a compra em 'Carteiras' >"
            " 'Compras parceladas'.")
    partidas = db.query(
        "SELECT p.conta_id, c.tipo FROM partida p JOIN conta c ON c.id = p.conta_id"
        " WHERE p.lancamento_id = ?", (lancamento_id,))
    for partida in partidas:
        if partida["tipo"] == "PASSIVO" and _fatura_paga_na_data(partida["conta_id"],
                                                                 lanc["data"]):
            raise RegraNegocioError(
                "Está numa fatura de cartão já paga: não pode mais ser alterada.")
    contas = [p["conta_id"] for p in partidas]
    with db.transaction() as conn:
        _apagar_lancamento(conn, lancamento_id, "apagado na tela")
    _atualizar_faturas_se_cartao(contas)
    return {"tipo": "registro"}


def listar_lancamentos(
    desde: str | None = None,
    ate: str | None = None,
    texto: str = "",
    conta_id: int | None = None,
    centro_custo_id: int | None = None,
    limite: int | None = None,
) -> list[db.sqlite3.Row]:
    """Lançamentos do período. Sem ``limite``, traz tudo — o histórico é inteiro
    do usuário, e cortar em mil registros escondia os mais antigos."""
    filtros, params = ["1=1"], []
    if desde:
        filtros.append("l.data >= ?")
        params.append(desde)
    if ate:
        filtros.append("l.data <= ?")
        params.append(ate)
    if texto:
        filtros.append("(l.historico LIKE ? OR l.documento LIKE ?)")
        params += [f"%{texto}%", f"%{texto}%"]
    if centro_custo_id:
        filtros.append("l.centro_custo_id = ?")
        params.append(centro_custo_id)
    if conta_id:
        filtros.append("EXISTS (SELECT 1 FROM partida p WHERE p.lancamento_id = l.id AND p.conta_id = ?)")
        params.append(conta_id)
    # Sem limite, a cláusula nem entra: o SQLite devolve o histórico inteiro.
    clausula_limite = ""
    if limite:
        clausula_limite = " LIMIT ?"
        params.append(limite)
    return db.query(
        "SELECT l.*, cc.nome AS centro_custo,"
        " (SELECT COUNT(*) FROM lancamento_anexo a WHERE a.lancamento_id = l.id) AS anexos,"
        " (SELECT GROUP_CONCAT(c.codigo || ' ' || c.nome, ' | ') FROM partida p"
        "   JOIN conta c ON c.id = p.conta_id WHERE p.lancamento_id = l.id AND p.tipo='D') AS debitos,"
        " (SELECT GROUP_CONCAT(c.codigo || ' ' || c.nome, ' | ') FROM partida p"
        "   JOIN conta c ON c.id = p.conta_id WHERE p.lancamento_id = l.id AND p.tipo='C') AS creditos"
        " FROM lancamento l LEFT JOIN centro_custo cc ON cc.id = l.centro_custo_id"
        f" WHERE {' AND '.join(filtros)} ORDER BY l.data DESC, l.id DESC{clausula_limite}",
        tuple(params),
    )


def classificar_lancamento(partidas: list[db.sqlite3.Row]) -> dict:
    """Traduz as partidas contábeis para a linguagem do dia a dia.

    Devolve ``tipo`` (ENTRADA, SAIDA, TRANSFERENCIA ou AJUSTE), a categoria
    envolvida e a conta de dinheiro movimentada.
    """
    tipos = {p["tipo_conta"] for p in partidas}
    debitos = [p for p in partidas if p["tipo"] == "D"]
    creditos = [p for p in partidas if p["tipo"] == "C"]

    def nomes(itens, tipos_desejados=None) -> str:
        alvo = [i for i in itens if tipos_desejados is None or i["tipo_conta"] in tipos_desejados]
        return ", ".join(i["nome"] for i in alvo)

    if "RECEITA" in tipos:
        return {"tipo": "ENTRADA", "rotulo": "Entrada",
                "categoria": nomes(creditos, {"RECEITA"}),
                "conta": nomes(debitos, {"ATIVO", "PASSIVO"})}
    if "DESPESA" in tipos:
        return {"tipo": "SAIDA", "rotulo": "Saída",
                "categoria": nomes(debitos, {"DESPESA"}),
                "conta": nomes(creditos, {"ATIVO", "PASSIVO"})}
    if "PATRIMONIO" in tipos:
        return {"tipo": "AJUSTE", "rotulo": "Saldo inicial",
                "categoria": "Ajuste de saldo",
                "conta": nomes(debitos + creditos, {"ATIVO", "PASSIVO"})}

    # Dívida de um lado e dinheiro do outro não é transferência: é pagamento
    # (a dívida diminui) ou dinheiro tomado emprestado (a dívida cresce).
    divida_debitada = [p for p in debitos if p["tipo_conta"] == "PASSIVO"]
    divida_creditada = [p for p in creditos if p["tipo_conta"] == "PASSIVO"]
    if divida_debitada and any(p["tipo_conta"] == "ATIVO" for p in creditos):
        return {"tipo": "SAIDA", "rotulo": "Pagamento de dívida",
                "categoria": nomes(divida_debitada),
                "conta": nomes(creditos, {"ATIVO"})}
    if divida_creditada and any(p["tipo_conta"] == "ATIVO" for p in debitos):
        return {"tipo": "ENTRADA", "rotulo": "Dívida tomada",
                "categoria": nomes(divida_creditada),
                "conta": nomes(debitos, {"ATIVO"})}

    return {"tipo": "TRANSFERENCIA", "rotulo": "Transferência",
            "categoria": "Entre suas contas",
            "conta": f"{nomes(creditos)} → {nomes(debitos)}"}


def listar_movimentos(
    desde: str | None = None,
    ate: str | None = None,
    texto: str = "",
    conta_id: int | None = None,
    apenas_tipo: str | None = None,
    limite: int | None = None,
    apenas_pendentes: bool = False,
) -> list[dict]:
    """Lançamentos já traduzidos para exibição em linguagem simples."""
    saida: list[dict] = []
    for lanc in listar_lancamentos(desde, ate, texto, conta_id, limite=limite):
        if apenas_pendentes and lanc["conferido"]:
            continue
        partidas = db.query(
            "SELECT p.tipo, p.valor, c.nome, c.codigo, c.tipo AS tipo_conta"
            " FROM partida p JOIN conta c ON c.id = p.conta_id WHERE p.lancamento_id = ?",
            (lanc["id"],),
        )
        info = classificar_lancamento(partidas)
        if apenas_tipo and info["tipo"] != apenas_tipo:
            continue
        saida.append({
            "id": lanc["id"],
            "data": lanc["data"],
            "descricao": lanc["historico"],
            "documento": lanc["documento"],
            "centro_custo": lanc["centro_custo"] or "",
            "valor": float(lanc["valor"]),
            "editavel": lanc["origem"] == "MANUAL",
            "origem": lanc["origem"],
            "conferido": bool(lanc["conferido"]),
            "anexos": int(lanc["anexos"] or 0),
            "alterado_em": lanc["alterado_em"] or "",
            **info,
        })
    return saida


# --------------------------------------------------------------------------- #
# Conferência (conciliação com o extrato do banco)
# --------------------------------------------------------------------------- #
def marcar_conferido(lancamento_id: int, conferido: bool = True) -> None:
    """Marca (ou desmarca) um movimento como já conferido no extrato do banco."""
    if db.query_one("SELECT 1 FROM lancamento WHERE id = ?", (lancamento_id,)) is None:
        raise RegraNegocioError("Movimento não encontrado.")
    db.execute("UPDATE lancamento SET conferido = ? WHERE id = ?",
               (1 if conferido else 0, lancamento_id))


def conferencia_automatica() -> bool:
    """Conferir sozinho é o padrão: só fica desligado se o usuário desmarcar."""
    return db.get_config("conferencia_automatica", "1") == "1"


def conferir_automatico(ate: str | None = None) -> int:
    """Confere sozinho tudo o que já aconteceu, sem o usuário marcar nada.

    Roda ao abrir o programa e ao entrar na tela de Entradas e Saídas. Registros
    com data no futuro ficam de fora — eles são conferidos quando o dia chegar.
    """
    if not conferencia_automatica():
        return 0
    ate = ate or hoje_iso()
    with db.transaction() as conn:
        cursor = conn.execute(
            "UPDATE lancamento SET conferido = 1 WHERE conferido = 0 AND data <= ?", (ate,))
    return cursor.rowcount


def conferir_periodo(desde: str, ate: str, conta_id: int | None = None) -> int:
    """Marca de uma vez tudo o que está no período (e na conta, se informada)."""
    clausulas = ["l.data BETWEEN ? AND ?", "l.conferido = 0"]
    params: list = [desde, ate]
    if conta_id:
        clausulas.append("EXISTS (SELECT 1 FROM partida p WHERE p.lancamento_id = l.id"
                         " AND p.conta_id = ?)")
        params.append(conta_id)
    with db.transaction() as conn:
        cursor = conn.execute(
            f"UPDATE lancamento SET conferido = 1 WHERE id IN ("
            f"  SELECT l.id FROM lancamento l WHERE {' AND '.join(clausulas)})", tuple(params))
    return cursor.rowcount


def resumo_conferencia(desde: str, ate: str, conta_id: int | None = None) -> dict:
    """Quanto do período já foi conferido — e quanto ainda falta."""
    clausulas = ["l.data BETWEEN ? AND ?"]
    params: list = [desde, ate]
    if conta_id:
        clausulas.append("EXISTS (SELECT 1 FROM partida p WHERE p.lancamento_id = l.id"
                         " AND p.conta_id = ?)")
        params.append(conta_id)
    row = db.query_one(
        f"SELECT COUNT(*) AS total,"
        f" COALESCE(SUM(CASE WHEN l.conferido = 1 THEN 1 ELSE 0 END), 0) AS conferidos,"
        f" COALESCE(SUM(CASE WHEN l.conferido = 0 THEN l.valor ELSE 0 END), 0) AS valor_pendente"
        f" FROM lancamento l WHERE {' AND '.join(clausulas)}", tuple(params))
    total = int(row["total"])
    conferidos = int(row["conferidos"])
    return {
        "total": total,
        "conferidos": conferidos,
        "pendentes": total - conferidos,
        "valor_pendente": round(float(row["valor_pendente"]), 2),
        "percentual": round(conferidos / total * 100, 1) if total else 100.0,
    }


def partidas_do_lancamento(lancamento_id: int) -> list[db.sqlite3.Row]:
    return db.query(
        "SELECT p.*, c.codigo, c.nome FROM partida p JOIN conta c ON c.id = p.conta_id"
        " WHERE p.lancamento_id = ? ORDER BY p.tipo DESC, p.id",
        (lancamento_id,),
    )


# --------------------------------------------------------------------------- #
# Títulos a pagar / receber
# --------------------------------------------------------------------------- #
ORIGENS_TITULO = ("AVULSA", "FIXA", "EMPRESTIMO", "FATURA")


def listar_titulos(
    tipo: str | None = None,
    status: str | None = None,
    desde: str | None = None,
    ate: str | None = None,
    texto: str = "",
    conta_id: int | None = None,
    centro_custo_id: int | None = None,
    origem: str | None = None,
    valor_min: float | None = None,
    valor_max: float | None = None,
    apenas_vencidas: bool = False,
    criterio: str = "vencimento",
    trazer_atrasadas: bool = False,
) -> list[db.sqlite3.Row]:
    """Lista os títulos. ``criterio`` escolhe se o período filtra pela data de
    vencimento ou pelo mês a que a conta se refere (competência).

    Com ``trazer_atrasadas``, as contas de antes do período que continuam sem
    pagamento (já vencidas) entram junto: a pendência não some ao virar o mês.
    """
    filtros, params = ["1=1"], []
    if tipo:
        filtros.append("t.tipo = ?")
        params.append(tipo)
    if status:
        filtros.append("t.status = ?")
        params.append(status)

    por_competencia = criterio == "competencia"
    periodo, params_periodo = [], []
    if desde:
        periodo.append("IFNULL(NULLIF(t.competencia,''), substr(t.vencimento,1,7)) >= ?"
                       if por_competencia else "t.vencimento >= ?")
        params_periodo.append(desde[:7] if por_competencia else desde)
    if ate:
        periodo.append("IFNULL(NULLIF(t.competencia,''), substr(t.vencimento,1,7)) <= ?"
                       if por_competencia else "t.vencimento <= ?")
        params_periodo.append(ate[:7] if por_competencia else ate)
    if periodo:
        clausula = " AND ".join(periodo)
        if trazer_atrasadas and desde:
            clausula = (f"(({clausula}) OR (t.status = 'ABERTO' AND t.vencimento < ?"
                        " AND t.vencimento < ?))")
            params_periodo += [desde, hoje_iso()]
        filtros.append(clausula)
        params += params_periodo
    if texto:
        filtros.append("(sem_acento(t.descricao) LIKE sem_acento(?)"
                       " OR sem_acento(t.pessoa) LIKE sem_acento(?))")
        params += [f"%{texto}%", f"%{texto}%"]
    if conta_id:
        filtros.append("t.conta_id = ?")
        params.append(conta_id)
    if centro_custo_id:
        filtros.append("t.centro_custo_id = ?")
        params.append(centro_custo_id)
    if valor_min is not None:
        filtros.append("t.valor >= ?")
        params.append(valor_min)
    if valor_max is not None:
        filtros.append("t.valor <= ?")
        params.append(valor_max)
    if apenas_vencidas:
        filtros.append("t.status = 'ABERTO' AND t.vencimento < ?")
        params.append(hoje_iso())

    if origem == "FIXA":
        filtros.append("t.recorrencia_id IS NOT NULL")
    elif origem == "EMPRESTIMO":
        filtros.append("EXISTS (SELECT 1 FROM emprestimo_parcela ep WHERE ep.titulo_id = t.id)")
    elif origem == "FATURA":
        filtros.append("EXISTS (SELECT 1 FROM fatura f WHERE f.titulo_id = t.id)")
    elif origem == "AVULSA":
        filtros.append("t.recorrencia_id IS NULL"
                       " AND NOT EXISTS (SELECT 1 FROM emprestimo_parcela ep"
                       "                 WHERE ep.titulo_id = t.id)"
                       " AND NOT EXISTS (SELECT 1 FROM fatura f WHERE f.titulo_id = t.id)")

    return db.query(
        "SELECT t.*, c.codigo AS conta_codigo, c.nome AS conta_nome, cc.nome AS centro_custo,"
        " cp.nome AS conta_pagamento_nome,"
        " (SELECT 1 FROM emprestimo_parcela ep WHERE ep.titulo_id = t.id) AS de_emprestimo,"
        " (SELECT 1 FROM fatura f WHERE f.titulo_id = t.id) AS de_fatura"
        " FROM titulo t LEFT JOIN conta c ON c.id = t.conta_id"
        " LEFT JOIN conta cp ON cp.id = t.conta_pagamento_id"
        " LEFT JOIN centro_custo cc ON cc.id = t.centro_custo_id"
        f" WHERE {' AND '.join(filtros)} ORDER BY t.status, t.vencimento, t.id",
        tuple(params),
    )


def obter_titulo(titulo_id: int) -> db.sqlite3.Row | None:
    return db.query_one("SELECT * FROM titulo WHERE id = ?", (titulo_id,))


# --------------------------------------------------------------------------- #
# Remarcar o vencimento
# --------------------------------------------------------------------------- #
# A conta que não foi paga no dia não deixa de existir: ela passa a vencer
# noutro dia. Antes só dava para corrigir o título inteiro, campo por campo, e
# a conta fixa continuava cobrando o dia antigo nos meses seguintes.
def remarcar_titulo(titulo_id: int, novo_vencimento: str,
                    seguintes: bool = False) -> dict:
    """Muda a data em que a conta vence. Devolve o que mudou.

    Com ``seguintes``, a conta fixa passa a vencer nesse dia de todo mês, e os
    meses à frente que ainda estão em aberto acompanham. Mês já pago nunca é
    tocado: ele é história, e história não se remarca.
    """
    titulo = obter_titulo(titulo_id)
    if titulo is None:
        raise RegraNegocioError("Conta não encontrada.")
    if titulo["status"] != "ABERTO":
        raise RegraNegocioError(
            "Esta conta já foi paga ou cancelada — remarcar não faria sentido."
            " Desfaça o pagamento antes, se for o caso.")
    _validar_data(novo_vencimento)
    _garantir_periodo_aberto(titulo["vencimento"], "remarcado")
    _garantir_periodo_aberto(novo_vencimento, "movido para esta data")

    anterior = titulo["vencimento"]
    if novo_vencimento == anterior and not seguintes:
        return {"titulo": 0, "seguintes": 0, "de": anterior, "para": novo_vencimento,
                "dia": int(novo_vencimento[8:])}

    db.execute("UPDATE titulo SET vencimento = ? WHERE id = ?",
               (novo_vencimento, titulo_id))

    adiante = 0
    dia = int(novo_vencimento[8:10])
    if seguintes and titulo["recorrencia_id"]:
        # O mês deste título já foi acertado acima; daqui para a frente é a
        # conta fixa que passa a nascer no dia novo.
        base = _mes_seguinte(titulo["competencia"] or novo_vencimento[:7])
        adiante = ajustar_dia_recorrencia(titulo["recorrencia_id"], dia, base)
    return {"titulo": 1, "seguintes": adiante, "de": anterior,
            "para": novo_vencimento, "dia": dia}


def sugestoes_de_remarcacao(titulo_id: int) -> list[dict]:
    """Datas prontas para um clique: as que a pessoa escolheria de qualquer jeito."""
    titulo = obter_titulo(titulo_id)
    if titulo is None:
        return []
    base = date.fromisoformat(max(titulo["vencimento"], hoje_iso()))
    atual = date.fromisoformat(titulo["vencimento"])
    opcoes = [
        ("Hoje", date.fromisoformat(hoje_iso())),
        ("Daqui a 7 dias", base + timedelta(days=7)),
        ("Daqui a 15 dias", base + timedelta(days=15)),
        ("Mesmo dia do mês que vem", somar_meses(atual, 1)),
    ]
    vistas, saida = set(), []
    for rotulo, quando in opcoes:
        iso = quando.isoformat()
        if iso in vistas or iso < hoje_iso():
            continue
        vistas.add(iso)
        saida.append({"rotulo": rotulo, "data": iso})
    return saida


def pode_remarcar(titulo_id: int) -> tuple[bool, str]:
    """Dá para remarcar esta conta? E, se não dá, por quê."""
    titulo = obter_titulo(titulo_id)
    if titulo is None:
        return False, "Conta não encontrada."
    if titulo["status"] != "ABERTO":
        return False, "Só contas em aberto podem ser remarcadas."
    if periodo_fechado(titulo["vencimento"]):
        return False, (f"{mes_nome(titulo['vencimento'][:7]).capitalize()} está fechado:"
                       " reabra a competência em Ajustes para mexer nesta conta.")
    return True, ""


def titulos_com_encargos(**filtros) -> list[dict]:
    """Títulos com multa e juros calculados até hoje (o lançado e o estimado).

    Aceita os mesmos filtros de :func:`listar_titulos`.
    """
    hoje = hoje_iso()
    saida = []
    for titulo in listar_titulos(**filtros):
        encargos = encargos_do_titulo(titulo, hoje)
        item = dict(titulo)
        item["encargos"] = encargos
        item["valor_atualizado"] = encargos["valor_atualizado"]
        saida.append(item)
    return saida


def salvar_titulo(
    titulo_id: int | None,
    tipo: str,
    descricao: str,
    pessoa: str,
    valor: float,
    vencimento_iso: str,
    conta_id: int | None,
    centro_custo_id: int | None,
    observacao: str = "",
    multa_pct: float | None = None,
    juros_mes_pct: float | None = None,
    conta_pagamento_id: int | None = None,
    pagamento_automatico: bool = False,
) -> int:
    if tipo not in ("PAGAR", "RECEBER"):
        raise RegraNegocioError("Tipo de título inválido.")
    if not descricao.strip():
        raise RegraNegocioError("Informe a descrição do título.")
    if valor <= 0:
        raise RegraNegocioError("O valor deve ser maior que zero.")
    if multa_pct is None:
        multa_pct = float(db.get_config("multa_padrao", "0") or 0) if tipo == "PAGAR" else 0.0
    if juros_mes_pct is None:
        juros_mes_pct = float(db.get_config("juros_padrao", "0") or 0) if tipo == "PAGAR" else 0.0

    if titulo_id:
        atual = db.query_one("SELECT status FROM titulo WHERE id = ?", (titulo_id,))
        if atual and atual["status"] == "QUITADO":
            raise RegraNegocioError("Título quitado não pode ser editado. Estorne a baixa antes.")
        db.execute(
            "UPDATE titulo SET tipo=?, descricao=?, pessoa=?, valor=?, vencimento=?,"
            " conta_id=?, centro_custo_id=?, observacao=?, multa_pct=?, juros_mes_pct=?,"
            " conta_pagamento_id=?, pagamento_automatico=? WHERE id=?",
            (tipo, descricao.strip(), pessoa.strip(), valor, vencimento_iso,
             conta_id, centro_custo_id, observacao, multa_pct, juros_mes_pct,
             conta_pagamento_id, int(bool(pagamento_automatico)), titulo_id),
        )
        return titulo_id
    return db.execute(
        "INSERT INTO titulo (tipo, descricao, pessoa, valor, vencimento, competencia,"
        " conta_id, centro_custo_id, observacao, multa_pct, juros_mes_pct,"
        " conta_pagamento_id, pagamento_automatico) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tipo, descricao.strip(), pessoa.strip(), valor, vencimento_iso,
         vencimento_iso[:7], conta_id, centro_custo_id, observacao, multa_pct, juros_mes_pct,
         conta_pagamento_id, int(bool(pagamento_automatico))),
    )


# --------------------------------------------------------------------------- #
# Contas fixas (recorrência mensal)
# --------------------------------------------------------------------------- #
MESES_GERADOS_A_FRENTE = 12

MESES_PT = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
            "agosto", "setembro", "outubro", "novembro", "dezembro"]


def mes_atual() -> str:
    return date.today().strftime("%Y-%m")


def mes_nome(competencia: str) -> str:
    """'2026-08' -> 'agosto de 2026'."""
    ano, mes = competencia.split("-")
    return f"{MESES_PT[int(mes) - 1]} de {ano}"


def mes_curto(competencia: str) -> str:
    """'2026-08' -> 'ago/2026'."""
    if not competencia or len(competencia) < 7:
        return ""
    ano, mes = competencia[:4], competencia[5:7]
    return f"{MESES_PT[int(mes) - 1][:3]}/{ano}"


def somar_meses(base: date, meses: int) -> date:
    """Avança meses preservando o dia sempre que ele existir no mês de destino."""
    indice = base.month - 1 + meses
    ano = base.year + indice // 12
    mes = indice % 12 + 1
    ultimo = _ultimo_dia(ano, mes)
    return date(ano, mes, min(base.day, ultimo))


def _ultimo_dia(ano: int, mes: int) -> int:
    bissexto = ano % 4 == 0 and (ano % 100 != 0 or ano % 400 == 0)
    return [31, 29 if bissexto else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mes - 1]


def _mes_seguinte(competencia: str) -> str:
    ano, mes = (int(p) for p in competencia.split("-"))
    return f"{ano + mes // 12}-{mes % 12 + 1:02d}"


def listar_recorrencias(apenas_ativas: bool = False) -> list[db.sqlite3.Row]:
    where = "WHERE r.ativo = 1" if apenas_ativas else ""
    return db.query(
        "SELECT r.*, c.nome AS conta_nome, cc.nome AS centro_custo,"
        " cp.nome AS conta_pagamento_nome,"
        " (SELECT COUNT(*) FROM titulo t WHERE t.recorrencia_id = r.id) AS gerados,"
        " (SELECT COUNT(*) FROM titulo t WHERE t.recorrencia_id = r.id AND t.status='QUITADO')"
        "   AS pagos,"
        # Conta fixa não tem parcelas: o que interessa é quando foi paga pela
        # última vez e quando vence a próxima.
        " (SELECT MAX(t.liquidado_em) FROM titulo t WHERE t.recorrencia_id = r.id"
        "   AND t.status='QUITADO') AS ultimo_pagamento,"
        " (SELECT MIN(t.vencimento) FROM titulo t WHERE t.recorrencia_id = r.id"
        "   AND t.status='ABERTO') AS proxima_cobranca"
        " FROM recorrencia r LEFT JOIN conta c ON c.id = r.conta_id"
        " LEFT JOIN conta cp ON cp.id = r.conta_pagamento_id"
        f" LEFT JOIN centro_custo cc ON cc.id = r.centro_custo_id {where}"
        " ORDER BY r.ativo DESC, r.descricao")


def listar_rendas_fixas(incluir_encerradas: bool = True) -> list[dict]:
    """As fontes de renda que se repetem todo mês — salário, aluguel, pensão.

    Traz quanto já entrou de cada uma e quando foi a última vez, para a tela de
    Salários mostrar a história completa mesmo depois de a fonte acabar.
    """
    saida = []
    for rec in listar_recorrencias():
        if rec["tipo"] != "RECEBER":
            continue
        if not incluir_encerradas and not rec["ativo"]:
            continue
        recebido = db.query_one(
            "SELECT COALESCE(SUM(IFNULL(valor_liquidado, valor)),0) AS total,"
            " COUNT(*) AS vezes FROM titulo"
            " WHERE recorrencia_id = ? AND status = 'QUITADO'", (rec["id"],))
        previsto = db.query_one(
            "SELECT COALESCE(SUM(valor),0) AS total FROM titulo"
            " WHERE recorrencia_id = ? AND status = 'ABERTO'", (rec["id"],))
        item = dict(rec)
        item["recebido"] = round(float(recebido["total"]), 2)
        item["vezes"] = int(recebido["vezes"])
        item["a_receber"] = round(float(previsto["total"]), 2)
        item["encerrada"] = not rec["ativo"]
        saida.append(item)
    # Primeiro as que ainda entram, depois as encerradas (mais recentes antes).
    saida.sort(key=lambda r: (r["encerrada"], -(r["valor"] or 0)))
    return saida


def historico_da_renda(recorrencia_id: int) -> list[dict]:
    """Mês a mês de uma fonte de renda: o que estava previsto e o que entrou."""
    linhas = db.query(
        "SELECT t.*, c.nome AS conta_nome, cp.nome AS conta_entrada"
        " FROM titulo t LEFT JOIN conta c ON c.id = t.conta_id"
        " LEFT JOIN conta cp ON cp.id = t.conta_pagamento_id"
        " WHERE t.recorrencia_id = ? ORDER BY t.competencia DESC, t.id DESC",
        (recorrencia_id,))
    saida = []
    for linha in linhas:
        recebido = (float(linha["valor_liquidado"]) if linha["valor_liquidado"] is not None
                    else None)
        item = dict(linha)
        item["recebido"] = recebido
        item["diferenca"] = (round(recebido - float(linha["valor"]), 2)
                             if recebido is not None else None)
        saida.append(item)
    return saida


def total_recebido_por_fonte(desde: str, ate: str) -> list[dict]:
    """Quanto cada fonte de renda trouxe no período (só o que foi recebido)."""
    linhas = db.query(
        "SELECT COALESCE(r.descricao, t.descricao) AS fonte,"
        " t.recorrencia_id, SUM(IFNULL(t.valor_liquidado, t.valor)) AS total,"
        " COUNT(*) AS vezes FROM titulo t"
        " LEFT JOIN recorrencia r ON r.id = t.recorrencia_id"
        " WHERE t.tipo = 'RECEBER' AND t.status = 'QUITADO'"
        "   AND t.liquidado_em BETWEEN ? AND ?"
        " GROUP BY fonte ORDER BY total DESC", (desde, ate))
    return [{"fonte": l["fonte"], "recorrencia_id": l["recorrencia_id"],
             "total": round(float(l["total"]), 2), "vezes": int(l["vezes"])}
            for l in linhas]


def salvar_recorrencia(
    recorrencia_id: int | None,
    tipo: str,
    descricao: str,
    pessoa: str,
    valor: float,
    dia_vencimento: int,
    conta_id: int | None,
    centro_custo_id: int | None,
    inicio: str,
    fim: str | None = None,
    observacao: str = "",
    ativo: bool = True,
    multa_pct: float | None = None,
    juros_mes_pct: float | None = None,
    conta_pagamento_id: int | None = None,
    pagamento_automatico: bool = False,
) -> int:
    if tipo not in ("PAGAR", "RECEBER"):
        raise RegraNegocioError("Tipo inválido para a conta fixa.")
    if not descricao.strip():
        raise RegraNegocioError("Escreva a descrição da conta fixa.")
    if valor <= 0:
        raise RegraNegocioError("O valor deve ser maior que zero.")
    if not 1 <= dia_vencimento <= 31:
        raise RegraNegocioError("O dia do vencimento deve estar entre 1 e 31.")
    if conta_id is None:
        raise RegraNegocioError("Escolha a categoria da conta fixa.")
    if fim and fim < inicio:
        raise RegraNegocioError("O mês final não pode ser anterior ao inicial.")

    if multa_pct is None:
        multa_pct = float(db.get_config("multa_padrao", "0") or 0) if tipo == "PAGAR" else 0.0
    if juros_mes_pct is None:
        juros_mes_pct = float(db.get_config("juros_padrao", "0") or 0) if tipo == "PAGAR" else 0.0

    if recorrencia_id:
        db.execute(
            "UPDATE recorrencia SET tipo=?, descricao=?, pessoa=?, valor=?, dia_vencimento=?,"
            " conta_id=?, centro_custo_id=?, inicio=?, fim=?, observacao=?, ativo=?,"
            " multa_pct=?, juros_mes_pct=?, conta_pagamento_id=?, pagamento_automatico=?"
            " WHERE id=?",
            (tipo, descricao.strip(), pessoa.strip(), valor, dia_vencimento, conta_id,
             centro_custo_id, inicio, fim, observacao, int(ativo), multa_pct, juros_mes_pct,
             conta_pagamento_id, int(bool(pagamento_automatico)), recorrencia_id))
        return recorrencia_id

    return db.execute(
        "INSERT INTO recorrencia (tipo, descricao, pessoa, valor, dia_vencimento, conta_id,"
        " centro_custo_id, inicio, fim, observacao, ativo, criado_em, multa_pct, juros_mes_pct,"
        " conta_pagamento_id, pagamento_automatico) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (tipo, descricao.strip(), pessoa.strip(), valor, dia_vencimento, conta_id,
         centro_custo_id, inicio, fim, observacao, int(ativo),
         datetime.now().isoformat(timespec="seconds"), multa_pct, juros_mes_pct,
         conta_pagamento_id, int(bool(pagamento_automatico))))


MESES_MAXIMO_A_FRENTE = 120      # teto de segurança para "ver o futuro": 10 anos


def gerar_titulos_recorrentes(ate_meses: int = MESES_GERADOS_A_FRENTE,
                              ate_competencia: str | None = None) -> int:
    """Cria os títulos ainda inexistentes das contas fixas ativas.

    Conta fixa não tem fim até ser desmarcada: sempre há pelo menos
    `ate_meses` lançados à frente, e navegar para um mês mais distante
    (`ate_competencia`) lança também os meses até lá. Idempotente: cada
    competência de cada recorrência só é gerada uma vez.
    """
    # Conta fixa pausada ou encerrada não pode deixar meses futuros na lista.
    limpar_futuros_de_inativas()

    limite = mes_atual()
    for _ in range(ate_meses):
        limite = _mes_seguinte(limite)
    if ate_competencia:
        teto = mes_atual()
        for _ in range(MESES_MAXIMO_A_FRENTE):
            teto = _mes_seguinte(teto)
        limite = max(limite, min(ate_competencia[:7], teto))

    criados = 0
    for rec in db.query("SELECT * FROM recorrencia WHERE ativo = 1"):
        # Com prazo definido, cada mês é uma parcela: a descrição numera (3/10)
        # para você saber quanto já andou e quanto falta.
        total_parcelas = _parcelas_da_recorrencia(rec)
        existentes = {t["competencia"] for t in db.query(
            "SELECT competencia FROM titulo WHERE recorrencia_id = ?", (rec["id"],))}
        competencia = max(rec["inicio"], _competencia_minima(rec, existentes))
        while competencia <= limite and (not rec["fim"] or competencia <= rec["fim"]):
            if competencia not in existentes:
                ano, mes = (int(p) for p in competencia.split("-"))
                dia = min(int(rec["dia_vencimento"]), _ultimo_dia(ano, mes))
                db.execute(
                    "INSERT INTO titulo (tipo, descricao, pessoa, valor, vencimento, competencia,"
                    " conta_id, centro_custo_id, observacao, recorrencia_id,"
                    " multa_pct, juros_mes_pct, conta_pagamento_id, pagamento_automatico)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (rec["tipo"], _descricao_da_parcela(rec, competencia, total_parcelas),
                     rec["pessoa"], rec["valor"],
                     date(ano, mes, dia).isoformat(), competencia, rec["conta_id"],
                     rec["centro_custo_id"], rec["observacao"], rec["id"],
                     rec["multa_pct"] or 0, rec["juros_mes_pct"] or 0,
                     rec["conta_pagamento_id"], rec["pagamento_automatico"] or 0))
                criados += 1
            competencia = _mes_seguinte(competencia)
    return criados


def meses_entre(inicio: str, fim: str) -> int:
    """Quantos meses de uma data a outra, contando o primeiro e o último."""
    return _meses_entre(inicio, fim)


def _meses_entre(inicio: str, fim: str) -> int:
    """Quantos meses de `inicio` até `fim`, contando os dois."""
    ano_i, mes_i = (int(p) for p in inicio[:7].split("-"))
    ano_f, mes_f = (int(p) for p in fim[:7].split("-"))
    return (ano_f * 12 + mes_f) - (ano_i * 12 + mes_i) + 1


def _parcelas_da_recorrencia(rec) -> int:
    """Total de parcelas quando a conta tem prazo; 0 quando é sem fim."""
    if not rec["fim"]:
        return 0
    return max(_meses_entre(rec["inicio"], rec["fim"]), 0)


def _descricao_da_parcela(rec, competencia: str, total: int) -> str:
    """'Notebook' vira 'Notebook (3/10)' quando a conta tem prazo."""
    if total <= 1:
        return rec["descricao"]
    numero = _meses_entre(rec["inicio"], competencia)
    if numero < 1 or numero > total:
        return rec["descricao"]
    return f"{rec['descricao']} ({numero}/{total})"


def _competencia_minima(rec: db.sqlite3.Row, existentes: set[str]) -> str:
    """De qual mês em diante vale gerar.

    Nunca volta ao passado: a geração continua do mês seguinte ao último título
    já criado. Sem isso, a segunda execução recriava todos os meses entre o
    início da conta fixa e hoje — meses que o usuário nunca teve a pagar, ou que
    apagou de propósito.
    """
    piso = max(rec["inicio"], mes_atual())
    if existentes:
        return max(piso, _mes_seguinte(max(existentes)))
    return piso


def aplicar_reajuste(recorrencia_id: int, competencia_base: str, valor: float,
                     descricao: str | None = None, pessoa: str | None = None,
                     conta_id: int | None = None,
                     centro_custo_id: int | None = None) -> int:
    """Propaga a alteração para a competência informada e todas as seguintes.

    Títulos já pagos ou cancelados nunca são tocados.
    """
    campos = ["valor = ?"]
    params: list = [valor]
    for coluna, novo in (("descricao", descricao), ("pessoa", pessoa),
                         ("conta_id", conta_id), ("centro_custo_id", centro_custo_id)):
        if novo is not None:
            campos.append(f"{coluna} = ?")
            params.append(novo)
    params += [recorrencia_id, competencia_base]

    with db.transaction() as conn:
        cursor = conn.execute(
            f"UPDATE titulo SET {', '.join(campos)}"
            " WHERE recorrencia_id = ? AND competencia >= ? AND status = 'ABERTO'",
            tuple(params))
        atingidos = cursor.rowcount
        conn.execute("UPDATE recorrencia SET valor = ? WHERE id = ?", (valor, recorrencia_id))
    return atingidos


def aplicar_pagamento_automatico(recorrencia_id: int, competencia_base: str,
                                 automatico: bool) -> int:
    """Liga/desliga o débito automático da fixa e dos meses em aberto daqui em diante."""
    valor = int(bool(automatico))
    with db.transaction() as conn:
        cursor = conn.execute(
            "UPDATE titulo SET pagamento_automatico = ?"
            " WHERE recorrencia_id = ? AND competencia >= ? AND status = 'ABERTO'",
            (valor, recorrencia_id, competencia_base))
        conn.execute("UPDATE recorrencia SET pagamento_automatico = ? WHERE id = ?",
                     (valor, recorrencia_id))
    return cursor.rowcount


def definir_pagamento_automatico(titulo_id: int, automatico: bool,
                                 propagar_fixa: bool = False) -> int:
    """Marca uma conta como paga por débito automático (ou volta para manual).

    Em conta fixa, ``propagar_fixa`` leva a marca para este mês e os seguintes
    ainda em aberto — é o caso normal: débito automático não é coisa de um mês só.
    """
    titulo = obter_titulo(titulo_id)
    if titulo is None:
        raise RegraNegocioError("Conta não encontrada.")
    if titulo["status"] != "ABERTO":
        raise RegraNegocioError("Só dá para mudar isso em conta que ainda está em aberto.")
    if automatico and not titulo["conta_pagamento_id"]:
        raise RegraNegocioError(
            "Escolha antes de qual conta o dinheiro sai: sem isso o sistema não tem"
            " de onde descontar no vencimento.")
    if propagar_fixa and titulo["recorrencia_id"]:
        return aplicar_pagamento_automatico(
            titulo["recorrencia_id"], titulo["competencia"] or titulo["vencimento"][:7],
            automatico)
    db.execute("UPDATE titulo SET pagamento_automatico = ? WHERE id = ?",
               (int(bool(automatico)), titulo_id))
    return 1


def titulos_automaticos_do_periodo(desde: str, ate: str) -> list[db.sqlite3.Row]:
    """Contas em aberto marcadas como débito automático com vencimento no período."""
    return db.query(
        "SELECT t.*, cp.nome AS conta_pagamento_nome FROM titulo t"
        " LEFT JOIN conta cp ON cp.id = t.conta_pagamento_id"
        " WHERE t.status = 'ABERTO' AND t.pagamento_automatico = 1"
        " AND t.vencimento BETWEEN ? AND ? ORDER BY t.vencimento, t.id", (desde, ate))


def pagar_automaticos(hoje: str | None = None) -> dict:
    """Dá baixa nas contas de débito automático que já venceram.

    O desconto é o mesmo de um pagamento manual: sai da conta escolhida, na data
    do vencimento. Quem não tem conta de desconto definida fica de fora e volta
    na lista de pendentes, para o usuário resolver.
    """
    hoje = hoje or hoje_iso()
    pagos, pendentes = [], []
    for titulo in db.query(
            "SELECT * FROM titulo WHERE status = 'ABERTO' AND pagamento_automatico = 1"
            " AND vencimento <= ? ORDER BY vencimento, id", (hoje,)):
        if not titulo["conta_pagamento_id"]:
            pendentes.append({"id": titulo["id"], "descricao": titulo["descricao"],
                              "vencimento": titulo["vencimento"],
                              "motivo": "sem conta de desconto definida"})
            continue
        # Multa e juros de atraso entram, como entrariam em um débito de verdade.
        devido = encargos_do_titulo(titulo, ate=titulo["vencimento"])["valor_atualizado"]
        try:
            baixar_titulo(titulo["id"], titulo["vencimento"], devido,
                          titulo["conta_pagamento_id"])
        except RegraNegocioError as erro:
            pendentes.append({"id": titulo["id"], "descricao": titulo["descricao"],
                              "vencimento": titulo["vencimento"], "motivo": str(erro)})
            continue
        pagos.append({"id": titulo["id"], "descricao": titulo["descricao"],
                      "vencimento": titulo["vencimento"], "valor": devido,
                      "conta": titulo["conta_pagamento_id"]})
    return {"pagos": pagos, "pendentes": pendentes}


def ajustar_valor_do_mes(recorrencia_id: int, competencia: str, valor: float) -> int:
    """Muda o valor de um único mês da conta fixa, sem mexer na regra.

    É o caso do mês fora da curva — adiantamento, 13º, desconto pontual: o valor
    combinado continua valendo para os outros meses.
    """
    if valor <= 0:
        raise RegraNegocioError("O valor deve ser maior que zero.")
    with db.transaction() as conn:
        cursor = conn.execute(
            "UPDATE titulo SET valor = ? WHERE recorrencia_id = ? AND competencia = ?"
            " AND status = 'ABERTO'", (round(valor, 2), recorrencia_id, competencia[:7]))
    if not cursor.rowcount:
        raise RegraNegocioError(
            f"{mes_nome(competencia)} não tem nenhum mês em aberto para corrigir.")
    return cursor.rowcount


def aplicar_conta_pagamento(recorrencia_id: int, competencia_base: str,
                            conta_pagamento_id: int | None) -> int:
    """Define a conta de desconto da fixa e dos meses em aberto daqui em diante."""
    with db.transaction() as conn:
        cursor = conn.execute(
            "UPDATE titulo SET conta_pagamento_id = ?"
            " WHERE recorrencia_id = ? AND competencia >= ? AND status = 'ABERTO'",
            (conta_pagamento_id, recorrencia_id, competencia_base))
        conn.execute("UPDATE recorrencia SET conta_pagamento_id = ? WHERE id = ?",
                     (conta_pagamento_id, recorrencia_id))
    return cursor.rowcount


def ajustar_dia_recorrencia(recorrencia_id: int, novo_dia: int,
                            a_partir_de: str | None = None) -> int:
    """Muda o dia de vencimento da conta fixa e reajusta os meses em aberto.

    Meses já pagos não são tocados. Devolve quantos vencimentos foram corrigidos.
    """
    if not 1 <= novo_dia <= 31:
        raise RegraNegocioError("O dia do vencimento deve estar entre 1 e 31.")
    rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (recorrencia_id,))
    if rec is None:
        raise RegraNegocioError("Conta fixa não encontrada.")

    a_partir_de = a_partir_de or mes_atual()
    db.execute("UPDATE recorrencia SET dia_vencimento = ? WHERE id = ?",
               (novo_dia, recorrencia_id))

    ajustados = 0
    for titulo in db.query(
            "SELECT id, competencia FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
            " AND competencia >= ?", (recorrencia_id, a_partir_de)):
        ano, mes = (int(p) for p in titulo["competencia"].split("-"))
        dia = min(novo_dia, _ultimo_dia(ano, mes))
        db.execute("UPDATE titulo SET vencimento = ? WHERE id = ?",
                   (date(ano, mes, dia).isoformat(), titulo["id"]))
        ajustados += 1
    return ajustados


def ajustar_inicio_recorrencia(recorrencia_id: int, novo_inicio: str,
                               apagar_anteriores: bool = True) -> int:
    """Muda o mês em que a conta fixa começa, removendo cobranças anteriores em aberto."""
    rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (recorrencia_id,))
    if rec is None:
        raise RegraNegocioError("Conta fixa não encontrada.")
    removidos = 0
    with db.transaction() as conn:
        conn.execute("UPDATE recorrencia SET inicio = ? WHERE id = ?",
                     (novo_inicio, recorrencia_id))
        if apagar_anteriores:
            cursor = conn.execute(
                "DELETE FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
                " AND competencia < ?", (recorrencia_id, novo_inicio))
            removidos = cursor.rowcount
    return removidos


def encerrar_recorrencia(recorrencia_id: int, apagar_futuros: bool = True,
                         ultimo_mes: str | None = None) -> int:
    """Desmarca a conta fixa: ela deixa de se repetir depois de `ultimo_mes`.

    O último mês (padrão: o atual) continua na lista; os meses seguintes ainda
    em aberto são removidos. Meses pagos nunca são apagados.
    """
    ultimo = (ultimo_mes or mes_atual())[:7]
    removidos = 0
    with db.transaction() as conn:
        conn.execute("UPDATE recorrencia SET ativo = 0, fim = ? WHERE id = ?",
                     (ultimo, recorrencia_id))
        if apagar_futuros:
            cursor = conn.execute(
                "DELETE FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
                " AND competencia > ?", (recorrencia_id, ultimo))
            removidos = cursor.rowcount
    return removidos


def reativar_recorrencia(recorrencia_id: int) -> int:
    """Volta a repetir uma conta fixa pausada ou encerrada, sem prazo de fim.

    Sem limpar o fim, a conta ficava "ativa" mas nunca mais gerava um mês.
    """
    rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (recorrencia_id,))
    if rec is None:
        raise RegraNegocioError("Conta fixa não encontrada.")
    # Um prazo que ainda está por vir é mantido; um fim já alcançado (inclusive o
    # deste mês, que é o que "encerrar" grava) é apagado.
    fim = rec["fim"] if rec["fim"] and rec["fim"] > mes_atual() else None
    db.execute("UPDATE recorrencia SET ativo = 1, fim = ? WHERE id = ?", (fim, recorrencia_id))
    return gerar_titulos_recorrentes()


def _mes_anterior(competencia: str) -> str:
    ano, mes = (int(p) for p in competencia[:7].split("-"))
    return f"{ano - 1}-12" if mes == 1 else f"{ano}-{mes - 1:02d}"


def pausar_recorrencia(recorrencia_id: int) -> int:
    """Desativa a conta fixa: ela some do mês atual em diante.

    Quem desativa não vai mais pagar (nem receber) — inclusive o mês corrente,
    que ainda estava pendente. O que já foi pago ou recebido nunca é tocado, e os
    meses anteriores continuam na lista para você resolver. Devolve quantos meses
    saíram.
    """
    with db.transaction() as conn:
        conn.execute("UPDATE recorrencia SET ativo = 0 WHERE id = ?", (recorrencia_id,))
        cursor = conn.execute(
            "DELETE FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
            " AND competencia >= ?", (recorrencia_id, mes_atual()))
    return cursor.rowcount


def limpar_futuros_de_inativas() -> int:
    """Tira da lista o que contas fixas inativas ainda têm lançado à frente.

    Vale para o que ficou para trás: antes, pausar só parava de gerar, e os meses
    já lançados continuavam aparecendo em Contas a Pagar e Receber.
    """
    anterior = _mes_anterior(mes_atual())
    with db.transaction() as conn:
        # Quem encerrou com um mês final combinado mantém os meses até lá; quem
        # apenas desativou sai do mês atual em diante.
        cursor = conn.execute(
            "DELETE FROM titulo WHERE status = 'ABERTO' AND EXISTS ("
            "  SELECT 1 FROM recorrencia r WHERE r.id = titulo.recorrencia_id"
            "    AND r.ativo = 0 AND titulo.competencia > IFNULL(r.fim, ?))",
            (anterior,))
    return cursor.rowcount


def tornar_recorrente(titulo_id: int, meses: int = 0) -> int:
    """Marca uma conta já cadastrada como fixa: ela passa a se repetir todo mês.

    A própria conta vira o primeiro mês da série — não é duplicada. Com
    `meses` = 0 repete até ser desmarcada. Devolve quantos meses foram lançados.
    """
    titulo = obter_titulo(titulo_id)
    if titulo is None:
        raise RegraNegocioError("Conta não encontrada.")
    if titulo["recorrencia_id"]:
        raise RegraNegocioError("Esta conta já é fixa.")
    competencia = titulo["competencia"] or titulo["vencimento"][:7]
    base = date.fromisoformat(titulo["vencimento"])
    fim = (somar_meses(date.fromisoformat(f"{competencia}-01"), meses - 1).strftime("%Y-%m")
           if meses else None)
    recorrencia_id = salvar_recorrencia(
        None, titulo["tipo"], titulo["descricao"], titulo["pessoa"], float(titulo["valor"]),
        base.day, titulo["conta_id"], titulo["centro_custo_id"], competencia, fim,
        titulo["observacao"], multa_pct=titulo["multa_pct"],
        juros_mes_pct=titulo["juros_mes_pct"],
        conta_pagamento_id=titulo["conta_pagamento_id"],
        pagamento_automatico=bool(titulo["pagamento_automatico"]))
    db.execute("UPDATE titulo SET recorrencia_id = ?, competencia = ? WHERE id = ?",
               (recorrencia_id, competencia, titulo_id))
    if meses > 1:
        # O título que virou a primeira parcela também ganha o "(1/N)".
        db.execute("UPDATE titulo SET descricao = ? WHERE id = ?",
                   (f"{titulo['descricao']} (1/{meses})", titulo_id))
    return gerar_titulos_recorrentes()


def criar_conta_fixa(tipo: str, descricao: str, pessoa: str, valor: float, vencimento: str,
                     conta_id: int | None, centro_custo_id: int | None = None,
                     observacao: str = "", meses: int = 0, multa_pct: float | None = None,
                     juros_mes_pct: float | None = None,
                     conta_pagamento_id: int | None = None,
                     pagamento_automatico: bool = False) -> tuple[int, int]:
    """Cria a conta fixa já com o primeiro mês lançado, mesmo que ele seja passado.

    A geração automática nunca volta ao passado (para não ressuscitar meses
    apagados). Por isso o mês escolhido no cadastro é lançado aqui, de forma
    explícita. Devolve (id da conta fixa, meses lançados).
    """
    titulo_id = salvar_titulo(None, tipo, descricao, pessoa, valor, vencimento, conta_id,
                              centro_custo_id, observacao, multa_pct, juros_mes_pct,
                              conta_pagamento_id=conta_pagamento_id,
                              pagamento_automatico=pagamento_automatico)
    lancados = 1 + tornar_recorrente(titulo_id, meses)
    return obter_titulo(titulo_id)["recorrencia_id"], lancados


# --------------------------------------------------------------------------- #
# Atraso: multa e juros
# --------------------------------------------------------------------------- #
CONTA_ENCARGOS = "5.7.01"      # Juros e Multas (despesa financeira)
CONTA_PROVISAO = "2.1.02"      # Contas a Pagar (obrigação já reconhecida)


def _conta_por_codigo(codigo: str) -> int:
    conta = db.query_one("SELECT id FROM conta WHERE codigo = ?", (codigo,))
    if conta is None:
        raise RegraNegocioError(f"A conta {codigo} não existe no plano de contas.")
    return conta["id"]


def encargos_do_titulo(titulo: db.sqlite3.Row, ate: str | None = None) -> dict:
    """Multa e juros de um título em atraso até a data informada.

    A multa incide uma única vez; os juros são proporcionais aos dias de atraso
    (juros simples, sem capitalização).
    """
    ate = ate or hoje_iso()
    if titulo["status"] != "ABERTO":
        return {"dias": 0, "multa": 0.0, "juros": 0.0, "total": 0.0,
                "valor_atualizado": float(titulo["valor"])}

    dias = (date.fromisoformat(ate) - date.fromisoformat(titulo["vencimento"])).days
    if dias <= 0:
        return {"dias": 0, "multa": 0.0, "juros": 0.0, "total": 0.0,
                "valor_atualizado": float(titulo["valor"])}

    valor = float(titulo["valor"])
    multa = round(valor * float(titulo["multa_pct"] or 0) / 100, 2)
    juros = round(valor * float(titulo["juros_mes_pct"] or 0) / 100 * dias / 30, 2)
    total = round(multa + juros, 2)
    return {"dias": dias, "multa": multa, "juros": juros, "total": total,
            "valor_atualizado": round(valor + total, 2)}


def lancar_encargos_do_mes(hoje: str | None = None) -> int:
    """Lança na contabilidade os encargos dos títulos em atraso.

    Roda uma vez por mês, sempre no fechamento do mês anterior: o que se deve de
    multa e juros até o último dia daquele mês vira despesa financeira e uma
    obrigação em Contas a Pagar. Devolve quantos títulos foram atualizados.
    """
    if db.get_config("encargos_automaticos", "1") != "1":
        return 0

    hoje = hoje or hoje_iso()
    referencia = date.fromisoformat(hoje)
    fim_mes_anterior = referencia.replace(day=1) - timedelta(days=1)
    corte = fim_mes_anterior.isoformat()

    atualizados = 0
    for titulo in db.query(
            "SELECT * FROM titulo WHERE status = 'ABERTO' AND tipo = 'PAGAR'"
            " AND vencimento <= ? AND (multa_pct > 0 OR juros_mes_pct > 0)"
            " AND (encargos_ate IS NULL OR encargos_ate < ?)", (corte, corte)):
        devidos = encargos_do_titulo(titulo, corte)["total"]
        diferenca = round(devidos - float(titulo["encargos_lancados"] or 0), 2)
        if diferenca <= CENTAVO:
            db.execute("UPDATE titulo SET encargos_ate = ? WHERE id = ?", (corte, titulo["id"]))
            continue

        salvar_lancamento(
            None, corte,
            f"Multa e juros por atraso — {titulo['descricao']}",
            [Partida(_conta_por_codigo(CONTA_ENCARGOS), "D", diferenca),
             Partida(_conta_por_codigo(CONTA_PROVISAO), "C", diferenca)],
            documento=f"ENC-{titulo['id']}", origem="ENCARGO")
        db.execute(
            "UPDATE titulo SET encargos_lancados = ?, encargos_ate = ? WHERE id = ?",
            (round(float(titulo["encargos_lancados"] or 0) + diferenca, 2), corte, titulo["id"]))
        atualizados += 1
    return atualizados


def estornar_provisao(titulo_id: int, data_iso: str | None = None) -> None:
    """Desfaz a provisão de encargos de um título que não será mais cobrado."""
    titulo = db.query_one("SELECT * FROM titulo WHERE id = ?", (titulo_id,))
    if titulo is None:
        return
    provisionado = round(float(titulo["encargos_lancados"] or 0), 2)
    if provisionado <= CENTAVO:
        return
    salvar_lancamento(
        None, data_iso or hoje_iso(),
        f"Estorno de multa e juros — {titulo['descricao']}",
        [Partida(_conta_por_codigo(CONTA_PROVISAO), "D", provisionado),
         Partida(_conta_por_codigo(CONTA_ENCARGOS), "C", provisionado)],
        documento=f"ENC-{titulo_id}", origem="ENCARGO")
    db.execute("UPDATE titulo SET encargos_lancados = 0, encargos_ate = NULL WHERE id = ?",
               (titulo_id,))


def baixar_titulo(
    titulo_id: int,
    data_iso: str,
    valor_pago: float,
    conta_caixa_id: int,
    saldo_em_aberto: bool = False,
    vencimento_do_saldo: str | None = None,
) -> int:
    """Liquida o título gerando o lançamento contábil correspondente.

    Pagou menos do que devia? Com ``saldo_em_aberto`` o que faltou vira uma nova
    conta a pagar, ligada a esta, para você quitar depois. Sem ela, o título é
    encerrado pelo valor pago — é o caso de desconto ou acordo.
    """
    titulo = db.query_one("SELECT * FROM titulo WHERE id = ?", (titulo_id,))
    if titulo is None:
        raise RegraNegocioError("Título não encontrado.")
    if titulo["status"] != "ABERTO":
        raise RegraNegocioError("Somente títulos em aberto podem ser baixados.")
    if titulo["conta_id"] is None:
        raise RegraNegocioError("Defina a conta de resultado/contrapartida do título antes de baixar.")
    if valor_pago <= 0:
        raise RegraNegocioError("Valor da baixa deve ser maior que zero.")

    encargos = encargos_do_titulo(titulo, ate=data_iso)
    devido = encargos["valor_atualizado"]
    restante = round(devido - valor_pago, 2)
    if saldo_em_aberto and restante <= CENTAVO:
        raise RegraNegocioError(
            "Não sobrou nada a pagar: o valor informado já cobre a conta inteira.")

    if titulo["tipo"] == "PAGAR":
        partidas = _partidas_pagamento(titulo, valor_pago, conta_caixa_id)
        historico = f"Pagamento — {titulo['descricao']}"
    else:
        partidas = [
            Partida(conta_caixa_id, "D", valor_pago),
            Partida(titulo["conta_id"], "C", valor_pago),
        ]
        historico = f"Recebimento — {titulo['descricao']}"
    if titulo["pessoa"]:
        historico += f" ({titulo['pessoa']})"

    lancamento_id = salvar_lancamento(
        None, data_iso, historico, partidas,
        documento=f"TIT-{titulo_id}",
        centro_custo_id=titulo["centro_custo_id"],
        origem="BAIXA",
        # Só depois de a conta estar marcada como paga: no meio do caminho a
        # fatura seria recalculada com o dinheiro já lançado e a conta ainda aberta.
        atualizar_faturas=False,
    )
    db.execute(
        "UPDATE titulo SET status='QUITADO', liquidado_em=?, valor_liquidado=?, lancamento_id=?"
        " WHERE id=?",
        (data_iso, valor_pago, lancamento_id, titulo_id),
    )

    if saldo_em_aberto and restante > CENTAVO:
        _criar_titulo_do_saldo(titulo, restante, vencimento_do_saldo or titulo["vencimento"])
    _atualizar_faturas_se_cartao(p.conta_id for p in partidas)
    return lancamento_id


def _criar_titulo_do_saldo(titulo: db.sqlite3.Row, valor: float, vencimento: str) -> int:
    """Cria a conta com o que faltou pagar, apontando para a conta de origem."""
    observacao = (MARCA_SALDO_PARCIAL.format(id=titulo["id"])
                  + f" — {titulo['descricao']}.")
    if titulo["observacao"]:
        observacao = f"{titulo['observacao']}\n{observacao}"
    return db.execute(
        "INSERT INTO titulo (tipo, descricao, pessoa, valor, vencimento, competencia,"
        " conta_id, centro_custo_id, observacao, multa_pct, juros_mes_pct,"
        " conta_pagamento_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (titulo["tipo"], f"{titulo['descricao']} (o que faltou)", titulo["pessoa"], valor,
         vencimento, titulo["competencia"], titulo["conta_id"], titulo["centro_custo_id"],
         observacao, titulo["multa_pct"], titulo["juros_mes_pct"],
         titulo["conta_pagamento_id"]))


def _partidas_pagamento(titulo: db.sqlite3.Row, valor_pago: float,
                        conta_caixa_id: int) -> list[Partida]:
    """Monta o pagamento separando principal, juros embutidos e encargos de atraso.

    Regras:
      * o principal vai para a categoria do título (ou amortiza a dívida);
      * juros embutidos (parcela de empréstimo) vão para despesa financeira;
      * encargos já provisionados baixam a obrigação em Contas a Pagar;
      * encargos pagos além do provisionado viram despesa financeira na hora;
      * provisão maior do que o efetivamente pago é estornada.
    """
    principal_total = round(float(titulo["valor"]) - float(titulo["juros_embutido"] or 0), 2)
    juros_embutido = round(float(titulo["juros_embutido"] or 0), 2)
    provisionado = round(float(titulo["encargos_lancados"] or 0), 2)

    pago_no_titulo = min(valor_pago, float(titulo["valor"]))
    encargos_pagos = round(max(0.0, valor_pago - float(titulo["valor"])), 2)

    # Reparte o que foi pago entre principal e juros embutidos, proporcionalmente.
    if juros_embutido > CENTAVO and float(titulo["valor"]) > CENTAVO:
        proporcao = pago_no_titulo / float(titulo["valor"])
        juros_pagos = round(juros_embutido * proporcao, 2)
    else:
        juros_pagos = 0.0
    principal_pago = round(pago_no_titulo - juros_pagos, 2)

    conta_encargos = _conta_por_codigo(CONTA_ENCARGOS)
    partidas: list[Partida] = []
    if principal_pago > CENTAVO:
        partidas.append(Partida(titulo["conta_id"], "D", principal_pago))
    if juros_pagos > CENTAVO:
        partidas.append(Partida(conta_encargos, "D", juros_pagos))
    if provisionado > CENTAVO:
        partidas.append(Partida(_conta_por_codigo(CONTA_PROVISAO), "D", provisionado))

    extra = round(encargos_pagos - provisionado, 2)
    if extra > CENTAVO:
        partidas.append(Partida(conta_encargos, "D", extra))
    elif extra < -CENTAVO:
        partidas.append(Partida(conta_encargos, "C", abs(extra)))

    partidas.append(Partida(conta_caixa_id, "C", round(valor_pago, 2)))
    if principal_total < 0:  # segurança: juros embutidos maiores que o valor
        raise RegraNegocioError("Os juros embutidos não podem superar o valor da parcela.")
    return partidas


MARCA_SALDO_PARCIAL = "Saldo do pagamento parcial da conta nº {id}"


def estornar_titulo(titulo_id: int) -> dict:
    """Marca como não paga: a conta volta a ficar em aberto e o dinheiro volta.

    Se o pagamento foi parcial e gerou a conta "(o que faltou)", ela é removida
    junto — senão a dívida ficaria em dobro. Se essa sobra já foi paga, é
    preciso desfazer aquele pagamento primeiro.
    """
    titulo = db.query_one("SELECT * FROM titulo WHERE id = ?", (titulo_id,))
    if titulo is None or titulo["status"] != "QUITADO":
        raise RegraNegocioError("Esta conta não está paga.")

    # O " —" logo após o número evita que a conta 1 ache a sobra da conta 12.
    marca = f"%{MARCA_SALDO_PARCIAL.format(id=titulo_id)} —%"
    sobras = db.query("SELECT * FROM titulo WHERE observacao LIKE ? AND status <> 'CANCELADO'",
                      (marca,))
    if any(s["status"] == "QUITADO" for s in sobras):
        raise RegraNegocioError(
            "O que faltou deste pagamento já foi pago em outra conta."
            " Marque aquela como não paga primeiro.")

    with db.transaction() as conn:
        conn.execute(
            "UPDATE titulo SET status='ABERTO', liquidado_em=NULL, valor_liquidado=NULL,"
            " lancamento_id=NULL WHERE id=?",
            (titulo_id,),
        )
        if titulo["lancamento_id"]:
            _apagar_lancamento(conn, titulo["lancamento_id"], "pagamento desfeito")
        for sobra in sobras:
            conn.execute("DELETE FROM titulo WHERE id = ?", (sobra["id"],))
    # Pagamento feito com cartão, ou de uma fatura: as faturas se reajustam.
    fechar_faturas()
    return {"sobras_removidas": len(sobras)}


def recebido_no_periodo(desde: str, ate: str, criterio: str = "vencimento") -> dict:
    """Quanto de fato entrou das contas a receber do período.

    Conta pelo mesmo critério da lista — vencimento ou mês de referência — e
    não pela data em que o dinheiro caiu. O salário de novembro pago em 31 de
    outubro é dinheiro de novembro: contado pela data do pagamento, ele sumia
    de novembro e aparecia em outubro, onde ninguém o procurava.

    O valor é o que entrou de verdade (``valor_liquidado``), não o combinado:
    receber menos do que o previsto é o caso em que a diferença importa.
    """
    if criterio not in ("vencimento", "competencia"):
        raise RegraNegocioError("Critério inválido.")
    coluna = "vencimento" if criterio == "vencimento" else "competencia"
    limites = (desde, ate) if coluna == "vencimento" else (desde[:7], ate[:7])
    row = db.query_one(
        "SELECT IFNULL(SUM(IFNULL(valor_liquidado, valor)), 0) AS recebido,"
        "       IFNULL(SUM(valor), 0) AS combinado, COUNT(*) AS quantas"
        f" FROM titulo WHERE tipo = 'RECEBER' AND status = 'QUITADO'"
        f"   AND {coluna} BETWEEN ? AND ?", limites)
    recebido = round(float(row["recebido"] or 0), 2)
    combinado = round(float(row["combinado"] or 0), 2)
    return {
        "recebido": recebido,
        "combinado": combinado,
        "diferenca": round(recebido - combinado, 2),
        "quantas": int(row["quantas"] or 0),
    }


def cancelar_titulo(titulo_id: int) -> None:
    titulo = db.query_one("SELECT status FROM titulo WHERE id = ?", (titulo_id,))
    if titulo is None:
        raise RegraNegocioError("Título não encontrado.")
    if titulo["status"] == "QUITADO":
        raise RegraNegocioError("Estorne a baixa antes de cancelar.")
    estornar_provisao(titulo_id)
    db.execute("UPDATE titulo SET status='CANCELADO' WHERE id = ?", (titulo_id,))


def excluir_titulo(titulo_id: int) -> None:
    titulo = db.query_one("SELECT status FROM titulo WHERE id = ?", (titulo_id,))
    if titulo and titulo["status"] == "QUITADO":
        raise RegraNegocioError("Estorne a baixa antes de excluir o título.")
    estornar_provisao(titulo_id)
    db.execute("DELETE FROM titulo WHERE id = ?", (titulo_id,))


PARCELAS_MAXIMAS = 120


def serie_do_titulo(titulo_id: int) -> dict:
    """O que ainda está em aberto na mesma série deste título, deste mês à frente.

    Série é a conta fixa ou o parcelamento de onde o título nasceu. Um título
    avulso é uma série de um. O que já foi pago nunca entra: pago é história, e
    história não se renegocia.
    """
    titulo = obter_titulo(titulo_id)
    if titulo is None:
        raise RegraNegocioError("Conta não encontrada.")
    competencia = titulo["competencia"] or titulo["vencimento"][:7]
    if titulo["recorrencia_id"]:
        abertas = db.query(
            "SELECT * FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
            "   AND competencia >= ? ORDER BY competencia",
            (titulo["recorrencia_id"], competencia))
    else:
        abertas = [titulo] if titulo["status"] == "ABERTO" else []

    rec = (db.query_one("SELECT * FROM recorrencia WHERE id = ?", (titulo["recorrencia_id"],))
           if titulo["recorrencia_id"] else None)
    total = round(sum(float(t["valor"]) for t in abertas), 2)
    return {
        "titulo": titulo,
        "recorrencia_id": titulo["recorrencia_id"],
        "nome": (rec["descricao"] if rec else titulo["descricao"]),
        "e_fixa": rec is not None,
        "tem_prazo": bool(rec and rec["fim"]),
        "abertas": list(abertas),
        "quantas": len(abertas),
        "total": total,
        "primeira": abertas[0]["competencia"] if abertas else "",
        "ultima": abertas[-1]["competencia"] if abertas else "",
    }


def encerrar_serie_do_titulo(titulo_id: int) -> dict:
    """Apaga este mês e os seguintes ainda em aberto, e para a repetição.

    Quem apaga a mensalidade de novembro de uma assinatura que cancelou não
    quer apagar só novembro: quer que ela pare. Antes, a conta fixa continuava
    ativa, e os meses que não estavam na tela — nem os que ela ainda ia gerar —
    sobreviviam ao gesto. Cancelar um serviço virava uma tarefa mensal.
    """
    serie = serie_do_titulo(titulo_id)
    for aberta in serie["abertas"]:
        _garantir_periodo_aberto(aberta["vencimento"], "apagado")

    # Os estornos vêm antes do bloco: cada um grava um lançamento próprio, e
    # gravá-los dentro da transação a encerraria no meio.
    for aberta in serie["abertas"]:
        estornar_provisao(aberta["id"])

    removidos = 0
    with db.transaction() as conn:
        if serie["recorrencia_id"]:
            # O fim fica no mês anterior ao primeiro que está sendo apagado:
            # assim a geração não recria amanhã o que se apagou hoje.
            anterior = _mes_anterior(serie["primeira"]) if serie["primeira"] else mes_atual()
            conn.execute("UPDATE recorrencia SET ativo = 0, fim = ? WHERE id = ?",
                         (anterior, serie["recorrencia_id"]))
        for aberta in serie["abertas"]:
            conn.execute("DELETE FROM titulo WHERE id = ?", (aberta["id"],))
            removidos += 1
    return {"removidos": removidos, "nome": serie["nome"], "era_fixa": serie["e_fixa"]}


def base_do_reparcelamento(titulo_id: int) -> dict:
    """O que entra quando se mexe nas parcelas desta conta.

    Conta com prazo (parcelamento, financiamento): tudo o que falta pagar.
    Conta fixa sem prazo (assinatura, mensalidade) com meses sem pagar: só os
    atrasados entram; a conta continua se repetindo normalmente, e o atraso
    vira parcelas à parte, para não pesar inteiro junto com o mês corrente.

    Conta fixa sem prazo em dia: entram os meses já lançados daqui em diante,
    como numa série com prazo (``sem_prazo_em_dia``).
    """
    serie = serie_do_titulo(titulo_id)
    if not (serie["e_fixa"] and not serie["tem_prazo"]):
        return {**serie, "so_atrasadas": False, "sem_prazo_em_dia": False}
    atrasadas = db.query(
        "SELECT * FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
        "   AND (competencia < ? OR vencimento < ?) ORDER BY competencia, vencimento",
        (serie["recorrencia_id"], mes_atual(), hoje_iso()))
    seguinte = db.query_one(
        "SELECT vencimento FROM titulo WHERE recorrencia_id = ? AND status = 'ABERTO'"
        "   AND competencia >= ? AND vencimento >= ? ORDER BY vencimento LIMIT 1",
        (serie["recorrencia_id"], mes_atual(), hoje_iso()))
    if not atrasadas:
        # Em dia: o que se refaz são os meses já lançados daqui em diante —
        # o acordo mudou (virou um parcelamento, mudou de valor) e a pessoa
        # diz em quantas vezes e por quanto. A repetição automática se encerra.
        return {**serie, "so_atrasadas": False, "sem_prazo_em_dia": True}
    return {
        **serie,
        "so_atrasadas": True,
        "sem_prazo_em_dia": False,
        "abertas": list(atrasadas),
        "quantas": len(atrasadas),
        "total": round(sum(float(t["valor"]) for t in atrasadas), 2),
        "primeira": atrasadas[0]["competencia"] if atrasadas else "",
        "ultima": atrasadas[-1]["competencia"] if atrasadas else "",
        # Sugestão de quando começar: junto com o próximo mês que ainda vai vencer.
        "proximo_vencimento": seguinte["vencimento"] if seguinte else hoje_iso(),
    }


def pode_reparcelar(titulo_id: int) -> tuple[bool, str]:
    """Dá para mexer nas parcelas desta conta? Quando não dá, por quê."""
    titulo = obter_titulo(titulo_id)
    if titulo is None:
        return False, "Conta não encontrada."
    if titulo["status"] != "ABERTO":
        return False, ("Esta conta já foi paga ou cancelada. Desfaça o pagamento antes"
                       " de mexer nas parcelas.")
    base = base_do_reparcelamento(titulo_id)
    if not base["abertas"]:
        return False, "Não há parcelas em aberto nesta conta."
    return True, ""


def reparcelar(titulo_id: int, parcelas: int, primeiro_vencimento: str,
               valor_total: float | None = None) -> dict:
    """Refaz o que falta pagar: em quantas vezes, a partir de quando, por quanto.

    Com ``parcelas = 1`` junta tudo num mês só — é o caso de quitar de uma vez.
    Com ``valor_total`` menor que a soma atual, registra o desconto combinado.

    As parcelas novas nascem soltas da conta fixa de origem, e a origem se
    encerra no mês anterior. É de propósito: renegociar é um acordo novo, e
    deixá-las presas à série antiga faria a geração automática recriar depois
    exatamente os meses que acabaram de ser substituídos.
    """
    pode, motivo = pode_reparcelar(titulo_id)
    if not pode:
        raise RegraNegocioError(motivo)
    if parcelas < 1 or parcelas > PARCELAS_MAXIMAS:
        raise RegraNegocioError(f"O número de parcelas deve ficar entre 1 e"
                                f" {PARCELAS_MAXIMAS}.")
    _validar_data(primeiro_vencimento)

    serie = base_do_reparcelamento(titulo_id)
    so_atrasadas = serie["so_atrasadas"]
    modelo = serie["titulo"]
    total = round(serie["total"] if valor_total is None else float(valor_total), 2)
    if total <= 0:
        raise RegraNegocioError("O total a pagar deve ser maior que zero.")

    base = date.fromisoformat(primeiro_vencimento)
    vencimentos = [somar_meses(base, n) for n in range(parcelas)]
    for aberta in serie["abertas"]:
        _garantir_periodo_aberto(aberta["vencimento"], "substituído")
    for vencimento in vencimentos:
        _garantir_periodo_aberto(vencimento.isoformat(), "lançado nesta data")

    # A sobra de centavos vai na primeira: quem paga prefere o arredondamento
    # para cima logo, e não uma última parcela diferente das outras.
    parcela = round(total / parcelas, 2)
    sobra = round(total - parcela * parcelas, 2)

    for aberta in serie["abertas"]:
        estornar_provisao(aberta["id"])

    with db.transaction() as conn:
        if so_atrasadas:
            # A conta continua se repetindo. Os meses atrasados não são apagados,
            # e sim cancelados com a marca do acordo: continuam existindo para a
            # geração automática não recriá-los, e ficam no histórico.
            for aberta in serie["abertas"]:
                conn.execute(
                    "UPDATE titulo SET status = 'CANCELADO',"
                    " observacao = TRIM(COALESCE(observacao, '') || ' ' || ?) WHERE id = ?",
                    (f"[atraso renegociado em {parcelas}x]", aberta["id"]))
        else:
            if serie["recorrencia_id"]:
                anterior = _mes_anterior(serie["primeira"])
                conn.execute("UPDATE recorrencia SET ativo = 0, fim = ? WHERE id = ?",
                             (anterior, serie["recorrencia_id"]))
            for aberta in serie["abertas"]:
                conn.execute("DELETE FROM titulo WHERE id = ?", (aberta["id"],))

        nome = f"{serie['nome']} — atrasado" if so_atrasadas else serie["nome"]
        criados = []
        for numero, vencimento in enumerate(vencimentos, start=1):
            valor = round(parcela + (sobra if numero == 1 else 0.0), 2)
            descricao = nome if parcelas == 1 else f"{nome} ({numero}/{parcelas})"
            criados.append(conn.execute(
                "INSERT INTO titulo (tipo, descricao, pessoa, valor, vencimento,"
                " competencia, conta_id, centro_custo_id, observacao, multa_pct,"
                " juros_mes_pct, conta_pagamento_id, pagamento_automatico)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (modelo["tipo"], descricao, modelo["pessoa"], valor,
                 vencimento.isoformat(), vencimento.isoformat()[:7], modelo["conta_id"],
                 modelo["centro_custo_id"], modelo["observacao"],
                 modelo["multa_pct"] or 0, modelo["juros_mes_pct"] or 0,
                 modelo["conta_pagamento_id"],
                 modelo["pagamento_automatico"] or 0)).lastrowid)

    return {
        "nome": serie["nome"],
        "so_atrasadas": so_atrasadas,
        "substituidas": serie["quantas"],
        "total_antes": serie["total"],
        "total_agora": total,
        "desconto": round(serie["total"] - total, 2),
        "parcelas": parcelas,
        "valor_parcela": parcela,
        "primeira_parcela": round(parcela + sobra, 2),
        "primeiro_vencimento": vencimentos[0].isoformat(),
        "ultimo_vencimento": vencimentos[-1].isoformat(),
        "ids": criados,
    }


def sugestoes_de_parcelamento(titulo_id: int) -> list[dict]:
    """Atalhos para o diálogo: as divisões que se escolheria de qualquer jeito."""
    serie = base_do_reparcelamento(titulo_id)
    if not serie["abertas"]:
        return []
    total = serie["total"]
    saida = []
    for quantas in dict.fromkeys([1, 2, 3, serie["quantas"], 6, 12]):
        if quantas < 1 or quantas > PARCELAS_MAXIMAS:
            continue
        saida.append({
            "parcelas": quantas,
            "valor": round(total / quantas, 2),
            "atual": quantas == serie["quantas"],
        })
    return saida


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


def _dia_anterior(iso: str) -> str:
    return (date.fromisoformat(iso) - timedelta(days=1)).isoformat()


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
def primeiro_mes_registrado() -> str | None:
    row = db.query_one("SELECT MIN(data) AS d FROM lancamento")
    return row["d"][:7] if row and row["d"] else None


def meses_do_historico(maximo: int | None = None) -> list[str]:
    """Todas as competências entre o primeiro registro e o mês atual, sem buracos."""
    inicio = primeiro_mes_registrado()
    if inicio is None:
        return []
    fim = mes_atual()
    if inicio > fim:
        fim = inicio
    meses, atual = [], inicio
    while atual <= fim:
        meses.append(atual)
        atual = _mes_seguinte(atual)
    return meses[-maximo:] if maximo else meses


def _fim_do_mes(competencia: str) -> str:
    ano, mes = (int(p) for p in competencia.split("-"))
    return date(ano, mes, _ultimo_dia(ano, mes)).isoformat()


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


def meses_de_compromisso(minimo: int = 6, maximo: int = 120) -> int:
    fim = ultimo_compromisso()
    if not fim:
        return minimo
    return max(minimo, min(meses_entre(mes_atual(), fim[:7]) + 1, maximo))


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


def meses_a_fechar() -> list[str]:
    """Meses que já terminaram e continuam abertos, do mais antigo ao mais novo."""
    resumo = resumo_fechamento()
    meses, atual = [], resumo["proximo"]
    while atual and atual <= resumo["ultimo_fechavel"]:
        meses.append(atual)
        atual = _mes_seguinte(atual)
    return meses


def lembrete_de_fechamento() -> dict:
    """O aviso de que há mês esperando para ser fechado.

    O fechamento só vale se acontecer: deixar para quando lembrar é o mesmo que
    não ter. Por isso o aviso é do próprio programa, aparece no mês seguinte e
    volta sempre, até o mês ser fechado ou o usuário dizer que não quer.
    """
    pendentes = meses_a_fechar()
    if not pendentes:
        return {"pendente": False, "meses": [], "quantos": 0, "primeiro": "",
                "nome": "", "lancamentos": 0, "ligado": lembrete_ligado()}
    primeiro = pendentes[0]
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM lancamento WHERE substr(data,1,7) <= ?", (primeiro,))
    return {
        "pendente": True,
        "meses": pendentes,
        "quantos": len(pendentes),
        "primeiro": primeiro,
        "nome": mes_nome(primeiro),
        "lancamentos": int(row["n"]) if row else 0,
        "ligado": lembrete_ligado(),
    }


def lembrete_ligado() -> bool:
    return db.get_config("lembrar_fechamento", "1") == "1"


def definir_lembrete(ligado: bool) -> None:
    db.set_config("lembrar_fechamento", "1" if ligado else "0")
    if ligado:
        db.set_config("fechamento_adiado_ate", "")


def adiar_lembrete(dias: int = 7) -> str:
    """'Depois' — o aviso cala por alguns dias e volta por conta própria."""
    volta = (date.today() + timedelta(days=max(1, dias))).isoformat()
    db.set_config("fechamento_adiado_ate", volta)
    return volta


def deve_lembrar_fechamento() -> bool:
    """Mostrar o aviso agora?"""
    if not lembrete_ligado():
        return False
    adiado = db.get_config("fechamento_adiado_ate", "")
    if adiado and hoje_iso() < adiado:
        return False
    return lembrete_de_fechamento()["pendente"]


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


# --------------------------------------------------------------------------- #
# Comprovantes
# --------------------------------------------------------------------------- #
# O arquivo vai para a pasta de comprovantes e o banco guarda só o cadastro:
# a cópia diária de segurança copia o .db, e enfiar PDFs lá dentro faria cada
# cópia crescer sem necessidade.
LIMITE_ANEXO_MB = 10
EXTENSOES_ANEXO = (
    ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".heic",
    ".txt", ".xml", ".csv", ".zip", ".ofx",
    ".doc", ".docx", ".xls", ".xlsx", ".odt", ".ods",
)


def _nome_seguro(nome: str) -> str:
    """Só o nome do arquivo, sem caminho e sem truques como ".." no meio."""
    nome = nome.replace("\\", "/").rsplit("/", 1)[-1]
    limpo = "".join(c if (c.isalnum() or c in " .-_") else "_" for c in nome)
    while ".." in limpo:
        limpo = limpo.replace("..", ".")
    return (limpo.strip(" .") or "comprovante")[:80]


def anexar_comprovante(lancamento_id: int, caminho, nome: str = "") -> int:
    """Guarda uma cópia do comprovante e amarra ao lançamento."""
    from pathlib import Path
    import shutil

    origem = Path(caminho)
    if not origem.is_file():
        raise RegraNegocioError("Arquivo não encontrado.")
    if origem.suffix.lower() not in EXTENSOES_ANEXO:
        raise RegraNegocioError(
            f"Tipo de arquivo não aceito ({origem.suffix or 'sem extensão'})."
            " Use PDF, imagem ou planilha.")
    tamanho = origem.stat().st_size
    if tamanho > LIMITE_ANEXO_MB * 1024 * 1024:
        raise RegraNegocioError(
            f"O arquivo tem {tamanho / 1048576:.1f} MB — o limite é {LIMITE_ANEXO_MB} MB.")
    lanc = db.query_one("SELECT data FROM lancamento WHERE id = ?", (lancamento_id,))
    if lanc is None:
        raise RegraNegocioError("Registro não encontrado.")

    config.ensure_dirs()
    pasta = config.ANEXO_DIR / lanc["data"][:4]
    pasta.mkdir(parents=True, exist_ok=True)
    nome = _nome_seguro(nome or origem.name)
    # Dois anexos no mesmo segundo colidiam e o segundo apagava o primeiro: o
    # sufixo garante um arquivo por anexo.
    carimbo = datetime.now().strftime("%Y%m%d%H%M%S")
    arquivo = f"{lancamento_id}_{carimbo}_{nome}"
    sufixo = 1
    while (pasta / arquivo).exists():
        arquivo = f"{lancamento_id}_{carimbo}_{sufixo}_{nome}"
        sufixo += 1
    shutil.copy2(origem, pasta / arquivo)

    return db.execute(
        "INSERT INTO lancamento_anexo (lancamento_id, nome, arquivo, tamanho, criado_em)"
        " VALUES (?,?,?,?,?)",
        (lancamento_id, nome, f"{lanc['data'][:4]}/{arquivo}", tamanho,
         datetime.now().isoformat(timespec="seconds")))


def listar_anexos(lancamento_id: int) -> list[dict]:
    return [{"id": r["id"], "nome": r["nome"], "arquivo": r["arquivo"],
             "tamanho": int(r["tamanho"]), "criado_em": r["criado_em"],
             "existe": (config.ANEXO_DIR / r["arquivo"]).is_file()}
            for r in db.query(
                "SELECT * FROM lancamento_anexo WHERE lancamento_id = ?"
                " ORDER BY id", (lancamento_id,))]


def caminho_do_anexo(anexo_id: int):
    row = db.query_one("SELECT arquivo FROM lancamento_anexo WHERE id = ?", (anexo_id,))
    if row is None:
        raise RegraNegocioError("Comprovante não encontrado.")
    caminho = config.ANEXO_DIR / row["arquivo"]
    if not caminho.is_file():
        raise RegraNegocioError(
            "O arquivo do comprovante não está mais na pasta de dados.\n\n"
            "Ele pode ter sido movido ou apagado por fora do programa.")
    return caminho


def remover_anexo(anexo_id: int) -> None:
    row = db.query_one("SELECT arquivo FROM lancamento_anexo WHERE id = ?", (anexo_id,))
    if row is None:
        return
    caminho = config.ANEXO_DIR / row["arquivo"]
    try:
        caminho.unlink()
    except OSError:
        pass            # o cadastro sai de qualquer forma
    db.execute("DELETE FROM lancamento_anexo WHERE id = ?", (anexo_id,))


def resumo_anexos() -> dict:
    row = db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT lancamento_id) AS registros,"
        " COALESCE(SUM(tamanho),0) AS bytes FROM lancamento_anexo")
    return {
        "total": int(row["n"] or 0),
        "registros": int(row["registros"] or 0),
        "bytes": int(row["bytes"] or 0),
        "mb": round(float(row["bytes"] or 0) / 1048576, 1),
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


# --------------------------------------------------------------------------- #
# Compras parceladas no cartão
# --------------------------------------------------------------------------- #
def criar_compra_parcelada(
    descricao: str,
    cartao_id: int,
    categoria_id: int,
    valor_total: float,
    parcelas: int,
    primeira_competencia: str,
    data_compra: str | None = None,
    centro_custo_id: int | None = None,
) -> int:
    """Distribui a compra pelas próximas faturas, uma parcela por mês."""
    descricao = descricao.strip()
    if not descricao:
        raise RegraNegocioError("Descreva a compra (ex.: Geladeira nova).")
    if valor_total <= 0:
        raise RegraNegocioError("O valor da compra deve ser maior que zero.")
    if parcelas < 1:
        raise RegraNegocioError("Informe em quantas vezes a compra foi feita.")
    cartao = obter_conta(cartao_id)
    if cartao is None or cartao["tipo"] != "PASSIVO":
        raise RegraNegocioError("Escolha o cartão de crédito usado na compra.")

    data_compra = data_compra or hoje_iso()
    valor_parcela = round(valor_total / parcelas, 2)
    compra_id = db.execute(
        "INSERT INTO compra_parcelada (descricao, cartao_id, categoria_id, valor_total,"
        " parcelas, valor_parcela, primeira, data_compra, centro_custo_id, criada_em)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (descricao, cartao_id, categoria_id, valor_total, parcelas, valor_parcela,
         primeira_competencia, data_compra, centro_custo_id,
         datetime.now().isoformat(timespec="seconds")))

    base = date.fromisoformat(f"{primeira_competencia}-01")
    dia_compra = date.fromisoformat(data_compra).day
    acumulado = 0.0
    for numero in range(1, parcelas + 1):
        # A última parcela absorve os centavos da divisão.
        valor = (round(valor_total - acumulado, 2) if numero == parcelas else valor_parcela)
        acumulado = round(acumulado + valor, 2)
        mes = somar_meses(base, numero - 1)
        data = _data_no_mes(mes, dia_compra)
        lancamento_id = salvar_lancamento(
            None, data.isoformat(),
            f"{descricao} ({numero}/{parcelas})",
            [Partida(categoria_id, "D", valor), Partida(cartao_id, "C", valor)],
            documento=f"PARC-{compra_id}", centro_custo_id=centro_custo_id, origem="PARCELA")
        db.execute("UPDATE lancamento SET compra_id = ? WHERE id = ?",
                   (compra_id, lancamento_id))
    return compra_id


def listar_compras_parceladas(apenas_ativas: bool = True) -> list[dict]:
    hoje = hoje_iso()
    saida = []
    for compra in db.query(
            "SELECT cp.*, ca.nome AS cartao, cat.nome AS categoria FROM compra_parcelada cp"
            " JOIN conta ca ON ca.id = cp.cartao_id JOIN conta cat ON cat.id = cp.categoria_id"
            " ORDER BY cp.data_compra DESC"):
        pagas = db.query_one(
            "SELECT COUNT(*) AS c, COALESCE(SUM(valor),0) AS t FROM lancamento"
            " WHERE compra_id = ? AND data <= ?", (compra["id"], hoje))
        falta = round(float(compra["valor_total"]) - float(pagas["t"]), 2)
        if apenas_ativas and falta <= CENTAVO:
            continue
        saida.append({
            "id": compra["id"],
            "descricao": compra["descricao"],
            "cartao": compra["cartao"],
            "categoria": compra["categoria"],
            "valor_total": float(compra["valor_total"]),
            "parcelas": int(compra["parcelas"]),
            "valor_parcela": float(compra["valor_parcela"]),
            "lancadas": int(pagas["c"]),
            "falta": max(falta, 0.0),
            "data_compra": compra["data_compra"],
        })
    return saida


def excluir_compra_parcelada(compra_id: int) -> int:
    """Remove as parcelas ainda não lançadas (futuras) e, se não sobrar nenhuma, a compra."""
    hoje = hoje_iso()
    with db.transaction() as conn:
        futuras = conn.execute("SELECT id FROM lancamento WHERE compra_id = ? AND data > ?",
                               (compra_id, hoje)).fetchall()
        for linha in futuras:
            _apagar_lancamento(conn, linha["id"], "compra parcelada cancelada")
        removidas = len(futuras)
        restantes = conn.execute("SELECT COUNT(*) AS c FROM lancamento WHERE compra_id = ?",
                                 (compra_id,)).fetchone()["c"]
        if not restantes:
            conn.execute("DELETE FROM compra_parcelada WHERE id = ?", (compra_id,))
    return removidas


def ajustar_compra_parcelada(compra_id: int, novo_total: float) -> int:
    """Muda o valor de uma compra parcelada preservando o que já foi faturado.

    As parcelas que já entraram numa fatura fechada não são tocadas — elas são
    história. O que sobra do novo total é dividido entre as parcelas seguintes.
    Devolve quantas parcelas foram recalculadas.
    """
    compra = db.query_one("SELECT * FROM compra_parcelada WHERE id = ?", (compra_id,))
    if compra is None:
        raise RegraNegocioError("Compra parcelada não encontrada.")
    if novo_total <= 0:
        raise RegraNegocioError("O novo valor total deve ser maior que zero.")

    corte = _ultimo_fechamento(compra["cartao_id"])
    lancamentos = db.query(
        "SELECT * FROM lancamento WHERE compra_id = ? ORDER BY data, id", (compra_id,))
    faturadas = [l for l in lancamentos if l["data"] <= corte]
    futuras = [l for l in lancamentos if l["data"] > corte]
    if not futuras:
        raise RegraNegocioError(
            "Todas as parcelas já entraram em faturas fechadas: não há o que alterar.")

    ja_cobrado = round(sum(float(l["valor"]) for l in faturadas), 2)
    restante = round(novo_total - ja_cobrado, 2)
    if restante <= 0:
        raise RegraNegocioError(
            f"As parcelas já faturadas somam {moeda(ja_cobrado)} — o novo total precisa"
            " ser maior que isso.")

    nova_parcela = round(restante / len(futuras), 2)
    acumulado = 0.0
    with db.transaction() as conn:
        for indice, lancamento in enumerate(futuras, start=1):
            valor = (round(restante - acumulado, 2) if indice == len(futuras)
                     else nova_parcela)
            acumulado = round(acumulado + valor, 2)
            _registrar_historico(conn, lancamento["id"], "ALTERADO",
                                 "valor da compra parcelada refeito")
            conn.execute("UPDATE lancamento SET valor = ?, alterado_em = ? WHERE id = ?",
                         (valor, datetime.now().isoformat(timespec="seconds"),
                          lancamento["id"]))
            conn.execute("UPDATE partida SET valor = ? WHERE lancamento_id = ?",
                         (valor, lancamento["id"]))
        conn.execute("UPDATE compra_parcelada SET valor_total = ?, valor_parcela = ?"
                     " WHERE id = ?", (novo_total, nova_parcela, compra_id))
    return len(futuras)


def _ultimo_fechamento(cartao_id: int) -> str:
    """Data da última fatura fechada — o que veio antes dela é intocável."""
    row = db.query_one("SELECT MAX(fechamento) AS f FROM fatura WHERE conta_id = ? AND fechada = 1",
                       (cartao_id,))
    return row["f"] if row and row["f"] else "1900-01-01"


def previsao_faturas(cartao_id: int, meses: int = 6) -> list[dict]:
    """As próximas faturas, com o que já está agendado para cair em cada uma.

    Junta as parcelas de compras já lançadas e as contas fixas que são pagas
    por este cartão. Serve para enxergar o mês em que o cartão aperta.
    """
    cartao = obter_conta(cartao_id)
    if cartao is None:
        raise RegraNegocioError("Cartão não encontrado.")
    dia_fechamento = int(cartao["dia_fechamento"] or 0)
    dia_vencimento = int(cartao["dia_vencimento"] or dia_fechamento or 0)

    hoje = date.today()
    corte = _ultimo_fechamento(cartao_id)
    saida = []
    for indice in range(meses):
        referencia = somar_meses(hoje, indice)
        competencia = referencia.strftime("%Y-%m")
        if dia_fechamento:
            fechamento = _data_no_mes(referencia, dia_fechamento)
            inicio = (date.fromisoformat(corte) + timedelta(days=1)).isoformat() \
                if indice == 0 else _data_no_mes(somar_meses(referencia, -1),
                                                 dia_fechamento).isoformat()
            base_venc = (fechamento if dia_vencimento > fechamento.day
                         else somar_meses(fechamento, 1))
            vencimento = _data_no_mes(base_venc, dia_vencimento).isoformat()
        else:   # sem ciclo definido: usa o mês cheio
            fechamento = _fim_do_mes_data(referencia)
            inicio = f"{competencia}-01"
            vencimento = fechamento.isoformat()
        if fechamento.isoformat() <= corte:
            continue

        parcelas = db.query_one(
            "SELECT COALESCE(SUM(p.valor),0) AS t FROM partida p"
            " JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE p.conta_id = ? AND p.tipo='C' AND l.compra_id IS NOT NULL"
            " AND l.data BETWEEN ? AND ?",
            (cartao_id, inicio, fechamento.isoformat()))["t"]
        avulsos = db.query_one(
            "SELECT COALESCE(SUM(p.valor),0) AS t FROM partida p"
            " JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE p.conta_id = ? AND p.tipo='C' AND l.compra_id IS NULL"
            " AND l.data BETWEEN ? AND ?",
            (cartao_id, inicio, fechamento.isoformat()))["t"]
        fixas = db.query_one(
            "SELECT COALESCE(SUM(valor),0) AS t FROM titulo"
            " WHERE conta_pagamento_id = ? AND status = 'ABERTO'"
            " AND vencimento BETWEEN ? AND ?",
            (cartao_id, inicio, fechamento.isoformat()))["t"]

        anterior = saldo_conta(cartao_id) if indice == 0 else 0.0
        parcelas, avulsos, fixas = (round(float(parcelas), 2), round(float(avulsos), 2),
                                    round(float(fixas), 2))
        saida.append({
            "mes": competencia,
            "nome": mes_nome(competencia),
            "fechamento": fechamento.isoformat(),
            "vencimento": vencimento,
            "saldo_atual": round(anterior, 2),
            "parcelas": parcelas,
            "outras_compras": avulsos,
            "contas_fixas": fixas,
            "previsto": round(anterior + parcelas + avulsos + fixas, 2),
        })
    return saida


def _fim_do_mes_data(referencia: date) -> date:
    return date(referencia.year, referencia.month,
                _ultimo_dia(referencia.year, referencia.month))


def comprometido_por_mes(cartao_id: int, meses: int = 6) -> list[dict]:
    """Quanto das próximas faturas já está tomado por parcelas."""
    hoje = date.today()
    saida = []
    for indice in range(meses):
        competencia = somar_meses(hoje, indice).strftime("%Y-%m")
        ano, mes = (int(p) for p in competencia.split("-"))
        row = db.query_one(
            "SELECT COALESCE(SUM(p.valor),0) AS t FROM partida p"
            " JOIN lancamento l ON l.id = p.lancamento_id"
            " WHERE p.conta_id = ? AND p.tipo='C' AND l.compra_id IS NOT NULL"
            " AND l.data BETWEEN ? AND ?",
            (cartao_id, f"{competencia}-01", date(ano, mes, _ultimo_dia(ano, mes)).isoformat()))
        saida.append({"mes": competencia, "nome": mes_nome(competencia),
                      "parcelas": round(float(row["t"]), 2)})
    return saida


def limite_do_cartao(conta_id: int) -> dict:
    """Limite, quanto já foi usado e quanto ainda dá para gastar.

    Cartão com limite garantido (o banco segura uma aplicação sua como garantia)
    não tem limite fixo: ele vale o que estiver aplicado na conta dada em
    garantia — se a aplicação render, o limite sobe junto.
    """
    conta = obter_conta(conta_id)
    garantia = obter_conta(conta["conta_garantia_id"]) if conta["conta_garantia_id"] else None
    if garantia is not None:
        limite = round(saldo_conta(garantia["id"]), 2)
    else:
        limite = round(float(conta["limite"] or 0), 2)
    usado = max(saldo_conta(conta_id), 0.0)
    return {"limite": limite, "usado": usado,
            "disponivel": round(limite - usado, 2) if limite else 0.0,
            "percentual": round(usado / limite * 100, 1) if limite else 0.0,
            "garantia_id": garantia["id"] if garantia is not None else None,
            "garantia_nome": garantia["nome"] if garantia is not None else ""}


def definir_garantia_cartao(cartao_id: int, conta_garantia_id: int | None) -> None:
    """Amarra (ou desamarra) a aplicação que garante o limite do cartão."""
    cartao = obter_conta(cartao_id)
    if cartao is None or cartao["tipo"] != "PASSIVO":
        raise RegraNegocioError("A garantia só vale para cartão de crédito.")
    if conta_garantia_id is not None:
        garantia = obter_conta(conta_garantia_id)
        if garantia is None or garantia["tipo"] != "ATIVO":
            raise RegraNegocioError("Escolha a aplicação que ficou em garantia.")
        if garantia["id"] == cartao["id"]:
            raise RegraNegocioError("Um cartão não pode garantir a si mesmo.")
    db.execute("UPDATE conta SET conta_garantia_id = ? WHERE id = ?",
               (conta_garantia_id, cartao_id))


def definir_conta_da_fatura(cartao_id: int, conta_pagamento_id: int | None) -> None:
    """De qual conta sai o dinheiro que paga a fatura deste cartão.

    Vale para as próximas faturas e também para as que já estão em aberto.
    """
    cartao = obter_conta(cartao_id)
    if cartao is None or cartao["tipo"] != "PASSIVO":
        raise RegraNegocioError("Escolha um cartão de crédito.")
    if conta_pagamento_id is not None:
        conta = obter_conta(conta_pagamento_id)
        if conta is None or conta["tipo"] != "ATIVO":
            raise RegraNegocioError("A fatura precisa ser paga por uma conta de dinheiro.")
    with db.transaction() as conn:
        conn.execute("UPDATE conta SET conta_pagamento_id = ? WHERE id = ?",
                     (conta_pagamento_id, cartao_id))
        conn.execute(
            "UPDATE titulo SET conta_pagamento_id = ? WHERE status = 'ABERTO'"
            " AND id IN (SELECT titulo_id FROM fatura WHERE conta_id = ?)",
            (conta_pagamento_id, cartao_id))


def definir_dados_do_cartao(conta_id: int, limite: float | None = None,
                            validade: str | None = None) -> None:
    """Grava o limite combinado e a validade impressa no cartão."""
    if obter_conta(conta_id) is None:
        raise RegraNegocioError("Cartão não encontrado.")
    if limite is not None:
        if limite < 0:
            raise RegraNegocioError("O limite não pode ser negativo.")
        db.execute("UPDATE conta SET limite = ? WHERE id = ?", (round(limite, 2), conta_id))
    if validade is not None:
        validade = validade.strip()
        if validade and not _validade_valida(validade):
            raise RegraNegocioError("Escreva a validade como MM/AAAA (ex.: 07/2030).")
        db.execute("UPDATE conta SET validade = ? WHERE id = ?", (validade, conta_id))


def _validade_valida(texto: str) -> bool:
    partes = texto.split("/")
    if len(partes) != 2 or not all(p.isdigit() for p in partes):
        return False
    mes, ano = int(partes[0]), int(partes[1])
    return 1 <= mes <= 12 and 2000 <= ano <= 2100


def cartao_vencido(validade: str, referencia: str | None = None) -> bool:
    """A validade impressa já passou?"""
    if not validade or not _validade_valida(validade):
        return False
    mes, ano = (int(p) for p in validade.split("/"))
    hoje = date.fromisoformat(referencia or hoje_iso())
    return (ano, mes) < (hoje.year, hoje.month)


def listar_cartoes() -> list[dict]:
    """Todos os cartões — de crédito e pré-pagos — com limite, fatura e validade."""
    saida = []
    for conta in listar_carteiras():
        rotulo = (conta["observacao"] or "").lower()
        # Cartão de crédito é a dívida com ciclo de fatura — empréstimo e
        # financiamento também são passivos, mas não entram nesta tela.
        credito = conta["tipo"] == "PASSIVO" and (
            "cartão" in rotulo or conta["dia_fechamento"] or conta["conta_garantia_id"]
            or conta["codigo"] == CODIGO_CARTAO_CREDITO)
        pre_pago = "pré-pago" in rotulo or conta["codigo"] == CODIGO_PRE_PAGO
        if not credito and not pre_pago:
            continue
        # As contas genéricas do plano padrão só aparecem depois de configuradas
        # ou usadas — senão a lista nasce com cartões que ninguém cadastrou.
        if (abs(saldo_conta(conta["id"])) < CENTAVO
                and not conta["dia_fechamento"] and not float(conta["limite"] or 0)
                and not conta["validade"] and not conta["conta_garantia_id"]
                and not db.query_one("SELECT 1 FROM partida WHERE conta_id = ? LIMIT 1",
                                     (conta["id"],))):
            continue

        limite = limite_do_cartao(conta["id"]) if credito else {}
        aberta = None
        if credito:
            aberta = db.query_one(
                "SELECT f.*, t.vencimento, t.valor, t.status FROM fatura f"
                " JOIN titulo t ON t.id = f.titulo_id"
                " WHERE f.conta_id = ? AND t.status = 'ABERTO'"
                " ORDER BY t.vencimento LIMIT 1", (conta["id"],))

        saida.append({
            "id": conta["id"],
            "nome": conta["nome"],
            "instituicao": conta["instituicao"] or "",
            "credito": credito,
            "tipo_texto": ("Pré-pago" if not credito
                           else "Saldo em garantia" if conta["conta_garantia_id"]
                           else "Crédito"),
            "saldo": round(saldo_conta(conta["id"]), 2),
            "limite": limite.get("limite", 0.0),
            "usado": limite.get("usado", 0.0),
            "disponivel": limite.get("disponivel", 0.0),
            "percentual": limite.get("percentual", 0.0),
            "garantia_id": limite.get("garantia_id"),
            "garantia_nome": limite.get("garantia_nome", ""),
            "dia_fechamento": conta["dia_fechamento"],
            "dia_vencimento": conta["dia_vencimento"],
            "juros_rotativo": float(conta["juros_rotativo"] or 0),
            "validade": conta["validade"] or "",
            "vencido": cartao_vencido(conta["validade"] or ""),
            "fatura_aberta": round(float(aberta["valor"]), 2) if aberta else 0.0,
            "fatura_vence": aberta["vencimento"] if aberta else None,
            "fatura_titulo_id": aberta["titulo_id"] if aberta else None,
            "gasto_desde_fechamento": _gasto_do_ciclo(conta) if credito else 0.0,
        })
    return saida


def _gasto_do_ciclo(cartao: db.sqlite3.Row) -> float:
    """Compras feitas depois do último fechamento — a fatura que ainda vai fechar."""
    ultima = db.query_one("SELECT MAX(fechamento) AS f FROM fatura WHERE conta_id = ? AND fechada = 1",
                          (cartao["id"],))
    inicio = (date.fromisoformat(ultima["f"]) + timedelta(days=1)).isoformat() \
        if ultima and ultima["f"] else "1900-01-01"
    row = db.query_one(
        "SELECT COALESCE(SUM(CASE WHEN p.tipo='C' THEN p.valor ELSE -p.valor END),0) AS t"
        " FROM partida p JOIN lancamento l ON l.id = p.lancamento_id"
        " WHERE p.conta_id = ? AND l.data >= ?", (cartao["id"], inicio))
    return round(max(float(row["t"]), 0.0), 2)


def resumo_cartoes() -> dict:
    cartoes = listar_cartoes()
    credito = [c for c in cartoes if c["credito"]]
    return {
        "cartoes": cartoes,
        "quantidade": len(cartoes),
        "limite_total": round(sum(c["limite"] for c in credito), 2),
        "usado_total": round(sum(c["usado"] for c in credito), 2),
        "livre_total": round(sum(c["disponivel"] for c in credito), 2),
        "fatura_aberta": round(sum(c["fatura_aberta"] for c in credito), 2),
        "saldo_pre_pago": round(sum(c["saldo"] for c in cartoes if not c["credito"]), 2),
        "vencidos": [c for c in cartoes if c["vencido"]],
    }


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
# O resultado da DRE (receitas − despesas) responde a uma pergunta boa, mas não
# é a pergunta do painel. Ele ignora o dinheiro que saiu para pagar dívida ou
# para virar aplicação, e por isso chegava a dizer que "sobrou" num mês em que a
# conta terminou vazia. Aqui o retrato é o do dinheiro: saldo no começo mais o
# que sobrou dá exatamente o saldo de hoje.
GRUPO_DO_FLUXO = "disponivel"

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

