"""Contas a pagar e a receber, com registro automático do pagamento."""
from __future__ import annotations

import re
import tkinter as tk
from datetime import date, timedelta
from tkinter import messagebox, ttk

from app import db, services
from app.ui import perguntas
from app.ui.theme import CORES, FONTE
from app.ui.widgets import (AreaRolavel, AutoConsulta, Cabecalho, CampoData,
                            CampoValor, FaixaPatrimonio, Paginacao, SeletorConta,
                            Tabela, centralizar)

ROTULO_STATUS = {"ABERTO": "Em aberto", "QUITADO": "Já pago", "CANCELADO": "Cancelada"}

# Períodos de vencimento oferecidos no filtro.
PERIODOS = ("Este mês", "Mês passado", "Próximo mês", "Próximos 3 meses",
            "Últimos 3 meses", "Este ano", "Só as atrasadas", "Tudo", "Escolher datas")

# Primeira opção do filtro de categoria: desfaz o filtro.
TODAS_AS_CATEGORIAS = "(todas as categorias)"


class Financeiro(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app

        self.cabecalho = Cabecalho(
            self, "Contas a Pagar e Receber",
            "Boletos, mensalidades e parcelas. Ao marcar como pago, o gasto entra sozinho"
            " nas suas movimentações.")
        self.cabecalho.pack(fill="x")
        self.cabecalho.botao("Cadastrar conta", self.novo, "Primario.TButton")
        # Um botão só: vira "Marcar como não pago" quando a linha escolhida já está paga.
        self.btn_pagamento = self.cabecalho.botao("Marcar como pago", self.alternar_pagamento,
                                                  "Sucesso.TButton")
        self.cabecalho.botao("Corrigir", self.editar)
        # A conta que não foi paga no dia não some: ela passa a vencer noutro dia.
        self.btn_remarcar = self.cabecalho.botao("Mudar a data", self.remarcar)
        self.cabecalho.botao("Dinheiro por conta", self.abrir_por_conta)
        # Conta fixa: liga e desliga a repetição direto daqui, que é onde se olha.
        self.btn_fixa = self.cabecalho.botao("Desativar", self.alternar_fixa)
        ttk.Separator(self).pack(fill="x")

        corpo = ttk.Frame(self, padding=(24, 18))
        corpo.pack(fill="both", expand=True)

        # O retrato do dinheiro vem antes da lista de propósito: a pergunta
        # desta tela não é "quanto devo", é "dá para pagar". Sem o saldo à
        # vista, a lista responde só metade.
        self.faixa = FaixaPatrimonio(
            corpo, "Investido e outros saldos não entram em 'Sobra':"
                   " é dinheiro que existe, mas não está à mão.")
        self.faixa.pack(fill="x", pady=(0, 12))

        filtros = ttk.Frame(corpo, style="Superficie.TFrame", padding=14)
        filtros.configure(relief="solid", borderwidth=1)
        filtros.pack(fill="x")

        # --- linha 1: o que mostrar e de qual período ---------------------
        linha1 = ttk.Frame(filtros, style="Superficie.TFrame")
        linha1.pack(fill="x")

        ttk.Label(linha1, text="Mostrar:", style="CampoSuperficie.TLabel").pack(side="left")
        self.cb_tipo = ttk.Combobox(linha1, state="readonly", width=14,
                                    values=["Todas", "Que eu pago", "Que eu recebo"])
        self.cb_tipo.set("Todas")
        self.cb_tipo.pack(side="left", padx=(8, 14))
        self.cb_tipo.bind("<<ComboboxSelected>>", lambda _e: self.recarregar())

        self.cb_status = ttk.Combobox(linha1, state="readonly", width=13,
                                      values=["Em aberto", "Já pagas", "Canceladas", "Todas"])
        self.cb_status.set("Em aberto")
        self.cb_status.pack(side="left", padx=(0, 14))
        self.cb_status.bind("<<ComboboxSelected>>", lambda _e: self.recarregar())

        ttk.Label(linha1, text="Filtrar por:", style="CampoSuperficie.TLabel").pack(side="left")
        self.cb_criterio = ttk.Combobox(linha1, state="readonly", width=16,
                                        values=["Data de vencimento", "Mês de referência"])
        self.cb_criterio.set("Data de vencimento")
        self.cb_criterio.pack(side="left", padx=(8, 14))

        self.cb_periodo = ttk.Combobox(linha1, state="readonly", width=16,
                                       values=list(PERIODOS))
        self.cb_periodo.set("Este mês")
        self.cb_periodo.pack(side="left", padx=8)
        self.cb_periodo.bind("<<ComboboxSelected>>", lambda _e: self._aplicar_periodo())

        ttk.Button(linha1, text="◀", width=3, takefocus=False,
                   command=lambda: self.mudar_mes(-1)).pack(side="left")
        self.lbl_periodo = ttk.Label(linha1, style="CampoSuperficie.TLabel", width=18,
                                     anchor="center")
        self.lbl_periodo.pack(side="left", padx=4)
        ttk.Button(linha1, text="▶", width=3, takefocus=False,
                   command=lambda: self.mudar_mes(1)).pack(side="left")

        self.area_datas = ttk.Frame(linha1, style="Superficie.TFrame")
        ttk.Label(self.area_datas, text="de", style="CampoSuperficie.TLabel").pack(side="left")
        self.dt_inicio = CampoData(self.area_datas, services.primeiro_dia_mes())
        self.dt_inicio.pack(side="left", padx=6)
        ttk.Label(self.area_datas, text="até", style="CampoSuperficie.TLabel").pack(side="left")
        self.dt_fim = CampoData(self.area_datas, services.ultimo_dia_mes())
        self.dt_fim.pack(side="left", padx=6)
        self.dt_inicio.ligar_intervalo(self.dt_fim)   # o fim nunca vem antes do início

        # --- linha 2: filtros finos ---------------------------------------
        linha2 = ttk.Frame(filtros, style="Superficie.TFrame")
        linha2.pack(fill="x", pady=(10, 0))

        ttk.Label(linha2, text="Tipo de conta:", style="CampoSuperficie.TLabel").pack(side="left")
        self.cb_origem = ttk.Combobox(linha2, state="readonly", width=14,
                                      values=["Todas", "Avulsas", "Contas fixas",
                                              "Parcelas de empréstimo", "Faturas de cartão"])
        self.cb_origem.set("Todas")
        self.cb_origem.pack(side="left", padx=(8, 14))
        self.cb_origem.bind("<<ComboboxSelected>>", lambda _e: self.recarregar())

        ttk.Label(linha2, text="Categoria:", style="CampoSuperficie.TLabel").pack(side="left")
        self.sel_categoria = SeletorConta(linha2, permitir_vazio=True, width=22,
                                          rotulo_vazio=TODAS_AS_CATEGORIAS)
        self.sel_categoria.pack(side="left", padx=8)
        self.sel_categoria.bind("<<ComboboxSelected>>", lambda _e: self.recarregar())

        ttk.Label(linha2, text="Valor de", style="CampoSuperficie.TLabel").pack(
            side="left", padx=(14, 0))
        self.cp_min = CampoValor(linha2, width=8)
        self.cp_min.pack(side="left", padx=6)
        ttk.Label(linha2, text="até", style="CampoSuperficie.TLabel").pack(side="left")
        self.cp_max = CampoValor(linha2, width=8)
        self.cp_max.pack(side="left", padx=6)

        ttk.Label(linha2, text="Procurar:", style="CampoSuperficie.TLabel").pack(
            side="left", padx=(14, 0))
        self.var_texto = tk.StringVar()
        entrada = ttk.Entry(linha2, textvariable=self.var_texto, width=14)
        entrada.pack(side="left", padx=8)
        entrada.bind("<Return>", lambda _e: self.recarregar())

        # "Limpar" fica na primeira linha: a segunda já é a mais cheia e o botão
        # ali dentro empurrava a tela toda para além da largura da janela.
        ttk.Button(linha1, text="Limpar", command=self.limpar_filtros).pack(side="right")

        # Consulta automática: qualquer filtro alterado já refaz a busca.
        self.auto = AutoConsulta(self, self.recarregar)
        self.auto.ligar_combos(self.cb_tipo, self.cb_status, self.cb_origem,
                               self.sel_categoria, self.cb_criterio)
        self.auto.ligar_textos(self.var_texto)
        self.auto.ligar_campos(self.cp_min, self.cp_max, self.dt_inicio, self.dt_fim)
        self.sel_categoria.bind("<KeyRelease>", self.auto.agendar, add="+")

        self._aplicar_periodo(recarregar=False)

        self.tabela = Tabela(corpo, [
            ("venc", "Vence em", 85, "center"),
            ("mes", "Referente a", 90, "center"),
            ("situacao", "Situação", 100, "center"),
            ("tipo", "O que é", 90, "center"),
            ("descricao", "Descrição", 160, "w"),
            ("pessoa", "Sai / entra na conta", 120, "w"),
            ("automatico", "Pagamento", 95, "center"),
            ("categoria", "Categoria", 100, "w"),
            ("valor", "Valor", 90, "e"),
            ("real", "Entrou / saiu", 110, "e"),
            ("atualizado", "Com juros hoje", 105, "e"),
            ("pago", "Pago em", 80, "center"),
        ], on_duplo_clique=lambda _i: self.editar(), largura_livre=True, altura=10)
        self.tabela.definir_texto_vazio(
            "Nenhuma conta encontrada. Clique em 'Cadastrar conta' para incluir um boleto.")
        self.tabela.pack(fill="both", expand=True, pady=(14, 0))
        self.tabela.tree.bind("<<TreeviewSelect>>", lambda _e: self._ajustar_botao_pagamento(),
                              add="+")

        # Barra "desfazer": aparece logo depois de marcar como pago, para o clique
        # sem querer — a conta some da lista de "Em aberto" e seria difícil achá-la.
        self.barra_desfazer = ttk.Frame(corpo, style="Superficie.TFrame", padding=(14, 8))
        self.barra_desfazer.configure(relief="solid", borderwidth=1)
        self.lbl_desfazer = ttk.Label(self.barra_desfazer, style="CampoSuperficie.TLabel")
        self.lbl_desfazer.pack(side="left")
        ttk.Button(self.barra_desfazer, text="Fechar aviso",
                   command=self._esconder_desfazer).pack(side="right")
        ttk.Button(self.barra_desfazer, text="Desfazer (marcar como não pago)",
                   style="Perigo.TButton", command=self._desfazer_ultimo).pack(side="right", padx=8)
        self._ultimo_pago: int | None = None
        self._timer_desfazer: str | None = None

        acoes = ttk.Frame(corpo)
        acoes.pack(fill="x", pady=(10, 0))
        ttk.Button(acoes, text="Contas fixas", command=self.abrir_fixas).pack(side="left")
        ttk.Button(acoes, text="Dívidas",
                   command=self.abrir_emprestimos).pack(side="left", padx=8)
        ttk.Button(acoes, text="Investimentos",
                   command=self.abrir_investimentos).pack(side="left")

        # Ações da linha selecionada, à direita. Sem rótulo: em telas menores
        # ele empurrava o botão "Apagar" para fora da janela.
        selecionada = ttk.Frame(acoes)
        selecionada.pack(side="right")
        ttk.Button(selecionada, text="Apagar", style="Perigo.TButton",
                   command=self.excluir).pack(side="right")
        ttk.Button(selecionada, text="Cancelar conta",
                   command=self.cancelar).pack(side="right", padx=8)
        ttk.Button(selecionada, text="Marcar como não pago",
                   command=self.estornar).pack(side="right")
        self.btn_automatico = ttk.Button(selecionada, text="Débito automático",
                                         command=self.alternar_automatico)
        self.btn_automatico.pack(side="right", padx=8)
        # Quitar de uma vez e refazer o número de parcelas são a mesma conta
        # vista de dois jeitos: o que falta, dividido de outro modo.
        ttk.Button(selecionada, text="Mudar as parcelas",
                   command=self.reparcelar).pack(side="right")

        rodape = ttk.Frame(corpo, style="Superficie.TFrame", padding=14)
        rodape.configure(relief="solid", borderwidth=1)
        rodape.pack(fill="x", pady=(10, 0))

        totais = ttk.Frame(rodape, style="Superficie.TFrame")
        totais.pack(fill="x")
        self.lbl_pagar = ttk.Label(totais, style="Total.TLabel", background=CORES["superficie"])
        self.lbl_pagar.pack(side="left", padx=(0, 28))
        self.lbl_receber = ttk.Label(totais, style="Total.TLabel", background=CORES["superficie"])
        self.lbl_receber.pack(side="left", padx=(0, 28))
        self.lbl_saldo = ttk.Label(totais, style="Total.TLabel", background=CORES["superficie"])
        self.lbl_saldo.pack(side="left", padx=(0, 28))
        # O que já entrou no período: os outros três totais falam só do que falta.
        self.lbl_entrou = ttk.Label(totais, style="Total.TLabel", background=CORES["superficie"])
        self.lbl_entrou.pack(side="left")
        # As linhas que a tela está mostrando, guardadas para o rodapé e para a
        # visão por conta contarem sobre exatamente o que está à vista.
        self._linhas: list = []
        self.var_atrasadas = tk.BooleanVar(value=True)
        ttk.Checkbutton(totais, text="Trazer as atrasadas dos meses anteriores",
                        variable=self.var_atrasadas, command=self.recarregar,
                        style="Superficie.TCheckbutton").pack(side="right")
        # A mesma conta atrasada e a do mês, numa linha só: o Spotify de
        # novembro e o de dezembro são uma pendência de 47,80, não dois itens
        # de 23,90 que o olho precisa somar.
        self.var_juntar = tk.BooleanVar(value=True)
        ttk.Checkbutton(totais, text="Juntar a atrasada com a do mês",
                        variable=self.var_juntar, command=self.recarregar,
                        style="Superficie.TCheckbutton").pack(side="right", padx=(0, 16))
        # Linha exibida -> títulos que ela representa, do mais antigo ao mais novo.
        self._grupos: dict[str, list[int]] = {}

        # Segunda linha: o dinheiro que existe para pagar o que está na lista.
        # A lista sozinha diz quanto se deve, não se dá para pagar.
        caixa = ttk.Frame(rodape, style="Superficie.TFrame")
        caixa.pack(fill="x", pady=(10, 0))
        self.lbl_tenho = ttk.Label(caixa, style="Total.TLabel",
                                   background=CORES["superficie"])
        self.lbl_tenho.pack(side="left", padx=(0, 28))
        self.lbl_depois = ttk.Label(caixa, style="Total.TLabel",
                                    background=CORES["superficie"])
        self.lbl_depois.pack(side="left", padx=(0, 28))
        self.lbl_recado = ttk.Label(caixa, style="DicaSuperficie.TLabel",
                                    wraplength=620, justify="left")
        self.lbl_recado.pack(side="left")

        # Linha própria para a soma das pendências: aparece só quando existem.
        self.lbl_pendencias = ttk.Label(corpo, style="Secao.TLabel", foreground=CORES["perigo"],
                                        wraplength=1000, justify="left")


    # ------------------------------------------------------------------ #
    def abrir_fixas(self) -> None:
        JanelaContasFixas(self, self._apos)

    def abrir_emprestimos(self) -> None:
        """Leva para a aba Dívidas, no menu lateral."""
        from app.ui.main_window import DIVIDAS
        self.app.ir_para(DIVIDAS)

    def abrir_investimentos(self) -> None:
        from app.ui.investimentos import JanelaInvestimentos
        JanelaInvestimentos(self, self._apos)

    # --- período -------------------------------------------------------- #
    def _aplicar_periodo(self, recarregar: bool = True) -> None:
        """Traduz a opção escolhida em um intervalo de datas."""
        opcao = self.cb_periodo.get()
        hoje = date.today()
        self._so_vencidas = opcao == "Só as atrasadas"

        if opcao == "Escolher datas":
            self.lbl_periodo.configure(text="")
            self.area_datas.pack(side="left", padx=(8, 0))
            if recarregar:
                self.recarregar()
            return
        self.area_datas.pack_forget()

        if opcao == "Este mês":
            inicio, fim = services.primeiro_dia_mes(), services.ultimo_dia_mes()
        elif opcao == "Mês passado":
            anterior = hoje.replace(day=1) - timedelta(days=1)
            inicio, fim = services.primeiro_dia_mes(anterior), services.ultimo_dia_mes(anterior)
        elif opcao == "Próximo mês":
            proximo = services.somar_meses(hoje.replace(day=1), 1)
            inicio, fim = services.primeiro_dia_mes(proximo), services.ultimo_dia_mes(proximo)
        elif opcao == "Próximos 3 meses":
            inicio = services.primeiro_dia_mes()
            fim = services.ultimo_dia_mes(services.somar_meses(hoje.replace(day=1), 2))
        elif opcao == "Últimos 3 meses":
            inicio = services.primeiro_dia_mes(services.somar_meses(hoje.replace(day=1), -2))
            fim = services.ultimo_dia_mes()
        elif opcao == "Este ano":
            inicio = hoje.replace(month=1, day=1).isoformat()
            fim = hoje.replace(month=12, day=31).isoformat()
        elif opcao == "Só as atrasadas":
            inicio, fim = "1900-01-01", hoje.isoformat()
        else:  # Tudo
            inicio, fim = "1900-01-01", "2999-12-31"

        self.dt_inicio.set_iso(inicio)
        self.dt_fim.set_iso(fim)
        self._atualizar_rotulo_periodo()
        if recarregar:
            self.recarregar()

    def _atualizar_rotulo_periodo(self) -> None:
        try:
            inicio, fim = self.dt_inicio.get_iso(), self.dt_fim.get_iso()
        except services.RegraNegocioError:
            return
        if inicio <= "1900-01-01" and fim >= "2999-12-31":
            texto = "todo o período"
        elif self._so_vencidas:
            texto = "até hoje"
        elif inicio[:7] == fim[:7] and inicio[8:] == "01":
            texto = services.mes_nome(inicio[:7]).capitalize()
        else:
            texto = f"{services.para_br(inicio)} a {services.para_br(fim)}"
        self.lbl_periodo.configure(text=texto)

    def mudar_mes(self, passos: int) -> None:
        """Setas: andam de mês em mês a partir do período atual."""
        try:
            inicio = date.fromisoformat(self.dt_inicio.get_iso())
        except services.RegraNegocioError:
            inicio = date.today()
        novo = services.somar_meses(inicio.replace(day=1), passos)
        self.cb_periodo.set("Escolher datas")
        self._so_vencidas = False
        self.area_datas.pack_forget()
        self.dt_inicio.set_iso(services.primeiro_dia_mes(novo))
        self.dt_fim.set_iso(services.ultimo_dia_mes(novo))
        self._atualizar_rotulo_periodo()
        self.recarregar()

    def limpar_filtros(self) -> None:
        self.auto.pausar()
        self.cb_tipo.set("Todas")
        self.cb_status.set("Em aberto")
        self.cb_origem.set("Todas")
        self.sel_categoria.set(TODAS_AS_CATEGORIAS)
        self.cp_min.limpar()
        self.cp_max.limpar()
        self.var_texto.set("")
        self.cb_periodo.set("Este mês")
        self.cb_criterio.set("Data de vencimento")
        self.auto.retomar(consultar=False)
        self._aplicar_periodo()

    # ------------------------------------------------------------------ #
    def ao_exibir(self) -> None:
        """Ao entrar na tela: põe as contas em dia e consulta."""
        self.recarregar(manutencao=True)

    def recarregar(self, manutencao: bool = False) -> None:
        """Refaz a consulta. As rotinas de manutenção só rodam ao abrir a tela."""
        if manutencao:
            services.gerar_titulos_recorrentes()
            services.fechar_faturas()
            services.lancar_encargos_do_mes()
            self._rodar_automaticos()
        tipo = {"Que eu pago": "PAGAR", "Que eu recebo": "RECEBER"}.get(self.cb_tipo.get())
        status = {"Em aberto": "ABERTO", "Já pagas": "QUITADO",
                  "Canceladas": "CANCELADO"}.get(self.cb_status.get())
        origem = {"Avulsas": "AVULSA", "Contas fixas": "FIXA",
                  "Parcelas de empréstimo": "EMPRESTIMO",
                  "Faturas de cartão": "FATURA"}.get(self.cb_origem.get())
        try:
            desde, ate = self.dt_inicio.get_iso(), self.dt_fim.get_iso()
            categoria = self.sel_categoria.get_conta_id()
            valor_min = self.cp_min.get_valor() if self.cp_min.var.get().strip() else None
            valor_max = self.cp_max.get_valor() if self.cp_max.var.get().strip() else None
        except services.RegraNegocioError:
            return  # filtro ainda incompleto: espera o usuário terminar
        self._atualizar_rotulo_periodo()

        # Conta fixa não acaba: ao olhar um mês mais distante que os 12 já
        # lançados, os meses até lá são lançados agora ("Tudo" não força isso).
        if ate < "2999-01-01" and ate[:7] > services.mes_atual():
            services.gerar_titulos_recorrentes(ate_competencia=ate)

        # A linha escolhida volta a ficar marcada depois de recarregar: sem isso,
        # cada ação (como ligar o débito automático) exigia clicar na conta de novo.
        selecionada_antes = self.tabela.selecionado()
        self.tabela.limpar()
        hoje = services.hoje_iso()
        total_pagar = total_receber = total_encargos = 0.0
        # O que já entrou no período não depende do filtro de situação: mesmo
        # vendo só as contas em aberto, o usuário quer saber quanto recebeu.
        criterio_entrada = ("competencia" if self.cb_criterio.get() == "Mês de referência"
                            else "vencimento")
        entrou = services.recebido_no_periodo(desde, ate, criterio_entrada)
        total_entrou = entrou["recebido"]
        # Pendências de antes do período, somadas à parte.
        atrasadas = {"PAGAR": 0.0, "RECEBER": 0.0, "encargos": 0.0, "quantidade": 0,
                     "desde": None}
        criterio = ("competencia" if self.cb_criterio.get() == "Mês de referência"
                    else "vencimento")
        # Guardadas para o rodapé contar o dinheiro sobre exatamente o que a
        # tela está mostrando — e não sobre uma consulta paralela.
        linhas = []
        # O que vai para a tabela. Separado de ``linhas`` porque juntar a
        # atrasada com a do mês muda o desenho, nunca as contas: os totais
        # continuam somando título por título.
        exibir: list[dict] = []
        # Ao olhar o mês atual ou um futuro, o que ficou sem pagar antes vem junto:
        # a conta atrasada não some da lista só porque o mês virou.
        trazer = (self.var_atrasadas.get() and not self._so_vencidas
                  and desde > "1900-01-01" and ate >= hoje and status in (None, "ABERTO"))
        for t in services.titulos_com_encargos(
                tipo=tipo, status=None if self._so_vencidas else status,
                desde=desde, ate=ate, texto=self.var_texto.get().strip(),
                conta_id=categoria, origem=origem, valor_min=valor_min, valor_max=valor_max,
                apenas_vencidas=self._so_vencidas, criterio=criterio,
                trazer_atrasadas=trazer):
            vencido = t["status"] == "ABERTO" and t["vencimento"] < hoje
            carregada = trazer and vencido and t["vencimento"] < desde
            dias = (date.fromisoformat(t["vencimento"]) - date.today()).days
            if t["status"] == "QUITADO":
                situacao, tags = "Já pago", ("quitado",)
            elif t["status"] == "CANCELADO":
                situacao, tags = "Cancelada", ("quitado",)
            elif carregada:
                situacao, tags = f"Atrasada · {abs(dias)} dia(s)", ("vencido",)
            elif vencido:
                situacao, tags = f"Atrasada há {abs(dias)} dia(s)", ("vencido",)
            elif dias == 0:
                situacao, tags = "Vence hoje", ("destaque",)
            else:
                situacao, tags = f"Faltam {dias} dia(s)", ()

            encargos = t["encargos"]["total"]
            if t["status"] == "ABERTO":
                if t["tipo"] == "PAGAR":
                    total_pagar += float(t["valor"])
                    total_encargos += encargos
                else:
                    total_receber += float(t["valor"])
                if carregada:
                    atrasadas[t["tipo"]] += float(t["valor"])
                    atrasadas["quantidade"] += 1
                    if t["tipo"] == "PAGAR":
                        atrasadas["encargos"] += encargos
                    atrasadas["desde"] = min(atrasadas["desde"] or t["vencimento"],
                                             t["vencimento"])

            quem = "Você paga" if t["tipo"] == "PAGAR" else "Você recebe"
            if t["de_emprestimo"]:
                quem += " · parcela"
            elif t["de_fatura"]:
                quem += " · fatura"
            elif t["recorrencia_id"]:
                quem += " · fixa"
            # Uma conta de agosto pode vencer em setembro: mostrar o mês de
            # referência evita a impressão de que há duas contas no mesmo mês.
            competencia = t["competencia"] or t["vencimento"][:7]
            mes_ref = services.mes_curto(competencia)
            if competencia != t["vencimento"][:7]:
                tags = tags + ("destaque",) if "destaque" not in tags else tags

            # O que de fato entrou ou saiu. Mostrar só o combinado escondia
            # justamente o caso em que a diferença importa: o salário que veio
            # menor, a conta paga com desconto.
            real = "—"
            if t["status"] == "QUITADO":
                recebido = (t["valor_liquidado"] if t["valor_liquidado"] is not None
                            else t["valor"])
                real = services.moeda(recebido)
                if abs(float(recebido) - float(t["valor"])) > 0.005:
                    real += "  ▲" if recebido > t["valor"] else "  ▼"
                    tags = tags + ("destaque",)

            linhas.append(t)
            # Pendência é o que já venceu ou o que é de um mês anterior ao que
            # se está olhando — inclusive a conta de outubro remarcada para
            # hoje: ela não está atrasada, mas continua sendo de outubro.
            de_antes = t["status"] == "ABERTO" and competencia < desde[:7]
            exibir.append({
                "titulo": t,
                "atrasada": vencido or carregada,
                "pendente": vencido or carregada or de_antes,
                "tags": tags,
                "valores": [
                    services.para_br(t["vencimento"]), mes_ref, situacao, quem,
                    t["descricao"], t["conta_pagamento_nome"] or "— não definida —",
                    self._texto_pagamento(t),
                    t["conta_nome"] or "",
                    services.moeda(t["valor"]), real,
                    services.moeda(t["valor_atualizado"]) if encargos > 0.005 else "—",
                    services.para_br(t["liquidado_em"])],
            })

        self._grupos = {}
        if self.var_juntar.get():
            exibir = self._juntar_pendencias(exibir)
        for item in exibir:
            self.tabela.inserir(item["valores"], iid=item["titulo"]["id"], tags=item["tags"])
        self.tabela.finalizar()
        if selecionada_antes and self.tabela.tree.exists(selecionada_antes):
            self.tabela.tree.selection_set(selecionada_antes)

        saldo = total_receber - total_pagar - total_encargos
        texto_pagar = f"A pagar: {services.moeda(total_pagar)}"
        if total_encargos > 0.005:
            texto_pagar += f"  (+ {services.moeda(total_encargos)} de multa e juros)"
        self.lbl_pagar.configure(text=texto_pagar, foreground=CORES["perigo"])

        if atrasadas["quantidade"]:
            do_periodo = round(total_pagar - atrasadas["PAGAR"], 2)
            partes = [f"Pendências de meses anteriores: {atrasadas['quantidade']} conta(s),"
                      f" {services.moeda(atrasadas['PAGAR'])}"]
            if atrasadas["encargos"] > 0.005:
                partes.append(f"+ {services.moeda(atrasadas['encargos'])} de multa e juros")
            partes.append(f"(desde {services.para_br(atrasadas['desde'])})")
            texto = " ".join(partes)
            texto += (f"   ·   do período: {services.moeda(do_periodo)}"
                      f"   ·   total a pagar: {services.moeda(total_pagar + total_encargos)}")
            if atrasadas["RECEBER"] > 0.005:
                texto += f"   ·   a receber atrasado: {services.moeda(atrasadas['RECEBER'])}"
            self.lbl_pendencias.configure(text=texto)
            self.lbl_pendencias.pack(fill="x", pady=(8, 0))
        else:
            self.lbl_pendencias.pack_forget()
        self.lbl_receber.configure(text=f"A receber: {services.moeda(total_receber)}",
                                   foreground=CORES["sucesso"])
        self.lbl_saldo.configure(
            text=f"Diferença: {services.moeda(saldo)}",
            foreground=CORES["sucesso"] if saldo >= 0 else CORES["perigo"])
        texto_entrou = f"Entrou: {services.moeda(total_entrou)}"
        if entrou["quantas"] and abs(entrou["diferenca"]) > 0.005:
            # A diferença entre o combinado e o que caiu é a informação que
            # some quando se mostra só um dos dois números.
            palavra = "a menos" if entrou["diferenca"] < 0 else "a mais"
            texto_entrou += (f"  (de {services.moeda(entrou['combinado'])} previstos —"
                             f" {services.moeda(abs(entrou['diferenca']))} {palavra})")
        self.lbl_entrou.configure(
            text=texto_entrou,
            foreground=CORES["sucesso"] if entrou["diferenca"] >= -0.005
            else CORES["perigo"])
        self._mostrar_caixa(linhas)
        self.faixa.recarregar()

    @staticmethod
    def _chave_da_serie(titulo) -> tuple | None:
        """Qual série este título continua, quando continua alguma.

        Só conta fixa e parcelamento formam série: são a mesma obrigação mês
        após mês. Dois boletos avulsos com o mesmo nome são duas dívidas, e
        juntá-los esconderia uma delas.
        """
        if titulo["status"] != "ABERTO" or not titulo["recorrencia_id"]:
            return None
        return (titulo["tipo"], titulo["recorrencia_id"])

    def _juntar_pendencias(self, exibir: list[dict]) -> list[dict]:
        """Une, numa linha, a conta atrasada e os meses seguintes da mesma série.

        Só junta quando há pendência — atraso, ou conta de mês anterior ainda
        em aberto: a série em dia continua mês a mês, porque aí cada linha é
        um vencimento diferente e nenhum está pendente. A
        linha juntada ocupa o lugar da mais antiga, que é a que pede atenção, e
        as ações da tela agem sobre ela.
        """
        series: dict[tuple, list[dict]] = {}
        for item in exibir:
            chave = self._chave_da_serie(item["titulo"])
            if chave is not None:
                series.setdefault(chave, []).append(item)

        juntar = {chave: sorted(itens, key=lambda i: (i["titulo"]["vencimento"],
                                                       i["titulo"]["id"]))
                  for chave, itens in series.items()
                  if len(itens) > 1 and any(i["pendente"] for i in itens)}
        if not juntar:
            return exibir

        saida = []
        for item in exibir:
            chave = self._chave_da_serie(item["titulo"])
            if chave not in juntar:
                saida.append(item)
                continue
            membros = juntar[chave]
            if item is not membros[0]:
                continue          # já está dentro da linha do mais antigo
            saida.append(self._linha_juntada(membros))
        return saida

    def _linha_juntada(self, membros: list[dict]) -> dict:
        titulos = [m["titulo"] for m in membros]
        primeiro = titulos[0]
        pendentes = sum(1 for m in membros if m["pendente"])
        alguma_vencida = any(m["atrasada"] for m in membros)
        total = round(sum(float(t["valor"]) for t in titulos), 2)
        com_juros = round(sum(float(t["valor_atualizado"]) for t in titulos), 2)

        meses = [services.mes_curto(t["competencia"] or t["vencimento"][:7]) for t in titulos]
        anos = {m[-4:] for m in meses}
        referencia = (" + ".join(m[:3] for m in meses) + "/" + anos.pop()
                      if len(anos) == 1 else " + ".join(meses))

        nome = re.sub(r"\s*\(\d+/\d+\)\s*$", "", primeiro["descricao"])
        quantos = len(titulos)
        self._grupos[str(primeiro["id"])] = [t["id"] for t in titulos]

        valores = list(membros[0]["valores"])
        valores[1] = referencia
        valores[2] = (f"{pendentes} pendente(s) de {quantos}" if pendentes < quantos
                      else f"{quantos} pendentes")
        valores[4] = f"{nome}  —  {quantos} meses juntos"
        valores[8] = services.moeda(total)
        valores[10] = services.moeda(com_juros) if com_juros - total > 0.005 else "—"
        return {"titulo": primeiro, "atrasada": alguma_vencida, "pendente": True,
                "tags": ("vencido",) if alguma_vencida else ("destaque",),
                "valores": valores}

    def abrir_por_conta(self) -> None:
        """A visão conta a conta do que está na lista."""
        JanelaDinheiroPorConta(self, list(self._linhas),
                               self.lbl_periodo.cget("text").strip().lower())

    def _mostrar_caixa(self, linhas: list) -> None:
        """Diz se o dinheiro que existe cobre as contas que estão na lista."""
        self._linhas = linhas
        caixa = services.caixa_para_as_contas(linhas)
        self.lbl_tenho.configure(
            text=f"Tenho em conta: {services.moeda(caixa['tem'])}",
            foreground=CORES["sucesso"] if caixa["tem"] > 0 else CORES["perigo"])
        self.lbl_depois.configure(
            text=f"Depois de pagar: {services.moeda(caixa['depois_de_pagar'])}",
            foreground=CORES["sucesso"] if caixa["cobre"] else CORES["perigo"])

        recado = services.recado_do_caixa(caixa)
        # O total pode cobrir e mesmo assim faltar numa conta específica: o
        # dinheiro existe, só está no lugar errado — e é isso que trava o Pix.
        if caixa["contas_negativas"]:
            nomes = ", ".join(f"{c['nome']} ({services.moeda(c['fica'])})"
                              for c in caixa["contas_negativas"][:3])
            recado += f"   Fica faltando em: {nomes}."
        if caixa["no_cartao"] > 0.005:
            recado += (f"   {services.moeda(caixa['no_cartao'])} vão para o cartão e"
                       " saem na fatura.")
        if caixa["sem_conta"] > 0.005:
            recado += (f"   {services.moeda(caixa['sem_conta'])} ainda sem conta"
                       " escolhida.")
        self.lbl_recado.configure(
            text=recado,
            foreground=CORES["perigo"] if not caixa["cobre"] else CORES["texto_suave"])

    def _rodar_automaticos(self) -> None:
        """Desconta as contas de débito automático já vencidas e avisa o usuário."""
        resultado = services.pagar_automaticos()
        if resultado["pagos"]:
            total = sum(p["valor"] for p in resultado["pagos"])
            nomes = ", ".join(p["descricao"] for p in resultado["pagos"][:3])
            if len(resultado["pagos"]) > 3:
                nomes += f" e mais {len(resultado['pagos']) - 3}"
            self.app.notificar(f"Débito automático: {len(resultado['pagos'])} conta(s) paga(s)"
                               f" — {services.moeda(total)} ({nomes}).")
        if resultado["pendentes"]:
            nomes = "\n".join(f"• {p['descricao']} — vence em {services.para_br(p['vencimento'])}"
                              f" ({p['motivo']})" for p in resultado["pendentes"])
            messagebox.showwarning(
                "Débito automático pendente",
                "Estas contas estão marcadas como automáticas, mas o sistema não conseguiu"
                f" descontar:\n\n{nomes}\n\nCorrija o cadastro ou marque como paga na mão.",
                parent=self)

    @staticmethod
    def _texto_pagamento(titulo) -> str:
        """Como esta conta é paga: no débito automático ou na mão."""
        if not titulo["pagamento_automatico"]:
            return "Manual" if titulo["status"] == "ABERTO" else "Manual ✓"
        return "Automático" if titulo["status"] == "ABERTO" else "Automático ✓"

    # ------------------------------------------------------------------ #
    def _selecionado(self) -> int | None:
        item = self.tabela.selecionado()
        if not item:
            messagebox.showinfo("Contas", "Escolha antes uma linha da lista.", parent=self)
            return None
        return int(item)

    def _ids_selecionados(self) -> list[int]:
        """Os títulos por trás das linhas selecionadas, na ordem da lista.

        A linha que junta meses vale por todos os meses que ela soma.
        """
        ids: list[int] = []
        for item in self.tabela.selecionados():
            for titulo_id in self._grupos.get(item, [int(item)]):
                if titulo_id not in ids:
                    ids.append(titulo_id)
        return ids

    @staticmethod
    def _status_de(titulo_id: int) -> str | None:
        titulo = services.obter_titulo(titulo_id)
        return titulo["status"] if titulo is not None else None

    def _varias_linhas(self) -> bool:
        return len(self.tabela.selecionados()) > 1

    def _resumo_dos(self, titulos: list) -> str:
        total = round(sum(float(t["valor"]) for t in titulos), 2)
        return f"{len(titulos)} conta(s), somando {services.moeda(total)}"

    def _lista_curta(self, titulos: list, limite: int = 8) -> str:
        linhas = [f"• {t['descricao']} — {services.mes_curto(t['competencia'] or t['vencimento'][:7])}"
                  f" — {services.moeda(t['valor'])}" for t in titulos[:limite]]
        if len(titulos) > limite:
            linhas.append(f"• … e mais {len(titulos) - limite}")
        return "\n".join(linhas)

    def novo(self) -> None:
        DialogoTitulo(self, None, self._apos)

    def remarcar(self) -> None:
        item = self.tabela.selecionado()
        if not item:
            messagebox.showinfo("Mudar a data",
                                "Escolha antes a conta que você quer remarcar.",
                                parent=self)
            return
        pode, motivo = services.pode_remarcar(int(item))
        if not pode:
            messagebox.showwarning("Não dá para remarcar", motivo, parent=self)
            return
        DialogoRemarcar(self, int(item), self._apos_remarcar)

    def _apos_remarcar(self, recado: str) -> None:
        self.recarregar()
        self.app.atualizar_dependentes()
        self.app.notificar(recado)

    def editar(self) -> None:
        titulo_id = self._selecionado()
        if titulo_id:
            DialogoTitulo(self, titulo_id, self._apos)

    def _titulo_selecionado(self):
        item = self.tabela.selecionado()
        return services.obter_titulo(int(item)) if item else None

    def _status_selecionado(self) -> str | None:
        titulo = self._titulo_selecionado()
        return titulo["status"] if titulo else None

    def _ajustar_botao_pagamento(self) -> None:
        titulo = self._titulo_selecionado()
        if titulo is not None and titulo["status"] == "QUITADO":
            self.btn_pagamento.configure(text="Marcar como não pago", style="Perigo.TButton")
        else:
            self.btn_pagamento.configure(text="Marcar como pago", style="Sucesso.TButton")
        automatica = titulo is not None and titulo["pagamento_automatico"]
        self.btn_automatico.configure(
            text="Tirar do débito automático" if automatica else "Pôr no débito automático")
        # Só faz sentido ligar/desligar o que se repete todo mês.
        regra = self._regra_da_linha(titulo)
        if regra is None:
            self.btn_fixa.configure(text="Desativar", state="disabled")
        elif regra["ativo"]:
            self.btn_fixa.configure(text="Desativar", state="normal",
                                    style="Perigo.TButton")
        else:
            self.btn_fixa.configure(text="Ativar", state="normal",
                                    style="Sucesso.TButton")

    @staticmethod
    def _regra_da_linha(titulo):
        """A conta fixa por trás da linha escolhida, se houver."""
        if titulo is None or not titulo["recorrencia_id"]:
            return None
        return db.query_one("SELECT * FROM recorrencia WHERE id = ?",
                            (titulo["recorrencia_id"],))

    def alternar_fixa(self) -> None:
        """Liga ou desliga a repetição da conta fixa da linha escolhida.

        Desativada, os meses seguintes saem da lista na hora; o mês atual e o
        histórico ficam. Ativada de novo, os meses à frente voltam.
        """
        titulo = self._titulo_selecionado()
        if titulo is None:
            messagebox.showinfo("Contas", "Escolha antes uma linha da lista.", parent=self)
            return
        regra = self._regra_da_linha(titulo)
        if regra is None:
            messagebox.showinfo(
                "Não é uma conta fixa",
                f"'{titulo['descricao']}' é uma conta avulsa: ela só existe neste mês.\n\n"
                "Para tirá-la da lista use 'Cancelar conta' ou 'Apagar'.", parent=self)
            return

        recebe = titulo["tipo"] == "RECEBER"
        if not regra["ativo"]:
            if not messagebox.askyesno(
                    "Ativar",
                    f"'{titulo['descricao']}' volta a"
                    f" {'entrar' if recebe else 'ser cobrada'} todo mês, a partir deste.\n\n"
                    "Os próximos meses voltam para a lista.\n\nConfirma?", parent=self):
                return
            criados = services.reativar_recorrencia(regra["id"])
            self._apos()
            self.app.notificar(f"'{titulo['descricao']}' ativada: {criados} mês(es)"
                               " voltaram para a lista.")
            return

        em_aberto = db.query_one(
            "SELECT COUNT(*) AS c FROM titulo WHERE recorrencia_id = ?"
            " AND status = 'ABERTO' AND competencia >= ?",
            (titulo["recorrencia_id"], services.mes_atual()))["c"]
        if not messagebox.askyesno(
                "Desativar",
                f"'{titulo['descricao']}' deixa de"
                f" {'entrar' if recebe else 'ser cobrada'} deste mês em diante.\n\n"
                f"{em_aberto} mês(es) em aberto saem da lista agora, incluindo o mês atual."
                f" Tudo o que já foi {'recebido' if recebe else 'pago'} continua no"
                " histórico.\n\nConfirma?", parent=self):
            return
        removidos = services.pausar_recorrencia(titulo["recorrencia_id"])
        self._apos()
        self.app.notificar(
            f"'{titulo['descricao']}' desativada: {removidos} mês(es) em aberto saíram da"
            " lista, deste mês em diante. Para voltar, use o botão 'Ativar'.")

    def alternar_automatico(self) -> None:
        """Liga ou desliga o débito automático da conta escolhida."""
        titulo = self._titulo_selecionado()
        if titulo is None:
            messagebox.showinfo("Contas", "Escolha antes uma linha da lista.", parent=self)
            return
        ligar = not titulo["pagamento_automatico"]
        propagar = False
        if titulo["recorrencia_id"]:
            propagar = messagebox.askyesno(
                "Débito automático",
                f"'{titulo['descricao']}' é uma conta fixa.\n\n"
                + ("Valer também para os próximos meses?" if ligar
                   else "Tirar também dos próximos meses?"),
                parent=self)
        try:
            services.definir_pagamento_automatico(titulo["id"], ligar, propagar_fixa=propagar)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Débito automático", str(erro), parent=self)
            return
        self._apos()
        if ligar:
            self.app.notificar(f"'{titulo['descricao']}' entra no débito automático:"
                               " o desconto acontece sozinho no vencimento.")
        else:
            self.app.notificar(f"'{titulo['descricao']}' volta a ser paga por você.")

    def alternar_pagamento(self) -> None:
        if self._status_selecionado() == "QUITADO":
            self.estornar()
        else:
            self.baixar()

    def baixar(self) -> None:
        titulo_id = self._selecionado()
        if not titulo_id:
            return
        varias = self._varias_linhas()
        if not varias and self._status_selecionado() == "CANCELADO":
            messagebox.showinfo("Marcar como pago", "Esta conta está cancelada.", parent=self)
            return
        juntos = (self._ids_selecionados() if varias
                  else self._grupos.get(str(titulo_id), []))
        if varias:
            juntos = [i for i in juntos if self._status_de(i) == "ABERTO"]
            if not juntos:
                perguntas.avisar(self, "Marcar como pago",
                                 "Nenhuma das linhas selecionadas está em aberto.")
                return
            if len(juntos) == 1:
                DialogoBaixa(self, juntos[0], lambda: self._apos_pagar(juntos[0]))
                return
        if len(juntos) > 1:
            titulos = [services.obter_titulo(i) for i in juntos]
            total = round(sum(float(t["valor"]) for t in titulos), 2)
            por_id = {t["id"]: t for t in titulos}
            hoje = services.hoje_iso()

            def item(t, marcado: bool) -> tuple:
                mes = services.mes_curto(t["competencia"] or t["vencimento"][:7])
                vencida = t["vencimento"] < hoje
                rotulo = f"{mes}  —  {services.moeda(t['valor'])}"
                if varias:
                    rotulo = f"{t['descricao']}  —  {rotulo}"
                return (rotulo,
                        f"Vence {services.para_br(t['vencimento'])}"
                        + ("  ·  já venceu" if vencida else ""),
                        t["id"], marcado)

            def resumo(ids: list) -> str:
                soma = round(sum(float(por_id[i]["valor"]) for i in ids), 2)
                return (f"Vai pagar {len(ids)} de {len(titulos)}:"
                        f" {services.moeda(soma)}")

            if varias:
                # Quem selecionou várias linhas quer pagar todas: vêm marcadas.
                pergunta = (f"{len(titulos)} contas em aberto selecionadas, somando"
                            f" {services.moeda(total)}. Desmarque as que não vai pagar.")
            else:
                pergunta = (f"Esta linha junta {len(juntos)} meses de"
                            f" '{titulos[0]['descricao']}', somando"
                            f" {services.moeda(total)}. Marque quais você está pagando.")
            escolhidos = perguntas.marcar(
                self, "Marcar como pago", pergunta,
                [item(t, varias or n == 0) for n, t in enumerate(titulos)],
                detalhe="Abre uma janela por conta marcada, na ordem, para conferir a"
                        " conta e a data de cada pagamento. Fechar uma janela"
                        " interrompe as seguintes.",
                resumo=resumo)
            if not escolhidos:
                return
            self._pagar_em_sequencia([i for i in juntos if i in escolhidos])
            return
        DialogoBaixa(self, titulo_id, lambda: self._apos_pagar(titulo_id))

    def _pagar_em_sequencia(self, ids: list[int], _posicao: int = 1,
                            _total: int | None = None) -> None:
        """Abre o pagamento de cada título, um depois do outro.

        Um por vez, e não um pagamento único: cada mês é um lançamento próprio,
        com a data e a conta em que de fato saiu. Somá-los num só apagaria do
        histórico qual mês foi pago quando.
        """
        if not ids:
            return
        total = _total or len(ids)
        atual, resto = ids[0], ids[1:]

        def seguinte() -> None:
            self._apos_pagar(atual)
            titulo = services.obter_titulo(atual)
            if titulo is not None and titulo["status"] == "QUITADO" and resto:
                self.after(50, lambda: self._pagar_em_sequencia(resto, _posicao + 1, total))

        DialogoBaixa(self, atual, seguinte,
                     posicao=(_posicao, total) if total > 1 else None)

    def _apos_pagar(self, titulo_id: int) -> None:
        self._apos()
        titulo = services.obter_titulo(titulo_id)
        if titulo is None or titulo["status"] != "QUITADO":
            return
        self._ultimo_pago = titulo_id
        self.lbl_desfazer.configure(
            text=f"'{titulo['descricao']}' marcada como paga"
                 f" ({services.moeda(titulo['valor_liquidado'])}"
                 f" em {services.para_br(titulo['liquidado_em'])}). Foi sem querer?")
        self.barra_desfazer.pack(fill="x", pady=(10, 0), before=self.tabela)
        if self._timer_desfazer:
            self.after_cancel(self._timer_desfazer)
        self._timer_desfazer = self.after(30000, self._esconder_desfazer)

    def _esconder_desfazer(self) -> None:
        self.barra_desfazer.pack_forget()
        self._ultimo_pago = None
        if self._timer_desfazer:
            self.after_cancel(self._timer_desfazer)
            self._timer_desfazer = None

    def _desfazer_ultimo(self) -> None:
        titulo_id = self._ultimo_pago
        self._esconder_desfazer()
        if titulo_id is None:
            return
        try:
            resultado = services.estornar_titulo(titulo_id)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Marcar como não pago", str(erro), parent=self)
            return
        self._apos()
        self._notificar_estorno(resultado)

    def _em_lote(self, titulo: str, ids: list[int], acao, feito: str) -> None:
        """Aplica ``acao`` a cada título; os que a regra recusa são contados à parte."""
        certos, recusados = 0, []
        for titulo_id in ids:
            try:
                acao(titulo_id)
                certos += 1
            except services.RegraNegocioError as erro:
                atual = services.obter_titulo(titulo_id)
                nome = atual["descricao"] if atual is not None else f"#{titulo_id}"
                recusados.append(f"• {nome}: {erro}")
        self._apos()
        if recusados:
            perguntas.avisar(self, titulo, "\n".join(recusados[:8])
                             + (f"\n… e mais {len(recusados) - 8}" if len(recusados) > 8 else ""),
                             destaque=f"{certos} {feito}; {len(recusados)} não puderam ser.")
        else:
            self.app.notificar(f"{certos} conta(s) {feito}.")

    def _estornar_varias(self) -> None:
        titulos = [t for t in (services.obter_titulo(i) for i in self._ids_selecionados())
                   if t is not None and t["status"] == "QUITADO"]
        if not titulos:
            perguntas.avisar(self, "Marcar como não pago",
                             "Nenhuma das linhas selecionadas está paga.")
            return
        if perguntas.escolher(
                self, "Marcar como não pago",
                f"Desfazer o pagamento de {self._resumo_dos(titulos)}?",
                [("Não, deixar como está", "", None),
                 ("Sim, voltar todas para Em aberto",
                  "O dinheiro volta para a conta de onde saiu e o registro de cada"
                  " pagamento é removido.", "sim")],
                detalhe=self._lista_curta(titulos)) != "sim":
            return
        self._em_lote("Marcar como não pago", [t["id"] for t in titulos],
                      services.estornar_titulo, "voltaram para Em aberto")

    def estornar(self) -> None:
        if self._varias_linhas():
            self._estornar_varias()
            return
        titulo_id = self._selecionado()
        if not titulo_id:
            return
        if self._status_selecionado() != "QUITADO":
            messagebox.showinfo("Marcar como não pago",
                                "Esta conta ainda não está paga. Para ver as pagas, escolha"
                                " 'Já pagas' (ou 'Todas') no filtro.", parent=self)
            return
        if not messagebox.askyesno(
                "Marcar como não pago",
                "A conta volta a ficar em aberto, o dinheiro volta para a conta de onde saiu e"
                " o registro criado pelo pagamento é removido. Se foi um pagamento parcial, a"
                " conta com o que faltou também sai.\n\nConfirma?", parent=self):
            return
        try:
            resultado = services.estornar_titulo(titulo_id)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Marcar como não pago", str(erro), parent=self)
            return
        self._apos()
        self._notificar_estorno(resultado)

    def _notificar_estorno(self, resultado: dict) -> None:
        texto = "Conta marcada como não paga: voltou para Em aberto."
        if resultado.get("sobras_removidas"):
            texto += " A conta com o que faltou também foi removida."
        self.app.notificar(texto)
        self._ajustar_botao_pagamento()

    def cancelar(self) -> None:
        if self._varias_linhas():
            titulos = [t for t in (services.obter_titulo(i) for i in self._ids_selecionados())
                       if t is not None and t["status"] == "ABERTO"]
            if not titulos:
                perguntas.avisar(self, "Cancelar contas",
                                 "Nenhuma das linhas selecionadas está em aberto.")
                return
            if perguntas.escolher(
                    self, "Cancelar contas",
                    f"Cancelar {self._resumo_dos(titulos)}?",
                    [("Não, deixar como está", "", None),
                     ("Sim, cancelar todas",
                      "Ficam guardadas no histórico, mas deixam de ser cobradas nos"
                      " totais.", "sim")],
                    detalhe=self._lista_curta(titulos)) != "sim":
                return
            self._em_lote("Cancelar contas", [t["id"] for t in titulos],
                          services.cancelar_titulo, "canceladas")
            return
        titulo_id = self._selecionado()
        if not titulo_id:
            return
        if not messagebox.askyesno(
                "Cancelar conta",
                "A conta fica guardada no histórico, mas deixa de ser cobrada nos totais."
                "\n\nConfirma?", parent=self):
            return
        try:
            services.cancelar_titulo(titulo_id)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Cancelar conta", str(erro), parent=self)
            return
        self._apos()

    def reparcelar(self) -> None:
        """Refaz o que falta pagar: em quantas vezes, de quando, por quanto."""
        titulo_id = self._selecionado()
        if not titulo_id:
            return
        pode, motivo = services.pode_reparcelar(titulo_id)
        if not pode:
            perguntas.avisar(self, "Não dá para mexer nas parcelas", motivo)
            return
        DialogoReparcelar(self, titulo_id, self._apos_reparcelar)

    def _apos_reparcelar(self, recado: str) -> None:
        self._apos()
        self.app.notificar(recado)

    def excluir(self) -> None:
        """Apaga a conta — e, sendo de uma série, oferece parar a série toda.

        Quem apaga a mensalidade de novembro de uma assinatura que cancelou não
        quer apagar só novembro. Antes, a conta fixa continuava ativa e os meses
        de fora da tela sobreviviam ao gesto: cancelar virava tarefa mensal.
        """
        if self._varias_linhas():
            self._excluir_varias()
            return
        titulo_id = self._selecionado()
        if not titulo_id:
            return
        serie = services.serie_do_titulo(titulo_id)
        if serie["e_fixa"] and serie["quantas"] > 1:
            quantas = serie["quantas"]
            escolha = perguntas.escolher(
                self, "Apagar conta",
                f"'{serie['nome']}' se repete: há {quantas} mês(es) em aberto, de"
                f" {services.mes_curto(serie['primeira'])} a"
                f" {services.mes_curto(serie['ultima'])}.",
                [("Apagar só este mês",
                  "Os outros meses continuam, e a conta segue se repetindo.", "um"),
                 ("Apagar este e parar de repetir",
                  f"Os {quantas} meses em aberto saem da lista e a repetição termina."
                  " O que já foi pago continua no histórico.", "serie")],
                detalhe=f"Total em aberto: {services.moeda(serie['total'])}")
            if escolha is None:
                return
            if escolha == "serie":
                try:
                    resultado = services.encerrar_serie_do_titulo(titulo_id)
                except services.RegraNegocioError as erro:
                    perguntas.avisar(self, "Não é possível apagar", str(erro))
                    return
                self._apos()
                self.app.notificar(
                    f"'{resultado['nome']}' parou de se repetir —"
                    f" {resultado['removidos']} mês(es) saíram da lista.")
                return
        elif not messagebox.askyesno(
                "Apagar conta",
                "A conta será apagada definitivamente.\n"
                "Se ela já foi paga, desfaça o pagamento antes.\n\nConfirma?", parent=self):
            return
        try:
            services.excluir_titulo(titulo_id)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não é possível apagar", str(erro), parent=self)
            return
        self._apos()

    def _excluir_varias(self) -> None:
        """Apaga de uma vez as contas selecionadas.

        Só as selecionadas: as contas fixas continuam se repetindo nos meses
        seguintes. Parar uma série inteira é decisão de uma conta por vez.
        As já pagas não são apagadas — o pagamento precisa ser desfeito antes.
        """
        titulos = [t for t in (services.obter_titulo(i) for i in self._ids_selecionados())
                   if t is not None]
        pagas = [t for t in titulos if t["status"] == "QUITADO"]
        apagaveis = [t for t in titulos if t["status"] != "QUITADO"]
        if not apagaveis:
            perguntas.avisar(self, "Apagar contas",
                             "Todas as selecionadas já foram pagas. Desfaça o pagamento"
                             " antes de apagar.")
            return
        detalhe = self._lista_curta(apagaveis)
        if pagas:
            detalhe += (f"\n\n{len(pagas)} já paga(s) ficam de fora: desfaça o pagamento"
                        " antes de apagar.")
        if any(t["recorrencia_id"] for t in apagaveis):
            detalhe += ("\n\nAs contas fixas continuam se repetindo nos próximos meses;"
                        " só os meses selecionados saem.")
        if perguntas.escolher(
                self, "Apagar contas",
                f"Apagar definitivamente {self._resumo_dos(apagaveis)}?",
                [("Não, deixar como está", "", None),
                 (f"Sim, apagar as {len(apagaveis)}", "Esta ação não pode ser desfeita.",
                  "sim")],
                detalhe=detalhe) != "sim":
            return
        self._em_lote("Apagar contas", [t["id"] for t in apagaveis],
                      services.excluir_titulo, "apagadas")

    def _apos(self) -> None:
        self.recarregar()
        self.app.atualizar_dependentes()
        self._ajustar_botao_pagamento()


# --------------------------------------------------------------------------- #
class DialogoReparcelar(tk.Toplevel):
    """Refaz o que falta pagar: em quantas vezes, a partir de quando, por quanto.

    Uma janela só para três pedidos que são o mesmo: quitar de uma vez é
    reparcelar em uma, esticar é reparcelar em mais, e negociar desconto é
    reparcelar por menos. Separá-los em três botões faria a pessoa procurar
    qual deles corresponde ao acordo que ela fez.
    """

    def __init__(self, master, titulo_id: int, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.titulo_id = titulo_id
        self.ao_salvar = ao_salvar
        self.serie = services.base_do_reparcelamento(titulo_id)
        atrasadas = self.serie["so_atrasadas"]
        self.title("Dividir o atraso" if atrasadas else "Mudar as parcelas")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text=self.serie["nome"], bg=CORES["superficie"],
                 fg=CORES["texto"], font=(FONTE, 15, "bold"), anchor="w").pack(fill="x")
        meses = (f"de {services.mes_curto(self.serie['primeira'])} a"
                 f" {services.mes_curto(self.serie['ultima'])}"
                 if self.serie["quantas"] > 1 else
                 f"de {services.mes_curto(self.serie['primeira'])}")
        if atrasadas:
            resumo = (f"{self.serie['quantas']} mês(es) sem pagar, {meses}:"
                      f" {services.moeda(self.serie['total'])} em atraso.\n"
                      "Divida o atraso em parcelas à parte. A conta continua se repetindo"
                      " normalmente todo mês.")
        elif self.serie["sem_prazo_em_dia"]:
            resumo = (f"Conta fixa em dia. Os {self.serie['quantas']} mês(es) já lançados,"
                      f" {meses}, somam {services.moeda(self.serie['total'])}.\n"
                      "Diga em quantas vezes e por quanto ficou o acordo: a repetição"
                      " automática se encerra e ficam só as parcelas novas.")
        else:
            resumo = (f"Falta pagar {services.moeda(self.serie['total'])} em"
                      f" {self.serie['quantas']} parcela(s), {meses}.")
        tk.Label(topo, bg=CORES["superficie"], fg=CORES["texto_suave"],
                 font=(FONTE, 10), anchor="w", justify="left", wraplength=580,
                 text=resumo).pack(fill="x", pady=(4, 0))
        if self.serie["sem_prazo_em_dia"]:
            # Muitas vezes a "alteração" é só o valor da mensalidade: para isso
            # a conta não precisa deixar de se repetir.
            ttk.Button(topo, text="Só mudar o valor de cada mês (continua se repetindo)",
                       command=self._so_mudar_valor).pack(anchor="w", pady=(10, 0))

        corpo = ttk.Frame(self, padding=(24, 18))
        corpo.pack(fill="both", expand=True)

        linha = ttk.Frame(corpo)
        linha.pack(fill="x")
        ttk.Label(linha, text="Em quantas vezes:", style="Campo.TLabel").pack(side="left")
        self.var_parcelas = tk.StringVar(value=str(self.serie["quantas"]))
        self.sp_parcelas = ttk.Spinbox(linha, from_=1, to=services.PARCELAS_MAXIMAS,
                                       width=5, textvariable=self.var_parcelas,
                                       command=self._recalcular)
        self.sp_parcelas.pack(side="left", padx=(8, 16))
        self.var_parcelas.trace_add("write", lambda *_: self._recalcular())
        # Atalho para o pedido mais comum: acabar com isso de uma vez.
        ttk.Button(linha, text="Pagar tudo num mês só",
                   command=lambda: self.var_parcelas.set("1")).pack(side="left")

        linha2 = ttk.Frame(corpo)
        linha2.pack(fill="x", pady=(14, 0))
        ttk.Label(linha2, text="Primeira parcela vence em:",
                  style="Campo.TLabel").pack(side="left")
        self.dt_vencimento = CampoData(
            linha2, self.serie.get("proximo_vencimento") if atrasadas
            else self.serie["abertas"][0]["vencimento"])
        self.dt_vencimento.pack(side="left", padx=8)

        linha3 = ttk.Frame(corpo)
        linha3.pack(fill="x", pady=(14, 0))
        ttk.Label(linha3, text="Total a pagar:", style="Campo.TLabel").pack(side="left")
        self.cp_total = CampoValor(linha3, width=12)
        self.cp_total.set_valor(self.serie["total"])
        self.cp_total.pack(side="left", padx=8)
        self.cp_total.var.trace_add("write", lambda *_: self._recalcular())
        ttk.Label(linha3, style="Dica.TLabel",
                  text="Mude só se combinou outro valor — desconto, acordo.").pack(
            side="left", padx=8)

        self.lbl_conta = ttk.Label(corpo, style="Secao.TLabel", wraplength=560,
                                   justify="left")
        self.lbl_conta.pack(anchor="w", pady=(16, 0))
        self.lbl_aviso = ttk.Label(corpo, style="Dica.TLabel", wraplength=560,
                                   justify="left")
        self.lbl_aviso.pack(anchor="w", pady=(6, 0))

        rodape = ttk.Frame(corpo)
        rodape.pack(fill="x", pady=(18, 0))
        ttk.Button(rodape, text="Cancelar", command=self.destroy).pack(side="right")
        ttk.Button(rodape, text="Refazer as parcelas", style="Primario.TButton",
                   command=self.salvar).pack(side="right", padx=8)

        self._recalcular()
        centralizar(self, 640, 430)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    # ------------------------------------------------------------------ #
    def _so_mudar_valor(self) -> None:
        """Troca esta janela pela de reajuste da conta fixa."""
        master, rec_id, ao_salvar = self.master, self.serie["recorrencia_id"], self.ao_salvar
        self.destroy()
        DialogoReajuste(master, rec_id,
                        lambda: ao_salvar("Valor da conta fixa atualizado."))

    def _quantas(self) -> int:
        try:
            return max(int(self.var_parcelas.get() or 0), 0)
        except ValueError:
            return 0

    def _total(self) -> float:
        try:
            return self.cp_total.get_valor() if self.cp_total.var.get().strip() else 0.0
        except Exception:
            return 0.0

    def _recalcular(self) -> None:
        """Conta na tela o que vai ser lançado, antes de salvar."""
        parcelas, total = self._quantas(), self._total()
        if parcelas < 1 or total <= 0:
            self.lbl_conta.configure(text="")
            self.lbl_aviso.configure(text="")
            return
        parcela = round(total / parcelas, 2)
        sobra = round(total - parcela * parcelas, 2)
        if parcelas == 1:
            texto = f"Uma parcela só, de {services.moeda(total)}."
        elif abs(sobra) > 0.005:
            texto = (f"{parcelas} parcelas de {services.moeda(parcela)}"
                     f" — a primeira de {services.moeda(round(parcela + sobra, 2))}.")
        else:
            texto = f"{parcelas} parcelas de {services.moeda(parcela)}."
        self.lbl_conta.configure(text=texto)

        if self.serie["so_atrasadas"]:
            avisos = [f"Os {self.serie['quantas']} mês(es) atrasados saem da lista de"
                      " Em aberto (ficam no histórico como renegociados) e no lugar"
                      " entram estas parcelas, com '— atrasado' no nome."]
        else:
            avisos = [f"{self.serie['quantas']} parcela(s) em aberto serão substituídas."]
        desconto = round(self.serie["total"] - total, 2)
        if desconto > 0.005:
            avisos.append(f"Você está registrando um desconto de"
                          f" {services.moeda(desconto)}.")
        elif desconto < -0.005:
            avisos.append(f"O total ficou {services.moeda(abs(desconto))} maior do que"
                          " o que estava lançado.")
        if self.serie["so_atrasadas"]:
            avisos.append("A conta continua se repetindo nos próximos meses.")
        elif self.serie["e_fixa"]:
            avisos.append("A repetição automática desta conta se encerra; as parcelas"
                          " novas ficam soltas, para editar uma a uma.")
        avisos.append("O que já foi pago não é tocado.")
        self.lbl_aviso.configure(text="  ".join(avisos))

    def salvar(self) -> None:
        try:
            resultado = services.reparcelar(
                self.titulo_id, self._quantas(), self.dt_vencimento.get_iso(),
                self._total())
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Não foi possível", str(erro))
            return
        except ValueError as erro:
            perguntas.avisar(self, "Data inválida", str(erro))
            return
        if resultado["parcelas"] == 1:
            recado = (f"'{resultado['nome']}' virou uma parcela só de"
                      f" {services.moeda(resultado['total_agora'])}, em"
                      f" {services.para_br(resultado['primeiro_vencimento'])}.")
        else:
            recado = (f"'{resultado['nome']}' agora tem {resultado['parcelas']} parcelas"
                      f" de {services.moeda(resultado['valor_parcela'])}, até"
                      f" {services.para_br(resultado['ultimo_vencimento'])}.")
        if resultado["so_atrasadas"]:
            recado = "O atraso de " + recado[0].lower() + recado[1:]
            recado += " A conta continua se repetindo todo mês."
        if resultado["desconto"] > 0.005:
            recado += f" Desconto de {services.moeda(resultado['desconto'])}."
        self.destroy()
        self.ao_salvar(recado)


# --------------------------------------------------------------------------- #
class DialogoTitulo(tk.Toplevel):
    def __init__(self, master, titulo_id: int | None, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.titulo_id = titulo_id
        self.ao_salvar = ao_salvar
        self.recorrencia_id: int | None = None
        # O grupo saiu do formulário; numa correção o que já estava gravado fica.
        self.centro_atual: int | None = None
        self.competencia = services.mes_atual()
        self.valor_original = 0.0
        self.title("Cadastrar conta" if titulo_id is None else f"Corrigir conta nº {titulo_id}")
        self.configure(bg=CORES["fundo"])
        # Formulário longo: quem tiver tela pequena pode esticar a janela.
        self.resizable(True, True)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=12)
        topo.pack(fill="x")
        tk.Label(topo, text="Conta a pagar ou a receber", bg=CORES["superficie"],
                 fg=CORES["texto"], font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="Cadastre agora e marque como pago quando acontecer de verdade.",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 10),
                 anchor="w").pack(fill="x", pady=(2, 0))

        # Formulário comprido: em vez de espremer tudo, ele rola. Os botões
        # ficam fora da rolagem, sempre à vista — "Salvar" que some quando a
        # tela é pequena é a pior coisa que um formulário faz.
        self.area = AreaRolavel(self)
        self.area.pack(fill="both", expand=True)
        corpo = ttk.Frame(self.area.interno, padding=(22, 14))
        corpo.pack(fill="both", expand=True)
        corpo.columnconfigure(0, weight=1)

        # --- 1. o que é ---------------------------------------------------
        bloco = self._secao(corpo, "1", "O que é esta conta",
                            "O tipo define se o dinheiro sai ou entra.")
        linha = ttk.Frame(bloco)
        linha.pack(fill="x")
        coluna = self._campo(linha, "Esta conta é...", lado="left")
        self.cb_tipo = ttk.Combobox(coluna, state="readonly", width=20,
                                    values=["Para eu pagar", "Para eu receber"])
        self.cb_tipo.set("Para eu pagar")
        self.cb_tipo.pack(anchor="w")
        self.cb_tipo.bind("<<ComboboxSelected>>", lambda _e: self._ajustar_categorias())

        coluna = self._campo(bloco, "Descrição",
                             "Ex.: Conta de luz de março, Mensalidade da faculdade.")
        self.var_desc = tk.StringVar()
        ttk.Entry(coluna, textvariable=self.var_desc).pack(fill="x")

        # --- 2. quando e quanto -------------------------------------------
        bloco = self._secao(corpo, "2", "Quando vence e quanto é",
                            "Sendo parcelado, esta é a data da primeira parcela.")
        linha = ttk.Frame(bloco)
        linha.pack(fill="x")
        coluna = self._campo(linha, "Vence em", lado="left")
        self.dt_venc = CampoData(coluna, services.hoje_iso())
        self.dt_venc.pack(anchor="w")
        self.dt_venc.var.trace_add("write", lambda *_: self._mostrar_parcelas())

        coluna = self._campo(linha, "Valor (R$)", lado="left")
        self.cp_valor = CampoValor(coluna, width=16)
        self.cp_valor.pack(anchor="w")

        # --- 3. de onde sai o dinheiro -------------------------------------
        bloco = self._secao(corpo, "3", "De onde sai o dinheiro",
                            "Nada é descontado agora: isto só diz de onde sairá"
                            " quando a conta for paga.")
        coluna = self._campo(
            bloco, "De qual conta vai sair o dinheiro?",
            "Conta corrente, carteira, poupança ou cartão. Já vem pré-escolhida"
            " na hora de dar baixa.")
        self.lbl_pagamento = coluna.titulo
        linha = ttk.Frame(coluna)
        linha.pack(fill="x")
        self.sel_pagamento = SeletorConta(linha, tipos=("ATIVO", "PASSIVO"), width=52,
                                          rotulo_vazio="(decidir na hora do pagamento)")
        self.sel_pagamento.pack(side="left")
        # Débito automático: o sistema desconta sozinho no vencimento, sem você
        # precisar marcar como pago.
        self.var_automatico = tk.BooleanVar(value=False)
        ttk.Checkbutton(linha, variable=self.var_automatico,
                        text="É débito automático nesta conta").pack(side="left", padx=12)
        # Mantido apenas para preservar o que já foi cadastrado antes deste campo.
        self.var_pessoa = tk.StringVar()

        coluna = self._campo(
            bloco, "Categoria do gasto",
            "Serve para o sistema saber em que grupo lançar quando você pagar.")
        self.lbl_categoria = coluna.titulo
        self.lbl_categoria_dica = coluna.dica
        self.sel_conta = SeletorConta(coluna, tipos=("DESPESA",), width=60)
        self.sel_conta.pack(anchor="w")

        # --- 4. repetição --------------------------------------------------
        bloco = self._secao(corpo, "4", "Repete todo mês?",
                            "Conta fixa e parcelamento são a mesma coisa aqui: a"
                            " diferença é ter prazo ou não.")
        self.quadro_fixa = ttk.Frame(bloco)
        self.quadro_fixa.pack(fill="x")
        self.var_fixa = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.quadro_fixa, variable=self.var_fixa,
                        command=self._alternar_fixa,
                        text="Sim, repete todo mês").pack(anchor="w")
        self.linha_fixa = ttk.Frame(self.quadro_fixa)

        ttk.Label(self.linha_fixa, text="Até quando", style="Campo.TLabel").pack(
            anchor="w", pady=(8, 2))
        self.var_prazo = tk.StringVar(value="parcelas")
        linha_prazo = ttk.Frame(self.linha_fixa)
        linha_prazo.pack(anchor="w")
        ttk.Radiobutton(linha_prazo, variable=self.var_prazo, value="parcelas",
                        command=self._mostrar_parcelas, text="Por").pack(side="left")
        self.var_meses = tk.IntVar(value=0)
        ttk.Spinbox(linha_prazo, from_=0, to=120, textvariable=self.var_meses, width=5,
                    command=self._mostrar_parcelas).pack(side="left", padx=6)
        ttk.Label(linha_prazo, text="parcelas  (0 = sem prazo, repete até encerrar)",
                  style="Dica.TLabel").pack(side="left")

        linha_ate = ttk.Frame(self.linha_fixa)
        linha_ate.pack(anchor="w", pady=(4, 0))
        ttk.Radiobutton(linha_ate, variable=self.var_prazo, value="ate",
                        command=self._mostrar_parcelas,
                        text="Até a última em").pack(side="left")
        self.dt_ate = CampoData(linha_ate, services.hoje_iso())
        self.dt_ate.pack(side="left", padx=6)
        self.dt_ate.var.trace_add("write", lambda *_: self._mostrar_parcelas())
        ttk.Label(linha_ate, text="(divide o valor entre os meses até lá)",
                  style="Dica.TLabel").pack(side="left")

        ttk.Label(self.linha_fixa, text="O valor que você digitou acima é...",
                  style="Campo.TLabel").pack(anchor="w", pady=(10, 2))
        # Com prazo, o valor digitado pode ser a parcela ou o total a dividir.
        self.var_base = tk.StringVar(value="parcela")
        linha_base = ttk.Frame(self.linha_fixa)
        linha_base.pack(anchor="w")
        ttk.Radiobutton(linha_base, variable=self.var_base, value="parcela",
                        command=self._mostrar_parcelas,
                        text="de cada parcela").pack(anchor="w")
        ttk.Radiobutton(linha_base, variable=self.var_base, value="total",
                        command=self._mostrar_parcelas,
                        text="o total, para dividir pelas parcelas").pack(anchor="w")
        self.lbl_parcelas = ttk.Label(self.linha_fixa, style="Secao.TLabel",
                                      wraplength=560, justify="left")
        self.lbl_parcelas.pack(anchor="w", pady=(8, 0))

        # --- 5. atraso -----------------------------------------------------
        bloco = self._secao(corpo, "5", "Se atrasar",
                            "Multa e juros entram sozinhos a partir do dia seguinte"
                            " ao vencimento. Deixe em zero para não cobrar nada.")
        atraso = ttk.Frame(bloco)
        atraso.pack(anchor="w")
        ttk.Label(atraso, text="Multa de", style="Dica.TLabel").pack(side="left")
        self.var_multa = tk.StringVar(value=db.get_config("multa_padrao", "0"))
        ttk.Spinbox(atraso, from_=0, to=100, increment=0.5, width=6,
                    textvariable=self.var_multa).pack(side="left", padx=6)
        ttk.Label(atraso, text="%  (uma vez só)   ·   juros de",
                  style="Dica.TLabel").pack(side="left")
        self.var_juros = tk.StringVar(value=db.get_config("juros_padrao", "0"))
        ttk.Spinbox(atraso, from_=0, to=100, increment=0.5, width=6,
                    textvariable=self.var_juros).pack(side="left", padx=6)
        ttk.Label(atraso, text="% ao mês  (proporcional aos dias)",
                  style="Dica.TLabel").pack(side="left")

        # --- 6. observação -------------------------------------------------
        bloco = self._secao(corpo, "6", "Observação",
                            "Opcional. Fica guardada junto da conta.")
        self.txt_obs = tk.Text(bloco, height=2, font=(FONTE, 10), relief="solid",
                               borderwidth=1)
        self.txt_obs.pack(fill="x")

        self.lbl_fixa = ttk.Label(corpo, style="Dica.TLabel", wraplength=680,
                                  justify="left")
        self.lbl_fixa.pack(anchor="w", pady=(10, 0))

        # Os botões ficam fora da área que rola.
        rodape = ttk.Frame(self, padding=(22, 12))
        rodape.pack(fill="x", side="bottom")
        ttk.Separator(self).pack(fill="x", side="bottom")
        ttk.Button(rodape, text="Salvar", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(rodape, text="Cancelar", command=self.destroy).pack(side="right",
                                                                       padx=8)

        self.cp_valor.ao_mudar(self._mostrar_parcelas)
        self.var_meses.trace_add("write", lambda *_: self._mostrar_parcelas())

        self._carregar()
        centralizar(self, 880, 760)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    # ------------------------------------------------------------------ #
    @staticmethod
    def _secao(pai, numero: str, titulo: str, descricao: str = "") -> ttk.Frame:
        """Um bloco do formulário, com número, título e o que ele serve.

        Um formulário comprido sem divisão vira uma parede de campos: a pessoa
        não sabe onde está nem quanto falta. Cada bloco responde a uma pergunta.
        """
        quadro = ttk.Frame(pai, style="Superficie.TFrame", padding=(14, 12))
        quadro.configure(relief="solid", borderwidth=1)
        quadro.pack(fill="x", pady=(0, 10))

        cabecalho = ttk.Frame(quadro, style="Superficie.TFrame")
        cabecalho.pack(fill="x")
        tk.Label(cabecalho, text=numero, bg=CORES["primaria"], fg="#ffffff",
                 font=(FONTE, 9, "bold"), width=3).pack(side="left")
        ttk.Label(cabecalho, text=titulo, style="SecaoSuperficie.TLabel").pack(
            side="left", padx=8)
        if descricao:
            ttk.Label(quadro, text=descricao, style="DicaSuperficie.TLabel",
                      wraplength=700, justify="left").pack(anchor="w", pady=(2, 0))

        corpo = ttk.Frame(quadro, style="Superficie.TFrame")
        corpo.pack(fill="x", pady=(10, 0))
        return corpo

    @staticmethod
    def _campo(pai, titulo: str, dica: str = "", lado: str | None = None) -> ttk.Frame:
        """Rótulo (e dica) acima do campo, devolvendo onde pôr o campo.

        O quadro devolvido carrega `.titulo` e `.dica`, porque alguns rótulos
        mudam de texto conforme a conta é de pagar ou de receber.
        """
        quadro = ttk.Frame(pai, style="Superficie.TFrame")
        if lado:
            quadro.pack(side=lado, anchor="n", padx=(0, 20))
        else:
            quadro.pack(fill="x", pady=(0, 8))
        quadro.titulo = ttk.Label(quadro, text=titulo, style="CampoSuperficie.TLabel")
        quadro.titulo.pack(anchor="w")
        quadro.dica = None
        if dica:
            quadro.dica = ttk.Label(quadro, text=dica, style="DicaSuperficie.TLabel",
                                    wraplength=700, justify="left")
            quadro.dica.pack(anchor="w", pady=(0, 3))
        return quadro

    def _ajustar_categorias(self) -> None:
        pagar = self.cb_tipo.get() == "Para eu pagar"
        self.sel_conta._tipos = ("DESPESA",) if pagar else ("RECEITA",)
        self.sel_conta.set("")
        self.sel_conta.recarregar()
        self.lbl_categoria.configure(
            text="Categoria do gasto" if pagar else "Origem do dinheiro")
        self.lbl_pagamento.configure(
            text="De qual conta vai sair o dinheiro?" if pagar
                 else "Em qual conta o dinheiro vai entrar?")

    def _quantas_parcelas(self) -> int:
        """Pelo número informado ou pelo mês da última parcela."""
        if self.var_prazo.get() == "ate":
            try:
                primeira, ultima = self.dt_venc.get_iso(), self.dt_ate.get_iso()
            except Exception:
                return 0
            return max(services.meses_entre(primeira, ultima), 0)
        try:
            return int(self.var_meses.get() or 0)
        except Exception:
            return 0

    def _valor_da_parcela(self) -> tuple[float, int, float]:
        """(valor de cada parcela, quantas, sobra de centavos na primeira)."""
        try:
            valor = self.cp_valor.get_valor() if self.cp_valor.var.get().strip() else 0.0
        except Exception:
            valor = 0.0
        parcelas = self._quantas_parcelas()
        if parcelas <= 1 or valor <= 0 or self.var_base.get() != "total":
            return valor, max(parcelas, 0), 0.0
        parcela = round(valor / parcelas, 2)
        sobra = round(valor - parcela * parcelas, 2)
        return parcela, parcelas, sobra

    def _mostrar_parcelas(self) -> None:
        """Conta na tela o que vai ser lançado, antes de salvar."""
        if not hasattr(self, "lbl_parcelas"):
            return
        parcela, parcelas, sobra = self._valor_da_parcela()
        if parcelas <= 0 or parcela <= 0:
            self.lbl_parcelas.configure(text="")
            return
        if parcelas == 1:
            self.lbl_parcelas.configure(text="Uma parcela só.",
                                        foreground=CORES["texto_suave"])
            return
        total = round(parcela * parcelas + sobra, 2)
        texto = (f"{parcelas}x de {services.moeda(parcela)}"
                 f" = {services.moeda(total)} no total")
        try:
            primeira = self.dt_venc.get_iso()
            ultima = services.somar_meses(date.fromisoformat(primeira), parcelas - 1)
            texto += (f", de {services.mes_curto(primeira[:7])}"
                      f" a {services.mes_curto(ultima.strftime('%Y-%m'))}")
        except Exception:
            pass
        texto += "."
        if abs(sobra) > 0.005:
            texto += f" A primeira fica {services.moeda(parcela + sobra)} (ajuste dos centavos)."
        self.lbl_parcelas.configure(text=texto, foreground=CORES["texto"])

    def _ajustar_altura(self) -> None:
        """Mantido por compatibilidade: a janela agora rola em vez de crescer.

        Antes o formulário esticava a janela quando o quadro das parcelas
        aparecia, e numa tela pequena isso empurrava o botão Salvar para fora.
        Com a área rolável e os botões fixos no rodapé, não há mais o que
        esticar — e esticar brigaria com a rolagem.
        """

    def _alternar_fixa(self) -> None:
        # Em conta que já é fixa, o prazo não se escolhe aqui: desmarcar encerra.
        if self.var_fixa.get() and not self.recorrencia_id:
            self.linha_fixa.pack(anchor="w", pady=(6, 0))
            self._mostrar_parcelas()
        else:
            self.linha_fixa.pack_forget()
        self._ajustar_altura()
        if self.recorrencia_id and not self.var_fixa.get():
            self.lbl_fixa.configure(
                text=f"Ao salvar, esta conta deixa de se repetir: {services.mes_nome(self.competencia)}"
                     " fica na lista e os meses seguintes ainda não pagos são removidos.",
                foreground=CORES["perigo"])
        elif self.recorrencia_id:
            self._aviso_fixa()

    def _carregar(self) -> None:
        if self.titulo_id is None:
            return
        t = db.query_one("SELECT * FROM titulo WHERE id = ?", (self.titulo_id,))
        if t is None:
            return
        self.recorrencia_id = t["recorrencia_id"]
        self.competencia = t["competencia"] or t["vencimento"][:7]
        self.valor_original = float(t["valor"])
        self.cb_tipo.set("Para eu pagar" if t["tipo"] == "PAGAR" else "Para eu receber")
        self._ajustar_categorias()
        self.dt_venc.set_iso(t["vencimento"])
        self.cp_valor.set_valor(float(t["valor"]))
        self.var_desc.set(t["descricao"])
        self.var_pessoa.set(t["pessoa"])
        if t["conta_pagamento_id"]:
            self.sel_pagamento.set_conta_id(t["conta_pagamento_id"])
        self.sel_conta.set_conta_id(t["conta_id"])
        self.centro_atual = t["centro_custo_id"]
        self.txt_obs.insert("1.0", t["observacao"])
        self.var_multa.set(str(t["multa_pct"] or 0))
        self.var_juros.set(str(t["juros_mes_pct"] or 0))
        self.var_automatico.set(bool(t["pagamento_automatico"]))
        # A opção continua visível ao editar: marcada se a conta é fixa (desmarcar
        # encerra a repetição), desmarcada se é avulsa (marcar passa a repetir).
        self.var_fixa.set(bool(self.recorrencia_id))
        if self.recorrencia_id:
            self._aviso_fixa()

    def _aviso_fixa(self) -> None:
        self.lbl_fixa.configure(
            text="Esta é uma conta fixa e se repete até você desmarcar. O que você mudar aqui"
                 f" vale para {services.mes_nome(self.competencia)} e para todos os meses"
                 " seguintes que ainda não foram pagos. Os meses já pagos não mudam.",
            foreground=CORES["alerta"])

    def salvar(self) -> None:
        try:
            tipo = "PAGAR" if self.cb_tipo.get() == "Para eu pagar" else "RECEBER"
            valor = self.cp_valor.get_valor()
            vencimento = self.dt_venc.get_iso()
            conta_id = self.sel_conta.get_conta_id()
            if conta_id is None:
                raise services.RegraNegocioError(
                    "Escolha a categoria — é ela que diz onde o valor será lançado no pagamento.")
            descricao = self.var_desc.get().strip() or self.sel_conta.get().split("  (")[0]
            observacao = self.txt_obs.get("1.0", "end").strip()
            centro_id = self.centro_atual
            multa = services.para_float(self.var_multa.get() or "0")
            juros = services.para_float(self.var_juros.get() or "0")
            pagamento_id = self.sel_pagamento.get_conta_id()
            automatico = bool(self.var_automatico.get())
            if automatico and pagamento_id is None:
                raise services.RegraNegocioError(
                    "No débito automático o sistema precisa saber de qual conta o dinheiro"
                    " sai. Escolha a conta ou desmarque a opção.")

            # Conta fixa desmarcada: salva este mês e encerra a repetição.
            if self.recorrencia_id and not self.var_fixa.get():
                if not messagebox.askyesno(
                        "Deixar de ser conta fixa",
                        f"'{descricao}' deixa de se repetir depois de"
                        f" {services.mes_nome(self.competencia)}.\n\n"
                        "Os meses seguintes que ainda não foram pagos serão removidos."
                        " Os meses já pagos continuam no histórico.\n\nConfirma?",
                        parent=self):
                    return
                services.salvar_titulo(self.titulo_id, tipo, descricao, self.var_pessoa.get(),
                                       valor, vencimento, conta_id, centro_id, observacao,
                                       multa, juros, conta_pagamento_id=pagamento_id,
                                       pagamento_automatico=automatico)
                removidos = services.encerrar_recorrencia(self.recorrencia_id,
                                                          ultimo_mes=self.competencia)
                self.ao_salvar()
                messagebox.showinfo(
                    "Conta fixa encerrada",
                    f"'{descricao}' não se repete mais. {removidos} mês(es) futuro(s) removido(s).",
                    parent=self.master)
                self.destroy()
                return

            # Conta avulsa marcada como fixa: ela vira o primeiro mês da série.
            if self.titulo_id is not None and not self.recorrencia_id and self.var_fixa.get():
                services.salvar_titulo(self.titulo_id, tipo, descricao, self.var_pessoa.get(),
                                       valor, vencimento, conta_id, centro_id, observacao,
                                       multa, juros, conta_pagamento_id=pagamento_id,
                                       pagamento_automatico=automatico)
                criados = services.tornar_recorrente(self.titulo_id,
                                                     int(self.var_meses.get() or 0))
                self.ao_salvar()
                messagebox.showinfo(
                    "Agora é conta fixa",
                    f"'{descricao}' passa a se repetir todo mês e continua até você desmarcar."
                    f"\n\n{criados} mês(es) seguinte(s) já foram lançados.", parent=self.master)
                self.destroy()
                return

            # Conta fixa em edição: propaga deste mês em diante.
            if self.recorrencia_id:
                services.salvar_titulo(self.titulo_id, tipo, descricao, self.var_pessoa.get(),
                                       valor, vencimento, conta_id, centro_id, observacao,
                                       multa, juros, conta_pagamento_id=pagamento_id,
                                       pagamento_automatico=automatico)
                services.aplicar_conta_pagamento(self.recorrencia_id, self.competencia,
                                                 pagamento_id)
                services.aplicar_pagamento_automatico(self.recorrencia_id, self.competencia,
                                                      automatico)
                atingidos = services.aplicar_reajuste(
                    self.recorrencia_id, self.competencia, valor, descricao,
                    self.var_pessoa.get().strip(), conta_id, centro_id)
                self.ao_salvar()
                # Só é reajuste quando o valor mudou. Trocar a conta de desconto
                # ou a categoria é uma correção de cadastro: salva e pronto.
                if abs(valor - self.valor_original) > 0.005:
                    messagebox.showinfo(
                        "Conta fixa atualizada",
                        f"O novo valor de {services.moeda(valor)} passa a valer a partir de"
                        f" {services.mes_nome(self.competencia)}.\n\n"
                        f"{atingidos} mês(es) em aberto foram atualizados."
                        " Os meses já pagos continuam com o valor antigo.", parent=self)
                self.destroy()
                return

            # Nova conta fixa (ou parcelada): cria a regra e gera os meses.
            if self.titulo_id is None and self.var_fixa.get():
                base = date.fromisoformat(vencimento)
                parcela, meses, sobra = self._valor_da_parcela()
                if self.var_prazo.get() == "ate" and meses <= 0:
                    raise services.RegraNegocioError(
                        "A última parcela precisa ser no mesmo mês do primeiro vencimento"
                        " ou depois dele.")
                rec_id, criados = services.criar_conta_fixa(
                    tipo, descricao, self.var_pessoa.get(), parcela, vencimento, conta_id,
                    centro_id, observacao, meses, multa_pct=multa, juros_mes_pct=juros,
                    conta_pagamento_id=pagamento_id, pagamento_automatico=automatico)
                if abs(sobra) > 0.005:
                    # Divisão que não fecha redonda: os centavos vão na primeira.
                    services.ajustar_valor_do_mes(rec_id, vencimento[:7],
                                                  round(parcela + sobra, 2))
                self.ao_salvar()
                if meses > 1:
                    resumo = (f"{meses} parcelas de {services.moeda(parcela)}"
                              f" = {services.moeda(round(parcela * meses + sobra, 2))},"
                              f" começando em {services.para_br(vencimento)}.")
                else:
                    resumo = (f"'{descricao}' passa a ser gerada todo dia {base.day}."
                              "\nEla continua até você desmarcar.")
                messagebox.showinfo(
                    "Pronto", f"{resumo}\n\n{criados} mês(es) já foram lançados.",
                    parent=self.master)
                self.destroy()
                return

            services.salvar_titulo(self.titulo_id, tipo, descricao, self.var_pessoa.get(),
                                   valor, vencimento, conta_id, centro_id, observacao,
                                   multa, juros, conta_pagamento_id=pagamento_id,
                                   pagamento_automatico=automatico)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Falta uma informação", str(erro), parent=self)
            return
        self.ao_salvar()
        self.destroy()


# --------------------------------------------------------------------------- #
class JanelaContasFixas(tk.Toplevel):
    """Gestão das contas que se repetem todo mês."""

    def __init__(self, master, ao_mudar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.ao_mudar = ao_mudar
        self.title("Contas fixas")
        self.configure(bg=CORES["fundo"])

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Contas fixas e salários", bg=CORES["superficie"],
                 fg=CORES["texto"], font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="O que se repete todo mês: aluguel, luz, internet, mensalidades"
                            " — e também o que entra, como salário e aluguel recebido."
                            " Trocou de emprego? Edite o valor ou encerre no último mês em"
                            " que o dinheiro entrou.",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 10),
                 anchor="w", justify="left").pack(fill="x", pady=(2, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        acoes = ttk.Frame(corpo)
        acoes.pack(fill="x", pady=(0, 12))
        ttk.Button(acoes, text="Editar", style="Primario.TButton",
                   command=self.reajustar).pack(side="left")
        ttk.Button(acoes, text="Ativar / pausar", command=self.alternar).pack(side="left", padx=8)
        ttk.Button(acoes, text="Débito automático",
                   command=self.alternar_automatico).pack(side="left", padx=(0, 8))
        ttk.Button(acoes, text="Encerrar", style="Perigo.TButton",
                   command=self.encerrar).pack(side="left")
        ttk.Label(acoes, text="Editar vale de um mês em diante. Encerrar tira só os meses"
                              " futuros — o histórico fica.",
                  style="Dica.TLabel").pack(side="left", padx=12)

        self.tabela = Tabela(corpo, [
            ("descricao", "Descrição", 200, "w"),
            ("tipo", "O que é", 90, "center"),
            ("valor", "Valor atual", 100, "e"),
            ("dia", "Vence dia", 75, "center"),
            ("categoria", "Categoria", 150, "w"),
            ("conta", "Sai da conta", 120, "w"),
            ("automatico", "Pagamento", 95, "center"),
            ("desde", "Cobrando desde", 115, "center"),
            ("ultimo", "Último pagamento", 125, "center"),
            ("proxima", "Próxima cobrança", 125, "center"),
            ("situacao", "Situação", 85, "center"),
        ], on_duplo_clique=lambda _i: self.reajustar(), altura=8)
        self.tabela.definir_texto_vazio(
            "Nada fixo por enquanto. Ao cadastrar uma conta a pagar ou a receber"
            " (salário, por exemplo), marque 'É uma conta fixa: repete todo mês'.")
        self.tabela.pack(fill="both", expand=True)

        self.recarregar()
        centralizar(self, 1280, 560)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def recarregar(self) -> None:
        self.tabela.limpar()
        for rec in services.listar_recorrencias():
            # Gasto fixo não tem parcelas: mostra desde quando é cobrado, o
            # último pagamento e a próxima cobrança — sem contagem "x de y".
            desde = services.mes_curto(rec["inicio"])
            if rec["fim"]:
                desde += f" até {services.mes_curto(rec['fim'])}"
            ultimo = (services.para_br(rec["ultimo_pagamento"][:10])
                      if rec["ultimo_pagamento"] else "ainda não pago")
            proxima = (services.para_br(rec["proxima_cobranca"]) if rec["proxima_cobranca"]
                       else "—")
            self.tabela.inserir(
                (rec["descricao"],
                 "Você paga" if rec["tipo"] == "PAGAR" else "Você recebe",
                 services.moeda(rec["valor"]), rec["dia_vencimento"],
                 rec["conta_nome"] or "",
                 rec["conta_pagamento_nome"] or "— não definida —",
                 "Automático" if rec["pagamento_automatico"] else "Manual",
                 desde, ultimo, proxima,
                 "Ativa" if rec["ativo"] else "Encerrada"),
                iid=rec["id"], tags=() if rec["ativo"] else ("quitado",))
        self.tabela.finalizar()

    def _selecionada(self) -> int | None:
        item = self.tabela.selecionado()
        if not item:
            messagebox.showinfo("Contas fixas", "Escolha antes uma linha da lista.", parent=self)
            return None
        return int(item)

    def reajustar(self) -> None:
        rec_id = self._selecionada()
        if rec_id:
            DialogoReajuste(self, rec_id, self._apos)

    def alternar(self) -> None:
        rec_id = self._selecionada()
        if not rec_id:
            return
        rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (rec_id,))
        if rec["ativo"]:
            removidos = services.pausar_recorrencia(rec_id)
            if removidos:
                messagebox.showinfo(
                    "Pausada",
                    f"'{rec['descricao']}' não gera mais meses.\n\n{removidos} mês(es) em"
                    " aberto saíram de Contas a Pagar e Receber, a partir do mês atual."
                    " O que já foi pago continua no histórico.", parent=self)
        else:
            # Reativar limpa um fim já passado: senão ela ficaria ativa sem gerar nada.
            services.reativar_recorrencia(rec_id)
        self._apos()

    def alternar_automatico(self) -> None:
        """Liga/desliga o débito automático da fixa, deste mês em diante."""
        rec_id = self._selecionada()
        if not rec_id:
            return
        rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (rec_id,))
        ligar = not rec["pagamento_automatico"]
        if ligar and not rec["conta_pagamento_id"]:
            messagebox.showwarning(
                "Débito automático",
                "Defina antes de qual conta o dinheiro sai (botão 'Mudar o valor'):"
                " sem isso o sistema não tem de onde descontar.", parent=self)
            return
        atingidos = services.aplicar_pagamento_automatico(rec_id, services.mes_atual(), ligar)
        self._apos()
        messagebox.showinfo(
            "Débito automático",
            (f"'{rec['descricao']}' passa a ser descontada sozinha no vencimento."
             if ligar else f"'{rec['descricao']}' volta a ser paga por você.")
            + f"\n\n{atingidos} mês(es) em aberto atualizado(s). Os meses já pagos não mudam.",
            parent=self)

    def encerrar(self) -> None:
        rec_id = self._selecionada()
        if rec_id:
            # A janela pergunta até qual mês valeu: trocar de emprego encerra o
            # salário antigo no último mês em que ele entrou, não hoje.
            DialogoEncerrarFixa(self, rec_id, self._apos)

    def _apos(self) -> None:
        self.recarregar()
        self.ao_mudar()


