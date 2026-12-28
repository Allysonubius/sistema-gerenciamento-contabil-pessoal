"""Investimentos: o mercado de hoje, o comparativo no seu prazo, o mês e o longo prazo.

As taxas vêm sozinhas, uma vez por dia, das fontes oficiais (Banco Central e
Tesouro), numa linha separada para não travar a tela. A tela faz as contas com
os seus números; não diz onde aplicar — isso é decisão de quem aplica.
"""
from __future__ import annotations

import logging
import threading
import tkinter as tk
from tkinter import ttk

from app import db, mercado, planejamento, services
from app.ui import perguntas
from app.ui.theme import CORES, FONTE
from app.ui.widgets import Cabecalho, Cartao, CampoValor, Tabela

AVISO = ("Informação e simulação com taxas públicas do dia e os seus números — não é"
         " recomendação de investimento. Rentabilidade passada ou estimada não garante"
         " resultado futuro; confira as condições na corretora antes de aplicar.")
INTERVALO_CHECAGEM_MS = 300


class Investir(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self._resultado_rede: dict | None = None
        self._buscando = False
        self._falha = ""

        self.cabecalho = Cabecalho(
            self, "Investimentos",
            "Taxas do dia (Banco Central e Tesouro Direto), atualizadas sozinhas, e as"
            " contas com os seus números.")
        self.cabecalho.pack(fill="x")
        self.cabecalho.botao("Minhas aplicações", self.abrir_aplicacoes, "Primario.TButton")
        self.cabecalho.botao("Consultar agora", lambda: self.atualizar_mercado(forcar=True))
        ttk.Separator(self).pack(fill="x")

        corpo = ttk.Frame(self, padding=(24, 16))
        corpo.pack(fill="both", expand=True)
        self.lbl_status = ttk.Label(corpo, style="Dica.TLabel")
        self.lbl_status.pack(anchor="w")
        ttk.Label(corpo, text=AVISO, style="Dica.TLabel", wraplength=1100,
                  justify="left").pack(anchor="w", pady=(2, 10))

        self.abas = ttk.Notebook(corpo)
        self.abas.pack(fill="both", expand=True)
        self.abas.add(self._aba_mercado(), text="  Mercado hoje  ")
        self.abas.add(self._aba_tipos(), text="  Tipos e simulação  ")
        self.abas.add(self._aba_comparar(), text="  Comparar no seu prazo  ")
        self.abas.add(self._aba_mes(), text="  Este mês  ")
        self.abas.add(self._aba_longo(), text="  Longo prazo  ")

    # ------------------------------------------------------------------ #
    # Abas
    # ------------------------------------------------------------------ #
    def _quadro(self) -> ttk.Frame:
        return ttk.Frame(self.abas, padding=16)

    def _aba_mercado(self) -> ttk.Frame:
        aba = self._quadro()
        grade = ttk.Frame(aba)
        grade.pack(fill="x")
        self.cartoes = {}
        for indice, (chave, rotulo) in enumerate((("selic", "Selic (meta)"),
                                                  ("cdi", "CDI (ao ano)"),
                                                  ("ipca_12m", "IPCA em 12 meses"))):
            grade.columnconfigure(indice, weight=1, uniform="ind")
            cartao = Cartao(grade, rotulo)
            cartao.grid(row=0, column=indice, sticky="ew", padx=6, pady=6)
            self.cartoes[chave] = cartao
        ttk.Label(aba, text="Títulos à venda no Tesouro Direto (taxa de compra do último"
                            " pregão)", style="Secao.TLabel").pack(anchor="w", pady=(12, 6))
        self.tab_titulos = Tabela(aba, [
            ("titulo", "Título", 300, "w"),
            ("vencimento", "Vencimento", 110, "center"),
            ("taxa", "Taxa", 90, "e"),
            ("rende", "Como rende", 260, "w"),
            ("estimado", "Estimativa ao ano", 130, "e"),
            ("pu", "Preço unitário", 120, "e"),
        ], largura_livre=True, altura=10)
        self.tab_titulos.definir_texto_vazio("Consultando as taxas do dia…")
        self.tab_titulos.pack(fill="both", expand=True)
        return aba

    def _campo(self, pai, rotulo: str, chave: str, largura: int = 10):
        quadro = ttk.Frame(pai)
        quadro.pack(side="left", padx=(0, 18))
        ttk.Label(quadro, text=rotulo, style="Campo.TLabel").pack(anchor="w")
        var = tk.StringVar(value=f"{planejamento.parametro(chave):g}")
        ttk.Entry(quadro, textvariable=var, width=largura).pack(anchor="w", pady=(4, 0))
        return var

    @staticmethod
    def _numero(var: tk.StringVar, nome: str) -> float:
        texto = var.get().strip().replace(".", "").replace(",", ".") \
            if "," in var.get() else var.get().strip()
        try:
            return float(texto)
        except ValueError:
            raise services.RegraNegocioError(f"'{nome}' precisa ser um número.") from None

    def _aba_comparar(self) -> ttk.Frame:
        aba = self._quadro()
        linha = ttk.Frame(aba)
        linha.pack(fill="x")
        self.var_aporte = self._campo(linha, "Aporte por mês (R$)", "plano_aporte")
        self.var_anos = self._campo(linha, "Prazo (anos)", "plano_anos", 6)
        self.var_inicial = self._campo(linha, "Valor inicial (R$)", "plano_inicial")
        self.var_cdb = self._campo(linha, "CDB: % do CDI", "plano_cdb_pct_cdi", 6)
        self.var_lci = self._campo(linha, "LCI/LCA: % do CDI", "plano_lci_pct_cdi", 6)
        ttk.Button(linha, text="Calcular", style="Primario.TButton",
                   command=self.calcular).pack(side="left", pady=(18, 0))
        ttk.Label(aba, text="Ordenado pelo valor líquido estimado no fim do prazo, já sem IR"
                            " (calculado aporte a aporte) e custódia do Tesouro (0,20% a.a.)."
                            " \"Em dinheiro de hoje\" desconta o IPCA dos últimos 12 meses.",
                  style="Dica.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", pady=(12, 6))
        self.tab_comparativo = Tabela(aba, [
            ("opcao", "Opção", 260, "w"),
            ("rende", "Como rende", 220, "w"),
            ("aportado", "Você aporta", 115, "e"),
            ("imposto", "IR", 100, "e"),
            ("custodia", "Custódia", 95, "e"),
            ("liquido", "Fica com", 120, "e"),
            ("hoje", "Em dinheiro de hoje", 140, "e"),
            ("avisos", "Atenção", 320, "w"),
        ], largura_livre=True, altura=10)
        self.tab_comparativo.definir_texto_vazio("Clique em Calcular.")
        self.tab_comparativo.pack(fill="both", expand=True)
        return aba

    def _aba_mes(self) -> ttk.Frame:
        aba = self._quadro()
        linha = ttk.Frame(aba)
        linha.pack(fill="x")
        self.var_reserva = self._campo(linha, "Reserva: meses de gasto", "plano_meses_reserva", 6)
        self.var_margem = self._campo(linha, "Margem de segurança (% do gasto)",
                                      "plano_margem_pct", 6)
        ttk.Button(linha, text="Recalcular", command=self.salvar_mes).pack(
            side="left", pady=(18, 0))
        self.lbl_livre = tk.Label(aba, bg=CORES["fundo"], fg=CORES["texto"],
                                  font=(FONTE, 16, "bold"), anchor="w", justify="left")
        self.lbl_livre.pack(anchor="w", pady=(16, 4))
        self.lbl_mes_detalhe = ttk.Label(aba, style="Dica.TLabel", justify="left",
                                         wraplength=1000)
        self.lbl_mes_detalhe.pack(anchor="w")
        self.quadro_conferencia = ttk.Frame(aba)
        self.quadro_conferencia.pack(anchor="w", pady=(12, 0))
        return aba

    def _aba_tipos(self) -> ttk.Frame:
        aba = self._quadro()
        ttk.Label(aba, text="Os tipos, lado a lado", style="Secao.TLabel").pack(anchor="w")
        ttk.Label(aba, text="Clique num tipo para ver por que considerá-lo e o cuidado que"
                            " ele pede.", style="Dica.TLabel").pack(anchor="w", pady=(2, 6))
        self.tab_tipos = Tabela(aba, [
            ("nome", "Investimento", 170, "w"),
            ("protecao", "Proteção", 170, "w"),
            ("ir", "Imposto de Renda", 140, "w"),
            ("liquidez", "Liquidez (resgate)", 190, "w"),
            ("ideal", "Ideal para", 220, "w"),
        ], altura=5)
        for chave, info in planejamento.CATEGORIAS.items():
            self.tab_tipos.inserir((info["nome"], info["protecao"], info["ir"],
                                    info["liquidez"], info["ideal"]), iid=chave)
        self.tab_tipos.finalizar()
        self.tab_tipos.pack(fill="x")
        self.tab_tipos.tree.bind("<<TreeviewSelect>>", lambda _e: self._explicar_tipo(),
                                 add="+")
        self.lbl_tipo = tk.Label(aba, bg=CORES["fundo"], fg=CORES["texto"], font=(FONTE, 10),
                                 anchor="w", justify="left", wraplength=1050)
        self.lbl_tipo.pack(anchor="w", pady=(6, 12))

        ttk.Label(aba, text="Simulação com base no que você ganha",
                  style="Secao.TLabel").pack(anchor="w")
        self.lbl_renda = ttk.Label(aba, style="Dica.TLabel", justify="left", wraplength=1050)
        self.lbl_renda.pack(anchor="w", pady=(2, 6))
        linha = ttk.Frame(aba)
        linha.pack(fill="x")
        self.var_pct_investir = self._campo_livre(linha, "% do que entra para investir",
                                                  self._pct_investir_salvo(), 6)
        self.var_anos_tipos = self._campo_livre(
            linha, "Prazo (anos)", db.get_config("plano_tipos_anos", "5") or "5", 6)
        self.var_dist = {}
        for chave, info in planejamento.CATEGORIAS.items():
            salvo = db.get_config(f"plano_dist_{chave}", "20") or "20"
            self.var_dist[chave] = self._campo_livre(linha, f"{info['nome']} (%)", salvo, 6)
        ttk.Button(linha, text="Simular", style="Primario.TButton",
                   command=self.simular_tipos).pack(side="left", pady=(18, 0))
        self.tab_dist = Tabela(aba, [
            ("tipo", "Tipo", 160, "w"),
            ("pct", "%", 60, "e"),
            ("aporte", "Por mês", 100, "e"),
            ("rende", "Como rende", 250, "w"),
            ("liquidez", "Quando dá para tirar", 190, "w"),
            ("liquido", "Fica com", 120, "e"),
            ("hoje", "Em dinheiro de hoje", 140, "e"),
        ], altura=5)
        self.tab_dist.definir_texto_vazio("Clique em Simular.")
        self.tab_dist.pack(fill="x", pady=(10, 6))
        self.lbl_dist = tk.Label(aba, bg=CORES["fundo"], fg=CORES["texto"],
                                 font=(FONTE, 12, "bold"), anchor="w", justify="left",
                                 wraplength=1050)
        self.lbl_dist.pack(anchor="w")
        self._explicar_tipo("tesouro_selic")
        return aba

    def _campo_livre(self, pai, rotulo: str, valor: str, largura: int = 10):
        quadro = ttk.Frame(pai)
        quadro.pack(side="left", padx=(0, 12))
        ttk.Label(quadro, text=rotulo, style="Campo.TLabel").pack(anchor="w")
        var = tk.StringVar(value=valor)
        ttk.Entry(quadro, textvariable=var, width=largura).pack(anchor="w", pady=(4, 0))
        return var

    @staticmethod
    def _pct_investir_salvo() -> str:
        salvo = db.get_config("plano_pct_investir", "")
        return salvo or f"{services.percentual_de_poupanca():g}"

    def _explicar_tipo(self, chave: str | None = None) -> None:
        chave = chave or self.tab_tipos.selecionado() or "tesouro_selic"
        info = planejamento.CATEGORIAS[chave]
        self.lbl_tipo.configure(
            text=f"{info['nome']} — por que considerar: {info['por_que']}\n"
                 f"Cuidado: {info['cuidado']}")

    def simular_tipos(self, salvar: bool = True) -> None:
        dados = mercado.guardado()
        renda = planejamento.renda_para_investir()
        try:
            pct = self._numero(self.var_pct_investir, "% para investir")
            anos = self._numero(self.var_anos_tipos, "Prazo")
            distribuicao = {c: self._numero(v, planejamento.CATEGORIAS[c]["nome"])
                            for c, v in self.var_dist.items()}
            if not 0 < pct <= 100:
                raise services.RegraNegocioError("O % para investir vai de 0 a 100.")
            if anos <= 0:
                raise services.RegraNegocioError("O prazo precisa ser maior que zero.")
            if not dados:
                raise services.RegraNegocioError("As taxas do dia ainda não chegaram."
                                                 " Tente de novo em instantes.")
            aporte = round(renda["renda"] * pct / 100, 2)
            if aporte <= 0:
                raise services.RegraNegocioError(
                    "Ainda não há renda registrada para calcular o aporte. Registre os"
                    " recebimentos em Salários e Rendas.")
            resultado = planejamento.simular_distribuicao(
                dados, aporte, int(round(anos * 12)), distribuicao,
                planejamento.parametro("plano_cdb_pct_cdi"),
                planejamento.parametro("plano_lci_pct_cdi"))
        except services.RegraNegocioError as erro:
            if salvar:
                perguntas.avisar(self, "Simulação", str(erro))
            return
        if salvar:
            db.set_config("plano_pct_investir", f"{pct:g}")
            db.set_config("plano_tipos_anos", f"{anos:g}")
            for chave, valor in distribuicao.items():
                db.set_config(f"plano_dist_{chave}", f"{valor:g}")
        self.lbl_renda.configure(
            text=f"Renda de referência: {services.moeda(renda['renda'])} por mês"
                 f"  ·  {pct:g}% para investir = {services.moeda(aporte)} por mês,"
                 f" por {anos:g} ano(s). Distribua entre os tipos (a soma dá 100%).")
        self.tab_dist.limpar()
        for linha in resultado["linhas"]:
            self.tab_dist.inserir(
                (linha["nome"], f"{linha['pct']:g}%", services.moeda(linha["aporte"]),
                 f"{linha['como_rende']} ≈ {linha['taxa']:.2f}% a.a.", linha["liquidez"],
                 services.moeda(linha["liquido"]), services.moeda(linha["liquido_hoje"])),
                tags=() if linha["rapido"] else ("quitado",))
        self.tab_dist.finalizar()
        self.lbl_dist.configure(
            text=f"Você aportaria {services.moeda(resultado['aportado'])} e ficaria com"
                 f" {services.moeda(resultado['liquido'])} (ganho líquido de"
                 f" {services.moeda(resultado['ganho'])}).\n"
                 f"Pode tirar rápido: {services.moeda(resultado['pode_tirar_rapido'])}"
                 f" ({resultado['pct_rapido']:g}%)  ·  Fica para o prazo (carência ou"
                 f" vencimento): {services.moeda(resultado['fica_para_o_prazo'])}")

    def _aba_longo(self) -> ttk.Frame:
        aba = self._quadro()
        linha = ttk.Frame(aba)
        linha.pack(fill="x")
        self.var_meta = self._campo(linha, "Meta (R$)", "plano_meta_valor", 12)
        self.var_meta_anos = self._campo(linha, "Em quantos anos", "plano_meta_anos", 6)
        self.var_meta_taxa = self._campo(linha, "Rendimento esperado (% a.a.)",
                                         "plano_meta_taxa", 6)
        ttk.Button(linha, text="Recalcular", command=self.salvar_longo).pack(
            side="left", pady=(18, 0))
        self.lbl_longo = tk.Label(aba, bg=CORES["fundo"], fg=CORES["texto"],
                                  font=(FONTE, 13, "bold"), anchor="w", justify="left",
                                  wraplength=1000)
        self.lbl_longo.pack(anchor="w", pady=(16, 8))
        self.tab_aportes = Tabela(aba, [
            ("mes", "Mês", 120, "center"),
            ("liquido", "Aplicou (aportes − resgates)", 220, "e"),
        ], altura=12)
        self.tab_aportes.pack(anchor="w")
        return aba

    # ------------------------------------------------------------------ #
    # Mercado: consulta em segundo plano
    # ------------------------------------------------------------------ #
    def ao_exibir(self) -> None:
        self.recarregar()
        self.atualizar_mercado()

    def atualizar_mercado(self, forcar: bool = False) -> None:
        if self._buscando:
            return
        if not forcar and mercado.esta_em_dia():
            return
        self._buscando = True
        self.lbl_status.configure(text="Consultando as taxas do dia…")
        anterior = mercado.guardado()

        def trabalhar():
            # Qualquer erro vira resposta: a consulta nunca pode ficar presa
            # em "consultando", nem derrubar a tela.
            try:
                self._resultado_rede = {"dados": mercado.buscar(anterior)}
            except Exception as erro:  # noqa: BLE001
                logging.info("Consulta ao mercado falhou: %r", erro)
                self._resultado_rede = {"erro": mercado.explicar_erro(erro)}

        threading.Thread(target=trabalhar, daemon=True).start()
        self.after(INTERVALO_CHECAGEM_MS, self._esperar_rede)

    def _esperar_rede(self) -> None:
        if self._resultado_rede is None:
            if self.winfo_exists():
                self.after(INTERVALO_CHECAGEM_MS, self._esperar_rede)
            return
        resultado, self._resultado_rede = self._resultado_rede, None
        self._buscando = False
        self._falha = ""
        if "dados" in resultado:
            mercado.salvar(resultado["dados"])        # o banco, só na linha principal
        else:
            self._falha = f"Não consegui consultar agora: {resultado['erro']}"
        self.recarregar()

    def recarregar(self) -> None:
        dados = mercado.guardado()
        self._mostrar_mercado(dados)
        if dados:
            try:
                self.calcular(salvar=False)
            except services.RegraNegocioError:
                pass
            self.simular_tipos(salvar=False)
        self._mostrar_mes()
        self._mostrar_longo()

    def _mostrar_mercado(self, dados: dict | None) -> None:
        falha = getattr(self, "_falha", "")
        if not dados:
            self.lbl_status.configure(
                text=falha or "Ainda sem consulta: as taxas aparecem aqui em instantes.",
                foreground=CORES["alerta"] if falha else CORES["texto_suave"])
            return
        indices, tesouro = dados["indices"], dados["tesouro"]
        consultado = dados.get("consultado_em", "")
        status = (f"Taxas consultadas em {services.para_br(consultado[:10])}"
                  f" às {consultado[11:16]} · Tesouro: pregão de"
                  f" {services.para_br(tesouro.get('data_base') or '')}")
        # Sucesso parcial: o que veio da consulta anterior é dito, com o motivo.
        avisos = list(dados.get("avisos") or [])
        partes = ([falha + " Mostrando a última consulta."] if falha else []) + avisos
        self.lbl_status.configure(
            text="  ·  ".join(partes + [status]),
            foreground=CORES["alerta"] if partes else CORES["texto_suave"])
        self.cartoes["selic"].atualizar(f"{indices['selic']:.2f}%", CORES["texto"],
                                        f"em {services.para_br(indices['selic_data'])}")
        self.cartoes["cdi"].atualizar(f"{indices['cdi']:.2f}%", CORES["texto"],
                                      f"em {services.para_br(indices['cdi_data'])}")
        self.cartoes["ipca_12m"].atualizar(f"{indices['ipca_12m']:.2f}%", CORES["texto"],
                                           f"até {services.para_br(indices['ipca_12m_data'])}")
        self.tab_titulos.limpar()
        for titulo in tesouro["titulos"]:
            self.tab_titulos.inserir(
                (titulo["tipo"], services.para_br(titulo["vencimento"]),
                 f"{titulo['taxa']:.2f}%",
                 planejamento._descricao_taxa(titulo, indices),
                 f"{planejamento._taxa_bruta(titulo, indices):.2f}%",
                 services.moeda(titulo["pu"])))
        self.tab_titulos.finalizar()

    # ------------------------------------------------------------------ #
    def calcular(self, salvar: bool = True) -> None:
        dados = mercado.guardado()
        if not dados:
            if salvar:
                perguntas.avisar(self, "Comparar", "As taxas do dia ainda não chegaram."
                                 " Tente de novo em instantes.")
            return
        try:
            aporte = self._numero(self.var_aporte, "Aporte por mês")
            anos = self._numero(self.var_anos, "Prazo")
            inicial = self._numero(self.var_inicial, "Valor inicial")
            cdb = self._numero(self.var_cdb, "CDB")
            lci = self._numero(self.var_lci, "LCI/LCA")
            meses = int(round(anos * 12))
            linhas = planejamento.comparativo(dados, aporte, meses, inicial, cdb, lci)
        except services.RegraNegocioError as erro:
            if salvar:
                perguntas.avisar(self, "Comparar", str(erro))
                return
            raise
        if salvar:
            for chave, valor in (("plano_aporte", aporte), ("plano_anos", anos),
                                 ("plano_inicial", inicial), ("plano_cdb_pct_cdi", cdb),
                                 ("plano_lci_pct_cdi", lci)):
                planejamento.definir_parametro(chave, valor)
        self.tab_comparativo.limpar()
        for linha in linhas:
            self.tab_comparativo.inserir(
                (linha["opcao"], linha["como_rende"], services.moeda(linha["aportado"]),
                 services.moeda(linha["imposto"]) if linha["ir"] == "regressivo" else "isento",
                 services.moeda(linha["custodia"]) if linha["custodia"] else "—",
                 services.moeda(linha["liquido"]), services.moeda(linha["liquido_hoje"]),
                 "; ".join(linha["avisos"])))
        self.tab_comparativo.finalizar()

    def salvar_mes(self) -> None:
        try:
            planejamento.definir_parametro("plano_meses_reserva",
                                           self._numero(self.var_reserva, "Reserva"))
            planejamento.definir_parametro("plano_margem_pct",
                                           self._numero(self.var_margem, "Margem"))
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Este mês", str(erro))
            return
        self._mostrar_mes()

    def _mostrar_mes(self) -> None:
        try:
            situacao = planejamento.situacao_do_mes()
        except Exception as erro:  # pragma: no cover - a tela não pode morrer
            self.lbl_livre.configure(text=f"Não consegui calcular: {erro}")
            return
        livre = situacao["livre"]
        self.lbl_livre.configure(
            text=(f"Sobra livre prevista este mês: {services.moeda(livre)}" if livre > 0.005
                  else "Este mês não sobra dinheiro livre para aplicar"),
            fg=CORES["sucesso"] if livre > 0.005 else CORES["alerta"])
        detalhe = (f"Previsão do fim do mês {services.moeda(situacao['previsto'])} − margem de"
                   f" segurança {services.moeda(situacao['margem'])}. Gasto médio dos últimos"
                   f" 3 meses fechados: {services.moeda(situacao['gasto_medio'])}.")
        if situacao["falta_reserva"] > 0.005:
            detalhe += (f" Para a reserva de {situacao['meses_reserva']:g} meses faltam"
                        f" {services.moeda(situacao['falta_reserva'])}.")
        self.lbl_mes_detalhe.configure(text=detalhe)
        for filho in self.quadro_conferencia.winfo_children():
            filho.destroy()
        for item in situacao["conferencia"]:
            tk.Label(self.quadro_conferencia, text=("✓  " if item["ok"] else "✗  ") + item["texto"],
                     bg=CORES["fundo"], fg=CORES["sucesso"] if item["ok"] else CORES["perigo"],
                     font=(FONTE, 11), anchor="w", justify="left",
                     wraplength=1000).pack(anchor="w", pady=2)

    def salvar_longo(self) -> None:
        try:
            for var, chave, nome in ((self.var_meta, "plano_meta_valor", "Meta"),
                                     (self.var_meta_anos, "plano_meta_anos", "Anos"),
                                     (self.var_meta_taxa, "plano_meta_taxa", "Rendimento")):
                planejamento.definir_parametro(chave, self._numero(var, nome))
        except services.RegraNegocioError as erro:
            perguntas.avisar(self, "Longo prazo", str(erro))
            return
        self._mostrar_longo()

    def _mostrar_longo(self) -> None:
        try:
            dados = planejamento.longo_prazo()
        except services.RegraNegocioError as erro:
            self.lbl_longo.configure(text=str(erro))
            return
        anos = dados["meses"] / 12
        texto = (f"Nos últimos 12 meses você aplicou em média {services.moeda(dados['media'])}"
                 f" por mês. Nesse ritmo, a {dados['taxa']:g}% a.a., em {anos:g} ano(s) teria"
                 f" cerca de {services.moeda(dados['no_ritmo_atual'])}.\n"
                 f"Para chegar a {services.moeda(dados['meta'])} no mesmo prazo, partindo do"
                 f" que já está aplicado ({services.moeda(dados['investido'])}), seriam"
                 f" {services.moeda(dados['necessario'])} por mês (antes do IR).")
        self.lbl_longo.configure(text=texto,
                                 fg=CORES["sucesso"] if dados["chega"] else CORES["texto"])
        self.tab_aportes.limpar()
        for item in dados["historico"]:
            self.tab_aportes.inserir(
                (services.mes_curto(item["mes"]), services.moeda(item["liquido"])),
                tags=("negativo",) if item["liquido"] < -0.005 else ())
        self.tab_aportes.finalizar()

    # ------------------------------------------------------------------ #
    def abrir_aplicacoes(self) -> None:
        from app.ui.investimentos import JanelaInvestimentos
        JanelaInvestimentos(self, self._apos_aplicacoes)

    def _apos_aplicacoes(self) -> None:
        self.recarregar()
        self.app.atualizar_dependentes()
