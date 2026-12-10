"""The contract the forge is written against, and the tracked `openapi.json`
that documents it, regenerated from the app and checked here."""
from __future__ import annotations

import json
from pathlib import Path

from presentation.api.main import app

ROOT = Path(__file__).resolve().parents[1]


def _schemas() -> dict:
    return app.openapi()["components"]["schemas"]


def _params(path: str) -> set[str]:
    return {p["name"] for p in app.openapi()["paths"][path]["get"].get("parameters", [])}


def test_contract_fields_exist() -> None:
    schemas = _schemas()
    assert "claims" in schemas["PassageOut"]["properties"]
    assert {"claims", "indexable"} <= set(schemas["FragmentOut"]["properties"])
    assert {"id", "speaker", "speaker_name", "stance", "quote", "text_pt",
            "concepts"} <= set(schemas["ClaimOut"]["properties"])
    assert {"id", "label_en", "label_pt"} <= set(schemas["ClaimConceptOut"]["properties"])
    assert {"match", "score", "id", "label_en", "label_pt", "aliases", "books",
            "claims"} <= set(schemas["ConceptMatchOut"]["properties"])
    assert "warnings" in schemas["ConceptSearchOut"]["properties"]
    assert "warnings" in schemas["DivisionSearchOut"]["properties"]
    assert "claims" in _params("/search")
    assert "claims" in _params("/books/{book_id}/fragments/{path}")
    assert "division" in _params("/fragments")


def test_tracked_openapi_matches_the_app() -> None:
    tracked = json.loads((ROOT / "openapi.json").read_text(encoding="utf-8"))
    assert tracked == app.openapi(), (
        "openapi.json is stale: regenerate it (CLAUDE.md, Comandos)")


def test_growth_phase_two_contract() -> None:
    schemas, paths = _schemas(), app.openapi()["paths"]
    assert "/growth/requests" in paths and "/growth/gaps/{gap_id}/reopen" in paths
    assert {"origin", "diagnosis", "book_attempts"} <= set(schemas["GapOut"]["properties"])
    assert {"daily_limit", "max_book_attempts", "invent_every", "invent_count",
            "diagnose_questions", "librarian_provider", "inventor_provider"} <= set(
        schemas["GrowthSettingsOut"]["properties"])


def test_growth_phase_three_contract() -> None:
    schemas, paths = _schemas(), app.openapi()["paths"]
    assert {"/search/config", "/search/config/{version}/activate",
            "/search/config/tune"} <= set(paths)
    assert {"get", "post"} <= set(paths["/search/config"])
    assert {"tune_min_net_wins", "tune_judge_calls"} <= set(
        schemas["GrowthSettingsOut"]["properties"])
    assert "tune_attempts" in schemas["GapOut"]["properties"]
    assert {"version", "origin", "active", "params", "measures"} <= set(
        schemas["SearchConfigOut"]["properties"])


def test_growth_phase_four_runs_contract() -> None:
    paths, schemas = app.openapi()["paths"], _schemas()
    assert {"/growth/runs", "/growth/runs/{job_id}"} <= set(paths)
    assert {"events", "llm_calls", "books", "result"} <= set(
        schemas["GrowthRunDetailOut"]["properties"])
    assert "mind_phase" in schemas["GrowthRunBookOut"]["properties"]
    assert "events" in schemas["GapDetailOut"]["properties"]


def test_growth_phase_four_improvements_contract() -> None:
    paths, schemas = app.openapi()["paths"], _schemas()
    assert {"/improvements", "/improvements/{improvement_id}"} <= set(paths)
    assert "patch" in paths["/improvements/{improvement_id}"]
    assert {"kind", "evidence", "diagnosis", "suggestion", "status", "note", "drafted", "file"} <= set(
        schemas["ImprovementOut"]["properties"])
    assert {"writer_provider", "writer_model"} <= set(schemas["GrowthSettingsOut"]["properties"])


def test_inherit_contract() -> None:
    spec = app.openapi()
    route = spec["paths"]["/admin/inherit"]
    assert "post" in route
    ref = route["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
    assert "from" in spec["components"]["schemas"][ref.rsplit("/", 1)[1]]["properties"]