class DialogoReajuste(tk.Toplevel):
    """Edita uma conta fixa — inclusive salário — de um mês em diante.

    Serve para o caso real de trocar de emprego: o salário novo é cadastrado
    como renda fixa, e o antigo se encerra no mês em que parou de entrar.
    """

    def __init__(self, master, recorrencia_id: int, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.recorrencia_id = recorrencia_id
        self.ao_salvar = ao_salvar
        self.rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (recorrencia_id,))
        self.recebe = self.rec["tipo"] == "RECEBER"
        recebe = self.recebe
        self.title("Editar renda fixa" if recebe else "Editar conta fixa")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Mudou o valor ou a fonte?" if recebe else "Subiu de preço?",
                 bg=CORES["superficie"], fg=CORES["texto"],
                 font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text=f"{self.rec['descricao']} — hoje"
                            f" {services.moeda(self.rec['valor'])} todo dia"
                            f" {self.rec['dia_vencimento']}",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 11),
                 anchor="w").pack(fill="x", pady=(4, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        ttk.Label(corpo, text="Descrição", style="Campo.TLabel").grid(
            row=0, column=0, sticky="w")
        self.var_desc = tk.StringVar(value=self.rec["descricao"])
        ttk.Entry(corpo, textvariable=self.var_desc, width=28).grid(
            row=1, column=0, sticky="w", pady=(4, 14), padx=(0, 24))

        ttk.Label(corpo, text="Quem paga" if recebe else "Para quem",
                  style="Campo.TLabel").grid(row=0, column=1, sticky="w")
        self.var_pessoa = tk.StringVar(value=self.rec["pessoa"] or "")
        ttk.Entry(corpo, textvariable=self.var_pessoa, width=28).grid(
            row=1, column=1, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="Novo valor (R$)", style="Campo.TLabel").grid(
            row=2, column=0, sticky="w")
        self.cp_valor = CampoValor(corpo, width=16)
        self.cp_valor.set_valor(float(self.rec["valor"]))
        self.cp_valor.grid(row=3, column=0, sticky="w", pady=(4, 14), padx=(0, 24))

        ttk.Label(corpo, text="Entra todo dia" if recebe else "Vence todo dia",
                  style="Campo.TLabel").grid(row=2, column=1, sticky="w")
        self.var_dia = tk.IntVar(value=int(self.rec["dia_vencimento"]))
        ttk.Spinbox(corpo, from_=1, to=31, textvariable=self.var_dia, width=6).grid(
            row=3, column=1, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="Origem do dinheiro" if recebe else "Categoria do gasto",
                  style="Campo.TLabel").grid(row=4, column=0, columnspan=2, sticky="w")
        self.sel_conta = SeletorConta(corpo, tipos=("RECEITA",) if recebe else ("DESPESA",),
                                      width=50)
        self.sel_conta.set_conta_id(self.rec["conta_id"])
        self.sel_conta.grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="Em qual conta o dinheiro entra?" if recebe
                              else "De qual conta sai o dinheiro?",
                  style="Campo.TLabel").grid(row=6, column=0, columnspan=2, sticky="w")
        self.sel_pagamento = SeletorConta(corpo, tipos=("ATIVO", "PASSIVO"), width=50,
                                          rotulo_vazio="(decidir na hora)")
        if self.rec["conta_pagamento_id"]:
            self.sel_pagamento.set_conta_id(self.rec["conta_pagamento_id"])
        self.sel_pagamento.grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="A partir de qual mês?", style="Campo.TLabel").grid(
            row=8, column=0, sticky="w")
        self.cb_mes = ttk.Combobox(corpo, state="readonly", width=24)
        meses = self._meses_disponiveis()
        self.cb_mes["values"] = [services.mes_nome(m).capitalize() for m in meses]
        self._meses = meses
        self.cb_mes.current(meses.index(services.mes_atual()) if services.mes_atual() in meses
                            else 0)
        self.cb_mes.grid(row=9, column=0, sticky="w", pady=(4, 14))
        self.cb_mes.bind("<<ComboboxSelected>>", lambda _e: self._mostrar_diferenca(), add="+")

        # Aumento vale daqui para a frente; mês fora da curva, só nele.
        self.var_alcance = tk.StringVar(value="daqui")
        quadro = ttk.Frame(corpo)
        quadro.grid(row=9, column=1, sticky="w", pady=(4, 14))
        ttk.Radiobutton(quadro, variable=self.var_alcance, value="daqui",
                        text="desse mês em diante"
                             f" ({'aumento' if recebe else 'reajuste'})").pack(anchor="w")
        ttk.Radiobutton(quadro, variable=self.var_alcance, value="so_este",
                        text="só nesse mês (foi exceção)").pack(anchor="w")

        self.lbl_diferenca = ttk.Label(corpo, style="Secao.TLabel", wraplength=560,
                                       justify="left")
        self.lbl_diferenca.grid(row=10, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.cp_valor.ao_mudar(self._mostrar_diferenca)
        self._mostrar_diferenca()

        ttk.Label(corpo, text="Os meses anteriores e todos os que já foram"
                              f" {'recebidos' if recebe else 'pagos'} continuam como estavam"
                              " — seu histórico não muda.",
                  style="Dica.TLabel", wraplength=520, justify="left").grid(
            row=11, column=0, columnspan=2, sticky="w", pady=(0, 14))

        botoes = ttk.Frame(corpo)
        botoes.grid(row=12, column=0, columnspan=2, sticky="e")
        ttk.Button(botoes, text="Salvar", style="Primario.TButton",
                   command=self.aplicar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 700, 680)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _meses_disponiveis(self) -> list[str]:
        meses = [t["competencia"] for t in db.query(
            "SELECT DISTINCT competencia FROM titulo WHERE recorrencia_id = ?"
            " AND status = 'ABERTO' ORDER BY competencia", (self.recorrencia_id,))]
        return meses or [services.mes_atual()]

    def _mostrar_diferenca(self) -> None:
        """Diz, em reais e em porcentagem, o que a mudança significa."""
        try:
            novo = self.cp_valor.get_valor() if self.cp_valor.var.get().strip() else 0.0
        except Exception:
            self.lbl_diferenca.configure(text="")
            return
        atual = float(self.rec["valor"])
        diferenca = round(novo - atual, 2)
        competencia = self._meses[self.cb_mes.current()]
        if self.var_alcance.get() == "so_este":
            quantos = 1
        else:
            quantos = len([m for m in self._meses if m >= competencia])

        if abs(diferenca) < 0.005:
            self.lbl_diferenca.configure(
                text=f"Mesmo valor de hoje ({services.moeda(atual)}).",
                foreground=CORES["texto_suave"])
            return
        pct = round(diferenca / atual * 100, 1) if atual > 0.005 else 0.0
        sentido = "aumento" if diferenca > 0 else "queda"
        self.lbl_diferenca.configure(
            text=f"{sentido.capitalize()} de {services.moeda(abs(diferenca))}"
                 f" ({pct:+.1f}%): de {services.moeda(atual)} para"
                 f" {services.moeda(novo)}. Vai valer em {quantos} mês(es),"
                 f" a partir de {services.mes_nome(competencia)}.",
            foreground=CORES["sucesso"] if (diferenca > 0) == self.recebe
            else CORES["alerta"])

    def aplicar(self) -> None:
        try:
            valor = self.cp_valor.get_valor()
            competencia = self._meses[self.cb_mes.current()]
            descricao = self.var_desc.get().strip()
            if not descricao:
                raise services.RegraNegocioError("Escreva a descrição.")
            conta_id = self.sel_conta.get_conta_id()
            if conta_id is None:
                raise services.RegraNegocioError(
                    "Escolha a origem do dinheiro." if self.recebe
                    else "Escolha a categoria do gasto.")
            pagamento_id = self.sel_pagamento.get_conta_id()
            dia = int(self.var_dia.get() or self.rec["dia_vencimento"])

            # Mês fora da curva: corrige só aquele mês e a regra fica como está.
            if self.var_alcance.get() == "so_este":
                services.ajustar_valor_do_mes(self.recorrencia_id, competencia, valor)
                self.ao_salvar()
                messagebox.showinfo(
                    "Pronto",
                    f"{services.mes_nome(competencia).capitalize()} passa a ser"
                    f" {services.moeda(valor)}.\n\nOs outros meses continuam em"
                    f" {services.moeda(self.rec['valor'])}.", parent=self)
                self.destroy()
                return

            # A regra passa a valer com os dados novos: os meses que ainda serão
            # gerados já nascem assim.
            services.salvar_recorrencia(
                self.recorrencia_id, self.rec["tipo"], descricao, self.var_pessoa.get(),
                valor, dia, conta_id, self.rec["centro_custo_id"], self.rec["inicio"],
                self.rec["fim"], self.rec["observacao"], bool(self.rec["ativo"]),
                conta_pagamento_id=pagamento_id,
                pagamento_automatico=bool(self.rec["pagamento_automatico"]))
            # E os meses já lançados, deste em diante, são corrigidos.
            atingidos = services.aplicar_reajuste(
                self.recorrencia_id, competencia, valor, descricao,
                self.var_pessoa.get().strip(), conta_id)
            services.aplicar_conta_pagamento(self.recorrencia_id, competencia, pagamento_id)
            if dia != int(self.rec["dia_vencimento"]):
                services.ajustar_dia_recorrencia(self.recorrencia_id, dia, competencia)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não foi possível", str(erro), parent=self)
            return
        self.ao_salvar()
        messagebox.showinfo(
            "Pronto",
            f"A partir de {services.mes_nome(competencia)}: {descricao},"
            f" {services.moeda(valor)}, todo dia {dia}.\n\n"
            f"{atingidos} mês(es) em aberto foram atualizados.", parent=self)
        self.destroy()


class DialogoEncerrarFixa(tk.Toplevel):
    """Encerra uma conta ou renda fixa a partir do mês escolhido.

    É o caso de trocar de emprego: o salário antigo vai até o último mês em que
    entrou e some dos meses seguintes, sem apagar o histórico.
    """

    def __init__(self, master, recorrencia_id: int, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.recorrencia_id = recorrencia_id
        self.ao_salvar = ao_salvar
        self.rec = db.query_one("SELECT * FROM recorrencia WHERE id = ?", (recorrencia_id,))
        recebe = self.rec["tipo"] == "RECEBER"
        self.title("Não recebo mais daqui" if recebe else "Encerrar conta fixa")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Até quando entrou?" if recebe else "Até quando foi paga?",
                 bg=CORES["superficie"], fg=CORES["texto"], font=(FONTE, 16, "bold"),
                 anchor="w").pack(fill="x")
        tk.Label(topo, text=f"{self.rec['descricao']} —"
                            f" {services.moeda(self.rec['valor'])} por mês",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 11),
                 anchor="w").pack(fill="x", pady=(4, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text="Último mês em que" + (" entrou" if recebe else " foi paga"),
                  style="Campo.TLabel").pack(anchor="w")
        self._meses = self._meses_possiveis()
        self.cb_mes = ttk.Combobox(corpo, state="readonly", width=28,
                                   values=[services.mes_nome(m).capitalize()
                                           for m in self._meses])
        self.cb_mes.current(len(self._meses) - 1)
        self.cb_mes.pack(anchor="w", pady=(4, 14))

        ttk.Label(corpo, text="Os meses até aí continuam no histórico, do jeito que foram"
                              f" {'recebidos' if recebe else 'pagos'}. Os meses seguintes que"
                              " ainda estão em aberto saem da lista.",
                  style="Dica.TLabel", wraplength=480, justify="left").pack(anchor="w",
                                                                            pady=(0, 16))

        botoes = ttk.Frame(corpo)
        botoes.pack(fill="x")
        ttk.Button(botoes, text="Encerrar", style="Perigo.TButton",
                   command=self.aplicar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 580, 380)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _meses_possiveis(self) -> list[str]:
        """Meses já lançados até o atual — não faz sentido encerrar no futuro."""
        atual = services.mes_atual()
        meses = sorted({t["competencia"] for t in db.query(
            "SELECT competencia FROM titulo WHERE recorrencia_id = ?", (self.recorrencia_id,))
            if t["competencia"] <= atual})
        return meses or [atual]

    def aplicar(self) -> None:
        ultimo = self._meses[self.cb_mes.current()]
        try:
            removidos = services.encerrar_recorrencia(self.recorrencia_id, ultimo_mes=ultimo)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não foi possível", str(erro), parent=self)
            return
        self.ao_salvar()
        messagebox.showinfo(
            "Pronto",
            f"'{self.rec['descricao']}' vai até {services.mes_nome(ultimo)}.\n\n"
            f"{removidos} mês(es) seguinte(s) saíram da lista. O histórico continua.",
            parent=self)
        self.destroy()


# --------------------------------------------------------------------------- #
class JanelaEmprestimos(tk.Toplevel):
    """Dívidas ativas: empréstimos, financiamentos e o que mais você deve."""

    def __init__(self, master, ao_mudar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.ao_mudar = ao_mudar
        self.title("Empréstimos e dívidas")
        self.configure(bg=CORES["fundo"])

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Empréstimos e dívidas", bg=CORES["superficie"],
                 fg=CORES["texto"], font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="Tudo o que você ainda deve, com o saldo devedor de cada dívida."
                            " Cada pagamento registrado aqui abate o valor.",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 10),
                 anchor="w", justify="left").pack(fill="x", pady=(2, 0))
        self.lbl_total = tk.Label(topo, bg=CORES["superficie"], font=(FONTE, 13, "bold"),
                                  anchor="w")
        self.lbl_total.pack(fill="x", pady=(10, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        acoes = ttk.Frame(corpo)
        acoes.pack(fill="x", pady=(0, 12))
        ttk.Button(acoes, text="Registrar pagamento", style="Sucesso.TButton",
                   command=self.pagar).pack(side="left")
        ttk.Button(acoes, text="Nova dívida que já tenho", style="Primario.TButton",
                   command=self.nova_divida).pack(side="left", padx=8)
        ttk.Button(acoes, text="Novo empréstimo com parcelas",
                   command=self.novo).pack(side="left")
        ttk.Button(acoes, text="Ver parcelas", command=self.ver_parcelas).pack(side="left", padx=8)
        ttk.Button(acoes, text="Acertar saldo devedor", command=self.acertar).pack(side="left")
        ttk.Button(acoes, text="Apagar", style="Perigo.TButton",
                   command=self.excluir).pack(side="right")

        self.tabela = Tabela(corpo, [
            ("nome", "Dívida", 220, "w"),
            ("credor", "Com quem", 140, "w"),
            ("saldo", "Quanto ainda devo", 150, "e"),
            ("parcela", "Parcela", 110, "e"),
            ("andamento", "Parcelas", 100, "center"),
            ("juros", "Juros ao mês", 100, "center"),
            ("proxima", "Próximo vencimento", 140, "center"),
        ], on_duplo_clique=lambda _i: self.ver_parcelas(), altura=8)
        self.tabela.definir_texto_vazio(
            "Nenhuma dívida registrada. Use 'Nova dívida que já tenho' para cadastrar"
            " o que você deve hoje.")
        self.tabela.pack(fill="both", expand=True)

        self.lbl_detalhe = ttk.Label(corpo, style="Dica.TLabel", justify="left")
        self.lbl_detalhe.pack(anchor="w", pady=(10, 0))
        ttk.Button(corpo, text="Fechar", command=self.destroy).pack(anchor="e", pady=(10, 0))

        self.recarregar()
        centralizar(self, 1180, 600)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def recarregar(self) -> None:
        self.tabela.limpar()
        for divida in services.listar_dividas():
            self.tabela.inserir(
                (divida["nome"], divida["credor"] or "—",
                 services.moeda(divida["saldo"]),
                 services.moeda(divida["valor_parcela"]) if divida["valor_parcela"] else "—",
                 f"{divida['pagas']}/{divida['parcelas']}" if divida["parcelas"] else "—",
                 f"{divida['juros_mes_pct']:.2f}%" if divida["juros_mes_pct"] else "—",
                 services.para_br(divida["proxima"]) if divida["proxima"] else "—"),
                iid=divida["conta_id"], tags=("negativo",))
        self.tabela.finalizar()

        resumo = services.resumo_dividas()
        self.lbl_total.configure(
            text=f"Total que você deve hoje: {services.moeda(resumo['total'])}"
                 + (f"     ·     parcelas do mês: {services.moeda(resumo['parcela_mensal'])}"
                    if resumo["parcela_mensal"] else ""),
            fg=CORES["perigo"] if resumo["total"] > 0.005 else CORES["sucesso"])
        self.lbl_detalhe.configure(
            text="Dívidas sem parcelas cadastradas mostram só o saldo devedor — use"
                 " 'Registrar pagamento' a cada valor pago para ele ir baixando.")

    def _selecionada(self) -> dict | None:
        item = self.tabela.selecionado()
        if not item:
            messagebox.showinfo("Dívidas", "Escolha antes uma dívida da lista.", parent=self)
            return None
        conta_id = int(item)
        return next((d for d in services.listar_dividas() if d["conta_id"] == conta_id), None)

    def nova_divida(self) -> None:
        DialogoNovaDivida(self, self._apos)

    def novo(self) -> None:
        DialogoEmprestimo(self, self._apos)

    def pagar(self) -> None:
        divida = self._selecionada()
        if divida:
            DialogoPagarDivida(self, divida, self._apos)

    def acertar(self) -> None:
        divida = self._selecionada()
        if divida:
            DialogoAcertarDivida(self, divida, self._apos)

    def ver_parcelas(self) -> None:
        divida = self._selecionada()
        if not divida:
            return
        if divida["emprestimo_id"] is None:
            messagebox.showinfo("Parcelas", "Esta dívida não tem um plano de parcelas"
                                            " cadastrado.", parent=self)
            return
        JanelaParcelas(self, divida["emprestimo_id"])

    def excluir(self) -> None:
        divida = self._selecionada()
        if not divida:
            return
        if divida["emprestimo_id"]:
            if not messagebox.askyesno(
                    "Apagar empréstimo",
                    "O empréstimo e todas as parcelas em aberto serão apagados.\n\nConfirma?",
                    parent=self):
                return
            try:
                services.excluir_emprestimo(divida["emprestimo_id"])
            except services.RegraNegocioError as erro:
                messagebox.showwarning("Não é possível apagar", str(erro), parent=self)
                return
        else:
            if not messagebox.askyesno(
                    "Apagar dívida",
                    f"Apagar '{divida['nome']}' e todos os lançamentos dela?\n\n"
                    "Use isto apenas se a dívida foi registrada por engano.", parent=self):
                return
            try:
                services.excluir_conta_com_lancamentos(divida["conta_id"])
            except services.RegraNegocioError as erro:
                messagebox.showwarning("Não é possível apagar", str(erro), parent=self)
                return
        self._apos()

    def _apos(self) -> None:
        self.recarregar()
        self.ao_mudar()


class DialogoNovaDivida(tk.Toplevel):
    """Cadastra uma dívida que já existe, pelo saldo devedor de hoje."""

    def __init__(self, master, ao_salvar):
        super().__init__(master)
        self.transient(master)
        self.ao_salvar = ao_salvar
        self.title("Nova dívida")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text="O que você deve hoje?", style="Secao.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(corpo, text="Para dívidas que já existem: informe apenas quanto falta pagar."
                              " Nada é lançado como dinheiro recebido.",
                  style="Dica.TLabel", wraplength=440, justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 14))

        ttk.Label(corpo, text="Nome da dívida", style="Campo.TLabel").grid(
            row=2, column=0, sticky="w")
        self.var_nome = tk.StringVar()
        ttk.Entry(corpo, textvariable=self.var_nome, width=44).grid(
            row=3, column=0, columnspan=2, sticky="we", pady=(4, 14))

        ttk.Label(corpo, text="Com quem (banco, financeira, pessoa)",
                  style="Campo.TLabel").grid(row=4, column=0, sticky="w")
        self.var_credor = tk.StringVar()
        ttk.Entry(corpo, textvariable=self.var_credor, width=44).grid(
            row=5, column=0, columnspan=2, sticky="we", pady=(4, 14))

        ttk.Label(corpo, text="Quanto ainda devo (R$)", style="Campo.TLabel").grid(
            row=6, column=0, sticky="w")
        self.cp_valor = CampoValor(corpo, width=16)
        self.cp_valor.grid(row=7, column=0, sticky="w", pady=(4, 14), padx=(0, 16))

        ttk.Label(corpo, text="Desde quando", style="Campo.TLabel").grid(row=6, column=1,
                                                                        sticky="w")
        self.dt_data = CampoData(corpo, services.hoje_iso())
        self.dt_data.grid(row=7, column=1, sticky="w", pady=(4, 14))

        botoes = ttk.Frame(corpo)
        botoes.grid(row=8, column=0, columnspan=2, sticky="e")
        ttk.Button(botoes, text="Cadastrar", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 560, 420)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def salvar(self) -> None:
        try:
            services.criar_divida(self.var_nome.get(), self.var_credor.get(),
                                  self.cp_valor.get_valor(), self.dt_data.get_iso())
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Falta uma informação", str(erro), parent=self)
            return
        self.ao_salvar()
        self.destroy()


