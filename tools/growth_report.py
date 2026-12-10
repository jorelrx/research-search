"""One Markdown entry on how the growth loop is doing, read over HTTP.

    python tools/growth_report.py                       # production, last 26 h
    python tools/growth_report.py --hours 48 --version 1.1.1
    python tools/growth_report.py --append docs/medicoes/crescimento-1.1.1.md

Only GETs: `/health`, `/growth/settings`, `/growth/runs` (and each run's
detail), `/growth/gaps`, `/improvements`, `/jobs` and `/books`. Nothing is
enqueued or changed. `--version` refuses (exit 2) an API serving another
acervo version, so the daily entry never describes the wrong acervo.

`collect` reads, `render` writes: the second is pure, so the entry's shape is
fixed by a test without an API.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_API = "http://127.0.0.1:8000"
MIND_KINDS = ("growth_mind", "growth_followup", "ingest", "resolve_concepts", "tune_search")


def _get(api: str, path: str):
    with urllib.request.urlopen(api.rstrip("/") + path, timeout=60) as response:
        return json.load(response)


def _when(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def collect(api: str, since: datetime) -> dict:
    """Everything one entry needs, as plain data."""
    health = _get(api, "/health")
    runs = [r for r in _get(api, "/growth/runs?limit=50")["runs"]
            if (_when(r["created_at"]) or since) >= since]
    details = [_get(api, f"/growth/runs/{r['job_id']}") for r in runs]
    jobs = [j for j in _get(api, "/jobs?limit=200")["jobs"]
            if j["kind"] in MIND_KINDS and (_when(j["created_at"]) or since) >= since]
    return {
        "now": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "since": since.isoformat(timespec="seconds"),
        "version": health["acervo"]["version"],
        "health": {k: health[k] for k in ("worker", "dense")} | {
            name: health[name]["ok"] for name in ("postgres", "qdrant", "neo4j")},
        "settings": _get(api, "/growth/settings"),
        "books": _get(api, "/books")["total"],
        "runs": details,
        "jobs": jobs,
        "gaps": _get(api, "/growth/gaps?limit=500")["gaps"],
        "improvements": _get(api, "/improvements?limit=500")["improvements"],
    }


def _counts(result: dict | None, stage: str, keys: tuple[str, ...]) -> str:
    part = (result or {}).get(stage)
    if not isinstance(part, dict):
        return "—"
    shown = []
    for key in keys:
        value = part.get(key)
        if isinstance(value, list):
            value = len(value)
        if value not in (None, 0, False, []):
            shown.append(f"{key} {value}")
    return ", ".join(shown) or "nada"


def _state(state: str, result: dict | None = None) -> str:
    """A quota stop is not a failure: the job waits to be resumed."""
    if state != "quota_exhausted":
        return state
    resets = (result or {}).get("quota_resets_at")
    return "parado por cota" + (f", renova {resets}" if resets else "")


def _run_lines(run: dict) -> list[str]:
    result = run.get("result") or {}
    budget = run.get("budget") or result.get("budget") or {}
    calls = ", ".join(f"{role} {n}" for role, n in sorted(run.get("llm_calls", {}).items())) or "nenhuma"
    lines = [
        f"### Ciclo {run.get('cycle') or '?'} — job `{run['job_id']}` ({_state(run['state'], result)})",
        "",
        f"- início {run.get('started_at') or '—'}, fim {run.get('finished_at') or '—'}",
        f"- orçamento {budget.get('used', '?')}/{budget.get('limit', '?')}; chamadas: {calls}",
    ]
    if run.get("note"):
        lines.append(f"- nota: {run['note']}")
    if run.get("error"):
        lines.append(f"- {'motivo' if run['state'] == 'quota_exhausted' else 'erro'}: "
                     f"{run['error'][:300]}")
    tune = (result.get("tune") or {}).get("tune") or {}
    lines += [
        "- 1/7 fila herdada: " + _counts(result, "backlog", ("imported", "skipped", "failed", "already_imported")),
        "- 2/7 juiz: " + _counts(result, "judge", ("judged", "served", "partial", "unserved", "failed")),
        "- 3/7 lacunas: " + _counts(result, "gaps", ("assigned", "created", "opened", "reopened")),
        "- 4/7 diagnóstico: " + _counts(result, "diagnose", ("diagnosed", "missing", "misranked", "failed", "reserved")),
        "- 5/7 livros: " + _counts(result, "grow", ("launched", "rechecked", "closed", "no_candidate", "failed",
                                                     "deferred_out", "awaiting_tune", "swept", "resumed")),
        "- 6/7 ajuste: " + (", ".join(f"{k} {tune[k]}" for k in ("measured", "candidates", "net_wins", "accepted",
                                                                  "version") if k in tune) or
                            _counts(result, "tune", ("ran", "reason"))),
        "- 7/7 propostas: " + _counts(result, "close", ("rechecked", "closed", "deferred", "failed")),
    ]
    books = run.get("books") or []
    if books:
        lines.append("- livros: " + "; ".join(
            f"{b['book_id']} ({b['origin']}, lacuna {b.get('gap_id') or '—'}, tentativa "
            f"{b.get('attempt_state') or '—'}, mente {b.get('mind_phase') or '—'})" for b in books))
    events = Counter(e["kind"] for e in run.get("events") or [])
    if events:
        lines.append("- diário: " + ", ".join(f"{k} {n}" for k, n in sorted(events.items())))
    return lines + [""]


def render(snap: dict) -> str:
    """The entry, newest facts first; pure."""
    s = snap["settings"]
    gaps = Counter(g["state"] for g in snap["gaps"])
    open_imps = [i for i in snap["improvements"] if i["status"] == "open"]
    health = snap["health"]
    dense = health["dense"]
    if isinstance(dense, dict):
        dense = ", ".join(f"{k} {v}" for k, v in dense.items())
    lines = [
        f"## {snap['now'][:10]} — acervo {snap['version']}",
        "",
        f"Janela: desde {snap['since']} (gerado {snap['now']}).",
        "",
        f"- saúde: worker {health['worker']}, postgres {health['postgres']}, qdrant {health['qdrant']}, "
        f"neo4j {health['neo4j']}, denso {dense}",
        f"- crescimento {'ligado' if s['enabled'] else 'DESLIGADO'} às {s['daily_at']}; "
        f"daily_limit {s['daily_limit']}, max_llm_calls {s['max_llm_calls']}",
        f"- livros no acervo: {snap['books']}",
        "- lacunas: " + (", ".join(f"{k} {n}" for k, n in sorted(gaps.items())) or "nenhuma"),
        f"- propostas abertas: {len(open_imps)} de {len(snap['improvements'])}",
        "",
    ]
    if snap["runs"]:
        for run in snap["runs"]:
            lines += _run_lines(run)
    else:
        lines += ["Nenhum ciclo na janela.", ""]
    if snap["jobs"]:
        lines.append("Jobs do crescimento na janela:")
        lines.append("")
        for j in snap["jobs"]:
            label = j["kind"] + (f" livro {j['book_id']}" if j.get("book_id") else "")
            extra = f" — {j['error'][:200]}" if j.get("error") else ""
            lines.append(f"- `{j['id']}` {label}: {_state(j['state'], j.get('result'))}{extra}")
        lines.append("")
    if open_imps:
        lines.append("Propostas abertas:")
        lines.append("")
        lines += [f"- {i['id']} ({i['kind']}{', redigida' if i['drafted'] else ''}): {i['title']}"
                  for i in open_imps]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default=DEFAULT_API)
    parser.add_argument("--hours", type=float, default=26.0, help="window of runs and jobs")
    parser.add_argument("--version", help="refuse an API serving another acervo version")
    parser.add_argument("--append", type=Path, help="append the entry to this Markdown file")
    args = parser.parse_args(argv)
    since = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    snap = collect(args.api, since)
    if args.version and snap["version"] != args.version:
        print(f"the API at {args.api} serves {snap['version']}, not {args.version}", file=sys.stderr)
        return 2
    entry = render(snap)
    if args.append:
        with args.append.open("a", encoding="utf-8", newline="\n") as out:
            out.write("\n" + entry)
    print(entry)
    return 0


if __name__ == "__main__":
    sys.exit(main())
