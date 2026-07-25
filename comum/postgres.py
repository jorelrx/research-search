"""Conexão com o PostgreSQL. Só conecta — nenhuma regra de negócio aqui."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg

from . import config


@contextmanager
def conectar() -> Iterator[psycopg.Connection]:
    """Abre uma conexão transacional. Commit no sucesso, rollback no erro."""
    conexao = psycopg.connect(config.POSTGRES_DSN)
    try:
        yield conexao
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()


def disponivel() -> tuple[bool, str]:
    """(ok, descrição) — usado por `infra status`."""
    try:
        with psycopg.connect(config.POSTGRES_DSN, connect_timeout=3) as conexao:
            versao = conexao.execute("SELECT version()").fetchone()[0]
        return True, versao.split(",")[0]
    except Exception as erro:                                      # noqa: BLE001
        return False, str(erro).strip().splitlines()[0]
