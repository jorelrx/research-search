"""Infrastructure lifecycle: docker compose, readiness wait, and provisioning."""
from __future__ import annotations

import shutil
import subprocess
import time

from infrastructure.config.settings import settings
from infrastructure.persistence.neo4j.driver import available as neo4j_available
from infrastructure.persistence.postgres.connection import available as postgres_available
from infrastructure.persistence.qdrant.client import available as qdrant_available
from infrastructure.persistence.qdrant.collections import create_collections
from . import schema

MAX_WAIT = 180


def _compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], cwd=settings().root, check=True)


def start() -> None:
    print("starting the containers…")
    _compose("up", "-d")
    _wait_ready()
    provision()


def stop() -> None:
    print("stopping the containers (data preserved)…")
    _compose("down")


def wipe() -> None:
    """Removes containers, the network, and the actual data on disk.

    docker-compose.yml mounts `dados/{postgres,qdrant,neo4j}` as host bind
    mounts, not named Docker volumes — `docker compose down -v` only removes
    named/anonymous volumes, so it leaves this data untouched. Without the
    explicit rmtree below, `acervo infra reset` restarts the same containers
    against the same old data and looks like it worked.
    """
    print("WIPING containers and volumes…")
    _compose("down", "-v")
    for name in ("postgres", "qdrant", "neo4j"):
        shutil.rmtree(settings().root / "dados" / name, ignore_errors=True)


def _wait_ready() -> None:
    """Waits for all three to answer, up to MAX_WAIT seconds."""
    deadline = time.time() + MAX_WAIT
    pending = {"postgres": postgres_available, "qdrant": qdrant_available,
               "neo4j": neo4j_available}
    while pending and time.time() < deadline:
        for name, check in list(pending.items()):
            ok, _ = check()
            if ok:
                print(f"  {name}: ready")
                del pending[name]
        if pending:
            time.sleep(3)
    if pending:
        raise TimeoutError(f"not ready within {MAX_WAIT}s: {', '.join(pending)}")


def provision() -> None:
    print("applying the Postgres schema…")
    schema.apply_postgres_schema()

    print("creating the Qdrant collections…")
    created = create_collections()
    print(f"  created: {', '.join(created) if created else 'none (already existed)'}")

    print("applying the Neo4j constraints…")
    schema.apply_neo4j_constraints()

    print("infrastructure ready.")


def status() -> list[tuple[str, bool, str]]:
    return [
        ("postgres", *postgres_available()),
        ("qdrant", *qdrant_available()),
        ("neo4j", *neo4j_available()),
    ]
