"""End-to-end rehearsal of the growth loop on a throwaway acervo: no LLM, no network.

    $env:ACERVO_VERSION='0.0.98'; $env:API_PORT='8098'; $env:PYTHONPATH='src;tools'
    python tools/test_instance.py up
    python tools/growth_rehearsal.py --request "Alice e a toca do coelho" --daily-limit 1

Only `0.0.*` versions are accepted (exit 2 before any connection opens), and
only while no other process holds the version's worker lock (exit 2): the
rehearsal is the worker for as long as it runs.

It builds the real container and swaps, in the objects already built, every
part that would call a model or Gutendex:

- the judge, librarian and inventor of the cycle and of `growth_followup`
  (and the judge of the manual `tune_search`) by scripted roles: the judge says `relevant` for a passage of a book in
  `growth_book` and `irrelevant` for any other (so `unserved` on the first
  pass); the librarian hands out, as the one search term, the title of the
  cached book that shares most words with the questions (each book once per
  run, never one already in the acervo) and chooses the first candidate; the
  inventor returns one fixed question;
- the improvement writer of stage 7 of the cycle by `ScriptedWriter`, which
  drafts a fixed diagnosis and a suggestion citing a listed file;
- `choose_book.finder` by `CachedFinder`, which only returns the rows of
  `.cache_gutendex/<id>.json` with `<id>-h.html` beside them;
- the annotator of stage 7 of the ingest and the four steps `growth_mind`
  walks (annotate, resolve concepts, relate, project) by recorders that
  return `{"annotated": 1, "failed": 0}`.

`--unanswerable "<question>"` is a user's request no book answers: for that
question the librarian hands out the question itself as the term, the finder
returns `[]` for it (no fallback to every row), and the judge finds no
passage relevant (so the gap is `missing` and every recheck leaves it open).
The gap spends its book attempts with no candidate (`--max-book-attempts`)
and waits for the tune stage to make it stuck.

A host guard refuses Gutendex, Project Gutenberg and the LLM providers'
hosts for the whole process, so a stand-in that was missed fails loudly
instead of spending quota. It patches `requests` (`HTTPAdapter.send`) and so
covers only the calls made through `requests`: a call through `urllib` or
another HTTP client would pass it.

The markdown mirror of the proposals goes to `GROWTH_IMPROVEMENTS_DIR`, which
the rehearsal sets, when unset, to `dados/melhorias/<version>` (ignored by
git; `tools/test_instance.py down` removes it); the repository's
`docs/melhorias` is refused (exit 2).

`--seed` (default 1656, *Apology*; none with `--inherit`) ingests one book
first, outside the growth, when it is not in the acervo yet: without a book
every search comes back empty, and an empty search is judged `unserved` by
rule, never by the judge.

Then it queues a `growth_cycle` (after `POST /growth/requests`' use case for
`--request` and `--unanswerable`), drains the queue with the real
`JobWorker` — then, with `--tune`, a manual `tune_search` — prints each job
(kind, state, params, result), the growth tables, `search_config`, the growth
gold files, the proposals and their mirror files, and the runs as `GET
/growth/runs` and `GET /growth/runs/{job_id}` see them.

`--inherit <version>` (another `0.0.*` acervo only, exit 2 for any other)
queues `inherit_books` instead of a cycle, as `POST /admin/inherit` does, and
drains its ingests and its `growth_mind`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Callable, MutableMapping
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.growth.books import Candidate  # noqa: E402
from domain.growth.records import PassageToJudge  # noqa: E402
from infrastructure.persistence.postgres.worker_lock import WorkerLock  # noqa: E402

THROWAWAY_PREFIX = "0.0."
DEFAULT_SEED = 1656
SCRIPTED = "scripted"
INVENTED_QUESTION = "What did the ancient Stoics teach about mastering anger?"
BLOCKED_HOSTS = ("gutendex.com", "gutenberg.org", "chatgpt.com", "openai.com",
                 "anthropic.com")

_WORD = re.compile(r"\w+")
IMPROVEMENTS_ENV = "GROWTH_IMPROVEMENTS_DIR"
_REPOSITORY_IMPROVEMENTS = ROOT / "docs" / "melhorias"


def scratch_improvements_dir(environ: MutableMapping[str, str], version: str) -> Path:
    """Where this rehearsal's proposal mirror goes: `GROWTH_IMPROVEMENTS_DIR`
    when set, else (set in `environ`, read by the settings)
    `dados/melhorias/<version>` — ignored by git, and removed by
    `tools/test_instance.py down`. `ValueError` for the repository's
    `docs/melhorias` or any directory inside it: a rehearsal never writes
    there."""
    if not environ.get(IMPROVEMENTS_ENV):
        environ[IMPROVEMENTS_ENV] = str(ROOT / "dados" / "melhorias" / version)
    directory = Path(environ[IMPROVEMENTS_ENV])
    if directory.resolve().is_relative_to(_REPOSITORY_IMPROVEMENTS.resolve()):
        raise ValueError(f"{IMPROVEMENTS_ENV}={directory} is the repository's docs/melhorias")
    return directory


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if len(w) >= 3}


def _same_text(text: str) -> str:
    return " ".join(text.casefold().split())


class CachedFinder:
    """Implements domain.growth.ports.BookFinder over the disk cache alone.

    `unanswerable` holds the questions no book answers (`--unanswerable`):
    the scripted librarian searches such a question itself, and the finder
    returns `[]` for it instead of falling back to every row."""

    def __init__(self, cache_dir: Path, unanswerable: set[str] = frozenset()) -> None:
        self.unanswerable = {_same_text(q) for q in unanswerable}
        self.rows: list[dict] = []
        self.sizes: dict[int, int] = {}
        for meta in sorted(cache_dir.glob("*.json")):
            html = cache_dir / f"{meta.stem}-h.html"
            if not meta.stem.isdigit() or not html.exists():
                continue
            row = json.loads(meta.read_text(encoding="utf-8"))
            self.rows.append(row)
            self.sizes[row["id"]] = html.stat().st_size

    def is_unanswerable(self, text: str) -> bool:
        return _same_text(text) in self.unanswerable

    def find(self, term: str) -> list[dict]:
        """The cached rows whose title contains the term, or every row;
        nothing for an unanswerable question."""
        if self.is_unanswerable(term):
            return []
        wanted = term.casefold()
        hits = [r for r in self.rows if wanted in (r.get("title") or "").casefold()]
        return hits or list(self.rows)


class ScriptedJudge:
    """A `RelevanceJudge` that reads no text: a passage is relevant when its
    book is a growth book, and never for an unanswerable question (so its gap
    is diagnosed `missing` and every recheck leaves it `open`)."""

    prompt_version = SCRIPTED
    provider = SCRIPTED
    model = ""

    def __init__(self, grown: Callable[[], set[int]], calls: Counter,
                 unanswerable: set[str] = frozenset()) -> None:
        self._grown = grown
        self._calls = calls
        self._unanswerable = {_same_text(q) for q in unanswerable}

    def judge(self, question: str,
              passages: list[PassageToJudge]) -> tuple[str, dict[str, str]]:
        self._calls["judge"] += 1
        grown = set() if _same_text(question) in self._unanswerable else self._grown()
        verdicts = {p.key: "relevant" if p.book_id in grown else "irrelevant"
                    for p in passages}
        return ("served" if "relevant" in verdicts.values() else "unserved"), verdicts


class ScriptedLibrarian:
    """A `Librarian`: the term is a cached title, the choice the first candidate.

    `handed` is shared by every librarian of the run, so two gaps of one cycle
    never get the same book while the first one's ingest is still queued."""

    prompt_version = SCRIPTED
    provider = SCRIPTED
    model = ""

    def __init__(self, finder: CachedFinder, ingested: Callable[[], list[int]],
                 handed: set[int], calls: Counter) -> None:
        self._finder = finder
        self._ingested = ingested
        self._handed = handed
        self._calls = calls

    def terms(self, questions: list[str]) -> list[str]:
        self._calls["librarian"] += 1
        unanswerable = [q for q in questions if self._finder.is_unanswerable(q)]
        if unanswerable:
            return unanswerable[:1]        # the finder answers [] for it
        asked = _words(" ".join(questions))
        gone = self._handed | set(self._ingested())
        rows = [r for r in self._finder.rows if r["id"] not in gone]
        if not rows:
            return []
        best = min(rows, key=lambda r: (-len(asked & _words(r.get("title") or "")),
                                        self._finder.sizes[r["id"]], r["id"]))
        self._handed.add(best["id"])
        return [best["title"]]

    def choose(self, questions: list[str],
               candidates: list[Candidate]) -> tuple[int, str]:
        self._calls["librarian"] += 1
        return candidates[0].book_id, "scripted: the first candidate"


