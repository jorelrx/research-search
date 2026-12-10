"""tools/growth_report.py: the daily entry's shape, without an API."""
from __future__ import annotations

from datetime import datetime, timezone

import growth_report as report

RUN = {
    "job_id": "abc123", "state": "completed", "cycle": 1, "started_at": "s", "finished_at": "f",
    "note": None, "error": "", "budget": {"limit": 80, "used": 17},
    "llm_calls": {"judge": 13, "librarian": 4},
    "result": {
        "backlog": {"imported": 147, "skipped": 0, "failed": 0},
        "judge": {"judged": 6, "served": 3, "partial": 3, "unserved": 0, "failed": 0},
        "gaps": {"assigned": 5, "created": 4, "opened": [97, 98, 99, 100], "reopened": []},
        "grow": {"launched": 1, "closed": [98], "no_candidate": 0, "failed": 2},
        "tune": {"ran": True, "tune": {"measured": True, "candidates": 28, "net_wins": 0, "accepted": False}},
        "close": {"rechecked": 0, "closed": [], "deferred": []},
    },
    "books": [{"book_id": 18269, "origin": "demand", "gap_id": 98, "attempt_state": "completed",
               "mind_phase": "pending"}],
    "events": [{"kind": "gap_opened"}, {"kind": "gap_opened"}, {"kind": "gap_closed"}],
}


def _snap(**over):
    snap = {
        "now": "2026-11-30T12:00:00+00:00", "since": "2026-11-29T10:00:00+00:00", "version": "1.1.1",
        "health": {"worker": "running", "dense": {"fragments": "ok"}, "postgres": True, "qdrant": True,
                   "neo4j": True},
        "settings": {"enabled": True, "daily_at": "03:00", "daily_limit": 1, "max_llm_calls": 80},
        "books": 30, "runs": [RUN],
        "jobs": [{"id": "j1", "kind": "growth_mind", "state": "failed", "book_id": None,
                  "error": "quota"}],
        "gaps": [{"state": "open"}, {"state": "closed"}, {"state": "open"}],
        "improvements": [{"id": 3, "kind": "other", "drafted": True, "status": "open", "title": "Lacuna 9"},
                         {"id": 2, "kind": "parsing", "drafted": False, "status": "done", "title": "x"}],
    }
    return snap | over


def test_an_entry_names_the_version_the_cycle_and_what_each_stage_did():
    text = report.render(_snap())
    assert text.startswith("## 2026-11-30 — acervo 1.1.1")
    assert "crescimento ligado às 03:00" in text
    assert "lacunas: closed 1, open 2" in text
    assert "### Ciclo 1 — job `abc123` (completed)" in text
    assert "orçamento 17/80; chamadas: judge 13, librarian 4" in text
    assert "1/7 fila herdada: imported 147" in text
    assert "3/7 lacunas: assigned 5, created 4, opened 4" in text
    assert "5/7 livros: launched 1, closed 1, failed 2" in text
    assert "6/7 ajuste: measured True, candidates 28, net_wins 0, accepted False" in text
    assert "18269 (demand, lacuna 98, tentativa completed, mente pending)" in text
    assert "diário: gap_closed 1, gap_opened 2" in text
    assert "`j1` growth_mind: failed — quota" in text
    assert "- 3 (other, redigida): Lacuna 9" in text and ": x" not in text


def test_an_entry_without_a_cycle_says_so_and_a_stage_that_did_not_run_is_a_dash():
    assert "Nenhum ciclo na janela." in report.render(_snap(runs=[], jobs=[]))
    lines = report._run_lines(RUN | {"result": {"note": "budget exhausted"}})
    assert "- 7/7 propostas: —" in lines


def test_another_version_is_refused(monkeypatch, capsys):
    monkeypatch.setattr(report, "collect", lambda api, since: _snap(version="1.1.0"))
    assert report.main(["--version", "1.1.1"]) == 2
    assert "serves 1.1.0, not 1.1.1" in capsys.readouterr().err


def test_append_adds_the_entry_to_the_file(monkeypatch, tmp_path):
    monkeypatch.setattr(report, "collect", lambda api, since: _snap())
    out = tmp_path / "log.md"
    out.write_text("# Log\n", encoding="utf-8")
    assert report.main(["--append", str(out)]) == 0
    assert out.read_text(encoding="utf-8").startswith("# Log\n\n## 2026-11-30")
    assert isinstance(datetime.now(timezone.utc), datetime)


def test_a_quota_stop_is_reported_as_such_not_as_a_failure():
    run = RUN | {"state": "quota_exhausted", "error": "usage limit",
                 "result": RUN["result"] | {"quota_resets_at": "2026-12-11T03:00:00+00:00"}}
    jobs = [{"id": "j1", "kind": "growth_followup", "state": "quota_exhausted", "book_id": 11,
             "error": "usage limit", "result": {"quota_resets_at": "2026-12-11T03:00:00+00:00"}}]
    text = report.render(_snap(runs=[run], jobs=jobs))
    assert "(parado por cota, renova 2026-12-11T03:00:00+00:00)" in text
    assert "- motivo: usage limit" in text and "- erro:" not in text
    assert "`j1` growth_followup livro 11: parado por cota, renova 2026-12-11" in text
    assert "quota_exhausted" not in text
