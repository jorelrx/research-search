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


def _services(monkeypatch, postgres=True, qdrant=True, neo4j=True) -> None:
    monkeypatch.setattr(lifecycle, "postgres_server_available",
                        lambda: (postgres, "up" if postgres else "refused"))
    monkeypatch.setattr(lifecycle, "qdrant_available",
                        lambda: (qdrant, "up" if qdrant else "refused"))
    monkeypatch.setattr(lifecycle, "neo4j_available",
                        lambda: (neo4j, "connected" if neo4j else "refused"))
    monkeypatch.setattr(lifecycle, "MAX_WAIT", 0.05)
    monkeypatch.setattr(lifecycle.time, "sleep", lambda seconds: None)


def test_neo4j_not_ready_is_a_warning_not_a_failure(monkeypatch) -> None:
    """The graph is derived: a Neo4j that never answers must not stop the two
    stores that hold the truth from being provisioned."""
    progress = SpyProgress()
    _services(monkeypatch, neo4j=False)

    lifecycle._wait_ready(progress=progress)

    notes = [c[1] for c in progress.calls if c[0] == "note"]
    assert any("neo4j" in n and "not ready" in n for n in notes)


@pytest.mark.parametrize("down", ["postgres", "qdrant"])
def test_postgres_and_qdrant_stay_hard_requirements(monkeypatch, down) -> None:
    _services(monkeypatch, **{down: False})
    with pytest.raises(TimeoutError, match=down):
        lifecycle._wait_ready(progress=SpyProgress())


class _FakeSearchConfig:
    def ensure_initial(self, params):
        from types import SimpleNamespace
        return SimpleNamespace(version=1, origin="env")


@pytest.fixture(autouse=True)
def _no_search_config_database(monkeypatch):
    monkeypatch.setattr(lifecycle, "SearchConfigRepository", _FakeSearchConfig)


class _NoMinds:
    def seed_minds(self):
        return 0


@pytest.fixture(autouse=True)
def _no_mind_database(monkeypatch):
    monkeypatch.setattr(lifecycle, "GrowthBookRepository", _NoMinds, raising=False)


class _NoBackfill:
    def backfill_label_pt_keys(self):
        return 0


def test_provision_seeds_a_mind_row_for_every_book_after_the_schema(monkeypatch) -> None:
    applied: list[str] = []

    class Minds:
        def seed_minds(self):
            applied.append("minds")
            return 44

    monkeypatch.setattr(lifecycle.schema, "ensure_database", lambda: False)
    monkeypatch.setattr(lifecycle.schema, "apply_postgres_schema",
                        lambda: applied.append("postgres"))
    monkeypatch.setattr(lifecycle, "AnnotationRepository", _NoBackfill)
    monkeypatch.setattr(lifecycle, "GrowthBookRepository", Minds, raising=False)
    monkeypatch.setattr(lifecycle, "create_collections",
                        lambda: applied.append("qdrant") or [])
    monkeypatch.setattr(lifecycle, "neo4j_available", lambda: (False, "refused"))
    progress = SpyProgress()

    lifecycle.provision(progress=progress)

    assert applied == ["postgres", "minds", "qdrant"]
    notes = [c[1] for c in progress.calls if c[0] == "note"]
    assert "book mind: seeded 44 books" in notes


def test_provision_backfills_label_pt_keys_after_the_schema(monkeypatch) -> None:
    applied: list[str] = []

    class Repo:
        def backfill_label_pt_keys(self):
            applied.append("backfill")
            return 3

    monkeypatch.setattr(lifecycle.schema, "ensure_database", lambda: False)
    monkeypatch.setattr(lifecycle.schema, "apply_postgres_schema",
                        lambda: applied.append("postgres"))
    monkeypatch.setattr(lifecycle, "AnnotationRepository", Repo)
    monkeypatch.setattr(lifecycle, "create_collections",
                        lambda: applied.append("qdrant") or [])
    monkeypatch.setattr(lifecycle, "neo4j_available", lambda: (False, "refused"))
    progress = SpyProgress()

    lifecycle.provision(progress=progress)

    assert applied == ["postgres", "backfill", "qdrant"]
    notes = [c[1] for c in progress.calls if c[0] == "note"]
    assert any("label_pt_key" in n and "3" in n for n in notes)
    assert "search config: version 1 active (env)" in notes


def test_provision_skips_the_constraints_when_neo4j_is_down(monkeypatch) -> None:
    applied: list[str] = []
    monkeypatch.setattr(lifecycle, "AnnotationRepository", _NoBackfill, raising=False)
    monkeypatch.setattr(lifecycle.schema, "ensure_database", lambda: False)
    monkeypatch.setattr(lifecycle.schema, "apply_postgres_schema",
                        lambda: applied.append("postgres"))
    monkeypatch.setattr(lifecycle, "create_collections",
                        lambda: applied.append("qdrant") or [])
    monkeypatch.setattr(lifecycle.schema, "apply_neo4j_constraints",
                        lambda: applied.append("neo4j"))
    monkeypatch.setattr(lifecycle, "neo4j_available", lambda: (False, "refused"))
    progress = SpyProgress()

    lifecycle.provision(progress=progress)

    assert applied == ["postgres", "qdrant"]
    notes = [c[1] for c in progress.calls if c[0] == "note"]
    assert any("neo4j" in n and "skipped" in n for n in notes)


def test_provision_applies_the_constraints_when_neo4j_is_up(monkeypatch) -> None:
    applied: list[str] = []
    monkeypatch.setattr(lifecycle, "AnnotationRepository", _NoBackfill, raising=False)
    monkeypatch.setattr(lifecycle.schema, "ensure_database", lambda: False)
    monkeypatch.setattr(lifecycle.schema, "apply_postgres_schema", lambda: None)
    monkeypatch.setattr(lifecycle, "create_collections", lambda: [])
    monkeypatch.setattr(lifecycle.schema, "apply_neo4j_constraints",
                        lambda: applied.append("neo4j"))
    monkeypatch.setattr(lifecycle, "neo4j_available", lambda: (True, "connected"))

    lifecycle.provision(progress=SpyProgress())

    assert applied == ["neo4j"]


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
