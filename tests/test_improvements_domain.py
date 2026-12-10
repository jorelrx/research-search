"""Improvement proposals: pure rules, evidence and the markdown mirror."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest

from domain.growth.books import Attempt, Candidate
from domain.growth.improvements import (
    ALL_FILES, MAX_EVIDENCE_QUESTIONS, Improvement, cites_a_file, coverage_of, from_coverage_refusal,
    from_stuck_gap, gap_kind, mirror_name, render_markdown, slug, validate_decision,
)
from domain.growth.records import LLM_ROLES
from domain.growth.settings import GrowthSettings

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 28, 12, 0, tzinfo=timezone.utc)
CANDIDATE_77 = Candidate(77, "A Treatise", ("Doe, Jane",), (), ("en",), "", 5)
GAP = {
    "id": 4, "state": "stuck", "label": "O que é a ética?", "origin": "demand", "diagnosis": "missing",
    "book_attempts": 3, "tune_attempts": 1, "evidence": {"relevant": [], "questions": [10]},
    "questions": [{"search_id": i, "question": f"q{i}", "origin": "api", "ts": NOW,
                   "feedback": None, "judgement": "unserved"} for i in range(25)],
    "attempts": [{"id": 1, "book_id": None, "state": "no_candidate", "reason": "no candidate",
                  "outcome": "", "served": 0, "total": 0, "error": "", "created_at": NOW}],
}


def test_a_misranked_or_a_book_that_did_not_help_is_retrieval():
    assert gap_kind("misranked", []) == "retrieval"
    assert gap_kind("missing", [{"state": "completed"}]) == "retrieval"
    assert gap_kind("missing", [{"state": "no_candidate"}, {"state": "failed"}]) == "other"


def test_a_stuck_gap_becomes_an_improvement_with_code_built_evidence():
    imp = from_stuck_gap(GAP)
    assert imp.gap_id == 4 and imp.kind == "other" and imp.title.startswith("Lacuna 4 sem saída: ")
    assert imp.evidence["source"] == "stuck_gap" and json.dumps(imp.evidence)
    assert len(imp.evidence["questions"]) == MAX_EVIDENCE_QUESTIONS == 20
    assert imp.evidence["gap"]["book_attempts"] == 3
    assert imp.evidence["attempts"][0]["state"] == "no_candidate"
    assert imp.evidence["diagnosis"] == GAP["evidence"]


def test_a_stuck_gap_title_cuts_the_label_at_80_characters():
    imp = from_stuck_gap({**GAP, "label": "x" * 200})
    assert imp.title == "Lacuna 4 sem saída: " + "x" * 80


def test_a_cut_title_never_ends_in_a_space():
    # Measured 2026-11-30: "…futebol masculino de 2022, no " was the real title.
    imp = from_stuck_gap({**GAP, "label": "a" * 79 + " no Catar"})
    assert imp.title == "Lacuna 4 sem saída: " + "a" * 79


@pytest.mark.parametrize("label", [None, ""])
def test_a_stuck_gap_without_a_label_is_named_by_its_id(label):
    imp = from_stuck_gap({**GAP, "label": label})
    assert imp.title == "Lacuna 4 sem saída: gap 4"
    assert "None" not in imp.title


def test_a_coverage_refusal_is_a_parsing_improvement_without_a_gap_id():
    a = Attempt(4, 77, "demand", "failed", "fits the gap", (CANDIDATE_77,), ("q",), "j1", id=3,
                error="coverage 61.5% below 90%. Send ...")
    imp = from_coverage_refusal(a)
    assert (imp.kind, imp.gap_id, imp.book_id) == ("parsing", None, 77)
    assert imp.evidence["gap_id"] == 4 and imp.evidence["coverage"] == 61.5
    assert imp.evidence["min_coverage"] == 90.0 and imp.evidence["title"] == "A Treatise"
    assert imp.title == "Livro 77 recusado: cobertura 61.5% abaixo de 90%"


def test_any_other_failure_is_no_coverage_refusal():
    assert coverage_of("book 7 has no indexable fragments") is None
    a = Attempt(4, 77, "demand", "failed", error="book 7 has no indexable fragments")
    assert from_coverage_refusal(a) is None
    assert from_coverage_refusal(Attempt(4, None, "demand", "failed", error="coverage 1% below 90%")) is None


def test_the_mirror_name_is_dated_and_slugged():
    imp = Improvement("other", "Lacuna 4 sem saída: O que é a ética?", {}, id=12,
                      created_at=datetime(2026, 11, 28, 3, 5, tzinfo=timezone.utc))
    assert re.fullmatch(r"2026-11-2[78]-v1\.2\.0-12-lacuna-4-sem-saida-o-que-e-a-etica\.md",
                        mirror_name(imp, "1.2.0"))


def test_two_versions_never_share_a_mirror_name():
    imp = Improvement("other", "T", {}, id=1, created_at=NOW)
    assert mirror_name(imp, "1.1.0") != mirror_name(imp, "1.2.0")


def test_a_title_with_no_ascii_slugs_to_a_default_and_a_long_one_is_cut():
    assert slug("日本語") == "melhoria"
    assert len(slug("a" * 49 + " " + "b" * 30)) <= 50 and not slug("a" * 49 + " " + "b" * 30).endswith("-")


def test_the_markdown_carries_every_section():
    text = render_markdown(Improvement("parsing", "T", {"b": 1}, id=1, created_at=NOW))
    for heading in ("## Diagnóstico", "## Sugestão", "## Nota", "## Evidência"):
        assert heading in text
    assert "(ainda não redigido)" in text and '"b": 1' in text and "- livro: —" in text


def test_a_suggestion_must_name_a_listed_file():
    assert cites_a_file("Mude src/application/retrieval/search_acervo.py para …")
    assert not cites_a_file("Melhore a busca.")


def test_every_listed_file_exists():
    assert all((ROOT / path).is_file() for path in ALL_FILES)


@pytest.mark.parametrize("status,note,errors", [
    (None, None, 1), ("merged", None, 1), ("done", "x" * 2001, 1), ("accepted", "ok", 0), (None, "só a nota", 0)])
def test_a_decision_is_validated(status, note, errors):
    assert len(validate_decision(status, note)) == errors


def test_the_writer_role_and_its_settings():
    assert "writer" in LLM_ROLES
    gs = GrowthSettings()
    assert (gs.writer_provider, gs.writer_model) == ("", "")
    assert GrowthSettings(writer_provider="nope").validate(("codex",)) == [
        "writer_provider 'nope' is not one of codex"]