class ScriptedInventor:
    """A `QuestionInventor` that always invents the same question."""

    prompt_version = SCRIPTED
    provider = SCRIPTED
    model = ""

    def __init__(self, calls: Counter) -> None:
        self._calls = calls

    def invent(self, catalogue: list[str], count: int) -> list[str]:
        self._calls["inventor"] += 1
        return [INVENTED_QUESTION]


class ScriptedWriter:
    """An `ImprovementWriter` that drafts the same diagnosis and suggestion,
    the suggestion citing a listed file (as `p1`'s draft must)."""

    prompt_version = SCRIPTED
    provider = SCRIPTED
    model = ""
    DRAFT = ("Ensaio: a evidência foi gravada pelo ciclo.",
             "Ensaio: inspecionar src/application/retrieval/search_acervo.py.")

    def __init__(self, calls: Counter | None = None) -> None:
        self._calls = calls if calls is not None else Counter()

    def draft(self, kind: str, title: str, evidence: dict,
              files: tuple[str, ...]) -> tuple[str, str]:
        self._calls["writer"] += 1
        return self.DRAFT


class Recorder:
    """Stands in for an annotator, a resolver, a relater or a projector.

    Has a `progress` field so the job handlers can rebind it like the real
    use case; the copies share the counter."""

    def __init__(self, name: str, calls: Counter) -> None:
        self.name = name
        self.calls = calls
        self.progress = None

    def __call__(self, *args, **kwargs) -> dict:
        self.calls[self.name] += 1
        return {"annotated": 1, "failed": 0}


