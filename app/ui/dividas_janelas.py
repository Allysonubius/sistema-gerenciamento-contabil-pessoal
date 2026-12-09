"""Dívidas e empréstimos: cadastrar, pagar, acertar, quitar e ver."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app import db, services
from app.ui import perguntas
from app.ui.theme import CORES, FONTE
from app.ui.widgets import (CampoData, CampoValor, Paginacao, SeletorConta, Tabela,
                            centralizar)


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
            perguntas.avisar(self, "Dívidas", "Escolha antes uma dívida da lista.")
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
            perguntas.avisar(self, "Parcelas", "Esta dívida não tem um plano de parcelas"
                                            " cadastrado.")
            return
        JanelaParcelas(self, divida["emprestimo_id"])

    def excluir(self) -> None:
        divida = self._selecionada()
        if not divida:
            return
        if divida["emprestimo_id"]:
            if not perguntas.confirmar(self, "Apagar empréstimo", "O empréstimo e todas as parcelas em aberto serão apagados.\n\nConfirma?"):
                return
            try:
                services.excluir_emprestimo(divida["emprestimo_id"])
            except services.RegraNegocioError as erro:
                perguntas.avisar(self, "Não é possível apagar", str(erro))
                return
        else:
            if not perguntas.confirmar(self, "Apagar dívida", f"Apagar '{divida['nome']}' e todos os lançamentos dela?\n\n"
                    "Use isto apenas se a dívida foi registrada por engano."):
                return
            try:
                services.excluir_conta_com_lancamentos(divida["conta_id"])
            except services.RegraNegocioError as erro:
                perguntas.avisar(self, "Não é possível apagar", str(erro))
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
            perguntas.avisar(self, "Falta uma informação", str(erro))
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
            perguntas.avisar(self, "Não foi possível", str(erro))
            return
        self.ao_salvar()
        if quitou:
            perguntas.avisar(self.master, "Dívida quitada", f"'{self.divida['nome']}' foi paga por inteiro e entrou no histórico"
                " (botão 'Dívidas quitadas').")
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
            perguntas.avisar(self, "Não foi possível", str(erro))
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
                if not perguntas.confirmar(self, "Isto não quita a dívida", f"Pagando {services.moeda(valor)} ainda ficam"
                        f" {services.moeda(resto)} a pagar." + chr(10) * 2 +
                        "Registrar como pagamento parcial? A dívida continua na"
                        " lista com o que falta."):
                    return
                services.pagar_divida(self.divida["conta_id"], valor, conta,
                                      self.dt_data.get_iso(),
                                      descricao=f"Pagamento — {self.divida['nome']}")
                self.ao_salvar()
                perguntas.avisar(self.master, "Pagamento registrado", f"{services.moeda(valor)} pagos. '{self.divida['nome']}' continua"
                    f" na lista com {services.moeda(resto)}.")
                self.destroy()
                return
            resultado = services.quitar_divida(
                self.divida["conta_id"], forma, conta, self.dt_data.get_iso(),
                observacao=self.var_obs.get(), valor_pago=valor,
                aceitar_desconto=self.var_acordo.get())
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Não foi possível", str(erro))
            return
        self.ao_salvar()
        detalhe = (f"'{self.divida['nome']}' foi quitada:"
                   f" {services.moeda(resultado['valor'])}.")
        if resultado.get("desconto", 0) > 0.005:
            detalhe = (f"'{self.divida['nome']}' foi quitada pagando"
                       f" {services.moeda(resultado['pago'])} de"
                       f" {services.moeda(resultado['valor'])} —"
                       f" desconto de {services.moeda(resultado['desconto'])}.")
        perguntas.avisar(self.master, "Dívida quitada", detalhe + "\n\nEla saiu da lista e está no histórico (botão 'Dívidas quitadas').")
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
            perguntas.avisar(self, "Dívidas quitadas", "Escolha antes uma linha da lista.")
            return
        if not perguntas.confirmar(self, "Reabrir dívida", "A dívida volta para a lista com o valor que tinha e o registro do"
                " pagamento é desfeito.\n\nConfirma?"):
            return
        try:
            services.desfazer_quitacao(int(item))
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Não foi possível", str(erro))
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
            perguntas.avisar(self, "Falta uma informação", str(erro))
            return
        self.ao_salvar()
        perguntas.avisar(self, "Pronto", "Empréstimo criado. As parcelas já estão na tela"
                                      " Contas a Pagar.")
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
