"""Progress reporting outside the ingestion pipeline.

Same contract as `test_progress.py`, applied to the use cases and to the
infrastructure lifecycle the other `acervo` commands drive.
"""
from __future__ import annotations

import pytest

from infrastructure.provisioning import lifecycle
from tests.test_progress import SpyProgress


def test_lifecycle_start_reports_through_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    progress = SpyProgress()
    monkeypatch.setattr(lifecycle, "_compose", lambda *args: None)
    monkeypatch.setattr(lifecycle, "_wait_ready", lambda progress=None: None)
    monkeypatch.setattr(lifecycle, "provision", lambda progress=None: None)

    lifecycle.start(progress=progress)

    assert any(call[0] in {"begin_stage", "note"} for call in progress.calls)


def test_lifecycle_waits_service_by_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """Three services come up one at a time — that is the bar's total.

    Unlike the use cases, `_wait_ready` owns its stage *and* knows the total
    upfront, so it passes it to `begin_stage` instead of `set_total`.
    """
    progress = SpyProgress()
    monkeypatch.setattr(lifecycle, "postgres_available", lambda: (True, "16.1"))
    monkeypatch.setattr(lifecycle, "qdrant_available", lambda: (True, "v1.12.4"))
    monkeypatch.setattr(lifecycle, "neo4j_available", lambda: (True, "connected"))

    lifecycle._wait_ready(progress=progress)

    assert ("begin_stage", "waiting for the services", 3) in progress.calls
    assert progress.names().count("advance") == 3
    assert progress.names().count("end_stage") == 1


def test_status_reports_three_services(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lifecycle, "postgres_available", lambda: (True, "16.1"))
    monkeypatch.setattr(lifecycle, "qdrant_available", lambda: (True, "v1.12.4"))
    monkeypatch.setattr(lifecycle, "neo4j_available", lambda: (True, "connected"))

    assert [name for name, _, _ in lifecycle.status()] == ["postgres", "qdrant", "neo4j"]


def test_cli_has_no_enrich_or_consolidate_command() -> None:
    """The LLM enrichment path is gone — the parser must not offer it.

    Everything except `infra` later moved to the HTTP API (see
    `tests/test_cli_surface.py`), so the enrichment/consolidation commands
    this test was written to rule out are doubly absent now."""
    from presentation.cli.main import build_parser

    actions = [a for a in build_parser()._actions if a.dest == "command"]
    commands = set(actions[0].choices)

    assert commands == {"infra"}
