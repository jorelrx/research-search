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
