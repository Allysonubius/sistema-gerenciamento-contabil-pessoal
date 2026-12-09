"""Tela inicial: os números mais importantes, em linguagem do dia a dia."""
from __future__ import annotations

import logging
import time
from tkinter import ttk

from app import db, services
from app.ui.theme import CORES
from app.ui.widgets import Cabecalho, Cartao, GraficoBarras, Paginacao, Tabela

INTERVALO_VIGIA_MS = 2000
RECARGA_PERIODICA_S = 300


class Dashboard(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app

        self.cabecalho = Cabecalho(
            self, "Início",
            "Um resumo rápido da sua situação financeira. Os valores se atualizam sozinhos"
            " a cada registro, em qualquer tela.")
        self.cabecalho.pack(fill="x")
        self.cabecalho.botao("Registrar entrada ou saída", self._novo_lancamento, "Primario.TButton")
        ttk.Separator(self).pack(fill="x")

        corpo = ttk.Frame(self, padding=(24, 20))
        corpo.pack(fill="both", expand=True)
        corpo.columnconfigure(0, weight=1)

        # --- cartões -----------------------------------------------------
        grade = ttk.Frame(corpo)
        grade.grid(row=0, column=0, sticky="ew")
        for coluna in range(4):
            grade.columnconfigure(coluna, weight=1, uniform="cartoes")

        self.cartoes: dict[str, Cartao] = {}
        definicoes = [
            ("disponivel", "Dinheiro que você tem hoje"),
            ("investido", "Aplicado em investimentos"),
            ("dividas", "Total que você deve"),
            ("patrimonio_liquido", "Seu patrimônio"),
            ("entrou_mes", "Entrou este mês"),
            ("saiu_mes", "Saiu este mês"),
            ("sobrou_mes", "Sobrou este mês"),
            ("previsto", "Previsão para o fim do mês"),
            ("a_pagar_30", "Contas a pagar neste mês"),
            ("a_receber_30", "Você tem a receber neste mês"),
            ("orcamento", "Orçamento do mês"),
            ("poupanca", "Poupança deste mês"),
        ]
        for indice, (chave, rotulo) in enumerate(definicoes):
            cartao = Cartao(grade, rotulo)
            cartao.grid(row=indice // 4, column=indice % 4, sticky="ew", padx=6, pady=6)
            self.cartoes[chave] = cartao

        # --- gráfico e categorias ---------------------------------------
        meio = ttk.Frame(corpo)
        meio.grid(row=1, column=0, sticky="nsew", pady=(14, 0))
        meio.columnconfigure(0, weight=3)
        meio.columnconfigure(1, weight=2)
        meio.rowconfigure(0, weight=1)

        quadro_grafico = ttk.Frame(meio, style="Superficie.TFrame", padding=16)
        quadro_grafico.configure(relief="solid", borderwidth=1)
        quadro_grafico.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        ttk.Label(quadro_grafico, text="O que entrou e o que saiu, mês a mês",
                  style="SecaoSuperficie.TLabel").pack(anchor="w")
        ttk.Label(quadro_grafico, text="Barras verdes são recebimentos; vermelhas são gastos.",
                  style="DicaSuperficie.TLabel").pack(anchor="w", pady=(2, 8))
        self.grafico = GraficoBarras(quadro_grafico, altura=140)
        self.grafico.pack(fill="both", expand=True)

        quadro_cat = ttk.Frame(meio, style="Superficie.TFrame", padding=16)
        quadro_cat.configure(relief="solid", borderwidth=1)
        quadro_cat.grid(row=0, column=1, sticky="nsew")
        ttk.Label(quadro_cat, text="Onde seu dinheiro foi este mês",
                  style="SecaoSuperficie.TLabel").pack(anchor="w")
        ttk.Label(quadro_cat, text="Seus maiores gastos, do maior para o menor.",
                  style="DicaSuperficie.TLabel").pack(anchor="w", pady=(2, 8))
        self.tab_categorias = Tabela(quadro_cat, [
            ("categoria", "Tipo de gasto", 150, "w"),
            ("valor", "Valor", 100, "e"),
            ("perc", "Do total", 70, "e"),
        ], largura_livre=True, altura=5)
        self.tab_categorias.definir_texto_vazio("Nenhum gasto registrado neste mês.")
        self.tab_categorias.pack(fill="both", expand=True)
        self.pag_categorias = Paginacao(quadro_cat, self._desenhar_categorias,
                                        nome_itens="categorias")
        self.pag_categorias.pack(fill="x", pady=(8, 0))

        # Atualização sozinha: a cada 2 segundos, enquanto o Início está à vista,
        # confere se o banco mudou (o contador de alterações da conexão é uma
        # leitura sem custo) e, se mudou, recarrega. A cada 5 minutos recarrega
        # de qualquer jeito, para o que depende do relógio — dias de atraso,
        # o mês que virou — também andar.
        self._marca_banco: int | None = None
        self._ultima_carga = 0.0
        self.after(INTERVALO_VIGIA_MS, self._vigiar)


    # ------------------------------------------------------------------ #
    def _novo_lancamento(self) -> None:
        self.app._atalho_novo_lancamento()

    def _vigiar(self) -> None:
        try:
            if self.winfo_exists() and self.winfo_ismapped():
                marca = db.get_connection().total_changes
                velha = time.monotonic() - self._ultima_carga > RECARGA_PERIODICA_S
                if marca != self._marca_banco or velha:
                    self.recarregar()
        except Exception:  # pragma: no cover - a vigia nunca derruba a janela
            logging.exception("Falha ao atualizar o Início")
        finally:
            if self.winfo_exists():
                self.after(INTERVALO_VIGIA_MS, self._vigiar)

    def recarregar(self) -> None:
        resumo = services.resumo_dashboard()

        def cor(valor: float) -> str:
            return CORES["sucesso"] if valor >= 0 else CORES["perigo"]

        contas = resumo["contas"]
        quantas = sum(1 for c in contas if c["grupo"] == "disponivel")
        outros = resumo["outros_saldos"]
        self.cartoes["disponivel"].atualizar(
            services.moeda(resumo["disponivel"]), CORES["texto"],
            f"só contas de dinheiro ({quantas})"
            + (f" · outros saldos {services.moeda(outros)}" if outros > 0.005 else ""),
            CORES["primaria"])

        investido = resumo["investido"]
        inv = resumo["investimentos"]
        self.cartoes["investido"].atualizar(
            services.moeda(investido),
            CORES["texto"] if investido > 0.005 else CORES["texto_suave"],
            (f"rendeu {services.moeda(inv['rendimento'])} · {inv['rentabilidade']:.2f}%"
             if investido > 0.005 else "não entra no dinheiro disponível"),
            CORES["primaria"])

        total_dividas = resumo["total_dividas"]
        self.cartoes["dividas"].atualizar(
            services.moeda(total_dividas),
            CORES["perigo"] if total_dividas > 0.005 else CORES["sucesso"],
            (f"cartões: {services.moeda(resumo['divida_cartoes'])}" if total_dividas > 0.005
             else "você não deve nada"),
            CORES["perigo"] if total_dividas > 0.005 else CORES["sucesso"])

        previsao = resumo["previsao"]
        previsto = previsao["previsto"]
        negativas = previsao["contas_negativas"]
        indefinido = previsao["sem_conta_pagar"]
        if negativas:
            nota = "falta em: " + ", ".join(c["nome"] for c in negativas[:2])
        elif indefinido > 0.005:
            nota = f"fora {services.moeda(indefinido)} sem conta definida"
        else:
            nota = "cada conta pagando o que sai dela"
        self.cartoes["previsto"].atualizar(
            services.moeda(previsto),
            CORES["perigo"] if negativas else cor(previsto), nota,
            CORES["perigo"] if negativas else CORES["primaria"])

        # Os três cartões do mês falam de dinheiro, não de competência: o que
        # entrou nas contas, o que saiu delas e a diferença. Assim o número
        # fecha com o saldo — antes dizia que havia sobrado 459,48 num mês que
        # terminou com 8,99 na conta.
        fluxo = resumo["fluxo"]
        sobrou = fluxo["sobrou"]
        self.cartoes["sobrou_mes"].atualizar(
            services.moeda(sobrou), cor(sobrou),
            f"você tinha {services.moeda(fluxo['saldo_inicial'])}"
            f" e tem {services.moeda(fluxo['saldo_final'])} hoje")

        def comparacao(variacao: float | None, para_gasto: bool) -> str:
            if variacao is None:
                return "sem comparação com o mês passado"
            if abs(variacao) < 0.5:
                return "igual ao mês passado"
            palavra = "a mais" if variacao > 0 else "a menos"
            return f"{abs(variacao):.0f}% {palavra} que no mês passado"

        # Quando tudo foi recebimento e gasto comum, o mais útil é comparar com
        # o mês passado. Quando parte do dinheiro saiu para pagar dívida ou
        # virar aplicação, o útil é dizer isso: é o que explica a diferença
        # entre o que se gastou e o que sobrou.
        def nota(parcelas: dict, comum: str, variacao: float | None,
                 para_gasto: bool) -> str:
            if set(parcelas) - {comum}:
                return services.detalhe_do_fluxo(parcelas)
            return comparacao(variacao, para_gasto)

        self.cartoes["entrou_mes"].atualizar(
            services.moeda(fluxo["entrou"]), CORES["sucesso"],
            nota(fluxo["entradas"], "recebimentos", resumo["var_receitas"], False))
        self.cartoes["saiu_mes"].atualizar(
            services.moeda(fluxo["saiu"]), CORES["perigo"],
            nota(fluxo["saidas"], "gastos", resumo["var_despesas"], True))

        vencidos_p = resumo["vencidos_pagar"]
        self.cartoes["a_pagar_30"].atualizar(
            services.moeda(resumo["a_pagar_30"]),
            CORES["alerta"] if vencidos_p else CORES["texto"],
            f"já venceram: {services.moeda(vencidos_p)}" if vencidos_p else "nada atrasado",
            CORES["alerta"] if vencidos_p else CORES["primaria"])

        self.cartoes["a_receber_30"].atualizar(
            services.moeda(resumo["a_receber_30"]), CORES["sucesso"],
            f"atrasados: {services.moeda(resumo['vencidos_receber'])}"
            if resumo["vencidos_receber"] else "nada atrasado")

        self.cartoes["patrimonio_liquido"].atualizar(
            services.moeda(resumo["patrimonio_liquido"]), cor(resumo["patrimonio_liquido"]),
            f"tem {services.moeda(resumo['total_ativo'])}"
            f" · deve {services.moeda(resumo['total_passivo'])}")

        previsto = resumo["orcamento_previsto"]
        if previsto > 0.005:
            percentual = resumo["orcamento_percentual"]
            cor_orcamento = (CORES["sucesso"] if percentual < 80
                             else CORES["alerta"] if percentual <= 100 else CORES["perigo"])
            nota = f"de {services.moeda(previsto)} planejados"
            if resumo["categorias_estouradas"]:
                nota += f" · {resumo['categorias_estouradas']} estourada(s)"
            self.cartoes["orcamento"].atualizar(
                f"{percentual:.0f}%", cor_orcamento, nota, cor_orcamento)
        else:
            self.cartoes["orcamento"].atualizar(
                "—", CORES["texto_suave"],
                "defina seus tetos na tela Orçamento", CORES["texto_suave"])

        # Guardar não é o que sobra depois de gastar: é uma fatia do que entrou.
        # O cartão compara as duas coisas antes de o mês acabar.
        poupanca = resumo["poupanca"]
        if poupanca["situacao"] == "sem_renda":
            self.cartoes["poupanca"].atualizar(
                "—", CORES["texto_suave"],
                "a meta aparece quando o dinheiro entrar", CORES["texto_suave"])
        else:
            cores_poupanca = {"em_dia": CORES["sucesso"], "parcial": CORES["alerta"],
                              "nada": CORES["perigo"]}
            tom = cores_poupanca[poupanca["situacao"]]
            if poupanca["situacao"] == "em_dia":
                nota = (f"{poupanca['do_que_entrou']:.0f}% do que entrou"
                        f"  ·  meta {poupanca['percentual_meta']:.0f}%")
            else:
                nota = (f"faltam {services.moeda(poupanca['falta'])} para"
                        f" os {poupanca['percentual_meta']:.0f}% do que entrou")
            self.cartoes["poupanca"].atualizar(
                services.moeda(poupanca["guardado"]), tom, nota, tom)


        self.grafico.definir_dados(services.fluxo_mensal(12))

        categorias = services.despesas_por_categoria(
            services.primeiro_dia_mes(), services.ultimo_dia_mes())
        self._total_categorias = sum(c["total"] for c in categorias) or 1.0
        self.pag_categorias.definir(categorias)

        # O próprio recarregar pode gravar (contas fixas geradas, faturas):
        # a marca é tirada depois, para não recarregar de novo à toa.
        self._marca_banco = db.get_connection().total_changes
        self._ultima_carga = time.monotonic()

    # ------------------------------------------------------------------ #
    def _desenhar_categorias(self, categorias: list) -> None:
        total = getattr(self, "_total_categorias", 1.0)
        self.tab_categorias.limpar()
        for item in categorias:
            self.tab_categorias.inserir(
                (item["nome"], services.moeda(item["total"]),
                 f"{item['total'] / total * 100:.0f}%"))
        self.tab_categorias.finalizar()
