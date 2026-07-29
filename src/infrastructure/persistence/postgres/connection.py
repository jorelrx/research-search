"""PostgreSQL connection. Connects, nothing else."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg

from infrastructure.config.settings import settings


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    """Opens a transactional connection. Commit on success, rollback on error."""
    connection = psycopg.connect(settings().postgres_dsn)
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def available() -> tuple[bool, str]:
    """(ok, description) — used by `acervo infra status`."""
    try:
        with psycopg.connect(settings().postgres_dsn, connect_timeout=3) as connection:
            version = connection.execute("SELECT version()").fetchone()[0]
        return True, version.split(",")[0]
    except Exception as error:                                     # noqa: BLE001
        return False, str(error).strip().splitlines()[0]
