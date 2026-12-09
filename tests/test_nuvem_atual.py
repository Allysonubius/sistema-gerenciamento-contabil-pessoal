"""A cópia na nuvem é sobrescrita a cada alteração, depois de uma pausa."""
from __future__ import annotations

import importlib
import sqlite3

import pytest


@pytest.fixture()
def nuvem(sistema, tmp_path):
    db = importlib.import_module("app.db")
    modulo = importlib.import_module("app.nuvem")
    pasta = tmp_path / "Meu Drive" / "sistema"
    db.definir_pasta_backup_nuvem(pasta)
    return modulo, db, pasta


class Relogio:
    def __init__(self):
        self.agora = 1000.0

    def __call__(self):
        return self.agora


def gastar(sistema, contas, descricao="Padaria", valor=9.0):
    sistema.salvar_lancamento(None, sistema.hoje_iso(), descricao,
                              [sistema.Partida(contas["despesa"], "D", valor),
                               sistema.Partida(contas["banco"], "C", valor)])


def historicos_na_copia(caminho):
    con = sqlite3.connect(f"file:{caminho}?mode=ro", uri=True)
    try:
        return [r[0] for r in con.execute("SELECT historico FROM lancamento")]
    finally:
        con.close()


def test_envia_depois_da_pausa_e_sobrescreve(sistema, contas, nuvem):
    modulo, _db, pasta = nuvem
    relogio = Relogio()
    vigia = modulo.Vigia(pausa_s=15, relogio=relogio)

    gastar(sistema, contas, "Padaria")
    assert vigia.passo() is None, "acabou de mudar: espera a pausa"
    relogio.agora += 16
    destino = vigia.passo()
    assert destino == pasta / "contabil_atual.db"
    assert "Padaria" in historicos_na_copia(destino)

    gastar(sistema, contas, "Farmácia")
    vigia.passo()
    relogio.agora += 16
    assert vigia.passo() == destino, "o mesmo arquivo, sobrescrito"
    assert "Farmácia" in historicos_na_copia(destino)
    assert [p.name for p in pasta.iterdir()] == ["contabil_atual.db"], \
        "sem arquivo provisório sobrando"


def test_sem_mudanca_nao_envia_de_novo(sistema, contas, nuvem):
    modulo, _db, _pasta = nuvem
    relogio = Relogio()
    vigia = modulo.Vigia(pausa_s=15, relogio=relogio)
    gastar(sistema, contas)
    vigia.passo()                              # a vigia vê a mudança (a cada 5 s)
    relogio.agora += 16
    assert vigia.passo() is not None

    relogio.agora += 60
    assert vigia.passo() is None, "o próprio envio não conta como mudança"


def test_mudancas_seguidas_viram_um_envio(sistema, contas, nuvem):
    modulo, _db, _pasta = nuvem
    relogio = Relogio()
    vigia = modulo.Vigia(pausa_s=15, relogio=relogio)
    enviados = 0
    for n in range(5):
        gastar(sistema, contas, f"Compra {n}")
        relogio.agora += 5                     # menos que a pausa entre uma e outra
        enviados += vigia.passo() is not None
    relogio.agora += 16
    enviados += vigia.passo() is not None
    assert enviados == 1


def test_ao_fechar_manda_o_pendente_sem_esperar(sistema, contas, nuvem):
    modulo, _db, pasta = nuvem
    vigia = modulo.Vigia(pausa_s=15, relogio=Relogio())
    gastar(sistema, contas, "Última do dia")
    assert vigia.descarregar() == pasta / "contabil_atual.db"
    assert "Última do dia" in historicos_na_copia(pasta / "contabil_atual.db")
    assert vigia.descarregar() is None, "nada pendente depois"


def test_sem_pasta_escolhida_nao_faz_nada(sistema, contas, nuvem):
    modulo, db, _pasta = nuvem
    db.definir_pasta_backup_nuvem(None)
    relogio = Relogio()
    vigia = modulo.Vigia(pausa_s=15, relogio=relogio)
    gastar(sistema, contas)
    vigia.passo()
    relogio.agora += 16
    assert vigia.passo() is None
    assert vigia.descarregar() is None


def test_pasta_inacessivel_nao_quebra(sistema, contas, nuvem, monkeypatch):
    modulo, db, _pasta = nuvem

    def negar(*_a, **_k):
        raise PermissionError("sem acesso")

    monkeypatch.setattr(modulo.shutil, "copy2", negar)
    assert modulo.enviar_estado_atual() is None


def test_atual_nao_conta_nas_15_copias_diarias(sistema, contas, nuvem):
    modulo, db, pasta = nuvem
    modulo.enviar_estado_atual()
    origem = db.fazer_backup()
    for n in range(17):
        copia = pasta / f"contabil_2026010{n % 10}_{n:02d}.db"
        copia.write_bytes(origem.read_bytes())
    db.copiar_para_nuvem(origem)
    assert (pasta / "contabil_atual.db").exists(), "a cópia de agora nunca sai na rotação"
    diarias = [p for p in pasta.glob("contabil_*.db") if p.name != "contabil_atual.db"]
    assert len(diarias) == 15