def _block_external_hosts() -> None:
    import requests.adapters

    send = requests.adapters.HTTPAdapter.send

    def guarded(self, request, **kwargs):
        host = (urlparse(request.url).hostname or "").lower()
        if any(host == b or host.endswith(f".{b}") for b in BLOCKED_HOSTS):
            raise RuntimeError(f"growth rehearsal: refused a call to {request.url!r}")
        return send(self, request, **kwargs)

    requests.adapters.HTTPAdapter.send = guarded


def _growth_book_ids() -> set[int]:
    from infrastructure.persistence.postgres.connection import connect
    with connect() as connection:
        return {row[0] for row in connection.execute("SELECT book_id FROM growth_book")}


def script(container, finder: CachedFinder, calls: Counter) -> None:
    """Swap every model and Gutendex call of the built container."""
    handed: set[int] = set()

    def judge(_gs) -> ScriptedJudge:
        return ScriptedJudge(_growth_book_ids, calls, finder.unanswerable)

    def librarian(_gs) -> ScriptedLibrarian:
        return ScriptedLibrarian(finder, container.book_ids, handed, calls)

    def inventor(_gs) -> ScriptedInventor:
        return ScriptedInventor(calls)

    cycle = container.run_growth_cycle
    cycle.judge_factory = judge
    cycle.librarian_factory = librarian
    cycle.inventor_factory = inventor
    cycle.writer_factory = lambda _gs: ScriptedWriter(calls)
    container.growth_followup.judge_factory = judge
    container.growth_followup.librarian_factory = librarian
    container.tune_search_job.judge_factory = judge
    container.choose_book.finder = finder
    container.annotate_book_inline = Recorder("annotate", calls)
    container.resolve_concepts = Recorder("resolve_concepts", calls)
    container.relate_book_inline = Recorder("relate", calls)
    container.project_mind_inline = Recorder("project_mind", calls)
    container.ingest_book.annotate_book = Recorder("annotate on ingest", calls)