class DialogoPagarDivida(tk.Toplevel):
    def __init__(self, master, divida: dict, ao_salvar):
        super().__init__(master)
        self.transient(master)
        self.divida = divida
        self.ao_salvar = ao_salvar
        self.title("Registrar pagamento")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text=f"Pagamento — {divida['nome']}", style="Secao.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(corpo, text=f"Você ainda deve {services.moeda(divida['saldo'])}",
                  style="Dica.TLabel").grid(row=1, column=0, columnspan=2, sticky="w",
                                            pady=(2, 14))

        ttk.Label(corpo, text="Quanto pagou (R$)", style="Campo.TLabel").grid(
            row=2, column=0, sticky="w")
        quadro_valor = ttk.Frame(corpo)
        quadro_valor.grid(row=3, column=0, sticky="w", pady=(4, 14), padx=(0, 16))
        self.cp_valor = CampoValor(quadro_valor, width=16)
        if divida["valor_parcela"]:
            self.cp_valor.set_valor(divida["valor_parcela"])
        self.cp_valor.pack(side="left")
        ttk.Button(quadro_valor, text="Limpar", width=7,
                   command=self._limpar_valor).pack(side="left", padx=(6, 0))

        ttk.Label(corpo, text="Quando", style="Campo.TLabel").grid(row=2, column=1, sticky="w")
        self.dt_data = CampoData(corpo, services.hoje_iso())
        self.dt_data.grid(row=3, column=1, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="De qual conta saiu", style="Campo.TLabel").grid(
            row=4, column=0, columnspan=2, sticky="w")
        self.sel_conta = SeletorConta(corpo, tipos=("ATIVO",), width=44)
        self.sel_conta.grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 2))
        self.sel_conta.bind("<<ComboboxSelected>>", lambda _e: self._conta_escolhida(),
                            add="+")
        self.lbl_saldo = ttk.Label(corpo, style="Secao.TLabel", wraplength=520,
                                   justify="left")
        self.lbl_saldo.grid(row=6, column=0, columnspan=2, sticky="w", pady=(0, 10))

        ttk.Label(corpo, text="Quanto disso foi juros (opcional)",
                  style="Campo.TLabel").grid(row=7, column=0, sticky="w")
        self.cp_juros = CampoValor(corpo, width=16)
        self.cp_juros.grid(row=8, column=0, sticky="w", pady=(4, 10))
        ttk.Label(corpo, text="Os juros viram despesa; o restante abate a dívida.",
                  style="Dica.TLabel").grid(row=8, column=1, sticky="w", pady=(4, 10))

        # Mostra na hora quanto ainda vai faltar: é o que a pessoa quer saber ao
        # pagar só um pedaço da dívida.
        self.lbl_previsao = ttk.Label(corpo, style="Secao.TLabel", wraplength=520,
                                      justify="left")
        self.lbl_previsao.grid(row=9, column=0, columnspan=2, sticky="w", pady=(4, 10))
        self.cp_valor.ao_mudar(self._prever)
        self.cp_juros.ao_mudar(self._prever)
        self._prever()

        botoes = ttk.Frame(corpo)
        botoes.grid(row=10, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(botoes, text="Registrar", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)
        ttk.Button(botoes, text="Pagar tudo o que falta",
                   command=self._pagar_tudo).pack(side="right", padx=8)

        centralizar(self, 660, 600)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _valores(self) -> tuple[float, float]:
        valor = self.cp_valor.get_valor() if self.cp_valor.var.get().strip() else 0.0
        juros = self.cp_juros.get_valor() if self.cp_juros.var.get().strip() else 0.0
        return valor, juros

    def _prever(self) -> None:
        self._conferir_saldo()
        try:
            valor, juros = self._valores()
        except services.RegraNegocioError:
            return
        abate = round(valor - juros, 2)
        falta = round(self.divida["saldo"] - abate, 2)
        if abate <= 0:
            self.lbl_previsao.configure(
                text="Informe quanto você pagou para ver quanto ainda vai faltar.",
                foreground=CORES["texto_suave"])
        elif falta > 0.005:
            self.lbl_previsao.configure(
                text=f"Abate {services.moeda(abate)} — ainda vão faltar"
                     f" {services.moeda(falta)}.", foreground=CORES["texto"])
        elif falta >= -0.005:
            self.lbl_previsao.configure(
                text="Isto paga a dívida inteira. Ao registrar, ela será encerrada e entra"
                     " no histórico de dívidas quitadas.", foreground=CORES["sucesso"])
        else:
            self.lbl_previsao.configure(
                text=f"Este valor passa {services.moeda(abs(falta))} do que você deve"
                     f" ({services.moeda(self.divida['saldo'])}).",
                foreground=CORES["perigo"])

    def _limpar_valor(self) -> None:
        self.cp_valor.limpar()
        self.cp_valor.focus_set()
        self._prever()

    def _conta_escolhida(self) -> None:
        """Trocou de conta: recomeça com o que dá para pagar por ela."""
        self.cp_valor.limpar()
        try:
            conta_id = self.sel_conta.get_conta_id()
            data = self.dt_data.get_iso()
        except Exception:
            conta_id = None
        if conta_id is not None:
            sugerido = min(services.saldo_conta(conta_id, ate=data),
                           float(self.divida["saldo"]))
            if sugerido > 0.005:
                self.cp_valor.set_valor(round(sugerido, 2))
        self._prever()

    def _conferir_saldo(self) -> None:
        """Quanto a conta escolhida tem e como fica depois deste pagamento."""
        if not hasattr(self, "lbl_saldo"):
            return
        try:
            conta_id = self.sel_conta.get_conta_id()
            valor = self.cp_valor.get_valor() if self.cp_valor.var.get().strip() else 0.0
            data = self.dt_data.get_iso()
        except Exception:
            self.lbl_saldo.configure(text="")
            return
        if conta_id is None:
            self.lbl_saldo.configure(text="Escolha a conta de onde o dinheiro sai.",
                                     foreground=CORES["texto_suave"])
            return
        conta = services.obter_conta(conta_id)
        saldo = services.saldo_conta(conta_id, ate=data)
        falta = round(valor - saldo, 2)
        texto = f"{conta['nome']} tem {services.moeda(saldo)}"
        if valor > 0.005:
            texto += f"  →  fica {services.moeda(round(saldo - valor, 2))}"
        if falta > 0.005:
            texto += f".  Faltam {services.moeda(falta)} nessa conta."
        self.lbl_saldo.configure(
            text=texto, foreground=CORES["perigo"] if falta > 0.005 else CORES["texto"])

    def _pagar_tudo(self) -> None:
        self.cp_juros.limpar()
        self.cp_valor.set_valor(self.divida["saldo"])
        self._prever()

    def salvar(self) -> None:
        try:
            conta = self.sel_conta.get_conta_id()
            if conta is None:
                raise services.RegraNegocioError("Escolha a conta de onde saiu o dinheiro.")
            valor, juros = self._valores()
            data = self.dt_data.get_iso()
            abate = round(valor - juros, 2)
            saldo = round(self.divida["saldo"], 2)
            if abate > saldo + 0.005:
                raise services.RegraNegocioError(
                    f"Você deve {services.moeda(saldo)} e está abatendo"
                    f" {services.moeda(abate)}. Corrija o valor — pagar mais do que se deve"
                    " não abate dívida nenhuma.")
            # Pagou tudo: encerra pelo caminho da quitação, para a dívida entrar
            # no histórico em vez de ficar zerada e solta na lista.
            if abate >= saldo - 0.005:
                services.quitar_divida(self.divida["conta_id"], "PAGAMENTO", conta, data,
                                       juros=juros)
                quitou = True
            else:
                services.pagar_divida(self.divida["conta_id"], valor, conta, data, juros)
                quitou = False
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não foi possível", str(erro), parent=self)
            return
        self.ao_salvar()
        if quitou:
            messagebox.showinfo(
                "Dívida quitada",
                f"'{self.divida['nome']}' foi paga por inteiro e entrou no histórico"
                " (botão 'Dívidas quitadas').", parent=self.master)
        self.destroy()


class DialogoAcertarDivida(tk.Toplevel):
    """Corrige quanto se deve. Não é pagamento: nada sai de conta nenhuma."""

    def __init__(self, master, divida: dict, ao_salvar):
        super().__init__(master)
        self.transient(master)
        self.divida = divida
        self.ao_salvar = ao_salvar
        self.title("Alterar o valor da dívida")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text=f"Alterar o valor — {divida['nome']}",
                  style="Secao.TLabel").grid(row=0, column=0, columnspan=2, sticky="w")
        ttk.Label(corpo, text=f"O sistema tem {services.moeda(divida['saldo'])}."
                              " Informe o valor que o credor diz que você deve — juros,"
                              " correção ou renegociação.\n\nIsto não é pagamento: nada sai"
                              " da sua conta. Para encerrar a dívida use 'Quitar dívida'.",
                  style="Dica.TLabel", wraplength=420, justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(2, 14))

        ttk.Label(corpo, text="Devo hoje (R$)", style="Campo.TLabel").grid(
            row=2, column=0, sticky="w")
        self.cp_valor = CampoValor(corpo, width=16)
        self.cp_valor.set_valor(divida["saldo"])
        self.cp_valor.grid(row=3, column=0, sticky="w", pady=(4, 14), padx=(0, 16))

        ttk.Label(corpo, text="Nesta data", style="Campo.TLabel").grid(row=2, column=1,
                                                                      sticky="w")
        self.dt_data = CampoData(corpo, services.hoje_iso())
        self.dt_data.grid(row=3, column=1, sticky="w", pady=(4, 14))

        botoes = ttk.Frame(corpo)
        botoes.grid(row=4, column=0, columnspan=2, sticky="e")
        ttk.Button(botoes, text="Alterar valor", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 580, 380)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def salvar(self) -> None:
        try:
            services.alterar_valor_divida(self.divida["conta_id"], self.cp_valor.get_valor(),
                                          self.dt_data.get_iso())
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não foi possível", str(erro), parent=self)
            return
        self.ao_salvar()
        self.destroy()


