"""Planejamento: quanto posso gastar em cada coisa e objetivos de poupança."""
from __future__ import annotations

import tkinter as tk
from datetime import date
from tkinter import ttk

from app import services
from app.ui import perguntas
from app.ui.theme import CORES, FONTE
from app.ui.widgets import (Cabecalho, CampoData, CampoValor, SeletorConta,
                            Tabela, centralizar)


class Orcamento(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.competencia = services.mes_atual()

        self.cabecalho = Cabecalho(
            self, "Orçamento",
            "Defina quanto pretende gastar em cada categoria e acompanhe o quanto já foi.")
        self.cabecalho.pack(fill="x")
        self.cabecalho.botao("Definir teto", self.definir, "Primario.TButton")
        # Um botão só. "Sugerir pelo histórico" e "Aplicar plano enxuto"
        # partiam do mesmo histórico e chegavam a números diferentes: um
        # copiava o gasto típico, o outro o cortava para caber na renda. Dois
        # caminhos para a mesma pergunta só servem para a pessoa escolher
        # errado.
        self.cabecalho.botao("Montar orçamento pelo histórico", self.aplicar_plano,
                             "Primario.TButton")
        self.cabecalho.botao("Poupança do mês", self.abrir_poupanca)
        self.cabecalho.botao("Meus objetivos", self.abrir_metas)
        ttk.Separator(self).pack(fill="x")

        corpo = ttk.Frame(self, padding=(24, 18))
        corpo.pack(fill="both", expand=True)
        corpo.columnconfigure(0, weight=1)
        corpo.rowconfigure(2, weight=1)

        # --- mês e resumo -------------------------------------------------
        topo = ttk.Frame(corpo, style="Superficie.TFrame", padding=14)
        topo.configure(relief="solid", borderwidth=1)
        topo.grid(row=0, column=0, sticky="ew")

        navegacao = ttk.Frame(topo, style="Superficie.TFrame")
        navegacao.pack(side="left")
        ttk.Button(navegacao, text="◀", width=3, takefocus=False,
                   command=lambda: self.mudar_mes(-1)).pack(side="left")
        self.lbl_mes = ttk.Label(navegacao, style="SecaoSuperficie.TLabel", width=20,
                                 anchor="center")
        self.lbl_mes.pack(side="left", padx=8)
        ttk.Button(navegacao, text="▶", width=3, takefocus=False,
                   command=lambda: self.mudar_mes(1)).pack(side="left")
        ttk.Button(navegacao, text="Mês atual", takefocus=False,
                   command=self.mes_atual).pack(side="left", padx=12)

        self.lbl_resumo = ttk.Label(topo, style="Total.TLabel", background=CORES["superficie"])
        self.lbl_resumo.pack(side="right")

        # --- barra geral --------------------------------------------------
        barra = ttk.Frame(corpo, style="Superficie.TFrame", padding=14)
        barra.configure(relief="solid", borderwidth=1)
        barra.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        self.canvas_barra = tk.Canvas(barra, height=34, bg=CORES["superficie"],
                                      highlightthickness=0)
        self.canvas_barra.pack(fill="x")
        self.canvas_barra.bind("<Configure>", lambda _e: self._desenhar_barra())
        self.lbl_aviso = ttk.Label(barra, style="DicaSuperficie.TLabel", justify="left")
        self.lbl_aviso.pack(anchor="w", pady=(8, 0))
        self._dados_barra = (0.0, 0.0)

        self.tabela = Tabela(corpo, [
            ("nome", "Categoria", 200, "w"),
            ("teto", "Posso gastar", 115, "e"),
            ("gasto", "Já gastei", 105, "e"),
            ("pct_gasto", "% do que recebo", 115, "center"),
            ("comprometido", "Já tem dono", 105, "e"),
            ("barra", "Consumo", 130, "w"),
            ("restante", "Sobra livre", 110, "e"),
            ("dia", "Por dia até o fim", 120, "e"),
            ("projecao", "Deve fechar em", 120, "e"),
            ("base", "Base (3 meses)", 120, "e"),
            ("sugerido", "Devia gastar", 110, "e"),
            ("excesso", "Passou do orçamento", 155, "e"),
        ], on_duplo_clique=lambda _i: self.definir(), largura_livre=True, altura=8)
        self.tabela.definir_texto_vazio(
            "Nenhuma categoria com teto ou gasto neste mês. Clique em 'Montar"
            " orçamento pelo histórico' para começar.")
        self.tabela.grid(row=2, column=0, sticky="nsew", pady=(12, 0))

        ttk.Label(corpo, text="Clique duas vezes em uma categoria para mudar o teto. O teto vale"
                              " para todos os meses, salvo se você ajustar só este."
                              "  ·  A base é o que a categoria costuma consumir nos três"
                              " meses fechados mais recentes.",
                  style="Dica.TLabel").grid(row=3, column=0, sticky="w", pady=(8, 0))

    # ------------------------------------------------------------------ #
    def mudar_mes(self, passos: int) -> None:
        base = date.fromisoformat(f"{self.competencia}-01")
        self.competencia = services.somar_meses(base, passos).strftime("%Y-%m")
        self.recarregar()

    def mes_atual(self) -> None:
        self.competencia = services.mes_atual()
        self.recarregar()

    def recarregar(self) -> None:
        self.lbl_mes.configure(text=services.mes_nome(self.competencia).capitalize())
        resumo = services.resumo_orcamento(self.competencia)

        # O mês contra o orçamento em vigor, calculado num lugar só: o teto que
        # a pessoa definiu ou, onde ela não definiu nada, o que o histórico
        # propõe. A tela e o recado contam a mesma história porque leem a mesma
        # conta.
        controle = services.controle_de_gastos(self.competencia)
        plano = controle["plano"]
        sugestoes = {l["conta_id"]: l for l in plano["categorias"]}

        self.tabela.limpar()
        for linha in controle["categorias"]:
            if linha["teto"] > 0:
                # A barra considera o que já tem dono: é o consumo real do teto.
                consumo = self._barrinha(linha["percentual_com_comprometido"])
                teto = services.moeda(linha["teto"]) + (" *" if linha["ajuste_do_mes"] else "")
                restante = services.moeda(linha["livre"])
                por_dia = (services.moeda(linha["por_dia_restante"])
                           if linha["por_dia_restante"] else "—")
            else:
                consumo, teto, restante, por_dia = "sem teto", "—", "—", "—"

            if linha["base"] > 0.005:
                base = services.moeda(linha["base"])
                if linha["estouros_anteriores"]:
                    base += f"  (estourou {linha['estouros_anteriores']}x)"
            else:
                base = "—"

            if linha["vai_passar_da_base"]:
                excesso = "vai passar"
            else:
                excesso = "—"

            tags: tuple[str, ...] = ()
            if linha["estourou"]:
                tags = ("negativo",)
            elif linha["risco"] or linha["vai_passar_da_base"]:
                tags = ("destaque",)

            sugestao = sugestoes.get(linha["conta_id"])
            if sugestao and sugestao["sugerido"] > 0.005:
                sugerido = services.moeda(sugestao["sugerido"])
                # Teto bem acima do que o plano pede: a linha merece atenção.
                if not tags and sugestao["corte"] > 0.005 and linha["teto"] > 0:
                    tags = ("destaque",)
            else:
                sugerido = "—"

            # Quanto desta categoria pesa no que entra. É a fatia que compara
            # categorias de tamanhos diferentes: cem reais a mais pesam de um
            # jeito em quem ganha mil e de outro em quem ganha dez mil.
            pct_gasto = (f"{linha['percentual_gasto_renda']:.1f}%"
                         if linha["percentual_gasto_renda"] else "—")
            if linha["extrapolou"]:
                excesso = ("+" + services.moeda(linha["excesso"])
                           + f"  ·  {linha['percentual_excesso_renda']:.1f}%")
                tags = ("negativo",)

            self.tabela.inserir(
                (linha["nome"], teto, services.moeda(linha["gasto"]), pct_gasto,
                 services.moeda(linha["comprometido"]) if linha["comprometido"] else "—",
                 consumo, restante, por_dia,
                 services.moeda(linha["projecao"]) if linha["projecao"] else "—",
                 base, sugerido, excesso),
                iid=linha["conta_id"], tags=tags)
        self.tabela.finalizar()

        livre = resumo["livre"]
        self.lbl_resumo.configure(
            text=f"Planejado: {services.moeda(resumo['previsto'])}   ·   "
                 f"Gasto: {services.moeda(resumo['gasto'])}   ·   "
                 f"Já tem dono: {services.moeda(resumo['comprometido'])}   ·   "
                 f"{'Livre' if livre >= 0 else 'Passei do planejado em'}:"
                 f" {services.moeda(abs(livre))}",
            foreground=CORES["sucesso"] if livre >= 0 else CORES["perigo"])

        avisos = []
        referencia = resumo["renda_referencia"]
        if referencia["origem"] == "historico":
            avisos.append(
                f"Ainda entraram {services.moeda(referencia['do_mes'])} neste mês, mas"
                f" costumam entrar {services.moeda(referencia['tipica'])}"
                f" (pelos últimos {referencia['meses_tipica']} meses). O orçamento está"
                " planejado por esse valor — planejar pelo que já caiu cortaria tudo"
                " para caber num salário que ainda vai chegar.")
        renda = resumo["renda"]
        if renda["total"] > 0.005:
            sobra = resumo["sobra_prevista"]
            futuro = self.competencia > services.mes_atual()
            linha = (f"Entram {services.moeda(renda['total'])} neste mês"
                     f" ({services.moeda(renda['recebido'])} já na conta).")
            if futuro:
                # Mês que não começou não tem ritmo: só o que já está agendado.
                linha += (f" Já agendados: {services.moeda(resumo['comprometido'])}."
                          f" Planejando gastar {services.moeda(resumo['previsto'])}"
                          f" ({resumo['percentual_da_renda']:.0f}% do que entra).")
            else:
                linha += (f" Já saíram {services.moeda(resumo['gasto_total'])} e"
                          f" {services.moeda(resumo['comprometido'])} têm dono.")
                if resumo["limite_ate_o_fim"] > 0.005:
                    linha += (" Para fechar o mês no azul, dá para gastar no máximo"
                              f" {services.moeda(resumo['limite_ate_o_fim'])} até o fim.")
                else:
                    linha += (" O que entra neste mês já acabou: qualquer gasto novo"
                              " sai do que você tinha guardado.")
                if sobra < -0.005:
                    linha += (f" No ritmo atual o mês fecha com"
                              f" {services.moeda(abs(sobra))} a descoberto.")
            avisos.append(linha)

        if resumo["acima_da_base"]:
            nomes = ", ".join(f"{l['nome']} +{services.moeda(l['excesso_sobre_base'])}"
                              for l in resumo["acima_da_base"][:4])
            avisos.append(
                f"Passou do que costuma gastar em {len(resumo['acima_da_base'])}"
                f" categoria(s), somando {services.moeda(resumo['excesso_sobre_base'])}:"
                f" {nomes}.")
        if resumo["vao_passar_da_base"]:
            avisos.append("No ritmo de agora vai passar da base em: "
                          + ", ".join(l["nome"] for l in resumo["vao_passar_da_base"][:4]))

        if controle["extrapoladas"]:
            nomes = ", ".join(
                f"{l['nome']} +{services.moeda(l['excesso'])}"
                f" ({l['percentual_excesso_renda']:.1f}% do que recebo)"
                for l in controle["extrapoladas"][:4])
            avisos.append(
                f"Passou do orçamento em {len(controle['extrapoladas'])} categoria(s),"
                f" somando {services.moeda(controle['total_extrapolado'])}"
                f" — {controle['percentual_extrapolado']:.1f}% do que recebo: {nomes}.")

        if plano["total_sugerido"] > 0.005:
            texto = (f"Orçamento pelos três meses fechados:"
                     f" {services.moeda(plano['total_sugerido'])}"
                     f" ({plano['percentual_da_renda']:.0f}% do que entra) —"
                     f" {services.moeda(plano['total_fixo'])} já são contas fixas."
                     f" Sobrariam {services.moeda(plano['sobra'])}.")
            if plano["aperta"]:
                texto += (" Nem o mínimo cabe no que entra: os valores variáveis foram"
                          " cortados na mesma proporção.")
            avisos.append(texto)
        if resumo["estouradas"]:
            avisos.append("Estourou o teto em: "
                          + ", ".join(l["nome"] for l in resumo["estouradas"][:4]))
        if resumo["em_risco"]:
            avisos.append("Contando o que já tem dono, vai estourar: "
                          + ", ".join(l["nome"] for l in resumo["em_risco"][:4]))
        if resumo["sem_teto_relevantes"]:
            nomes = ", ".join(l["nome"] for l in resumo["sem_teto_relevantes"][:4])
            avisos.append(f"{services.moeda(resumo['sem_teto'])} em categorias sem teto"
                          f" ({nomes}) — clique duas vezes para definir um.")
        self.lbl_aviso.configure(
            text="\n".join(avisos) or "Tudo dentro do planejado até aqui.",
            foreground=CORES["perigo"] if resumo["estouradas"] or resumo["acima_da_base"]
            else CORES["texto_suave"])

        self._dados_barra = (resumo["previsto"], resumo["gasto"])
        self._desenhar_barra()

    @staticmethod
    def _barrinha(percentual: float) -> str:
        cheios = min(int(round(percentual / 10)), 10)
        return "█" * cheios + "░" * (10 - cheios) + f" {percentual:.0f}%"

    def _desenhar_barra(self) -> None:
        canvas = self.canvas_barra
        canvas.delete("all")
        largura = canvas.winfo_width()
        if largura < 50:
            return
        previsto, gasto = self._dados_barra
        canvas.create_rectangle(0, 8, largura, 30, fill=CORES["superficie_suave"], outline="")
        if previsto <= 0:
            canvas.create_text(largura / 2, 19, text="Nenhum teto definido ainda",
                               fill=CORES["texto_suave"], font=(FONTE, 9))
            return
        fracao = min(gasto / previsto, 1.0)
        cor = (CORES["sucesso"] if fracao < 0.8
               else CORES["alerta"] if fracao <= 1.0 else CORES["perigo"])
        if gasto > previsto:
            cor = CORES["perigo"]
        canvas.create_rectangle(0, 8, largura * fracao, 30, fill=cor, outline="")
        canvas.create_text(8, 19, anchor="w", font=(FONTE, 9, "bold"), fill="#ffffff"
                           if fracao > 0.15 else CORES["texto"],
                           text=f"{gasto / previsto * 100:.0f}% do orçamento do mês")

    # ------------------------------------------------------------------ #
    def definir(self) -> None:
        item = self.tabela.selecionado()
        DialogoTeto(self, int(item) if item else None, self.competencia, self.recarregar)

    def aplicar_plano(self) -> None:
        """Grava os tetos do orçamento montado a partir do histórico."""
        plano = services.plano_sugerido(self.competencia)
        if not plano["categorias"]:
            perguntas.avisar(
                self, "Sem histórico ainda",
                "Ainda não há meses fechados com gasto registrado para montar um"
                " orçamento. Depois de um mês de uso, este botão passa a funcionar.")
            return
        referencia = plano["renda_referencia"]
        maiores = "\n".join(f"   · {l['nome']}: {services.moeda(l['sugerido'])}"
                            f" ({l['percentual_renda']:.1f}% do que recebo)"
                            for l in plano["categorias"][:5])
        de_onde = ("o que você costuma receber" if referencia["origem"] == "historico"
                   else "o que entra neste mês")
        detalhe = (
            f"Renda de referência: {services.moeda(plano['renda'])} — {de_onde}.\n\n"
            f"Teto proposto para o mês: {services.moeda(plano['total_sugerido'])}"
            f" ({plano['percentual_da_renda']:.0f}% do que recebo), sobrando"
            f" {services.moeda(plano['sobra'])}.\n"
            f"Destes, {services.moeda(plano['total_fixo'])} já são contas fixas"
            " — isso é piso, não escolha.\n\n"
            f"Maiores tetos:\n{maiores}")
        if plano["aperta"]:
            detalhe += ("\n\nNem o mínimo histórico cabe no que você recebe. Os valores"
                        " variáveis foram cortados na mesma proporção, e o buraco é"
                        " estrutural: não se resolve escolhendo melhor dentro do mês.")
        escolha = perguntas.escolher(
            self, "Montar orçamento pelo histórico",
            "O teto de cada categoria passa a ser o mês mais barato dela nos três meses"
            " fechados mais recentes. Não é um valor inventado para apertar — é um gasto"
            " que já aconteceu, logo cabe.",
            [("Não mudar nada", "Os tetos atuais ficam como estão.", "nada"),
             ("Montar o orçamento",
              "Os tetos atuais são substituídos. Dá para ajustar um a um depois.",
              "sim")],
            detalhe=detalhe)
        if escolha != "sim":
            return
        quantas = services.aplicar_plano_sugerido(self.competencia)
        self.recarregar()
        perguntas.avisar(self, "Pronto", f"{quantas} categoria(s) com teto novo."
                                         " Ajuste o que quiser clicando duas vezes.")

    def abrir_metas(self) -> None:
        JanelaMetas(self, self.recarregar)

    def abrir_poupanca(self) -> None:
        JanelaPoupanca(self, self._apos_poupanca)

    def _apos_poupanca(self) -> None:
        self.recarregar()
        self.app.atualizar_dependentes()


# --------------------------------------------------------------------------- #
class DialogoTeto(tk.Toplevel):
    def __init__(self, master, conta_id: int | None, competencia: str, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.competencia = competencia
        self.ao_salvar = ao_salvar
        self.title("Teto de gasto")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Quanto pretendo gastar?", bg=CORES["superficie"], fg=CORES["texto"],
                 font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="Um limite mensal para a categoria. O sistema avisa quando você"
                            " estiver perto ou passar dele.",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 10),
                 anchor="w", justify="left").pack(fill="x", pady=(2, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        ttk.Label(corpo, text="Categoria", style="Campo.TLabel").grid(row=0, column=0, sticky="w")
        self.sel_conta = SeletorConta(corpo, tipos=("DESPESA",), width=48)
        self.sel_conta.set_conta_id(conta_id)
        self.sel_conta.grid(row=1, column=0, columnspan=2, sticky="w", pady=(4, 6))
        self.sel_conta.bind("<<ComboboxSelected>>", lambda _e: self._mostrar_media())

        self.lbl_media = ttk.Label(corpo, style="Dica.TLabel")
        self.lbl_media.grid(row=2, column=0, columnspan=2, sticky="w", pady=(0, 14))

        ttk.Label(corpo, text="Posso gastar por mês (R$)", style="Campo.TLabel").grid(
            row=3, column=0, sticky="w")
        self.cp_valor = CampoValor(corpo, width=16)
        self.cp_valor.grid(row=4, column=0, sticky="w", pady=(4, 14))
        ttk.Button(corpo, text="Usar o típico", command=self._usar_media).grid(
            row=4, column=1, sticky="w", padx=8, pady=(4, 14))

        self.var_so_este = tk.BooleanVar(value=False)
        ttk.Checkbutton(corpo, variable=self.var_so_este,
                        text=f"Valer só para {services.mes_nome(competencia)}"
                             " (nos outros meses continua o teto normal)").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Label(corpo, text="Deixe o valor em 0 para remover o teto da categoria.",
                  style="Dica.TLabel").grid(row=6, column=0, columnspan=2, sticky="w",
                                            pady=(0, 16))

        botoes = ttk.Frame(corpo)
        botoes.grid(row=7, column=0, columnspan=2, sticky="e")
        ttk.Button(botoes, text="Salvar", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        if conta_id:
            teto, ajuste = services.teto_da_categoria(conta_id, competencia)
            if teto:
                self.cp_valor.set_valor(teto)
            self.var_so_este.set(ajuste)
            self._mostrar_media()

        centralizar(self, 600, 460)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _media(self) -> float:
        conta_id = self.sel_conta.get_conta_id()
        return services.sugerir_orcamento(conta_id) if conta_id else 0.0

    def _mostrar_media(self) -> None:
        """Mostra a base dos meses fechados, o piso e quantas vezes estourou.

        O piso aparece junto porque é ele que responde "dá para gastar menos?":
        um mês em que a categoria custou aquilo já aconteceu, então o valor não
        é teoria.
        """
        conta_id = self.sel_conta.get_conta_id()
        if not conta_id:
            self.lbl_media.configure(text="")
            return
        historico = services._historico_da_categoria(conta_id, services.mes_atual())
        if not historico["meses_com_gasto"]:
            self.lbl_media.configure(
                text="Esta categoria não teve gasto nos últimos meses fechados.")
            return
        quantos = historico["meses_com_gasto"]
        texto = (f"Nos últimos {quantos} mês(es) com gasto, o valor do meio foi"
                 f" {services.moeda(historico['mediana'])}.")
        if historico["piso"] > 0.005 and historico["piso"] < historico["mediana"] - 0.005:
            texto += f" O mês mais barato ficou em {services.moeda(historico['piso'])}."
        if historico["estouros"]:
            texto += f" Estourou o teto {historico['estouros']}x."
        self.lbl_media.configure(text=texto)

    def _usar_media(self) -> None:
        media = self._media()
        if media:
            self.cp_valor.set_valor(media)

    def salvar(self) -> None:
        try:
            conta_id = self.sel_conta.get_conta_id()
            if conta_id is None:
                raise services.RegraNegocioError("Escolha a categoria.")
            valor = self.cp_valor.get_valor() if self.cp_valor.var.get().strip() else 0.0
            competencia = self.competencia if self.var_so_este.get() else ""
            services.definir_orcamento(conta_id, valor, competencia)
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Falta uma informação", str(erro))
            return
        self.ao_salvar()
        self.destroy()


# --------------------------------------------------------------------------- #
class JanelaMetas(tk.Toplevel):
    """Objetivos de poupança com acompanhamento do progresso."""

    def __init__(self, master, ao_mudar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.ao_mudar = ao_mudar
        self.title("Meus objetivos")
        self.configure(bg=CORES["fundo"])

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Meus objetivos", bg=CORES["superficie"], fg=CORES["texto"],
                 font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="Escolha a conta onde o dinheiro é guardado: o progresso é medido"
                            " pelo que entrou nela depois que o objetivo foi criado.",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 10),
                 anchor="w", justify="left").pack(fill="x", pady=(2, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        acoes = ttk.Frame(corpo)
        acoes.pack(fill="x", pady=(0, 12))
        ttk.Button(acoes, text="Novo objetivo", style="Primario.TButton",
                   command=self.novo).pack(side="left")
        ttk.Button(acoes, text="Alterar", command=self.editar).pack(side="left", padx=8)
        ttk.Button(acoes, text="Apagar", style="Perigo.TButton",
                   command=self.excluir).pack(side="left")

        self.tabela = Tabela(corpo, [
            ("nome", "Objetivo", 220, "w"),
            ("alvo", "Quanto quero", 130, "e"),
            ("guardado", "Já guardei", 130, "e"),
            ("barra", "Progresso", 160, "w"),
            ("falta", "Falta", 130, "e"),
            ("prazo", "Até quando", 110, "center"),
            ("mes", "Por mês", 120, "e"),
        ], on_duplo_clique=lambda _i: self.editar(), altura=8)
        self.tabela.definir_texto_vazio(
            "Nenhum objetivo ainda. Ex.: reserva de emergência, viagem, troca de carro.")
        self.tabela.pack(fill="both", expand=True)

        ttk.Button(corpo, text="Fechar", command=self.destroy).pack(anchor="e", pady=(12, 0))
        self.recarregar()
        centralizar(self, 1120, 520)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def recarregar(self) -> None:
        self.tabela.limpar()
        for meta in services.listar_metas():
            cheios = min(int(round(meta["percentual"] / 10)), 10)
            barra = "█" * cheios + "░" * (10 - cheios) + f" {meta['percentual']:.0f}%"
            if meta["concluida"]:
                prazo, por_mes, tags = "concluído", "—", ("positivo",)
            elif meta["atrasada"]:
                prazo = services.para_br(meta["data_alvo"])
                por_mes = services.moeda(meta["por_mes"])
                tags = ("negativo",)
            else:
                prazo = services.para_br(meta["data_alvo"]) if meta["data_alvo"] else "sem prazo"
                por_mes = services.moeda(meta["por_mes"]) if meta["meses_restantes"] else "—"
                tags = ()
            self.tabela.inserir(
                (meta["nome"], services.moeda(meta["valor_alvo"]),
                 services.moeda(meta["guardado"]), barra, services.moeda(meta["falta"]),
                 prazo, por_mes),
                iid=meta["id"], tags=tags)
        self.tabela.finalizar()

    def _selecionada(self) -> int | None:
        if len(self.tabela.selecionados()) > 1:
            self.tabela.unica(self)
            return None
        item = self.tabela.selecionado()
        if not item:
            perguntas.avisar(self, "Objetivos", "Escolha antes um objetivo da lista.")
            return None
        return int(item)

    def novo(self) -> None:
        DialogoMeta(self, None, self._apos)

    def editar(self) -> None:
        meta_id = self._selecionada()
        if meta_id:
            DialogoMeta(self, meta_id, self._apos)

    def excluir(self) -> None:
        itens = self.tabela.selecionados()
        if len(itens) > 1:
            nomes = "\n".join(f"• {self.tabela.tree.item(i, 'values')[0]}" for i in itens[:8])
            if perguntas.escolher(
                    self, "Apagar objetivos", f"Apagar {len(itens)} objetivos?",
                    [("Não, deixar como está", "", None),
                     (f"Sim, apagar os {len(itens)}",
                      "O dinheiro guardado continua na conta.", "sim")],
                    detalhe=nomes) != "sim":
                return
            for item in itens:
                services.excluir_meta(int(item))
            self._apos()
            return
        meta_id = self._selecionada()
        if not meta_id:
            return
        if not perguntas.confirmar(self, "Apagar objetivo", "O objetivo será apagado. O dinheiro guardado continua na"
                                   " conta.\n\nConfirma?"):
            return
        services.excluir_meta(meta_id)
        self._apos()

    def _apos(self) -> None:
        self.recarregar()
        self.ao_mudar()


class DialogoMeta(tk.Toplevel):
    def __init__(self, master, meta_id: int | None, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.meta_id = meta_id
        self.ao_salvar = ao_salvar
        self.title("Objetivo")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text="O que você quer conquistar?", style="Secao.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 14))

        ttk.Label(corpo, text="Nome do objetivo", style="Campo.TLabel").grid(
            row=1, column=0, sticky="w")
        self.var_nome = tk.StringVar()
        ttk.Entry(corpo, textvariable=self.var_nome, width=44).grid(
            row=2, column=0, columnspan=2, sticky="we", pady=(4, 14))

        ttk.Label(corpo, text="Quanto quero juntar (R$)", style="Campo.TLabel").grid(
            row=3, column=0, sticky="w")
        self.cp_valor = CampoValor(corpo, width=16)
        self.cp_valor.grid(row=4, column=0, sticky="w", pady=(4, 14), padx=(0, 16))

        ttk.Label(corpo, text="Até quando (opcional)", style="Campo.TLabel").grid(
            row=3, column=1, sticky="w")
        self.dt_alvo = CampoData(corpo)
        self.dt_alvo.grid(row=4, column=1, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="Onde o dinheiro fica guardado", style="Campo.TLabel").grid(
            row=5, column=0, columnspan=2, sticky="w")
        self.sel_conta = SeletorConta(corpo, tipos=("ATIVO",), width=44)
        self.sel_conta.grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="O progresso conta o que entrar nessa conta a partir de agora.",
                  style="Dica.TLabel", wraplength=420, justify="left").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(0, 16))

        botoes = ttk.Frame(corpo)
        botoes.grid(row=8, column=0, columnspan=2, sticky="e")
        ttk.Button(botoes, text="Salvar", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        if meta_id:
            from app import db
            meta = db.query_one("SELECT * FROM meta WHERE id = ?", (meta_id,))
            self.var_nome.set(meta["nome"])
            self.cp_valor.set_valor(float(meta["valor_alvo"]))
            if meta["data_alvo"]:
                self.dt_alvo.set_iso(meta["data_alvo"])
            self.sel_conta.set_conta_id(meta["conta_id"])

        centralizar(self, 560, 440)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def salvar(self) -> None:
        try:
            data_alvo = self.dt_alvo.get_iso() if self.dt_alvo.var.get().strip() else None
            services.salvar_meta(self.meta_id, self.var_nome.get(), self.cp_valor.get_valor(),
                                 data_alvo, self.sel_conta.get_conta_id())
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Falta uma informação", str(erro))
            return
        self.ao_salvar()
        self.destroy()


# --------------------------------------------------------------------------- #
class JanelaPoupanca(tk.Toplevel):
    """O medidor: quanto entrou, quanto devia ficar guardado, quanto ficou.

    Guardar não é o que sobra depois de gastar. A meta é uma fatia do que
    entrou no próprio mês — recebeu menos, guarda menos — e o medidor diz,
    antes de o mês acabar, se o ritmo de gasto está comendo a poupança.
    """

    def __init__(self, master, ao_mudar=None):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.title("Poupança do mês")
        self.ao_mudar = ao_mudar

        cabecalho = Cabecalho(
            self, "Poupança do mês",
            "Uma fatia do que entra fica guardada todo mês. Aqui dá para ver se está"
            " acontecendo.")
        cabecalho.pack(fill="x")
        cabecalho.botao("Fechar", self.destroy)
        ttk.Separator(self).pack(fill="x")

        corpo = ttk.Frame(self, padding=(20, 16))
        corpo.pack(fill="both", expand=True)

        # --- a meta ------------------------------------------------------
        ajuste = ttk.Frame(corpo, style="Superficie.TFrame", padding=14)
        ajuste.configure(relief="solid", borderwidth=1)
        ajuste.pack(fill="x")
        linha = ttk.Frame(ajuste, style="Superficie.TFrame")
        linha.pack(fill="x")
        ttk.Label(linha, text="Guardar", style="CampoSuperficie.TLabel").pack(side="left")
        self.var_pct = tk.StringVar(value=f"{services.percentual_de_poupanca():.0f}")
        ttk.Spinbox(linha, from_=0, to=100, increment=1, width=6,
                    textvariable=self.var_pct).pack(side="left", padx=6)
        ttk.Label(linha, text="% de tudo o que entrar no mês",
                  style="CampoSuperficie.TLabel").pack(side="left")
        ttk.Button(linha, text="Salvar", style="Primario.TButton",
                   command=self.salvar_pct).pack(side="left", padx=12)
        ttk.Label(ajuste,
                  text="A meta acompanha o que você recebe: num mês magro ela encolhe"
                       " junto, em vez de virar uma cobrança impossível.",
                  style="DicaSuperficie.TLabel", wraplength=700,
                  justify="left").pack(anchor="w", pady=(8, 0))

        # --- o mês -------------------------------------------------------
        self.quadro_mes = ttk.Frame(corpo, style="Superficie.TFrame", padding=14)
        self.quadro_mes.configure(relief="solid", borderwidth=1)
        self.quadro_mes.pack(fill="x", pady=(12, 0))
        self.lbl_mes = ttk.Label(self.quadro_mes, style="SecaoSuperficie.TLabel")
        self.lbl_mes.pack(anchor="w")
        self.canvas = tk.Canvas(self.quadro_mes, height=34, bg=CORES["superficie"],
                                highlightthickness=0)
        self.canvas.pack(fill="x", pady=(10, 0))
        self.canvas.bind("<Configure>", lambda _e: self._desenhar())
        self.lbl_recado = ttk.Label(self.quadro_mes, style="DicaSuperficie.TLabel",
                                    wraplength=700, justify="left")
        self.lbl_recado.pack(anchor="w", pady=(10, 0))
        self.lbl_contas = ttk.Label(self.quadro_mes, style="DicaSuperficie.TLabel",
                                    wraplength=700, justify="left")
        self.lbl_contas.pack(anchor="w", pady=(6, 0))

        # --- os últimos meses --------------------------------------------
        ttk.Label(corpo, text="Como foi nos últimos meses",
                  style="Secao.TLabel").pack(anchor="w", pady=(16, 6))
        self.tabela = Tabela(corpo, [
            ("mes", "Mês", 160, "w"),
            ("recebido", "Entrou", 120, "e"),
            ("alvo", "Meta", 110, "e"),
            ("guardado", "Guardei", 110, "e"),
            ("pct", "% do que entrou", 130, "center"),
            ("situacao", "Resultado", 130, "center"),
        ], largura_livre=True, altura=7)
        self.tabela.definir_texto_vazio("Ainda não há meses com dinheiro entrando.")
        self.tabela.pack(fill="both", expand=True)
        self.lbl_resumo = ttk.Label(corpo, style="SecaoSuperficie.TLabel", wraplength=700,
                                    justify="left")
        self.lbl_resumo.pack(anchor="w", pady=(10, 0))

        self.recarregar()
        centralizar(self, 820, 620)
        self.grab_set()

    # ------------------------------------------------------------------ #
    def salvar_pct(self) -> None:
        try:
            services.definir_percentual_de_poupanca(
                services.para_float(self.var_pct.get() or "0"))
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Não foi possível", str(erro))
            return
        self.recarregar()
        if self.ao_mudar:
            self.ao_mudar()

    def recarregar(self) -> None:
        self.meta = services.meta_de_poupanca()
        meta = self.meta
        self.var_pct.set(f"{meta['percentual_meta']:.0f}")
        quando = " (até agora)" if meta["em_curso"] else ""
        self.lbl_mes.configure(
            text=f"{meta['nome'].capitalize()}{quando}  —  entrou"
                 f" {services.moeda(meta['recebido'])}, meta de guardar"
                 f" {services.moeda(meta['alvo'])}")
        self.lbl_recado.configure(text=services.recado_da_poupanca(meta),
                                  foreground=self._cor(meta["situacao"]))
        self.lbl_contas.configure(
            text=f"Hoje você tem {services.moeda(meta['total_guardado'])} guardados."
                 f"  Neste mês: aplicou {services.moeda(meta['aplicou'])},"
                 f" resgatou {services.moeda(meta['resgatou'])},"
                 f" gastou {services.moeda(meta['gastou'])}.")
        self._desenhar()

        resumo = services.resumo_poupanca()
        self.tabela.limpar()
        for linha in resumo["historico"]:
            self.tabela.inserir(
                (linha["nome"].capitalize(), services.moeda(linha["recebido"]),
                 services.moeda(linha["alvo"]), services.moeda(linha["guardado"]),
                 f"{linha['do_que_entrou']:.1f}%".replace(".", ","),
                 "em dia" if linha["situacao"] == "em_dia"
                 else "faltou" if linha["situacao"] == "parcial" else "nada"),
                iid=linha["competencia"],
                tags=() if linha["situacao"] == "em_dia" else ("negativo",))
        self.tabela.finalizar()

        if resumo["meses"]:
            self.lbl_resumo.configure(
                text=f"Você bateu a meta em {resumo['em_dia']} de {resumo['meses']} meses."
                     f"  Na média guarda {services.moeda(resumo['media_guardado'])} por mês,"
                     f" {resumo['media_pct']:.1f}% do que entra.".replace(".0%", "%"),
                foreground=CORES["sucesso"] if resumo["em_dia"] * 2 >= resumo["meses"]
                else CORES["alerta"])
        else:
            self.lbl_resumo.configure(text="")

    @staticmethod
    def _cor(situacao: str) -> str:
        return {"em_dia": CORES["sucesso"], "parcial": CORES["alerta"],
                "nada": CORES["perigo"]}.get(situacao, CORES["texto_suave"])

    def _desenhar(self) -> None:
        """Barra do quanto da meta já foi guardado."""
        meta = getattr(self, "meta", None)
        if meta is None:
            return
        self.canvas.delete("all")
        largura = max(self.canvas.winfo_width(), 10)
        altura = 34
        self.canvas.create_rectangle(0, 8, largura, altura - 8, fill=CORES["fundo"],
                                     outline=CORES["borda"])
        fatia = max(0.0, min(meta["atingido"], 100.0)) / 100
        if fatia > 0:
            self.canvas.create_rectangle(0, 8, largura * fatia, altura - 8,
                                         fill=self._cor(meta["situacao"]), outline="")
        texto = (f"{meta['atingido']:.0f}% da meta" if meta["alvo"] > 0.005
                 else "sem meta neste mês")
        self.canvas.create_text(largura / 2, altura / 2, text=texto,
                                font=(FONTE, 10, "bold"), fill=CORES["texto"])