def _print_job(job) -> None:
    print(f"\n[{job.kind}] {job.state}  id={job.id}  book={job.book_id}")
    print(f"  params: {json.dumps(job.params, ensure_ascii=False)}")
    if job.result is not None:
        print(f"  result: {json.dumps(job.result, ensure_ascii=False)}")
    if job.error:
        print(f"  error: {job.error}")
    sys.stdout.flush()


def _drain(worker, store, ran: list) -> None:
    while worker.run_once():
        job = store.get(store.last.id)
        ran.append(job)
        _print_job(job)


def _report(cycle_ids: list[str], first_attempt: int, calls: Counter) -> None:
    from infrastructure.config.settings import settings
    from infrastructure.persistence.postgres.connection import connect

    today = date.today()
    print("\n=== growth_book")
    with connect() as c:
        for book_id, origin, gap_id, day, phase, inherited in c.execute(
                "SELECT book_id, origin, gap_id, completed_day, mind_phase, inherited_from "
                "FROM growth_book ORDER BY created_at"):
            counted = origin != "user" and day == today
            print(f"  book {book_id}: origin={origin} gap={gap_id} completed_day={day} "
                  f"mind_phase={phase} inherited_from={inherited!r} "
                  f"counted_today={counted}")
        print("\n=== growth_attempt (this run)")
        for row in c.execute(
                "SELECT id, gap_id, book_id, origin, state, checked, outcome, served, total, "
                "error FROM growth_attempt WHERE id >= %s ORDER BY id", (first_attempt,)):
            print("  attempt {} gap={} book={} origin={} state={} checked={} outcome={!r} "
                  "served={}/{} error={!r}".format(*row))
        print("\n=== gap")
        for row in c.execute(
                "SELECT id, origin, state, diagnosis, book_attempts, tune_attempts, "
                "rechecked_config, size, label FROM gap ORDER BY id"):
            print("  gap {} origin={} state={} diagnosis={} book_attempts={} "
                  "tune_attempts={} rechecked_config={} size={} label={!r}".format(
                      *row[:8], row[8][:50]))
        print("\n=== search_config")
        for version, origin, active, measures in c.execute(
                "SELECT version, origin, active, measures FROM search_config "
                "ORDER BY version"):
            print(f"  version {version} origin={origin} active={active} "
                  f"net_wins={measures.get('net_wins')} "
                  f"accepted={measures.get('accepted')} "
                  f"reasons={json.dumps(measures.get('reasons'), ensure_ascii=False)}")
        print("\n=== growth_llm_call (this run's cycles and tunes)")
        for row in c.execute(
                "SELECT cycle_id, role, calls FROM growth_llm_call WHERE cycle_id = ANY(%s) "
                "ORDER BY cycle_id, role", (cycle_ids,)):
            print("  cycle {} {}: {}".format(*row))
        print("\n=== search_log by origin")
        for row in c.execute(
                "SELECT origin, status, count(*) FROM search_log GROUP BY 1, 2 ORDER BY 1, 2"):
            print("  {} status={}: {}".format(*row))
    gold_dir = settings().growth_gold_dir
    print(f"\n=== growth gold ({gold_dir})")
    files = sorted(gold_dir.glob("*.json")) if gold_dir.is_dir() else []
    for path in files:
        queries = json.loads(path.read_text(encoding="utf-8")).get("queries", [])
        print(f"  {path.name}: {len(queries)} questions")
    if not files:
        print("  none")
    _report_proposals()
    print("\n=== scripted calls in this process")
    for name, n in sorted(calls.items()):
        print(f"  {name}: {n}")