class DialogoQuitarDivida(tk.Toplevel):
    """Encerra a dívida: zera o saldo e guarda a linha no histórico."""

    def __init__(self, master, divida: dict, ao_salvar):
        super().__init__(master)
        self.transient(master)
        self.divida = divida
        self.ao_salvar = ao_salvar
        self.title("Quitar dívida")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text=f"Quitar — {divida['nome']}", style="Secao.TLabel").pack(anchor="w")
        ttk.Label(corpo, text=f"Falta {services.moeda(divida['saldo'])}. Ao quitar, a dívida"
                              " zera, sai da lista e entra no histórico de dívidas quitadas.",
                  style="Dica.TLabel", wraplength=460, justify="left").pack(anchor="w",
                                                                           pady=(2, 14))

        self.var_forma = tk.StringVar(value="PAGAMENTO")
        ttk.Radiobutton(corpo, text="Paguei o que faltava", value="PAGAMENTO",
                        variable=self.var_forma, command=self._ajustar).pack(anchor="w")
        ttk.Radiobutton(corpo, text="Foi perdoada / baixada sem eu pagar", value="PERDAO",
                        variable=self.var_forma, command=self._ajustar).pack(anchor="w",
                                                                             pady=(2, 12))

        self.area_pagamento = ttk.Frame(corpo)
        self.area_pagamento.pack(fill="x")
        linha_valor = ttk.Frame(self.area_pagamento)
        linha_valor.pack(fill="x")
        ttk.Label(linha_valor, text="Quanto foi pago (R$)", style="Campo.TLabel").pack(
            side="left")
        self.cp_valor = CampoValor(linha_valor, width=16)
        self.cp_valor.set_valor(float(divida["saldo"]))
        self.cp_valor.pack(side="left", padx=10)
        ttk.Button(linha_valor, text="Tudo o que falta",
                   command=self._preencher_tudo).pack(side="left")
        ttk.Button(linha_valor, text="Limpar", width=7,
                   command=self._limpar_valor).pack(side="left", padx=(6, 0))

        self.var_acordo = tk.BooleanVar(value=False)
        self.chk_acordo = ttk.Checkbutton(
            self.area_pagamento, variable=self.var_acordo, command=self._conferir,
            text="Foi acordo: o credor perdoou o resto e a dívida está encerrada")
        self.chk_acordo.pack(anchor="w", pady=(8, 0))

        ttk.Label(self.area_pagamento, text="De qual conta saiu",
                  style="Campo.TLabel").pack(anchor="w", pady=(10, 0))
        self.sel_conta = SeletorConta(self.area_pagamento, tipos=("ATIVO",), width=44)
        self.sel_conta.pack(anchor="w", pady=(4, 4))
        self.sel_conta.bind("<<ComboboxSelected>>", lambda _e: self._conta_escolhida(),
                            add="+")
        self.lbl_saldo = ttk.Label(self.area_pagamento, style="Secao.TLabel",
                                   wraplength=520, justify="left")
        self.lbl_saldo.pack(anchor="w", pady=(0, 10))
        self.cp_valor.ao_mudar(self._conferir)

        linha = ttk.Frame(corpo)
        linha.pack(fill="x", pady=(4, 12))
        ttk.Label(linha, text="Quando", style="Campo.TLabel").pack(side="left")
        self.dt_data = CampoData(linha, services.hoje_iso())
        self.dt_data.pack(side="left", padx=10)

        ttk.Label(corpo, text="Observação (opcional)", style="Campo.TLabel").pack(anchor="w")
        self.var_obs = tk.StringVar()
        ttk.Entry(corpo, textvariable=self.var_obs).pack(fill="x", pady=(4, 14))

        botoes = ttk.Frame(corpo)
        botoes.pack(fill="x")
        ttk.Button(botoes, text="Quitar", style="Sucesso.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 680, 660)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())
    def _ajustar(self) -> None:
        """Perdoada não tem conta de onde sai o dinheiro."""
        if self.var_forma.get() == "PAGAMENTO":
            self.area_pagamento.pack(fill="x", before=self.dt_data.master)
            self._conferir()
        else:
            self.area_pagamento.pack_forget()

    def _preencher_tudo(self) -> None:
        self.cp_valor.set_valor(float(self.divida["saldo"]))
        self._conferir()

    def _limpar_valor(self) -> None:
        self.cp_valor.limpar()
        self.cp_valor.focus_set()
        self._conferir()

    def _conta_escolhida(self) -> None:
        """Trocou de conta: recomeça com o que dá para quitar por ela."""
        self.cp_valor.limpar()
        try:
            conta_id = self.sel_conta.get_conta_id()
            data = self.dt_data.get_iso()
        except Exception:
            conta_id = None
        if conta_id is not None:
            sugerido = min(services.saldo_conta(conta_id, ate=data),
                           float(self.divida["saldo"]))
            if sugerido > 0.005:
                self.cp_valor.set_valor(round(sugerido, 2))
        self._conferir()

    def _conferir(self) -> None:
        """Mostra o saldo da conta escolhida e avisa quando o valor não cabe."""
        try:
            valor = self.cp_valor.get_valor() if self.cp_valor.var.get().strip() else 0.0
            conta_id = self.sel_conta.get_conta_id()
            data = self.dt_data.get_iso()
        except Exception:
            self.lbl_saldo.configure(text="")
            return
        if conta_id is None:
            self.lbl_saldo.configure(text="Escolha a conta de onde o dinheiro sai.",
                                     foreground=CORES["texto_suave"])
            return
        conta = services.obter_conta(conta_id)
        saldo = services.saldo_conta(conta_id, ate=data)
        falta = round(valor - saldo, 2)
        texto = f"{conta['nome']} tem {services.moeda(saldo)}"
        if valor > 0.005:
            texto += f"  →  fica {services.moeda(round(saldo - valor, 2))}"
        if falta > 0.005:
            texto += f".  Faltam {services.moeda(falta)} nessa conta."
        cor = CORES["perigo"] if falta > 0.005 else CORES["texto"]

        # O ponto que mais confunde: pagar menos não encerra a dívida.
        resto = round(float(self.divida["saldo"]) - valor, 2)
        if valor > 0.005 and resto > 0.005:
            if self.var_acordo.get():
                texto += (chr(10) + f"Acordo: {services.moeda(resto)} perdoados e a"
                          " dívida é encerrada.")
            else:
                texto += (chr(10) + f"Isto não quita: sobram {services.moeda(resto)}."
                          " Vou registrar como pagamento parcial.")
                cor = CORES["alerta"]
        self.lbl_saldo.configure(text=texto, foreground=cor)

    def salvar(self) -> None:
        forma = self.var_forma.get()
        try:
            conta = self.sel_conta.get_conta_id() if forma == "PAGAMENTO" else None
            valor = None
            if forma == "PAGAMENTO" and self.cp_valor.var.get().strip():
                valor = self.cp_valor.get_valor()
            resto = (round(float(self.divida["saldo"]) - valor, 2)
                     if valor is not None else 0.0)
            if forma == "PAGAMENTO" and resto > 0.005 and not self.var_acordo.get():
                if not messagebox.askyesno(
                        "Isto não quita a dívida",
                        f"Pagando {services.moeda(valor)} ainda ficam"
                        f" {services.moeda(resto)} a pagar." + chr(10) * 2 +
                        "Registrar como pagamento parcial? A dívida continua na"
                        " lista com o que falta.",
                        " parcial? A dívida continua na lista com o que falta.",
                        parent=self):
                    return
                services.pagar_divida(self.divida["conta_id"], valor, conta,
                                      self.dt_data.get_iso(),
                                      descricao=f"Pagamento — {self.divida['nome']}")
                self.ao_salvar()
                messagebox.showinfo(
                    "Pagamento registrado",
                    f"{services.moeda(valor)} pagos. '{self.divida['nome']}' continua"
                    f" na lista com {services.moeda(resto)}.", parent=self.master)
                self.destroy()
                return
            resultado = services.quitar_divida(
                self.divida["conta_id"], forma, conta, self.dt_data.get_iso(),
                observacao=self.var_obs.get(), valor_pago=valor,
                aceitar_desconto=self.var_acordo.get())
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não foi possível", str(erro), parent=self)
            return
        self.ao_salvar()
        detalhe = (f"'{self.divida['nome']}' foi quitada:"
                   f" {services.moeda(resultado['valor'])}.")
        if resultado.get("desconto", 0) > 0.005:
            detalhe = (f"'{self.divida['nome']}' foi quitada pagando"
                       f" {services.moeda(resultado['pago'])} de"
                       f" {services.moeda(resultado['valor'])} —"
                       f" desconto de {services.moeda(resultado['desconto'])}.")
        messagebox.showinfo(
            "Dívida quitada",
            detalhe + "\n\nEla saiu da lista e está no histórico (botão 'Dívidas quitadas').",
            parent=self.master)
        self.destroy()


class JanelaExtratoDivida(tk.Toplevel):
    """Tudo o que já mexeu numa dívida: pagamentos e correções, separados."""

    def __init__(self, master, divida: dict):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.divida = divida
        self.title(f"Extrato — {divida['nome']}")
        self.configure(bg=CORES["fundo"])

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text=divida["nome"], bg=CORES["superficie"], fg=CORES["texto"],
                 font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text=f"Você ainda deve {services.moeda(divida['saldo'])}"
                            f"  ·  com {divida['credor'] or 'sem credor informado'}",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 11),
                 anchor="w").pack(fill="x", pady=(4, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        filtros = ttk.Frame(corpo)
        filtros.pack(fill="x", pady=(0, 8))
        ttk.Label(filtros, text="Mostrar:", style="Campo.TLabel").pack(side="left")
        self.cb_tipo = ttk.Combobox(filtros, state="readonly", width=22,
                                    values=["Tudo", "Só pagamentos", "Só correções de valor"])
        self.cb_tipo.set("Tudo")
        self.cb_tipo.pack(side="left", padx=8)
        self.cb_tipo.bind("<<ComboboxSelected>>", lambda _e: self.recarregar())
        self.lbl_resumo = ttk.Label(filtros, style="Dica.TLabel")
        self.lbl_resumo.pack(side="left", padx=14)

        self.tabela = Tabela(corpo, [
            ("data", "Quando", 100, "center"),
            ("tipo", "O que foi", 150, "w"),
            ("historico", "Descrição", 280, "w"),
            ("conta", "Saiu da conta", 150, "w"),
            ("valor", "Valor", 120, "e"),
            ("saldo", "Dívida depois", 130, "e"),
        ], largura_livre=True, altura=10)
        self.tabela.definir_texto_vazio("Nenhum movimento nesta dívida ainda.")
        self.tabela.pack(fill="both", expand=True)

        self.paginacao = Paginacao(corpo, self._desenhar, por_pagina=10, fundo="TFrame",
                                   nome_itens="movimentos")
        self.paginacao.pack(fill="x", pady=(8, 0))
        ttk.Button(corpo, text="Fechar", command=self.destroy).pack(anchor="e", pady=(12, 0))

        self.recarregar()
        centralizar(self, 1080, 620)
        self.bind("<Escape>", lambda _e: self.destroy())

    def recarregar(self) -> None:
        movimentos = services.extrato_da_divida(self.divida["conta_id"])
        pago = round(sum(m["valor"] for m in movimentos if m["tipo"] == "Pagamento"), 2)
        escolha = self.cb_tipo.get()
        if escolha == "Só pagamentos":
            movimentos = [m for m in movimentos if m["tipo"] == "Pagamento"]
        elif escolha == "Só correções de valor":
            movimentos = [m for m in movimentos if "Correção" in m["tipo"]
                          or m["tipo"] == "Aumentou o valor"]
        self.lbl_resumo.configure(text=f"já pago de verdade: {services.moeda(pago)}")
        self.paginacao.definir(movimentos)

    def _desenhar(self, movimentos: list) -> None:
        self.tabela.limpar()
        for indice, mov in enumerate(movimentos):
            sinal = "+" if mov["aumentou"] else "−"
            self.tabela.inserir(
                (services.para_br(mov["data"]), mov["tipo"], mov["historico"],
                 mov["conta_dinheiro"] or "—",
                 f"{sinal} {services.moeda(mov['valor'])}",
                 services.moeda(mov["saldo_depois"])),
                iid=f"{mov['lancamento_id']}-{indice}",
                tags=("negativo",) if mov["aumentou"] else ("positivo",))
        self.tabela.finalizar()


class JanelaDividasQuitadas(tk.Toplevel):
    """Histórico do que já terminou de pagar."""

    def __init__(self, master, ao_mudar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.ao_mudar = ao_mudar
        self.title("Dívidas quitadas")
        self.configure(bg=CORES["fundo"])

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Dívidas quitadas", bg=CORES["superficie"], fg=CORES["texto"],
                 font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="O que você já terminou de pagar. Nada aqui entra nas contas do"
                            " mês: é só a memória de cada dívida encerrada.",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 10),
                 anchor="w").pack(fill="x", pady=(2, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        filtros = ttk.Frame(corpo)
        filtros.pack(fill="x", pady=(0, 10))
        ttk.Label(filtros, text="Procurar:", style="Campo.TLabel").pack(side="left")
        self.var_texto = tk.StringVar()
        entrada = ttk.Entry(filtros, textvariable=self.var_texto, width=28)
        entrada.pack(side="left", padx=8)
        entrada.bind("<KeyRelease>", lambda _e: self.recarregar())
        ttk.Label(filtros, text="Como terminou:", style="Campo.TLabel").pack(side="left",
                                                                            padx=(14, 0))
        self.cb_forma = ttk.Combobox(filtros, state="readonly", width=26,
                                     values=["Todas", *services.FORMAS_QUITACAO.values()])
        self.cb_forma.set("Todas")
        self.cb_forma.pack(side="left", padx=8)
        self.cb_forma.bind("<<ComboboxSelected>>", lambda _e: self.recarregar())
        ttk.Button(filtros, text="Reabrir a dívida escolhida",
                   command=self.reabrir).pack(side="right")

        self.tabela = Tabela(corpo, [
            ("data", "Quitada em", 105, "center"),
            ("nome", "Dívida", 200, "w"),
            ("credor", "Com quem", 130, "w"),
            ("valor", "Quanto faltava", 125, "e"),
            ("pago", "Quanto paguei", 125, "e"),
            ("desconto", "Desconto", 110, "e"),
            ("forma", "Como terminou", 180, "w"),
            ("conta", "Saiu da conta", 140, "w"),
            ("observacao", "Observação", 180, "w"),
        ], largura_livre=True, altura=8)
        self.tabela.definir_texto_vazio("Nenhuma dívida quitada por aqui ainda.")
        self.tabela.pack(fill="both", expand=True)

        self.paginacao = Paginacao(corpo, self._desenhar, por_pagina=10,
                                   fundo="TFrame", nome_itens="dívidas")
        self.paginacao.pack(fill="x", pady=(8, 0))
        self.lbl_total = ttk.Label(corpo, style="Secao.TLabel")
        self.lbl_total.pack(anchor="w", pady=(8, 0))

        ttk.Button(corpo, text="Fechar", command=self.destroy).pack(anchor="e", pady=(12, 0))
        self.recarregar()
        centralizar(self, 1180, 620)
        self.bind("<Escape>", lambda _e: self.destroy())

    def recarregar(self) -> None:
        itens = services.listar_dividas_quitadas(self.var_texto.get())
        escolha = self.cb_forma.get()
        if escolha != "Todas":
            itens = [i for i in itens if i["forma_texto"] == escolha]
        self.paginacao.definir(itens)
        # Somar tudo junto enganava: pagar e ser perdoado não são a mesma coisa.
        devido = round(sum(i["valor"] for i in itens), 2)
        pago = round(sum(i["valor_pago"] for i in itens), 2)
        desconto = round(sum(i["desconto"] for i in itens), 2)
        texto = (f"{len(itens)} dívida(s) encerrada(s) · deviam"
                 f" {services.moeda(devido)} · paguei {services.moeda(pago)}")
        if desconto > 0.005:
            texto += f" · {services.moeda(desconto)} em desconto ou perdão"
        self.lbl_total.configure(text=texto, foreground=CORES["sucesso"])

    def _desenhar(self, itens: list) -> None:
        self.tabela.limpar()
        for item in itens:
            self.tabela.inserir(
                (services.para_br(item["data"]), item["nome"], item["credor"] or "—",
                 services.moeda(item["valor"]),
                 services.moeda(item["valor_pago"]) if item["valor_pago"] else "—",
                 services.moeda(item["desconto"]) if item["desconto"] else "—",
                 item["forma_texto"], item["conta_dinheiro_nome"] or "—",
                 (item["observacao"] or "").replace(chr(10), " · ")),
                iid=item["id"], tags=("quitado",))
        self.tabela.finalizar()

    def reabrir(self) -> None:
        item = self.tabela.selecionado()
        if not item:
            messagebox.showinfo("Dívidas quitadas", "Escolha antes uma linha da lista.",
                                parent=self)
            return
        if not messagebox.askyesno(
                "Reabrir dívida",
                "A dívida volta para a lista com o valor que tinha e o registro do"
                " pagamento é desfeito.\n\nConfirma?", parent=self):
            return
        try:
            services.desfazer_quitacao(int(item))
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não foi possível", str(erro), parent=self)
            return
        self.recarregar()
        self.ao_mudar()


class DialogoEmprestimo(tk.Toplevel):
    def __init__(self, master, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.ao_salvar = ao_salvar
        self.title("Novo empréstimo")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Quanto você pegou emprestado?", bg=CORES["superficie"],
                 fg=CORES["texto"], font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="Informe o valor, os juros e o número de parcelas. O sistema faz o"
                            " resto.", bg=CORES["superficie"], fg=CORES["texto_suave"],
                 font=(FONTE, 10), anchor="w").pack(fill="x", pady=(2, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        corpo.columnconfigure(2, weight=1)

        ttk.Label(corpo, text="Descrição", style="Campo.TLabel").grid(row=0, column=0, sticky="w")
        self.var_desc = tk.StringVar()
        ttk.Entry(corpo, textvariable=self.var_desc, width=60).grid(
            row=1, column=0, columnspan=3, sticky="we", pady=(4, 14))

        ttk.Label(corpo, text="Com quem (banco, pessoa)", style="Campo.TLabel").grid(
            row=2, column=0, sticky="w")
        self.var_credor = tk.StringVar()
        ttk.Entry(corpo, textvariable=self.var_credor, width=60).grid(
            row=3, column=0, columnspan=3, sticky="we", pady=(4, 14))

        ttk.Label(corpo, text="Valor pego (R$)", style="Campo.TLabel").grid(
            row=4, column=0, sticky="w")
        self.cp_valor = CampoValor(corpo, width=16)
        self.cp_valor.grid(row=5, column=0, sticky="w", pady=(4, 14), padx=(0, 16))

        ttk.Label(corpo, text="Juros ao mês (%)", style="Campo.TLabel").grid(
            row=4, column=1, sticky="w")
        self.var_juros = tk.StringVar(value="2")
        ttk.Spinbox(corpo, from_=0, to=100, increment=0.1, width=8,
                    textvariable=self.var_juros).grid(row=5, column=1, sticky="w",
                                                      pady=(4, 14), padx=(0, 16))

        ttk.Label(corpo, text="Em quantas vezes", style="Campo.TLabel").grid(
            row=4, column=2, sticky="w")
        self.var_parcelas = tk.IntVar(value=12)
        ttk.Spinbox(corpo, from_=1, to=480, width=8, textvariable=self.var_parcelas).grid(
            row=5, column=2, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="Primeira parcela vence em", style="Campo.TLabel").grid(
            row=6, column=0, sticky="w")
        self.dt_primeira = CampoData(corpo, services.hoje_iso())
        self.dt_primeira.grid(row=7, column=0, sticky="w", pady=(4, 14), padx=(0, 16))

        ttk.Label(corpo, text="O dinheiro entrou em", style="Campo.TLabel").grid(
            row=6, column=1, columnspan=2, sticky="w")
        self.sel_conta = SeletorConta(corpo, tipos=("ATIVO",), permitir_vazio=True, width=34)
        self.sel_conta.grid(row=7, column=1, columnspan=2, sticky="w", pady=(4, 14))

        ttk.Label(corpo, text="Deixe em branco se o dinheiro não passou pela sua conta"
                              " (ex.: financiamento de um bem).",
                  style="Dica.TLabel", wraplength=560, justify="left").grid(
            row=8, column=0, columnspan=3, sticky="w", pady=(0, 10))

        self.lbl_previa = ttk.Label(corpo, style="SecaoSuperficie.TLabel",
                                    background=CORES["fundo"], wraplength=560, justify="left")
        self.lbl_previa.grid(row=9, column=0, columnspan=3, sticky="w", pady=(0, 12))
        for var in (self.var_juros, self.var_parcelas):
            var.trace_add("write", lambda *_a: self._simular())
        self.cp_valor.ao_mudar(self._simular)

        botoes = ttk.Frame(corpo)
        botoes.grid(row=10, column=0, columnspan=3, sticky="e")
        ttk.Button(botoes, text="Criar", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 660, 620)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def _simular(self) -> None:
        try:
            valor = self.cp_valor.get_valor()
            juros = services.para_float(self.var_juros.get() or "0")
            parcelas = int(self.var_parcelas.get())
            plano = services.tabela_price(valor, juros, parcelas)
        except (services.RegraNegocioError, ValueError, tk.TclError):
            self.lbl_previa.configure(text="")
            return
        total = round(sum(p["total"] for p in plano), 2)
        self.lbl_previa.configure(
            text=f"{parcelas}x de {services.moeda(plano[0]['total'])}   ·   "
                 f"total a pagar {services.moeda(total)}   ·   "
                 f"juros {services.moeda(total - valor)}",
            foreground=CORES["texto"])

    def salvar(self) -> None:
        try:
            primeira = self.dt_primeira.get_iso()
            services.criar_emprestimo(
                self.var_desc.get(), self.var_credor.get(), self.cp_valor.get_valor(),
                services.para_float(self.var_juros.get() or "0"), int(self.var_parcelas.get()),
                primeira[:7], int(primeira[8:10]), self.sel_conta.get_conta_id(), primeira)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Falta uma informação", str(erro), parent=self)
            return
        self.ao_salvar()
        messagebox.showinfo("Pronto", "Empréstimo criado. As parcelas já estão na tela"
                                      " Contas a Pagar.", parent=self)
        self.destroy()


class JanelaParcelas(tk.Toplevel):
    def __init__(self, master, emprestimo_id: int):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        emp = db.query_one("SELECT * FROM emprestimo WHERE id = ?", (emprestimo_id,))
        self.title(f"Parcelas — {emp['descricao']}")
        self.configure(bg=CORES["fundo"])

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text=emp["descricao"], bg=CORES["superficie"], fg=CORES["texto"],
                 font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text=f"{emp['parcelas']}x de {services.moeda(emp['valor_parcela'])}"
                            f"  ·  juros de {emp['juros_mes_pct']:.2f}% ao mês"
                            f"  ·  valor pego {services.moeda(emp['valor_contratado'])}",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 11),
                 anchor="w").pack(fill="x", pady=(4, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)
        ttk.Label(corpo, text="Cada parcela é parte juros e parte abatimento da dívida."
                              " O pagamento é feito na tela Contas a Pagar.",
                  style="Dica.TLabel").pack(anchor="w", pady=(0, 10))

        self.emprestimo_id = emprestimo_id
        filtros = ttk.Frame(corpo)
        filtros.pack(fill="x", pady=(0, 8))
        ttk.Label(filtros, text="Mostrar:", style="Campo.TLabel").pack(side="left")
        self.cb_situacao = ttk.Combobox(filtros, state="readonly", width=16,
                                        values=["Todas", "Em aberto", "Pagas", "Atrasadas"])
        self.cb_situacao.set("Todas")
        self.cb_situacao.pack(side="left", padx=8)
        self.cb_situacao.bind("<<ComboboxSelected>>", lambda _e: self.recarregar())
        self.lbl_resumo = ttk.Label(filtros, style="Dica.TLabel")
        self.lbl_resumo.pack(side="left", padx=14)

        self.tabela = Tabela(corpo, [
            ("numero", "Nº", 60, "center"),
            ("venc", "Vence em", 110, "center"),
            ("juros", "Juros", 120, "e"),
            ("amortizacao", "Abate da dívida", 140, "e"),
            ("total", "Parcela", 120, "e"),
            ("saldo", "Falta depois dela", 140, "e"),
            ("situacao", "Situação", 120, "center"),
        ], altura=10)
        self.tabela.pack(fill="both", expand=True)
        self.paginacao = Paginacao(corpo, self._desenhar, por_pagina=10, fundo="TFrame",
                                   nome_itens="parcelas")
        self.paginacao.pack(fill="x", pady=(8, 0))

        self.recarregar()
        ttk.Button(corpo, text="Fechar", command=self.destroy).pack(anchor="e", pady=(12, 0))
        centralizar(self, 940, 640)
        self.bind("<Escape>", lambda _e: self.destroy())

    def recarregar(self) -> None:
        hoje = services.hoje_iso()
        parcelas = list(services.parcelas_do_emprestimo(self.emprestimo_id))
        escolha = self.cb_situacao.get()
        if escolha == "Em aberto":
            filtradas = [p for p in parcelas if p["status"] == "ABERTO"]
        elif escolha == "Pagas":
            filtradas = [p for p in parcelas if p["status"] == "QUITADO"]
        elif escolha == "Atrasadas":
            filtradas = [p for p in parcelas
                         if p["status"] == "ABERTO" and p["vencimento"] < hoje]
        else:
            filtradas = parcelas

        pagas = sum(1 for p in parcelas if p["status"] == "QUITADO")
        falta = round(sum(float(p["total"]) for p in parcelas if p["status"] == "ABERTO"), 2)
        self.lbl_resumo.configure(text=f"{pagas} de {len(parcelas)} paga(s) · faltam"
                                       f" {services.moeda(falta)}")
        self.paginacao.definir(filtradas)

    def _desenhar(self, parcelas: list) -> None:
        hoje = services.hoje_iso()
        self.tabela.limpar()
        for p in parcelas:
            situacao = {"QUITADO": "Paga", "CANCELADO": "Cancelada"}.get(p["status"], "Em aberto")
            atrasada = p["status"] == "ABERTO" and p["vencimento"] < hoje
            if atrasada:
                situacao = "Atrasada"
            self.tabela.inserir(
                (p["numero"], services.para_br(p["vencimento"]), services.moeda(p["juros"]),
                 services.moeda(p["amortizacao"]), services.moeda(p["total"]),
                 services.moeda(p["saldo_depois"]), situacao),
                iid=p["numero"],
                tags=("quitado",) if p["status"] == "QUITADO"
                else ("vencido",) if atrasada else ())
        self.tabela.finalizar()


# --------------------------------------------------------------------------- #
class DialogoBaixa(tk.Toplevel):
    def __init__(self, master, titulo_id: int, ao_salvar,
                 posicao: tuple[int, int] | None = None):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.titulo_id = titulo_id
        self.ao_salvar = ao_salvar
        self.titulo = db.query_one("SELECT * FROM titulo WHERE id = ?", (titulo_id,))
        pagar = self.titulo["tipo"] == "PAGAR"
        titulo_janela = "Marcar como pago" if pagar else "Marcar como recebido"
        if posicao:
            titulo_janela += f" — {posicao[0]} de {posicao[1]}"
        self.title(titulo_janela)
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Você já pagou esta conta?" if pagar
                            else "Você já recebeu este valor?",
                 bg=CORES["superficie"], fg=CORES["texto"], font=(FONTE, 16, "bold"),
                 anchor="w").pack(fill="x")
        self.encargos = services.encargos_do_titulo(self.titulo)
        resumo = f"{self.titulo['descricao']} — {services.moeda(self.titulo['valor'])}"
        tk.Label(topo, text=resumo, bg=CORES["superficie"], fg=CORES["texto_suave"],
                 font=(FONTE, 11), anchor="w").pack(fill="x", pady=(4, 0))
        # Qual mês é este, sem margem para dúvida — principalmente quando a
        # pessoa paga vários meses da mesma conta em sequência.
        competencia = self.titulo["competencia"] or self.titulo["vencimento"][:7]
        identificacao = (f"Mês {services.mes_curto(competencia)}"
                         f"  ·  vence {services.para_br(self.titulo['vencimento'])}")
        if posicao:
            identificacao = f"Pagamento {posicao[0]} de {posicao[1]}  ·  " + identificacao
        self.lbl_identificacao = tk.Label(topo, text=identificacao, bg=CORES["superficie"],
                                          fg=CORES["primaria"],
                                          font=(FONTE, 11, "bold"), anchor="w")
        self.lbl_identificacao.pack(fill="x", pady=(2, 0))
        if self.encargos["total"] > 0.005:
            detalhe = (f"Atrasada há {self.encargos['dias']} dia(s):"
                       f" multa {services.moeda(self.encargos['multa'])}"
                       f" + juros {services.moeda(self.encargos['juros'])}"
                       f"  →  total hoje {services.moeda(self.encargos['valor_atualizado'])}")
            tk.Label(topo, text=detalhe, bg=CORES["superficie"], fg=CORES["perigo"],
                     font=(FONTE, 10, "bold"), anchor="w").pack(fill="x", pady=(6, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        ttk.Label(corpo, text="Em que dia?", style="Campo.TLabel").grid(row=0, column=0, sticky="w")
        self.dt_data = CampoData(corpo, services.hoje_iso())
        self.dt_data.grid(row=1, column=0, sticky="w", pady=(4, 16), padx=(0, 20))

        ttk.Label(corpo, text="Valor efetivo (R$)", style="Campo.TLabel").grid(
            row=0, column=1, sticky="w")
        quadro_valor = ttk.Frame(corpo)
        quadro_valor.grid(row=1, column=1, sticky="w", pady=(4, 16))
        self.cp_valor = CampoValor(quadro_valor, width=16)
        self.cp_valor.set_valor(self.encargos["valor_atualizado"])
        self.cp_valor.pack(side="left")
        ttk.Button(quadro_valor, text="Limpar", width=7,
                   command=self._limpar_valor).pack(side="left", padx=(6, 0))

        ttk.Label(corpo, text="De qual conta saiu o dinheiro?" if pagar
                              else "Em qual conta o dinheiro entrou?",
                  style="Campo.TLabel").grid(row=2, column=0, columnspan=2, sticky="w")
        ttk.Label(corpo, text="Conta corrente, carteira, poupança ou cartão.",
                  style="Dica.TLabel").grid(row=3, column=0, columnspan=2, sticky="w")
        self.sel_caixa = SeletorConta(corpo, tipos=("ATIVO", "PASSIVO"), width=56)
        self.sel_caixa.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 4))
        self.sel_caixa.bind("<<ComboboxSelected>>", lambda _e: self._conta_escolhida(),
                            add="+")
        self.lbl_saldo = ttk.Label(corpo, style="Secao.TLabel", wraplength=560,
                                   justify="left")
        self.lbl_saldo.grid(row=5, column=0, columnspan=2, sticky="w", pady=(0, 10))
        if self.titulo["conta_pagamento_id"]:
            # A conta escolhida no cadastro já vem preenchida.
            self.sel_caixa.set_conta_id(self.titulo["conta_pagamento_id"])
        else:
            for conta in services.listar_contas(apenas_ativas=True, apenas_analiticas=True):
                if conta["codigo"].startswith("1.1.02"):
                    self.sel_caixa.set_conta_id(conta["id"])
                    break

        # --- pagamento parcial ------------------------------------------
        self.quadro_parcial = ttk.Frame(corpo, style="Superficie.TFrame", padding=12)
        self.quadro_parcial.configure(relief="solid", borderwidth=1)
        self.quadro_parcial.grid(row=6, column=0, columnspan=2, sticky="we", pady=(0, 12))
        self.lbl_parcial = ttk.Label(self.quadro_parcial, style="CampoSuperficie.TLabel",
                                     wraplength=520, justify="left")
        self.lbl_parcial.pack(anchor="w")
        self.var_resto = tk.StringVar(value="aberto")
        ttk.Radiobutton(self.quadro_parcial, variable=self.var_resto, value="aberto",
                        style="Superficie.TRadiobutton", command=self._ajustar_parcial,
                        text="Ainda devo o resto: criar uma conta com o que faltou").pack(
            anchor="w", pady=(8, 0))
        ttk.Radiobutton(self.quadro_parcial, variable=self.var_resto, value="quitado",
                        style="Superficie.TRadiobutton", command=self._ajustar_parcial,
                        text="Foi desconto ou acordo: considerar a conta quitada").pack(
            anchor="w")
        self.linha_venc = ttk.Frame(self.quadro_parcial, style="Superficie.TFrame")
        ttk.Label(self.linha_venc, text="O que faltou vence em",
                  style="CampoSuperficie.TLabel").pack(side="left")
        self.dt_saldo = CampoData(self.linha_venc, self.titulo["vencimento"])
        self.dt_saldo.pack(side="left", padx=8)
        self.quadro_parcial.grid_remove()

        # Conferência do valor: o que foi combinado nem sempre é o que caiu na
        # conta (salário com hora extra, desconto, reajuste). A diferença tem de
        # saltar aos olhos antes de confirmar.
        self.lbl_conferencia = ttk.Label(corpo, style="Secao.TLabel", wraplength=560,
                                         justify="left")
        self.lbl_conferencia.grid(row=7, column=0, columnspan=2, sticky="w", pady=(0, 10))

        ttk.Label(corpo, text="Ao confirmar, este valor entra automaticamente na lista de"
                              " Entradas e Saídas.", style="Dica.TLabel").grid(
            row=8, column=0, columnspan=2, sticky="w", pady=(0, 16))

        self._parcial_visivel: bool | None = None
        self.cp_valor.ao_mudar(self._ao_mudar_valor)

        botoes = ttk.Frame(corpo)
        botoes.grid(row=9, column=0, columnspan=2, sticky="e")
        ttk.Button(botoes, text="Confirmar", style="Sucesso.TButton",
                   command=self.confirmar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 660, 460)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())
        self._ao_mudar_valor()   # já abre avisando se o valor sugerido é parcial

    # ------------------------------------------------------------------ #
    def _devido(self) -> float:
        """Quanto falta pagar hoje, já com multa e juros se houver atraso."""
        return services.encargos_do_titulo(self.titulo,
                                           ate=self.dt_data.get_iso())["valor_atualizado"]

    def _ao_mudar_valor(self) -> None:
        self._conferir_parcial()
        self._conferir_valor()
        self._conferir_saldo()

    def _limpar_valor(self) -> None:
        self.cp_valor.limpar()
        self.cp_valor.focus_set()
        self._ao_mudar_valor()

    def _conta_escolhida(self) -> None:
        """Trocou a conta: o valor recomeça no que dá para pagar por ela.

        Cabendo o valor devido, é ele que fica; se a conta tem menos, o campo
        vem com o saldo — pagamento parcial à vista, em vez de um número que a
        conta não cobre.
        """
        try:
            conta_id = self.sel_caixa.get_conta_id()
            data = self.dt_data.get_iso()
        except Exception:
            self._ao_mudar_valor()
            return
        devido = self._devido()
        self.cp_valor.limpar()
        if conta_id is not None:
            conta = services.obter_conta(conta_id)
            if conta["tipo"] == "PASSIVO" or self.titulo["tipo"] == "RECEBER":
                self.cp_valor.set_valor(devido)      # cartão e recebimento não têm teto
            else:
                saldo = services.saldo_conta(conta_id, ate=data)
                sugerido = min(devido, max(saldo, 0.0))
                if sugerido > 0.005:
                    self.cp_valor.set_valor(round(sugerido, 2))
        self._ao_mudar_valor()

    def _conferir_saldo(self) -> None:
        """Mostra quanto a conta escolhida tem e como fica depois do pagamento."""
        if not hasattr(self, "lbl_saldo"):
            return
        try:
            conta_id = self.sel_caixa.get_conta_id()
            valor = self.cp_valor.get_valor() if self.cp_valor.var.get().strip() else 0.0
            data = self.dt_data.get_iso()
        except Exception:
            self.lbl_saldo.configure(text="")
            return
        if conta_id is None:
            self.lbl_saldo.configure(text="")
            return
        conta = services.obter_conta(conta_id)
        saldo = services.saldo_conta(conta_id, ate=data)
        if conta["tipo"] == "PASSIVO":
            # Pagar com cartão aumenta a dívida; não há saldo para estourar.
            self.lbl_saldo.configure(
                text=f"{conta['nome']}: dívida de {services.moeda(saldo)}"
                     + (f"  →  fica {services.moeda(saldo + valor)}" if valor else ""),
                foreground=CORES["texto_suave"])
            return
        if self.titulo["tipo"] == "RECEBER":
            self.lbl_saldo.configure(
                text=f"{conta['nome']} tem {services.moeda(saldo)}"
                     + (f"  →  fica {services.moeda(saldo + valor)}" if valor else ""),
                foreground=CORES["sucesso"] if valor else CORES["texto_suave"])
            return
        falta = round(valor - saldo, 2)
        texto = f"{conta['nome']} tem {services.moeda(saldo)}"
        if valor > 0.005:
            texto += f"  →  fica {services.moeda(round(saldo - valor, 2))}"
        if falta > 0.005:
            texto += f".  Faltam {services.moeda(falta)} nessa conta."
        self.lbl_saldo.configure(
            text=texto, foreground=CORES["perigo"] if falta > 0.005 else CORES["texto"])

    def _conferir_valor(self) -> None:
        """Compara o valor digitado com o previsto e avisa a diferença."""
        recebe = self.titulo["tipo"] == "RECEBER"
        try:
            informado = self.cp_valor.get_valor()
            previsto = self._devido()
        except services.RegraNegocioError:
            self.lbl_conferencia.configure(text="")
            return
        diferenca = round(informado - previsto, 2)
        if recebe:
            # Salário e recebimento: entra o que você digitar. Sem "falta",
            # sem desconto — só a referência do que estava previsto.
            texto = f"Vai entrar {services.moeda(informado)}."
            if abs(diferenca) >= 0.005:
                texto += f"  (Previsto era {services.moeda(previsto)}.)"
            self.lbl_conferencia.configure(text=texto, foreground=CORES["texto_suave"])
            return
        if abs(diferenca) < 0.005:
            self.lbl_conferencia.configure(
                text=f"Confere com o previsto: {services.moeda(previsto)}.",
                foreground=CORES["texto_suave"])
        elif diferenca > 0:
            self.lbl_conferencia.configure(
                text=(f"{services.moeda(diferenca)} A MAIS que o previsto"
                      f" ({services.moeda(previsto)})."
                      + ("  Entrou mais do que o combinado?" if recebe
                         else "  Pagou mais do que devia?")),
                foreground=CORES["sucesso"] if recebe else CORES["alerta"])
        else:
            self.lbl_conferencia.configure(
                text=(f"{services.moeda(abs(diferenca))} A MENOS que o previsto"
                      f" ({services.moeda(previsto)})."
                      + ("  Recebeu menos do que o combinado?" if recebe else "")),
                foreground=CORES["alerta"] if recebe else CORES["texto"])

    def _conferir_parcial(self) -> None:
        """Mostra as opções de saldo quando o valor digitado é menor que o devido."""
        try:
            pago = self.cp_valor.get_valor()
            devido = self._devido()
        except services.RegraNegocioError:
            pago, devido = 0.0, 0.0
        falta = round(devido - pago, 2)
        # Recebimento não tem "resto": o que entrou é o valor, e a conta fecha.
        mostrar = (pago > 0.005 and falta > 0.005
                   and self.titulo["tipo"] != "RECEBER")
        if mostrar:
            self.lbl_parcial.configure(
                text=f"Você está pagando {services.moeda(pago)} de"
                     f" {services.moeda(devido)} — faltam {services.moeda(falta)}.")
        # A janela só é redimensionada quando o quadro aparece ou some — nunca
        # a cada tecla, o que travava a digitação.
        if mostrar == self._parcial_visivel:
            return
        self._parcial_visivel = mostrar
        if mostrar:
            self.quadro_parcial.grid()
            self._ajustar_parcial()
        else:
            self.quadro_parcial.grid_remove()
            self._ajustar_altura()

    def _ajustar_parcial(self) -> None:
        if self.var_resto.get() == "aberto":
            self.linha_venc.pack(anchor="w", pady=(8, 0))
        else:
            self.linha_venc.pack_forget()
        self._ajustar_altura()

    def _ajustar_altura(self) -> None:
        """A janela cresce quando as opções de saldo aparecem, para não cortar
        os botões de confirmar e cancelar."""
        self.update_idletasks()
        altura = max(self.winfo_reqheight(), 400)
        limite = self.winfo_screenheight() - 80
        largura = max(self.winfo_width(), self.winfo_reqwidth())
        self.geometry(f"{largura}x{min(altura, limite)}")

    def _confirmar_valor(self, pago: float, data: str, caixa_id: int) -> bool:
        """Pergunta se o valor é esse mesmo — sempre, antes de registrar."""
        recebe = self.titulo["tipo"] == "RECEBER"
        previsto = self._devido()
        diferenca = round(pago - previsto, 2)
        conta = services.obter_conta(caixa_id)

        linhas = [f"{self.titulo['descricao']}",
                  "",
                  f"Previsto:   {services.moeda(previsto)}",
                  f"{'Recebido' if recebe else 'Pago'}:   {services.moeda(pago)}"]
        if abs(diferenca) >= 0.005 and not recebe:
            lado = "a mais" if diferenca > 0 else "a menos"
            linhas.append(f"Diferença:  {services.moeda(abs(diferenca))} {lado}")
        linhas += ["",
                   f"{'Entra em' if recebe else 'Sai de'}: {conta['nome'] if conta else '—'}",
                   f"Data: {services.para_br(data)}",
                   "",
                   "Foi esse valor mesmo?"]
        return messagebox.askyesno("Confirme o valor", "\n".join(linhas), parent=self)

    def _oferecer_novo_valor_fixo(self, pago: float) -> None:
        """Conta fixa que mudou de valor: quando faz sentido, oferece propagar.

        Receber menos num mês quase nunca é o salário novo — é desconto, falta,
        adiantamento. Antes o programa perguntava do mesmo jeito, com a caixa do
        Windows e "Sim" já escolhido, e um Enter distraído rebaixava o ano
        inteiro. Agora a diferença para menos fica só no mês, e quem de fato
        teve corte muda o valor em "Salários e Rendas".
        """
        if not self.titulo["recorrencia_id"]:
            return
        previsto = float(self.titulo["valor"])
        diferenca = round(pago - previsto, 2)
        if abs(diferenca) < 0.005:
            return

        recebe = self.titulo["tipo"] == "RECEBER"
        competencia = self.titulo["competencia"] or self.titulo["vencimento"][:7]
        if diferenca < 0:
            perguntas.avisar(
                self.master, "Registrado só neste mês",
                f"Os próximos meses continuam previstos em"
                f" {services.moeda(previsto)}.\n\n"
                + ("Se o seu salário mudou de verdade, altere o valor em"
                   " 'Salários e Rendas'." if recebe else
                   "Se a conta mudou de valor para valer, corrija-a aqui mesmo,"
                   " em 'Corrigir'."),
                destaque=(f"{services.mes_nome(competencia).capitalize()}:"
                          f" entrou {services.moeda(pago)}." if recebe else
                          f"{services.mes_nome(competencia).capitalize()}:"
                          f" saiu {services.moeda(pago)},"
                          f" {services.moeda(abs(diferenca))} a menos que o previsto."))
            return

        escolha = perguntas.escolher(
            self.master, "Vale para os próximos meses?",
            f"'{self.titulo['descricao']}' estava em {services.moeda(previsto)} e desta"
            f" vez {'entrou' if recebe else 'saiu'} {services.moeda(pago)}"
            f" — {services.moeda(diferenca)} a mais.",
            [("Foi só neste mês",
              f"{services.mes_nome(competencia).capitalize()} fica com"
              f" {services.moeda(pago)} e os próximos continuam em"
              f" {services.moeda(previsto)}.", "mes"),
             ("Passou a ser este o valor",
              f"Os meses em aberto daqui para a frente passam a usar"
              f" {services.moeda(pago)}. Os já pagos não mudam.", "sempre")])
        if escolha != "sempre":
            return
        try:
            atingidos = services.aplicar_reajuste(self.titulo["recorrencia_id"],
                                                  competencia, pago)
        except services.RegraNegocioError as erro:
            perguntas.avisar(self.master, "Não foi possível", str(erro))
            return
        perguntas.avisar(
            self.master, "Valor atualizado", "Os meses já pagos não mudaram.",
            destaque=f"{atingidos} mês(es) em aberto passaram a usar"
                     f" {services.moeda(pago)}.")

    def confirmar(self) -> None:
        try:
            caixa_id = self.sel_caixa.get_conta_id()
            if caixa_id is None:
                raise services.RegraNegocioError("Escolha a conta usada no pagamento.")
            pago = self.cp_valor.get_valor()
            data = self.dt_data.get_iso()
            if not self._confirmar_valor(pago, data, caixa_id):
                return                      # volta para o formulário, nada é registrado
            falta = round(self._devido() - pago, 2)
            parcial = (falta > 0.005 and self.var_resto.get() == "aberto"
                       and self.titulo["tipo"] != "RECEBER")
            services.baixar_titulo(
                self.titulo_id, data, pago, caixa_id,
                saldo_em_aberto=parcial,
                vencimento_do_saldo=self.dt_saldo.get_iso() if parcial else None)
        except services.RegraNegocioError as erro:
            messagebox.showwarning("Não foi possível concluir", str(erro), parent=self)
            return
        self.ao_salvar()
        if parcial:
            messagebox.showinfo(
                "Pagamento parcial registrado",
                f"Foram pagos {services.moeda(pago)}.\n\n"
                f"O que faltou ({services.moeda(falta)}) virou uma nova conta a pagar,"
                f" com vencimento em {services.para_br(self.dt_saldo.get_iso())}.",
                parent=self.master)
        elif self.titulo["recorrencia_id"]:
            self._oferecer_novo_valor_fixo(pago)
        self.destroy()


# --------------------------------------------------------------------------- #
class DialogoRemarcar(tk.Toplevel):
    """Mudar o dia em que a conta vence — só esta, ou daqui para a frente.

    A conta que não foi paga no dia não deixa de existir: ela passa a vencer
    noutro dia. Corrigir isso campo por campo no cadastro inteiro era trabalho
    demais para uma decisão tão pequena, e deixava a conta fixa cobrando o dia
    antigo nos meses seguintes.
    """

    def __init__(self, master, titulo_id: int, ao_salvar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.title("Mudar a data de vencimento")
        self.titulo_id = titulo_id
        self.ao_salvar = ao_salvar
        self.titulo = services.obter_titulo(titulo_id)
        self.remarcado = False

        corpo = ttk.Frame(self, padding=(24, 20))
        corpo.pack(fill="both", expand=True)

        ttk.Label(corpo, text=self.titulo["descricao"], style="Secao.TLabel",
                  wraplength=460, justify="left").pack(anchor="w")
        ttk.Label(corpo, text=self._situacao(), style="Dica.TLabel", wraplength=460,
                  justify="left").pack(anchor="w", pady=(4, 0))

        ttk.Label(corpo, text="Passa a vencer em", style="Campo.TLabel").pack(
            anchor="w", pady=(16, 2))
        self.dt_nova = CampoData(corpo, self.titulo["vencimento"])
        self.dt_nova.pack(anchor="w")

        atalhos = ttk.Frame(corpo)
        atalhos.pack(anchor="w", pady=(10, 0))
        for opcao in services.sugestoes_de_remarcacao(titulo_id):
            ttk.Button(atalhos, text=opcao["rotulo"],
                       command=lambda d=opcao["data"]: self._usar(d)).pack(side="left",
                                                                            padx=(0, 6))

        self.var_seguintes = tk.BooleanVar(value=False)
        self.chk_seguintes = ttk.Checkbutton(
            corpo, variable=self.var_seguintes, command=self._explicar,
            text="Valer também para os próximos meses desta conta fixa")
        if self.titulo["recorrencia_id"]:
            self.chk_seguintes.pack(anchor="w", pady=(16, 0))

        self.lbl_efeito = ttk.Label(corpo, style="Dica.TLabel", wraplength=460,
                                    justify="left")
        self.lbl_efeito.pack(anchor="w", pady=(8, 0))
        self.lbl_erro = ttk.Label(corpo, text="", style="Dica.TLabel",
                                  foreground=CORES["perigo"], wraplength=460,
                                  justify="left")
        self.lbl_erro.pack(anchor="w", pady=(8, 0))

        acoes = ttk.Frame(corpo)
        acoes.pack(fill="x", pady=(18, 0))
        ttk.Button(acoes, text="Mudar a data", style="Primario.TButton",
                   command=self.salvar).pack(side="left")
        ttk.Button(acoes, text="Cancelar", command=self.destroy).pack(side="left", padx=8)

        self.dt_nova.bind("<KeyRelease>", self._explicar, add="+")
        self._explicar()
        centralizar(self, 520, 440)
        self.grab_set()

    # ------------------------------------------------------------------ #
    def _situacao(self) -> str:
        venc = self.titulo["vencimento"]
        dias = (date.fromisoformat(services.hoje_iso()) - date.fromisoformat(venc)).days
        if dias > 0:
            quando = f"venceu há {dias} dia(s)"
        elif dias == 0:
            quando = "vence hoje"
        else:
            quando = f"vence em {-dias} dia(s)"
        return (f"Hoje vence em {services.para_br(venc)} — {quando}."
                f"   Valor: {services.moeda(float(self.titulo['valor']))}")

    def _usar(self, data_iso: str) -> None:
        self.dt_nova.set_iso(data_iso)
        self._explicar()

    def _explicar(self, *_a) -> None:
        """Diz, antes de clicar, o que vai mudar — e o que não vai."""
        try:
            nova = self.dt_nova.get_iso()
        except services.RegraNegocioError:
            self.lbl_efeito.configure(text="")
            return
        partes = [f"Esta conta passa a vencer em {services.para_br(nova)}."]
        if self.titulo["recorrencia_id"]:
            if self.var_seguintes.get():
                partes.append(
                    f"Os próximos meses em aberto passam a vencer no dia"
                    f" {int(nova[8:10])}. Meses já pagos não são tocados.")
            else:
                partes.append("Os próximos meses continuam no dia de sempre.")
        self.lbl_efeito.configure(text="  ".join(partes))

    def salvar(self) -> None:
        try:
            resultado = services.remarcar_titulo(
                self.titulo_id, self.dt_nova.get_iso(), bool(self.var_seguintes.get()))
        except services.RegraNegocioError as erro:
            self.lbl_erro.configure(text=str(erro))
            return
        self.remarcado = True
        self.destroy()
        recado = f"Conta remarcada para {services.para_br(resultado['para'])}."
        if resultado["seguintes"]:
            recado += (f" Mais {resultado['seguintes']} mês(es) passaram para o dia"
                       f" {resultado['dia']}.")
        self.ao_salvar(recado)


# --------------------------------------------------------------------------- #
class JanelaDinheiroPorConta(tk.Toplevel):
    """Conta a conta: quanto tem, quanto sai, quanto entra e como fica.

    O rodapé responde "dá para pagar?". Esta janela responde a pergunta
    seguinte, que é a que trava o pagamento na hora: *desta* conta, dá? O
    dinheiro pode existir e estar no lugar errado.
    """

    def __init__(self, master, linhas: list, periodo: str = ""):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.title("Dinheiro por conta")
        self.linhas = linhas

        cabecalho = Cabecalho(
            self, "Dinheiro por conta",
            (f"As contas a pagar e a receber {periodo}, separadas pela conta de onde o"
             " dinheiro sai ou entra." if periodo else
             "Separadas pela conta de onde o dinheiro sai ou entra."))
        cabecalho.pack(fill="x")
        cabecalho.botao("Fechar", self.destroy)
        ttk.Separator(self).pack(fill="x")

        corpo = ttk.Frame(self, padding=(20, 16))
        corpo.pack(fill="both", expand=True)

        self.tabela = Tabela(corpo, [
            ("conta", "Conta", 210, "w"),
            ("onde", "Onde", 150, "w"),
            ("saldo", "Tem hoje", 120, "e"),
            ("sai", "Vai sair", 120, "e"),
            ("entra", "Vai entrar", 120, "e"),
            ("fica", "Fica depois", 130, "e"),
            ("situacao", "Situação", 190, "w"),
        ], largura_livre=True, altura=10)
        self.tabela.definir_texto_vazio("Nenhuma conta de dinheiro cadastrada.")
        self.tabela.pack(fill="both", expand=True)

        self.var_todas = tk.BooleanVar(value=False)
        ttk.Checkbutton(corpo, variable=self.var_todas, command=self.recarregar,
                        text="Mostrar também as contas sem saldo e sem movimento").pack(
            anchor="w", pady=(10, 0))

        self.lbl_total = ttk.Label(corpo, style="Secao.TLabel")
        self.lbl_total.pack(anchor="w", pady=(10, 0))
        self.lbl_recado = ttk.Label(corpo, style="Dica.TLabel", wraplength=880,
                                    justify="left")
        self.lbl_recado.pack(anchor="w", pady=(6, 0))
        self.lbl_fora = ttk.Label(corpo, style="Dica.TLabel", wraplength=880,
                                  justify="left")
        self.lbl_fora.pack(anchor="w", pady=(6, 0))

        self.recarregar()
        centralizar(self, 1060, 560)
        self.grab_set()

    # ------------------------------------------------------------------ #
    def recarregar(self) -> None:
        resumo = services.contas_para_pagamento(self.linhas)
        self.tabela.limpar()
        for conta in resumo["contas"]:
            interessa = (conta["usada"] or abs(conta["saldo"]) > 0.005
                         or self.var_todas.get())
            if not interessa:
                continue
            if not conta["usada"]:
                situacao, tags = "nada a pagar por ela", ()
            elif conta["cobre"]:
                situacao, tags = f"{conta['quantas']} conta(s) — tem saldo", ()
            else:
                situacao = f"faltam {services.moeda(conta['falta'])}"
                tags = ("negativo",)
            self.tabela.inserir(
                (conta["nome"], conta["instituicao"] or "—",
                 services.moeda(conta["saldo"]),
                 services.moeda(conta["sai"]) if conta["sai"] else "—",
                 services.moeda(conta["entra"]) if conta["entra"] else "—",
                 services.moeda(conta["fica"]), situacao),
                iid=str(conta["id"]), tags=tags)
        self.tabela.finalizar()

        self.lbl_total.configure(
            text=f"Somando tudo:  tem {services.moeda(resumo['tem'])}"
                 f"   ·   vai sair {services.moeda(resumo['sai'])}"
                 f"   ·   vai entrar {services.moeda(resumo['entra'])}"
                 f"   ·   fica {services.moeda(resumo['fica'])}",
            foreground=CORES["sucesso"] if resumo["fica"] >= 0 else CORES["perigo"])
        self.lbl_recado.configure(
            text=services.recado_por_conta(resumo),
            foreground=CORES["perigo"] if resumo["faltando"] else CORES["texto_suave"])

        fora = []
        if resumo["no_cartao"] > 0.005:
            fora.append(f"{services.moeda(resumo['no_cartao'])} vão para o cartão e saem"
                        " quando a fatura vencer")
        if resumo["sem_conta"] > 0.005:
            fora.append(f"{services.moeda(resumo['sem_conta'])} ainda sem conta escolhida")
        if resumo["a_receber_sem_conta"] > 0.005:
            fora.append(f"{services.moeda(resumo['a_receber_sem_conta'])} a receber sem"
                        " conta escolhida")
        self.lbl_fora.configure(
            text=("Fora destas contas: " + "; ".join(fora) + "." if fora else
                  "Tudo o que está na lista passa por estas contas."))
