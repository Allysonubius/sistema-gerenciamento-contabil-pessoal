"""Comprovantes guardados junto dos registros."""
from __future__ import annotations

from datetime import datetime
from app import config
from app import db
from app.services import (CENTAVO, RegraNegocioError)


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




