"""Progress reporting outside the ingestion pipeline.

Same contract as `test_progress.py`, applied to the use cases and to the
infrastructure lifecycle the other `acervo` commands drive.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from application.knowledge.consolidate import Consolidate
from application.knowledge.enrich import Enrich
from infrastructure.provisioning import lifecycle
from tests.test_progress import SpyProgress


def _assertion_row(model: str = "gliner_glirel", confidence: float = 0.8) -> dict:
    return {"provider": "local", "model": model, "tier": 1.0, "confidence": confidence,
            "book_id": 1342, "source_path": "1.f1",
            "content": {"nome": "Sócrates", "tipo": "pessoa"}}


def test_enrich_advances_once_per_llm_window() -> None:
    progress = SpyProgress()
    # (path, order, words, text) — `_plan_windows` budgets on words * 1.3.
    fragments = [(f"1.f{n}", n, 100, f"text {n}") for n in range(1, 5)]
    enrich = Enrich(
        completion_model=SimpleNamespace(
            complete_structured=lambda system, message, schema: {"mencoes": [], "relacoes": []}),
        resolve_entity=lambda *a, **k: None,
        assertions=SimpleNamespace(
            fragments_with_order=lambda book_id: fragments,
            start_pass=lambda *a: 7, register_batch=lambda *a: None,
            mark_batch=lambda *a: None, finish_pass=lambda *a: None, save=lambda *a: None),
        consolidate=lambda book_ids: None,
        provider="openai", model="gpt-x", tier=1.0, tier_label="high",
        token_budget=130,  # 100 words * 1.3 -> one fragment per window
        progress=progress,
    )

    result = enrich(book_id=1342)

    assert result["windows"] == 4
    assert ("set_total", 4) in progress.calls
    assert progress.names().count("advance") == 4


def test_enrich_never_opens_a_stage_itself() -> None:
    """Stage naming belongs to the caller — same rule as the ingest pipeline."""
    progress = SpyProgress()
    enrich = Enrich(
        completion_model=SimpleNamespace(
            complete_structured=lambda system, message, schema: {"mencoes": [], "relacoes": []}),
        resolve_entity=lambda *a, **k: None,
        assertions=SimpleNamespace(
            fragments_with_order=lambda book_id: [("1.f1", 1, 10, "text")],
            start_pass=lambda *a: 7, register_batch=lambda *a: None,
            mark_batch=lambda *a: None, finish_pass=lambda *a: None, save=lambda *a: None),
        consolidate=lambda book_ids: None,
        provider="openai", model="gpt-x", tier=1.0, tier_label="high",
        token_budget=1000, progress=progress,
    )

    enrich(book_id=1342)

    assert "begin_stage" not in progress.names()
    assert "end_stage" not in progress.names()


def test_consolidate_advances_over_entities_and_relations() -> None:
    progress = SpyProgress()
    consolidate = Consolidate(
        assertions=SimpleNamespace(
            affected_entities=lambda book_ids: ["socrates", "platao"],
            mention_rows=lambda key: [_assertion_row()],
            relation_groups=lambda book_ids: {
                ("socrates", "INFLUENCIA", "platao"): [_assertion_row()]}),
        graph=SimpleNamespace(store_entity=lambda *a, **k: None,
                              store_mention=lambda *a, **k: None,
                              store_relation=lambda *a, **k: None),
        progress=progress,
    )

    consolidate([1342])

    assert ("set_total", 3) in progress.calls          # 2 entities + 1 relation
    assert progress.names().count("advance") == 3


def test_consolidate_reports_nothing_by_default() -> None:
    """`ExtractEntities` and `Enrich` call `Consolidate` from inside a stage
    they do not own — the nested call must not touch that stage's bar."""
    consolidate = Consolidate(
        assertions=SimpleNamespace(
            affected_entities=lambda book_ids: [],
            mention_rows=lambda key: [],
            relation_groups=lambda book_ids: {}),
        graph=SimpleNamespace(store_entity=lambda *a, **k: None,
                              store_mention=lambda *a, **k: None,
                              store_relation=lambda *a, **k: None),
    )
    assert consolidate([1342]) == {"entities": 0}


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
    monkeypatch.setattr(lifecycle, "neo4j_available", lambda: (True, "5.26"))

    lifecycle._wait_ready(progress=progress)

    assert ("begin_stage", "waiting for the services", 3) in progress.calls
    assert progress.names().count("advance") == 3
    assert progress.names().count("end_stage") == 1
