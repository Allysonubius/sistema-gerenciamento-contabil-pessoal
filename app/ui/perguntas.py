"""Perguntas e avisos com a cara da ferramenta, não a do Windows.

A caixa do sistema não respeita o tema, não cabe texto longo com folga, e põe
"Sim" como botão escolhido por padrão — o que faz a pessoa confirmar no
automático justamente onde ela não devia. Aqui o botão escolhido é o seguro, e
cada opção diz o que vai acontecer.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from app.config import APP_NAME
from app.ui.theme import CORES, FONTE
from app.ui.widgets import centralizar, trazer_para_frente


class _Caixa(tk.Toplevel):
    """Base das caixas: mesmo visual, mesma teimosia de aparecer na frente."""

    def __init__(self, master, titulo: str, largura: int = 540, altura: int = 300):
        super().__init__(master)
        if master is not None and master.winfo_ismapped():
            self.transient(master.winfo_toplevel())
        self.title(f"{APP_NAME} — {titulo}")
        self.resizable(False, False)
        self.resposta = None
        self._tamanho = (largura, altura)

        topo = tk.Frame(self, bg=CORES["superficie"], padx=22, pady=14)
        topo.pack(fill="x")
        tk.Label(topo, text=titulo, bg=CORES["superficie"], fg=CORES["texto"],
                 font=(FONTE, 14, "bold"), anchor="w").pack(fill="x")
        ttk.Separator(self).pack(fill="x")

        self.corpo = ttk.Frame(self, padding=(22, 16))
        self.corpo.pack(fill="both", expand=True)

    def apresentar(self, foco=None) -> None:
        centralizar(self, *self._tamanho)
        trazer_para_frente(self, 0.4)
        self.grab_set()
        (foco or self).focus_force()
        self.wait_window(self)

    def _texto(self, texto: str, destaque: bool = False) -> ttk.Label:
        rotulo = ttk.Label(self.corpo, text=texto, wraplength=480, justify="left",
                           style="Secao.TLabel" if destaque else "Dica.TLabel")
        rotulo.pack(anchor="w", pady=(0, 8))
        return rotulo


class CaixaDeAviso(_Caixa):
    """Só informa. Um botão, e pronto."""

    def __init__(self, master, titulo: str, texto: str, destaque: str = ""):
        super().__init__(master, titulo, 540, 280)
        if destaque:
            self._texto(destaque, destaque=True)
        self._texto(texto)
        acoes = ttk.Frame(self.corpo)
        acoes.pack(fill="x", pady=(10, 0))
        botao = ttk.Button(acoes, text="Entendi", style="Primario.TButton",
                           command=self.destroy)
        botao.pack(side="right")
        self.bind("<Return>", lambda _e: self.destroy())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.apresentar(botao)


class CaixaDeEscolha(_Caixa):
    """Duas saídas, cada uma dizendo o que faz — e a segura em destaque.

    ``opcoes`` é uma lista de (rótulo, explicação, valor). A primeira é a que
    recebe o foco: por isso a primeira tem de ser sempre a que não estraga
    nada se a pessoa apertar Enter sem ler.
    """

    def __init__(self, master, titulo: str, pergunta: str,
                 opcoes: list[tuple[str, str, object]], detalhe: str = ""):
        super().__init__(master, titulo, 580, 320 + 40 * len(opcoes))
        self._texto(pergunta, destaque=True)
        if detalhe:
            self._texto(detalhe)

        self.var = tk.StringVar(value=str(opcoes[0][2]))
        self._valores = {str(valor): valor for _r, _e, valor in opcoes}
        quadro = ttk.Frame(self.corpo, style="Superficie.TFrame", padding=(14, 12))
        quadro.configure(relief="solid", borderwidth=1)
        quadro.pack(fill="x", pady=(4, 0))
        for rotulo, explicacao, valor in opcoes:
            ttk.Radiobutton(quadro, text=rotulo, variable=self.var, value=str(valor),
                            style="Superficie.TRadiobutton").pack(anchor="w", pady=(4, 0))
            if explicacao:
                ttk.Label(quadro, text=f"        {explicacao}",
                          style="DicaSuperficie.TLabel", wraplength=480,
                          justify="left").pack(anchor="w")

        acoes = ttk.Frame(self.corpo)
        acoes.pack(fill="x", pady=(16, 0))
        confirmar = ttk.Button(acoes, text="Confirmar", style="Primario.TButton",
                               command=self._confirmar)
        confirmar.pack(side="right")
        ttk.Button(acoes, text="Cancelar", command=self.destroy).pack(side="right",
                                                                      padx=8)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.apresentar(confirmar)

    def _confirmar(self) -> None:
        self.resposta = self._valores.get(self.var.get())
        self.destroy()


class CaixaDeConfirmacao(_Caixa):
    """Sim ou não — com o "Não" escolhido por padrão.

    Substitui a caixa do Windows, que deixa o "Sim" pronto para um Enter
    distraído. Aqui Enter e Esc respondem "não"; para dizer sim é preciso
    clicar (ou ir até o botão com Tab).
    """

    def __init__(self, master, titulo: str, texto: str, sim: str = "Sim",
                 nao: str = "Não"):
        linhas = texto.count("\n") + len(texto) // 70
        super().__init__(master, titulo, 560, min(220 + 20 * linhas, 640))
        self.resposta = False
        self._texto(texto, destaque=False).configure(style="Campo.TLabel")
        acoes = ttk.Frame(self.corpo)
        acoes.pack(fill="x", pady=(14, 0))
        botao_sim = ttk.Button(acoes, text=sim, style="Primario.TButton",
                               command=self._sim)
        botao_sim.pack(side="right")
        botao_nao = ttk.Button(acoes, text=nao, command=self.destroy)
        botao_nao.pack(side="right", padx=8)
        botao_nao.bind("<Return>", lambda _e: self.destroy())
        botao_sim.bind("<Return>", lambda _e: self._sim())
        self.bind("<Escape>", lambda _e: self.destroy())
        self.apresentar(botao_nao)

    def _sim(self) -> None:
        self.resposta = True
        self.destroy()


def confirmar(master, titulo: str, texto: str, sim: str = "Sim", nao: str = "Não") -> bool:
    """True só se a pessoa clicou em "Sim"."""
    return CaixaDeConfirmacao(master, titulo, texto, sim, nao).resposta


class CaixaDeMarcar(_Caixa):
    """Lista com uma caixinha por item: a pessoa marca quais quer.

    ``itens`` é uma lista de (rótulo, explicação, valor, marcado). Devolve a
    lista de valores marcados, na ordem em que aparecem — ou None se desistiu.
    """

    def __init__(self, master, titulo: str, pergunta: str,
                 itens: list[tuple[str, str, object, bool]], detalhe: str = "",
                 resumo=None):
        super().__init__(master, titulo, 580, 300 + 46 * len(itens))
        self._texto(pergunta, destaque=True)
        if detalhe:
            self._texto(detalhe)

        self._itens: list[tuple[tk.BooleanVar, object]] = []
        quadro = ttk.Frame(self.corpo, style="Superficie.TFrame", padding=(14, 12))
        quadro.configure(relief="solid", borderwidth=1)
        quadro.pack(fill="x", pady=(4, 0))
        for rotulo, explicacao, valor, marcado in itens:
            var = tk.BooleanVar(value=marcado)
            ttk.Checkbutton(quadro, text=rotulo, variable=var,
                            style="Superficie.TCheckbutton",
                            command=self._atualizar).pack(anchor="w", pady=(4, 0))
            if explicacao:
                ttk.Label(quadro, text=f"        {explicacao}",
                          style="DicaSuperficie.TLabel", wraplength=480,
                          justify="left").pack(anchor="w")
            self._itens.append((var, valor))

        self._resumo = resumo
        self.lbl_resumo = ttk.Label(self.corpo, style="Secao.TLabel")
        self.lbl_resumo.pack(anchor="w", pady=(10, 0))

        acoes = ttk.Frame(self.corpo)
        acoes.pack(fill="x", pady=(12, 0))
        self.btn_confirmar = ttk.Button(acoes, text="Confirmar", style="Primario.TButton",
                                        command=self._confirmar)
        self.btn_confirmar.pack(side="right")
        ttk.Button(acoes, text="Cancelar", command=self.destroy).pack(side="right",
                                                                      padx=8)
        self.bind("<Escape>", lambda _e: self.destroy())
        self._atualizar()
        self.apresentar(self.btn_confirmar)

    def marcados(self) -> list:
        return [valor for var, valor in self._itens if var.get()]

    def _atualizar(self) -> None:
        escolhidos = self.marcados()
        self.btn_confirmar.state(["!disabled"] if escolhidos else ["disabled"])
        texto = self._resumo(escolhidos) if self._resumo else ""
        self.lbl_resumo.configure(text=texto if escolhidos else "Marque ao menos um.")

    def _confirmar(self) -> None:
        escolhidos = self.marcados()
        if escolhidos:
            self.resposta = escolhidos
            self.destroy()


def marcar(master, titulo: str, pergunta: str,
           itens: list[tuple[str, str, object, bool]], detalhe: str = "", resumo=None):
    """Devolve a lista de valores marcados, ou None se a pessoa desistiu."""
    return CaixaDeMarcar(master, titulo, pergunta, itens, detalhe, resumo).resposta


def avisar(master, titulo: str, texto: str, destaque: str = "") -> None:
    CaixaDeAviso(master, titulo, texto, destaque)


def escolher(master, titulo: str, pergunta: str,
             opcoes: list[tuple[str, str, object]], detalhe: str = ""):
    """Devolve o valor da opção escolhida, ou None se a pessoa desistiu."""
    return CaixaDeEscolha(master, titulo, pergunta, opcoes, detalhe).resposta
