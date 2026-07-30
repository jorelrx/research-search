"""Infrastructure lifecycle: docker compose, readiness wait, and provisioning.

Every step reports through `ProgressReporter` rather than printing: `docker
compose up` can sit for minutes pulling images, and the readiness wait polls
three services for up to MAX_WAIT seconds. The default reporter is silent, so
importing this module from a script still prints nothing.
"""
from __future__ import annotations

import shutil
import subprocess
import time

from infrastructure.config.settings import settings
from infrastructure.persistence.neo4j.driver import available as neo4j_available
from infrastructure.persistence.postgres.connection import available as postgres_available
from infrastructure.persistence.qdrant.client import available as qdrant_available
from infrastructure.persistence.qdrant.collections import create_collections
from shared.contracts.progress import NullProgress, ProgressReporter
from . import schema

MAX_WAIT = 180


def _compose(*args: str) -> None:
    subprocess.run(["docker", "compose", *args], cwd=settings().root, check=True)


def start(progress: ProgressReporter | None = None) -> None:
    progress = progress or NullProgress()
    progress.begin_stage("starting the containers")
    try:
        _compose("up", "-d")
    finally:
        progress.end_stage()
    _wait_ready(progress=progress)
    provision(progress=progress)


def stop(progress: ProgressReporter | None = None) -> None:
    progress = progress or NullProgress()
    progress.begin_stage("stopping the containers (data preserved)")
    try:
        _compose("down")
    finally:
        progress.end_stage()


def wipe(progress: ProgressReporter | None = None) -> None:
    """Removes containers, the network, and the actual data on disk.

    docker-compose.yml mounts `dados/{postgres,qdrant,neo4j}` as host bind
    mounts, not named Docker volumes — `docker compose down -v` only removes
    named/anonymous volumes, so it leaves this data untouched. Without the
    explicit rmtree below, `acervo infra reset` restarts the same containers
    against the same old data and looks like it worked.
    """
    progress = progress or NullProgress()
    progress.begin_stage("WIPING containers and volumes")
    try:
        _compose("down", "-v")
        for name in ("postgres", "qdrant", "neo4j"):
            shutil.rmtree(settings().root / "dados" / name, ignore_errors=True)
    finally:
        progress.end_stage()


def _wait_ready(progress: ProgressReporter | None = None) -> None:
    """Waits for all three to answer, up to MAX_WAIT seconds."""
    progress = progress or NullProgress()
    deadline = time.time() + MAX_WAIT
    pending = {"postgres": postgres_available, "qdrant": qdrant_available,
               "neo4j": neo4j_available}
    progress.begin_stage("waiting for the services", total=len(pending))
    try:
        while pending and time.time() < deadline:
            for name, check in list(pending.items()):
                ok, _ = check()
                if ok:
                    progress.note(f"{name}: ready")
                    progress.advance()
                    del pending[name]
            if pending:
                time.sleep(3)
    finally:
        progress.end_stage()
    if pending:
        raise TimeoutError(f"not ready within {MAX_WAIT}s: {', '.join(pending)}")


def provision(progress: ProgressReporter | None = None) -> None:
    progress = progress or NullProgress()
    progress.begin_stage("applying the Postgres schema")
    try:
        schema.apply_postgres_schema()
    finally:
        progress.end_stage()

    progress.begin_stage("creating the Qdrant collections")
    try:
        created = create_collections()
    finally:
        progress.end_stage()
    progress.note(f"created: {', '.join(created) if created else 'none (already existed)'}")

    progress.begin_stage("applying the Neo4j constraints")
    try:
        schema.apply_neo4j_constraints()
    finally:
        progress.end_stage()

    progress.note("infrastructure ready.")


def status() -> list[tuple[str, bool, str]]:
    return [
        ("postgres", *postgres_available()),
        ("qdrant", *qdrant_available()),
        ("neo4j", *neo4j_available()),
    ]