def _report_proposals() -> None:
    from domain.growth.improvements import mirror_name
    from infrastructure.config.settings import settings
    from infrastructure.persistence.postgres.repositories.improvement_repository import (
        ImprovementRepository,
    )

    s = settings()
    print("\n=== improvement")
    found = ImprovementRepository().list(None, 1000)
    for imp in sorted(found, key=lambda i: i.id):
        print(f"  improvement {imp.id}: kind={imp.kind} status={imp.status} "
              f"drafted={imp.drafted} gap={imp.gap_id} book={imp.book_id} "
              f"file={mirror_name(imp, s.acervo_version)}")
    if not found:
        print("  none")
    directory = s.growth_improvements_dir
    print(f"\n=== proposal files ({directory})")
    names = sorted(p.name for p in directory.glob("*.md")) if directory.is_dir() else []
    for name in names:
        print(f"  {name}")
    if not names:
        print("  none")


def _report_runs(container, job_ids: list[str]) -> None:
    """`GET /growth/runs` and `GET /growth/runs/{job_id}`, read in process."""
    print("\n=== growth runs (the last 5 cycles)")
    for run in container.growth_runs.list(5):
        print(f"  {run['job_id']} {run['state']} events={run['event_count']} "
              f"budget={json.dumps(run['budget'])}")
    for job_id in job_ids:
        run = container.growth_runs.get(job_id)
        if run is None:
            continue
        kinds = Counter(e["kind"] for e in run["events"])
        print(f"\n=== growth run {job_id}")
        print(f"  events: {json.dumps(dict(sorted(kinds.items())))}")
        print(f"  llm_calls: {json.dumps(run['llm_calls'], sort_keys=True)}")
        for book in run["books"]:
            print(f"  book: {json.dumps(book, ensure_ascii=False, default=str)}")


