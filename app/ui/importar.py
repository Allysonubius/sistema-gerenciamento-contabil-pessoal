"""Importar extrato do banco ou fatura do cartão, sem digitar tudo à mão."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from app import importacao, services
from app.ui import perguntas
from app.ui.theme import CORES, FONTE
from app.ui.widgets import SeletorCentro, SeletorConta, Tabela, centralizar


class JanelaImportar(tk.Toplevel):
    def __init__(self, master, ao_importar):
        super().__init__(master)
        self.transient(master.winfo_toplevel())
        self.ao_importar = ao_importar
        self.itens: list[importacao.ItemExtrato] = []
        self.title("Importar extrato")
        self.configure(bg=CORES["fundo"])

        topo = tk.Frame(self, bg=CORES["superficie"], padx=24, pady=16)
        topo.pack(fill="x")
        tk.Label(topo, text="Importar extrato ou fatura", bg=CORES["superficie"],
                 fg=CORES["texto"], font=(FONTE, 16, "bold"), anchor="w").pack(fill="x")
        tk.Label(topo, text="Baixe o arquivo OFX no site do seu banco (ou um CSV) e traga aqui."
                            " O sistema adivinha a categoria de cada linha — você só confere.",
                 bg=CORES["superficie"], fg=CORES["texto_suave"], font=(FONTE, 10),
                 anchor="w", justify="left").pack(fill="x", pady=(2, 0))

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        # --- passo 1: arquivo e conta ------------------------------------
        passo1 = ttk.Frame(corpo, style="Superficie.TFrame", padding=14)
        passo1.configure(relief="solid", borderwidth=1)
        passo1.pack(fill="x")

        linha = ttk.Frame(passo1, style="Superficie.TFrame")
        linha.pack(fill="x")
        ttk.Button(linha, text="Escolher arquivo...", style="Primario.TButton",
                   command=self.escolher).pack(side="left")
        self.lbl_arquivo = ttk.Label(linha, text="Nenhum arquivo escolhido.",
                                     style="DicaSuperficie.TLabel")
        self.lbl_arquivo.pack(side="left", padx=12)

        linha2 = ttk.Frame(passo1, style="Superficie.TFrame")
        linha2.pack(fill="x", pady=(12, 0))
        ttk.Label(linha2, text="Este extrato é de qual conta?",
                  style="CampoSuperficie.TLabel").pack(side="left")
        self.sel_conta = SeletorConta(linha2, tipos=("ATIVO", "PASSIVO"), width=40)
        self.sel_conta.pack(side="left", padx=8)
        ttk.Label(linha2, text="Grupo (opcional):",
                  style="CampoSuperficie.TLabel").pack(side="left", padx=(12, 0))
        self.sel_centro = SeletorCentro(linha2, width=18)
        self.sel_centro.pack(side="left", padx=8)

        # --- passo 2: conferência ----------------------------------------
        acoes = ttk.Frame(corpo)
        acoes.pack(fill="x", pady=(14, 8))
        ttk.Label(acoes, text="Confira as categorias antes de gravar:",
                  style="Campo.TLabel").pack(side="left")
        ttk.Button(acoes, text="Mudar categoria", command=self.mudar_categoria).pack(
            side="left", padx=12)
        ttk.Button(acoes, text="Incluir / deixar de fora", command=self.alternar).pack(side="left")
        self.lbl_contagem = ttk.Label(acoes, style="Dica.TLabel")
        self.lbl_contagem.pack(side="right")

        self.tabela = Tabela(corpo, [
            ("marcado", "Importar", 80, "center"),
            ("data", "Data", 95, "center"),
            ("descricao", "Descrição no extrato", 300, "w"),
            ("valor", "Valor", 120, "e"),
            ("categoria", "Vai entrar como", 200, "w"),
            ("origem", "Sugestão", 110, "center"),
            ("situacao", "Situação", 130, "center"),
        ], on_duplo_clique=lambda _i: self.mudar_categoria(), altura=10)
        self.tabela.definir_texto_vazio("Escolha um arquivo para ver os lançamentos.")
        self.tabela.pack(fill="both", expand=True)

        rodape = ttk.Frame(corpo)
        rodape.pack(fill="x", pady=(12, 0))
        ttk.Label(rodape, text="Nada é gravado duas vezes: itens já importados antes aparecem"
                               " marcados e são ignorados.", style="Dica.TLabel").pack(side="left")
        ttk.Button(rodape, text="Importar", style="Primario.TButton",
                   command=self.importar).pack(side="right")
        ttk.Button(rodape, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 1150, 740)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    # ------------------------------------------------------------------ #
    def escolher(self) -> None:
        caminho = filedialog.askopenfilename(
            parent=self, title="Escolha o extrato",
            filetypes=[("Extrato do banco (OFX)", "*.ofx *.qfx"),
                       ("Planilha (CSV)", "*.csv *.txt"),
                       ("Todos os arquivos", "*.*")])
        if not caminho:
            return
        try:
            self.itens = importacao.preparar(caminho)
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Não foi possível ler", str(erro))
            return
        self.lbl_arquivo.configure(text=Path(caminho).name)
        self._render()

    def _render(self) -> None:
        self.tabela.limpar()
        for indice, item in enumerate(self.itens):
            if item.ja_importado:
                situacao, tags = "Já importado", ("quitado",)
            elif item.categoria_id is None:
                situacao, tags = "Escolha a categoria", ("negativo",)
            else:
                situacao, tags = "Pronto", ()
            self.tabela.inserir(
                ("Sim" if item.importar else "Não", services.para_br(item.data),
                 item.descricao[:70],
                 ("+ " if item.valor > 0 else "- ") + services.moeda(abs(item.valor)),
                 item.categoria_nome or "—", item.origem_sugestao or "—", situacao),
                iid=indice,
                tags=tags + (("positivo",) if item.valor > 0 and not item.ja_importado else ()))
        self.tabela.finalizar()
        marcados = sum(1 for i in self.itens if i.importar and not i.ja_importado)
        self.lbl_contagem.configure(
            text=f"{marcados} de {len(self.itens)} serão importados")

    def _selecionado(self) -> int | None:
        if len(self.tabela.selecionados()) > 1:
            self.tabela.unica(self)
            return None
        item = self.tabela.selecionado()
        if item is None:
            perguntas.avisar(self, "Importar", "Escolha antes uma linha da lista.")
            return None
        return int(item)

    def _escolhidos(self) -> list:
        """Os itens do extrato das linhas selecionadas (uma ou várias)."""
        selecionadas = self.tabela.selecionados()
        if not selecionadas:
            perguntas.avisar(self, "Importar", "Escolha antes uma linha da lista.")
            return []
        return [self.itens[int(i)] for i in selecionadas]

    def alternar(self) -> None:
        itens = self._escolhidos()
        livres = [i for i in itens if not i.ja_importado]
        if not livres:
            if itens:
                perguntas.avisar(self, "Importar", "Este lançamento já existe no sistema."
                                 if len(itens) == 1 else
                                 "Os selecionados já existem no sistema.")
            return
        # Com vários, todos ficam iguais: se algum estava de fora, todos entram.
        incluir = not all(i.importar for i in livres)
        for item in livres:
            item.importar = incluir
        self._render()

    def mudar_categoria(self) -> None:
        itens = self._escolhidos()
        if itens:
            DialogoCategoria(self, itens, self._render)

    def importar(self) -> None:
        if not self.itens:
            perguntas.avisar(self, "Importar", "Escolha um arquivo primeiro.")
            return
        try:
            conta_id = self.sel_conta.get_conta_id()
            if conta_id is None:
                raise services.RegraNegocioError(
                    "Diga de qual conta é este extrato (conta corrente, cartão...).")
            resultado = importacao.importar(self.itens, conta_id,
                                            self.sel_centro.get_centro_id())
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Não foi possível importar", str(erro))
            return
        self.ao_importar()
        perguntas.avisar(self, "Pronto", f"{resultado['criados']} lançamento(s) importados."
            + (f"\n{resultado['ignorados']} ficaram de fora (já existiam ou sem categoria)."
               if resultado["ignorados"] else ""))
        self.destroy()


class DialogoCategoria(tk.Toplevel):
    """Escolhe a categoria de um ou de vários itens do extrato."""

    def __init__(self, master, itens, ao_salvar):
        super().__init__(master)
        self.transient(master)
        if not isinstance(itens, (list, tuple)):
            itens = [itens]
        self.itens = list(itens)
        self.item = self.itens[0]
        item = self.item
        self.ao_salvar = ao_salvar
        self.title("Categoria do lançamento" if len(self.itens) == 1
                   else "Categoria dos lançamentos")
        self.configure(bg=CORES["fundo"])
        self.resizable(False, False)

        corpo = ttk.Frame(self, padding=20)
        corpo.pack(fill="both", expand=True)

        if len(self.itens) == 1:
            ttk.Label(corpo, text=item.descricao[:60], style="Secao.TLabel").pack(anchor="w")
            ttk.Label(corpo, text=f"{services.para_br(item.data)}   ·   "
                                  f"{'entrada' if item.valor > 0 else 'saída'} de"
                                  f" {services.moeda(abs(item.valor))}",
                      style="Dica.TLabel").pack(anchor="w", pady=(2, 14))
        else:
            soma = round(sum(i.valor for i in self.itens), 2)
            ttk.Label(corpo, text=f"{len(self.itens)} lançamentos selecionados",
                      style="Secao.TLabel").pack(anchor="w")
            ttk.Label(corpo, text=f"Somam {services.moeda(soma)}. Todos recebem a mesma"
                                  " categoria.",
                      style="Dica.TLabel").pack(anchor="w", pady=(2, 14))

        ttk.Label(corpo, text="Vai entrar como", style="Campo.TLabel").pack(anchor="w")
        entradas = {i.valor > 0 for i in self.itens}
        if entradas == {True}:
            tipos = ("RECEITA",)
        elif entradas == {False}:
            tipos = ("DESPESA",)
        else:
            tipos = ("RECEITA", "DESPESA")
        self.sel_conta = SeletorConta(corpo, tipos=tipos, width=46)
        self.sel_conta.set_conta_id(item.categoria_id)
        self.sel_conta.pack(anchor="w", pady=(4, 12))

        self.var_lembrar = tk.BooleanVar(value=True)
        ttk.Checkbutton(corpo, variable=self.var_lembrar,
                        text="Lembrar desta escolha para lançamentos parecidos").pack(anchor="w")

        botoes = ttk.Frame(corpo)
        botoes.pack(fill="x", pady=(16, 0))
        ttk.Button(botoes, text="Confirmar", style="Primario.TButton",
                   command=self.salvar).pack(side="right")
        ttk.Button(botoes, text="Cancelar", command=self.destroy).pack(side="right", padx=8)

        centralizar(self, 540, 300)
        self.grab_set()
        self.bind("<Escape>", lambda _e: self.destroy())

    def salvar(self) -> None:
        try:
            conta_id = self.sel_conta.get_conta_id()
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Categoria", str(erro))
            return
        if conta_id is None:
            perguntas.avisar(self, "Categoria", "Escolha uma categoria.")
            return
        conta = services.obter_conta(conta_id)
        for item in self.itens:
            item.categoria_id = conta_id
            item.categoria_nome = conta["nome"]
            item.origem_sugestao = "você escolheu"
            if not item.ja_importado:
                item.importar = True
            if self.var_lembrar.get():
                importacao.aprender_categoria(item.descricao, conta_id)
        self.ao_salvar()
        self.destroy()

