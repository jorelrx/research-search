"""How well does the LLM annotation read the passages? Measured against a gold set.

The gold set lives in `tests/gold/annotations/<book_id>.json`, one file per
book: fragments annotated in a Claude draft pending human review with the
claims they make, each claim an `anchor` copied from `fragment.text`, a
`stance` and a `speaker`. A gold claim
is paired with a predicted one (a row of `claim`) when their quotes `match`;
the report then says

- `anchor_rate`: of every quote the annotator proposed for the gold books,
  the share that passed the literal-anchor gate (`annotation_run`);
- `coverage`: of the gold claims, the share that found a predicted pair;
- `stance_precision` / `speaker_precision`: over the pairs, the share whose
  stance / speaker agrees with the gold;
- every disagreement and every missed claim, for reading.

Only fragments that were actually annotated (an `ok` row in
`fragment_annotation`) count: a book nobody has annotated yet is named, not
scored as zero. When the prompt version changes the claims of the latest
version are the ones measured (`--prompt-version` picks another one).

    python tools/evaluate_annotations.py
    python tools/evaluate_annotations.py --book 56852
    python tools/evaluate_annotations.py --json

    python tools/evaluate_annotations.py --annotate-gold   # enqueue, then wait

`--annotate-gold` measures nothing: it asks the running `acervo-api` (`--api`,
which must be the process running the job worker; it refuses otherwise) to
annotate exactly the gold fragments, one `POST /books/{id}/annotate` per
gold book with that book's gold paths, and prints the job ids. The API's job
worker is the one that calls the model; this script never does. Measure once
the jobs are done. It is how a new prompt version is checked without
annotating the gold books whole.

Otherwise read-only: it never writes to the database and never calls a model. Before it
scores anything it checks that every gold anchor is still a literal, unique
substring of an annotated fragment — a gold set that drifted from the text
would otherwise measure nothing.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.annotation.anchor import normalise                       # noqa: E402
from domain.annotation.drafts import ANNOTATED_ROLES, SPEAKERS, STANCES  # noqa: E402

GOLD = ROOT / "tests" / "gold" / "annotations"
SOURCES = ("claude-draft", "human")
MIN_ANCHOR_WORDS, MAX_ANCHOR_WORDS = 3, 25


class GoldError(ValueError):
    """The annotation gold set on disk is malformed."""


# --------------------------------------------------------------------------
# the gold set
# --------------------------------------------------------------------------

def load_gold(directory: Path = GOLD) -> list[dict]:
    """Every book file, validated, ordered by book id."""
    if not directory.is_dir():
        raise GoldError(f"gold directory does not exist: {directory}")
    books = []
    for path in sorted(directory.glob("*.json"), key=lambda p: p.stem):
        if not path.stem.isdigit():
            raise GoldError(f"{path.name}: a gold file is named after its book id")
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("book_id") != int(path.stem):
            raise GoldError(f"{path.name}: declares book {entry.get('book_id')!r}")
        if entry.get("source") not in SOURCES:
            raise GoldError(f"{path.name}: source must be one of {SOURCES}")
        seen = set()
        for fragment in entry.get("fragments", []):
            if fragment["path"] in seen:
                raise GoldError(f"{path.name}: {fragment['path']} appears twice")
            seen.add(fragment["path"])
            for claim in fragment["claims"]:
                if claim["stance"] not in STANCES:
                    raise GoldError(f"{path.name}: unknown stance {claim['stance']!r}")
                if claim["speaker"] not in SPEAKERS:
                    raise GoldError(f"{path.name}: unknown speaker {claim['speaker']!r}")
        books.append(entry)
    return sorted(books, key=lambda e: e["book_id"])


def check_anchors(gold: list[dict], texts: dict[tuple[int, str], str]) -> list[str]:
    """Problems with the gold anchors against the fragment texts; [] is clean.

    Each anchor must be a normalised substring of its fragment, occur there
    once (a repeated anchor cannot say which claim it means) and be
    MIN..MAX words long. `texts` holds only fragments the annotator selects.
    """
    problems = []
    for entry in gold:
        book = entry["book_id"]
        for fragment in entry["fragments"]:
            where = f"{book} {fragment['path']}"
            text = texts.get((book, fragment["path"]))
            if text is None:
                problems.append(f"{where}: no such fragment among the annotated ones")
                continue
            haystack = normalise(text)
            for claim in fragment["claims"]:
                anchor = claim["anchor"]
                needle = normalise(anchor)
                words = len(needle.split())
                if not MIN_ANCHOR_WORDS <= words <= MAX_ANCHOR_WORDS:
                    problems.append(f"{where}: {anchor!r} has {words} words")
                count = haystack.count(needle) if needle else 0
                if count == 0:
                    problems.append(f"{where}: {anchor!r} is not in the fragment")
                elif count > 1:
                    problems.append(f"{where}: {anchor!r} occurs more than once")
    return problems


# --------------------------------------------------------------------------
# pairing
# --------------------------------------------------------------------------

def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", normalise(text)))


def _contains(text: str, part: str) -> bool:
    """`part` occurs in `text` on word boundaries: "is immortal" is not in
    "this immortal"."""
    return re.search(r"(?<!\w)" + re.escape(part) + r"(?!\w)", text) is not None


def _closeness(predicted_quote: str, gold_anchor: str) -> float:
    """1.0 when one quote contains the other (whole words); otherwise the
    share of the smaller one's words that the other has too."""
    a, b = normalise(predicted_quote), normalise(gold_anchor)
    if not a or not b:
        return 0.0
    if _contains(b, a) or _contains(a, b):
        return 1.0
    wa, wb = _words(a), _words(b)
    smaller = min(wa, wb, key=len)
    return len(wa & wb) / len(smaller) if smaller else 0.0