def _rehearse(args) -> int:
    os.chdir(ROOT)   # `.cache_gutendex` is relative: the ingest reads the same cache
    _block_external_hosts()

    from domain.jobs.job import JobKind
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.postgres.repositories.job_repository import (
        JobRepository,
    )
    from presentation.api.handlers import build_handlers
    from presentation.api.registry import JobRegistry
    from presentation.api.worker import JobWorker
    from presentation.container import build

    class WatchedJobs(JobRepository):
        last = None

        def claim_next(self):
            job = super().claim_next()
            if job is not None:
                WatchedJobs.last = job
            return job

    from infrastructure.config.settings import settings
    print(f"proposals mirrored to: {settings().growth_improvements_dir}")

    container = build()
    if args.inherit and not container.inherit_source.exists(args.inherit):
        print(f"refusing: no database for acervo {args.inherit}", file=sys.stderr)
        return 2
    calls: Counter = Counter()
    unanswerable = {args.unanswerable} if args.unanswerable else set()
    script(container, CachedFinder(ROOT / ".cache_gutendex", unanswerable), calls)
    changed = {k: v for k, v in (("daily_limit", args.daily_limit),
                                 ("judge_sample", args.judge_sample),
                                 ("max_book_attempts", args.max_book_attempts))
               if v is not None}
    if changed:
        container.growth_settings.update(**changed)
    print(f"settings: {json.dumps(vars(container.growth_settings.get()))}")

    store = WatchedJobs()
    worker = JobWorker(store, JobRegistry(), build_handlers(container))
    with connect() as c:
        first_attempt = c.execute(
            "SELECT coalesce(max(id), 0) + 1 FROM growth_attempt").fetchone()[0]
    ran: list = []
    if args.seed and args.seed not in container.book_ids():
        print(f"seed: book {args.seed}, ingested outside the growth")
        store.enqueue(JobKind.INGEST, args.seed, {"annotate": False})
        _drain(worker, store, ran)
    if args.inherit:
        # `POST /admin/inherit`'s job, then its ingests and its growth_mind.
        print(f"inherit: the books of acervo {args.inherit}")
        store.enqueue(JobKind.INHERIT_BOOKS, None, {"from": args.inherit})
        _drain(worker, store, ran)
    else:
        params: dict = {"manual": True}
        for question in (args.request, args.unanswerable):
            if question:
                gap_id = container.request_book(question)
                params.setdefault("request", gap_id)
                print(f"request: gap {gap_id} for {question!r}")
        store.enqueue(JobKind.GROWTH_CYCLE, None, params)
        _drain(worker, store, ran)
    if args.tune:
        print("\ntune: a manual tune_search after the cycle")
        store.enqueue(JobKind.TUNE_SEARCH, None, {"manual": True})
        _drain(worker, store, ran)
    cycles = [j.id for j in ran if j.kind in (JobKind.GROWTH_CYCLE, JobKind.TUNE_SEARCH,
                                              JobKind.INHERIT_BOOKS)]
    print(f"\nqueue drained: {len(ran)} jobs")
    _report(cycles, first_attempt, calls)
    _report_runs(container, cycles)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rehearse the growth cycle on a throwaway acervo, with scripted roles.")
    parser.add_argument("--request", help="a user's book request (POST /growth/requests)")
    parser.add_argument("--daily-limit", type=int, help="set growth_settings.daily_limit")
    parser.add_argument("--judge-sample", type=int, help="set growth_settings.judge_sample")
    parser.add_argument("--max-book-attempts", type=int,
                        help="set growth_settings.max_book_attempts")
    parser.add_argument("--seed", type=int, default=None,
                        help=f"a book ingested first, outside the growth (0: none; default "
                             f"{DEFAULT_SEED}, none with --inherit)")
    parser.add_argument("--tune", action="store_true",
                        help="queue a manual tune_search after the cycle")
    parser.add_argument("--unanswerable", metavar="QUESTION",
                        help="a user's request no cached book answers: the librarian "
                             "searches the question itself and the finder returns nothing")
    parser.add_argument("--inherit", metavar="VERSION",
                        help=f"queue inherit_books from another {THROWAWAY_PREFIX}* acervo "
                             "and drain the queue (no cycle)")
    args = parser.parse_args(argv)
    if args.inherit and (args.request or args.unanswerable):
        parser.error("--inherit runs no cycle: no --request or --unanswerable with it")
    if args.seed is None:
        # A seed ingested first would make the source's copy come out `skipped`.
        args.seed = 0 if args.inherit else DEFAULT_SEED

    from infrastructure.config.settings import settings
    version = settings().acervo_version
    if not version.startswith(THROWAWAY_PREFIX):
        print(f"refusing ACERVO_VERSION={version!r}: the rehearsal writes, and only "
              f"throwaway {THROWAWAY_PREFIX}* acervos are written here", file=sys.stderr)
        return 2
    if args.inherit is not None and (not args.inherit.startswith(THROWAWAY_PREFIX)
                                     or args.inherit == version):
        print(f"refusing --inherit {args.inherit!r}: only another throwaway "
              f"{THROWAWAY_PREFIX}* acervo is read here", file=sys.stderr)
        return 2
    try:
        scratch_improvements_dir(os.environ, version)
    except ValueError as exc:
        print(f"refusing: {exc}", file=sys.stderr)
        return 2
    settings.cache_clear()       # the container reads the directory set above
    lock = WorkerLock()
    if not lock.acquire():
        print(f"refusing: another process holds the worker lock of acervo {version}",
              file=sys.stderr)
        return 2
    try:
        return _rehearse(args)
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
