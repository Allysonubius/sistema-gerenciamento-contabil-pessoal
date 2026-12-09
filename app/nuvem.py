"""A cópia na nuvem acompanha cada alteração, não só a do dia.

Na pasta escolhida (Google Drive, OneDrive…) existe um arquivo fixo,
``contabil_atual.db``, sobrescrito sempre que algo muda nos dados. As cópias
diárias continuam ao lado dele, como histórico para voltar atrás.

- Depois de uma pausa: a foto sai ``PAUSA_S`` segundos depois da última
  alteração. Dez registros seguidos viram um envio, não dez.
- Sem arquivo pela metade: a foto é tirada com a API de backup do SQLite
  numa pasta local, copiada para a nuvem com outro nome e só então troca de
  lugar com a anterior (``os.replace``). O programa da nuvem nunca vê um
  arquivo incompleto com o nome definitivo.
- Quem envia para a internet é o próprio aplicativo da nuvem; aqui só se
  grava na pasta.
"""
from __future__ import annotations

import logging
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

from app import db

NOME_ATUAL = "contabil_atual.db"
PAUSA_S = 15.0


def enviar_estado_atual() -> Path | None:
    """Sobrescreve o ``contabil_atual.db`` na pasta da nuvem. None se não deu."""
    pasta = db.pasta_backup_nuvem()
    if pasta is None:
        return None
    db.ensure_dirs()
    foto = db.BACKUP_DIR / "_nuvem_atual.db"
    try:
        db.fazer_backup(foto)
        pasta.mkdir(parents=True, exist_ok=True)
        provisorio = pasta / (NOME_ATUAL + ".gravando")
        shutil.copy2(foto, provisorio)
        destino = pasta / NOME_ATUAL
        os.replace(provisorio, destino)
        db.set_config("ultimo_envio_nuvem_atual", datetime.now().isoformat(timespec="seconds"))
        return destino
    except OSError as erro:
        logging.warning("Não foi possível atualizar a cópia na nuvem: %s", erro)
        return None
    finally:
        try:
            foto.unlink(missing_ok=True)
        except OSError:
            pass


class Vigia:
    """Decide quando mandar a foto: houve mudança e ela já assentou.

    Olha o contador de alterações da conexão (uma leitura sem custo). A marca
    é tirada depois do envio — o próprio envio grava a hora dele no banco, e
    sem isso a vigia se acharia de novo diante de uma mudança, para sempre.
    """

    def __init__(self, pausa_s: float = PAUSA_S, relogio=time.monotonic):
        self.pausa_s = pausa_s
        self.relogio = relogio
        self._enviada: int | None = None      # marca do que já está na nuvem
        self._vista: int | None = None        # última marca observada
        self._mudou_em = relogio()

    @staticmethod
    def _marca() -> int:
        return db.get_connection().total_changes

    def pendente(self) -> bool:
        return db.pasta_backup_nuvem() is not None and self._marca() != self._enviada

    def passo(self) -> Path | None:
        """Chamado de tempos em tempos. Envia quando a mudança assentou."""
        if db.pasta_backup_nuvem() is None:
            return None
        marca = self._marca()
        if marca != self._vista:
            self._vista = marca
            self._mudou_em = self.relogio()
        if marca == self._enviada or self.relogio() - self._mudou_em < self.pausa_s:
            return None
        return self._enviar()

    def descarregar(self) -> Path | None:
        """Ao fechar: manda o que estiver pendente, sem esperar a pausa."""
        if not self.pendente():
            return None
        return self._enviar()

    def _enviar(self) -> Path | None:
        destino = enviar_estado_atual()
        if destino is not None:
            self._enviada = self._vista = self._marca()
        return destino