def match(predicted_quote: str, gold_anchor: str) -> bool:
    """One contains the other after `normalise` (on word boundaries), or
    >= 50% of the smaller one's words are in common."""
    return _closeness(predicted_quote, gold_anchor) >= 0.5


def pair(gold_claims: list[dict], predicted: list[dict]) -> list[tuple[dict, dict]]:
    """One-to-one pairs of (gold, predicted) claims of a single fragment,
    closest quotes first; ties keep the order of the lists."""
    candidates = []
    for gi, gold in enumerate(gold_claims):
        for pi, pred in enumerate(predicted):
            score = _closeness(pred["quote"], gold["anchor"])
            if score >= 0.5:
                candidates.append((-score, gi, pi))
    used_gold, used_pred, pairs = set(), set(), []
    for _, gi, pi in sorted(candidates):
        if gi in used_gold or pi in used_pred:
            continue
        used_gold.add(gi)
        used_pred.add(pi)
        pairs.append((gi, pi))
    return [(gold_claims[gi], predicted[pi]) for gi, pi in sorted(pairs)]


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------

def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def report(gold: list[dict], predicted: dict[tuple[int, str], list[dict]],
           annotated: set[tuple[int, str]], runs: list[dict]) -> dict:
    """The numbers, from data already read. `predicted` maps (book, path) to
    its claims (`quote`, `stance`, `speaker`, `speaker_name`); `annotated` is
    the set of (book, path) annotated `ok`; `runs` the `annotation_run` rows
    of the gold books (`finished`, `fragments_done`, `fragments_failed`, the
    three counters and `ok_fragments`, the `ok` rows it last wrote).

    A run counts toward `anchor_rate` only if it finished **and** recorded
    fragments: a run still going reports only the batches done so far (the
    counters are written per batch; a killed run is closed as `failed` by the
    next run of its book), and a run finished before 55190a1 stored 0 kept
    next to its real rejections, which would drag the rate toward 0."""
    unfinished = [r for r in runs if not r["finished"]]
    no_counters = [r for r in runs if r["finished"]
                   and r["fragments_done"] + r["fragments_failed"] == 0]
    counted = [r for r in runs if r["finished"]
               and r["fragments_done"] + r["fragments_failed"] > 0]
    kept = sum(r["concepts_kept"] + r["claims_kept"] for r in counted)
    rejected = sum(r["quotes_rejected"] for r in counted)

    gold_claims = paired = 0
    agree = {"stance": 0, "speaker": 0}
    disagreements, missed, skipped = [], [], set()
    for entry in gold:
        book = entry["book_id"]
        for fragment in entry["fragments"]:
            key = (book, fragment["path"])
            if key not in annotated:
                skipped.add(book)
                continue
            claims = fragment["claims"]
            gold_claims += len(claims)
            pairs = pair(claims, predicted.get(key, []))
            paired += len(pairs)
            matched = {id(g) for g, _ in pairs}
            missed += [{"book_id": book, "path": fragment["path"], **g}
                       for g in claims if id(g) not in matched]
            for g, p in pairs:
                for field in agree:
                    if g[field] == p[field]:
                        agree[field] += 1
                        continue
                    disagreements.append({
                        "book_id": book, "path": fragment["path"],
                        "field": field, "gold": g[field], "predicted": p[field],
                        "anchor": g["anchor"], "quote": p["quote"],
                        "speaker_name": p.get("speaker_name", ""),
                    })
    annotated_books = {book for book, _ in annotated}
    return {
        "anchor_rate": _ratio(kept, kept + rejected),
        "quotes_kept": kept, "quotes_rejected": rejected,
        "runs_counted": len(counted), "runs_unfinished": len(unfinished),
        "runs_without_counters": len(no_counters),
        # how much of what is annotated the rate actually speaks for
        "ok_fragments_counted": sum(r["ok_fragments"] for r in counted),
        "ok_fragments_annotated": len(annotated),
        "gold_claims": gold_claims, "paired": paired,
        "coverage": _ratio(paired, gold_claims),
        "stance_precision": _ratio(agree["stance"], paired),
        "speaker_precision": _ratio(agree["speaker"], paired),
        # nothing of the book annotated yet / some of its gold fragments not
        "unannotated_books": sorted(skipped - annotated_books),
        "partially_annotated_books": sorted(skipped & annotated_books),
        "disagreements": disagreements,
        "missed": missed,
    }


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def render(r: dict) -> str:
    lines = []
    if not r["gold_claims"]:
        lines.append("no annotations for these books: "
                     + ", ".join(str(b) for b in r["unannotated_books"]))
        return "\n".join(lines)
    lines += [
        f"anchor_rate        {_pct(r['anchor_rate'])}  "
        f"({r['quotes_kept']} kept, {r['quotes_rejected']} rejected)",
        f"  runs             {r['runs_counted']} counted; not counted: "
        f"{r['runs_unfinished']} unfinished, {r['runs_without_counters']} "
        f"finished without fragment counters (before 55190a1)",
        f"  ok fragments     {r['ok_fragments_counted']} of "
        f"{r['ok_fragments_annotated']} annotated in the gold books come from "
        f"counted runs",
        f"coverage           {_pct(r['coverage'])}  "
        f"({r['paired']}/{r['gold_claims']} gold claims paired)",
        f"stance_precision   {_pct(r['stance_precision'])}",
        f"speaker_precision  {_pct(r['speaker_precision'])}",
    ]
    if r["unannotated_books"]:
        lines.append("no annotations for these books: "
                     + ", ".join(str(b) for b in r["unannotated_books"]))
    if r["partially_annotated_books"]:
        lines.append("gold fragments not annotated yet in: "
                     + ", ".join(str(b) for b in r["partially_annotated_books"]))
    if r["disagreements"]:
        lines += ["", "DISAGREEMENTS"]
        for d in r["disagreements"]:
            name = f" ({d['speaker_name']})" if d["speaker_name"] else ""
            lines.append(f"  {d['book_id']} {d['path']}  {d['field']}: gold "
                         f"{d['gold']}, predicted {d['predicted']}{name}")
            lines.append(f"      gold:      {d['anchor']}")
            lines.append(f"      predicted: {d['quote']}")
    if r["missed"]:
        lines += ["", "MISSED (no predicted claim matches)"]
        for m in r["missed"]:
            lines.append(f"  {m['book_id']} {m['path']}  {m['stance']}/"
                         f"{m['speaker']}: {m['anchor']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# reading the acervo (read-only)
# --------------------------------------------------------------------------

def fetch_fragments(book_ids: list[int]) -> dict[tuple[int, str], str]:
    """Text of the fragments the annotator selects, for these books."""
    from infrastructure.config.settings import settings
    from infrastructure.persistence.postgres.connection import connect

    with connect() as conn, conn.cursor() as cursor:
        cursor.execute(
            "SELECT book_id, path, text FROM fragment"
            " WHERE book_id = ANY(%s) AND indexable AND word_count >= %s"
            " AND role = ANY(%s)",
            (book_ids, settings().annotate_min_words, sorted(ANNOTATED_ROLES)))
        return {(b, p): t for b, p, t in cursor.fetchall()}


def fetch_annotations(book_ids: list[int], prompt_version: str | None = None
                      ) -> tuple[str | None, dict, set, list[dict]]:
    """(prompt version, predicted claims, annotated fragments, runs).

    Without `prompt_version`, the version of the latest run of these books.
    """
    from infrastructure.persistence.postgres.connection import connect

    with connect() as conn, conn.cursor() as cursor:
        if prompt_version is None:
            cursor.execute(
                "SELECT prompt_version FROM annotation_run WHERE book_id = ANY(%s)"
                " ORDER BY id DESC LIMIT 1", (book_ids,))
            row = cursor.fetchone()
            if row is None:
                return None, {}, set(), []
            prompt_version = row[0]
        cursor.execute(
            "SELECT r.id, r.book_id, r.concepts_kept, r.claims_kept,"
            " r.quotes_rejected, r.fragments_done, r.fragments_failed,"
            " r.finished_at IS NOT NULL,"
            " (SELECT count(*) FROM fragment_annotation a"
            "   WHERE a.run_id = r.id AND a.status = 'ok')"
            " FROM annotation_run r"
            " WHERE r.book_id = ANY(%s) AND r.prompt_version = %s",
            (book_ids, prompt_version))
        runs = [{"id": i, "book_id": b, "concepts_kept": c, "claims_kept": k,
                 "quotes_rejected": r, "fragments_done": d,
                 "fragments_failed": f, "finished": fin, "ok_fragments": ok}
                for i, b, c, k, r, d, f, fin, ok in cursor.fetchall()]
        cursor.execute(
            "SELECT book_id, path FROM fragment_annotation"
            " WHERE book_id = ANY(%s) AND prompt_version = %s AND status = 'ok'",
            (book_ids, prompt_version))
        annotated = {(b, p) for b, p in cursor.fetchall()}
        cursor.execute(
            "SELECT c.book_id, c.path, c.quote, c.stance, c.speaker, c.speaker_name"
            " FROM claim c JOIN fragment_annotation a"
            "   ON a.book_id = c.book_id AND a.path = c.path"
            " WHERE c.book_id = ANY(%s) AND a.prompt_version = %s"
            " ORDER BY c.book_id, c.path, c.id",
            (book_ids, prompt_version))
        predicted: dict[tuple[int, str], list[dict]] = {}
        for b, p, quote, stance, speaker, name in cursor.fetchall():
            predicted.setdefault((b, p), []).append({
                "quote": quote, "stance": stance, "speaker": speaker,
                "speaker_name": name})
    return prompt_version, predicted, annotated, runs


# --------------------------------------------------------------------------
# annotating the gold fragments, through the API
# --------------------------------------------------------------------------

DEFAULT_API = "http://127.0.0.1:8000"  # gold_requests' default; main reads API_PORT


def gold_requests(gold: list[dict], api: str = DEFAULT_API) -> list[tuple[str, dict]]:
    """(url, body) of one `POST /books/{id}/annotate` per gold book, asking
    for that book's gold paths only."""
    base = api.rstrip("/")
    return [(f"{base}/books/{entry['book_id']}/annotate",
             {"paths": [f["path"] for f in entry["fragments"]]})
            for entry in gold if entry["fragments"]]


def _post(url: str, body: dict) -> dict:
    import requests
    response = requests.post(url, json=body, timeout=30)
    response.raise_for_status()
    return response.json()


def _get(url: str) -> dict:
    import requests
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return response.json()


def accepts_paths(openapi: dict) -> bool:
    """Whether the API's `POST /books/{id}/annotate` body has `paths`. A
    process built before it would ignore the field and annotate whole books."""
    schema = openapi.get("components", {}).get("schemas", {}).get("AnnotateIn", {})
    return "paths" in schema.get("properties", {})


def annotate_gold(gold: list[dict], api: str = DEFAULT_API, post=_post,
                  get=_get, version: str | None = None) -> int:
    """Enqueues the gold fragments' annotation and prints each job id.
    1 when a request failed (the others are still sent); 2, sending nothing,
    when the API does not accept `paths` or does not run the worker.

    Both checks, because the job runs on whichever process holds the
    version's worker lock, not on the one that took the request: a new-code
    standby would accept `paths` while an older worker drops them and
    annotates the whole books.

    With `version`, also 2 when the API serves another acervo version: the
    report reads this process's database, so annotating another one would
    spend quota where nothing measures it — or on the acervo the forge reads."""
    base = api.rstrip("/")
    try:
        supported = accepts_paths(get(f"{base}/openapi.json"))
        health = get(f"{base}/health")
        worker = health.get("worker")
    except Exception as exc:                                      # noqa: BLE001
        print(f"{base}: {exc}", file=sys.stderr)
        return 2
    served = (health.get("acervo") or {}).get("version")
    if version is not None and served != version:
        print(f"{base} serves acervo {served!r}, not {version!r}: point --api at "
              f"the process of this version (API_PORT), or set ACERVO_VERSION.",
              file=sys.stderr)
        return 2
    if not supported:
        print(f"{base} does not accept `paths` on POST /books/{{id}}/annotate: it "
              f"would annotate the whole books. Restart it on the current code.",
              file=sys.stderr)
        return 2
    if worker != "running":
        print(f"{base} does not run the job worker (worker: {worker!r}): the "
              f"jobs would run on another process, maybe on older code. Point "
              f"--api at the process that holds the worker lock.", file=sys.stderr)
        return 2
    status = 0
    for url, body in gold_requests(gold, api):
        try:
            job_id = post(url, body)["job_id"]
        except Exception as exc:                                  # noqa: BLE001
            print(f"POST {url}: {exc}", file=sys.stderr)
            status = 1
            continue
        print(f"{url}  {len(body['paths'])} fragments  job {job_id}")
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure the LLM annotation against the annotation gold set.")
    parser.add_argument("--book", type=int, action="append",
                        help="only this book (repeatable)")
    parser.add_argument("--prompt-version",
                        help="measure this prompt version (default: the latest run's)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--annotate-gold", action="store_true",
                        help="enqueue, through the API, the annotation of the gold "
                             "fragments only, print the job ids and exit")
    parser.add_argument("--api", default=None,
                        help="base URL of the acervo-api that runs the job worker, "
                             "for --annotate-gold (default 127.0.0.1:API_PORT); it "
                             "must serve this process's ACERVO_VERSION")
    args = parser.parse_args(argv)

    gold = load_gold()
    if args.book:
        gold = [e for e in gold if e["book_id"] in set(args.book)]
        if not gold:
            print(f"no gold file for {args.book}", file=sys.stderr)
            return 2
    if args.annotate_gold:
        from infrastructure.config.settings import settings
        api = args.api or f"http://127.0.0.1:{settings().api_port}"
        return annotate_gold(gold, api, version=settings().acervo_version)
    book_ids = [e["book_id"] for e in gold]

    problems = check_anchors(gold, fetch_fragments(book_ids))
    if problems:
        print("the gold set no longer matches the text:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1

    version, predicted, annotated, runs = fetch_annotations(
        book_ids, args.prompt_version)
    r = report(gold, predicted, annotated, runs)
    r["prompt_version"] = version
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        if version:
            print(f"prompt_version     {version}")
        print(render(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
