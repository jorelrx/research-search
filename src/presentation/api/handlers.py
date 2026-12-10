"""What the worker runs for each job kind.

Each handler does two things and no more: rebind the use case to this job's
reporter, and run it. The use cases themselves are untouched by the whole
conversion — `IngestBook` still owns its seven stage labels, `StoreVectors` still
only counts inside whatever stage its caller opened.

FlagEmbedding does not declare itself thread-safe, and a search handler on the
threadpool can be encoding a query at the same moment a job here is encoding a
fragment. That serialisation lives inside `BgeM3` itself now (an internal
lock around the actual model calls), not here — a single class-level lock is
strictly finer-grained than a lock held for a whole job's duration, and it
protects `/search` and `/books/search` too, which never went through this
module in the first place.
"""
from __future__ import annotations

import copy
import time
from collections.abc import Callable

from application.growth.budget import LlmBudget
from application.growth.grow_mind import GrowMind
from domain.growth.diary import followup_events, mind_events
from domain.jobs.job import Job, JobKind

from shared.exceptions import AnnotatorUnavailable, JobCancelled

from .progress import JobProgress

_MAX_FAILED_BOOKS_IN_A_ROW = 3


class _DetailOnly:
    """Reporter for the per-book linker inside a rebuild: the handler's own
    stage counts books, so window counts and notes must not reach the job.
    `advance` still honours cancellation, which is what stops a long book."""

    def __init__(self, progress) -> None:
        self._progress = progress

    def detail(self, text: str) -> None:
        self._progress.detail(text)

    def advance(self, amount: int = 1) -> None:
        store = getattr(self._progress, "store", None)
        if store is not None and store.cancel_requested(self._progress.job_id):
            raise JobCancelled(f"job {self._progress.job_id} cancelled")

    def set_total(self, total: int) -> None: pass
    def note(self, text: str) -> None: pass
    def plan(self, labels) -> None: pass
    def begin_stage(self, label: str, total=None) -> None: pass
    def end_stage(self, summary: str = "") -> None: pass
    def paused(self): 
        from contextlib import nullcontext
        return nullcontext()


def build_handlers(container) -> dict:

    def ingest(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.ingest_book, progress)
        options = {"reingest": bool(job.params.get("reingest", False))}
        if job.params.get("allow_low_coverage", False):
            options["allow_low_coverage"] = True
        if job.params.get("annotate") is False:
            options["annotate"] = False
        return use_case(job.book_id, **options)

    def reindex(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.reindex_book, progress)
        return {"book_id": job.book_id, "vectors": use_case(job.book_id)}

    def backfill(job: Job, progress: JobProgress) -> dict:
        """One embed per book. Not a reindex: a reindex re-encodes thousands of
        windows, and a missing catalogue vector costs one forward pass.

        Owns its own single stage — unlike ingest/reindex, which delegate
        entirely to a use case that already owns its stage numbering, nothing
        else opens a stage for a pure backfill loop."""
        store = container.store_book_vector
        book_ids = (container.book_ids() if job.params.get("all")
                    else store.missing())
        progress.plan(["1/1 book vectors"])
        progress.begin_stage("1/1 book vectors", total=len(book_ids))
        written = 0
        try:
            for book_id in book_ids:
                progress.detail(f"encoding book {book_id}")
                if store(book_id):
                    written += 1
                progress.advance()
        finally:
            progress.end_stage()
        return {"books": written, "considered": len(book_ids)}

    def link(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.link_echoes, progress)
        return {"book_id": job.book_id, "echoes": use_case(job.book_id)}

    def graph_rebuild(job: Job, progress: JobProgress) -> dict:
        """Sequential on purpose: one book at a time inside a single stage this
        handler opens itself, so the linker runs with `own_stages=False`. A
        book that fails is recorded and the loop goes on.

        The version's whole subgraph is wiped first, so a rebuild converges to
        "built from scratch": books removed from Postgres, stale fragments and
        edges written under old `ECHO_*` rules do not survive it. The wipe
        takes the mind with it, so a second stage projects it again from
        Postgres; a failure there fails the job (the echoes stay)."""
        linker = _with_progress(container.link_echoes_inline, _DetailOnly(progress))
        book_ids = container.book_ids()
        progress.plan(["1/2 relink books", "2/2 project mind"])
        progress.begin_stage("1/2 relink books", total=len(book_ids))
        echoes, failed = 0, {}
        try:
            progress.detail("wiping the version's graph")
            progress.note(f"wiped {container.graph.wipe_version()} graph nodes")
            progress.set_total(len(book_ids))
            for book_id in book_ids:
                progress.detail(f"linking book {book_id}")
                try:
                    echoes += linker(book_id)
                except JobCancelled:
                    raise
                except Exception as error:                             # noqa: BLE001
                    failed[book_id] = str(error)
                progress.advance()
        finally:
            progress.end_stage()
        project = _with_progress(container.project_mind_inline, _DetailOnly(progress))
        progress.begin_stage("2/2 project mind")
        try:
            mind = project()
        finally:
            progress.end_stage()
        result = {"books": len(book_ids), "echoes": echoes, "mind": mind}
        if failed:
            result["failed"] = failed
        return result

    def annotate(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.annotate_book, progress)
        return use_case(job.book_id, force=bool(job.params.get("force", False)),
                        paths=job.params.get("paths"))

    def annotate_backfill(job: Job, progress: JobProgress) -> dict:
        """Every book, one at a time, inside a single stage this handler opens
        (so the use case runs with `own_stages=False`). A provider that is out
        of quota or logged out stops the loop and fails the job: books already
        done stay, and a rerun skips them (the use case resumes by text hash).
        Any other failure is recorded per book and the loop goes on.

        Three books in a row in which every fragment sent failed (nothing
        annotated, something failed) also stop it as `AnnotatorUnavailable`:
        small books never reach the use case's three-batches rule, and would
        otherwise pay for a broken provider one book at a time. A book with
        nothing pending says nothing about the provider and leaves the streak
        as it is."""
        annotator = _with_progress(container.annotate_book_inline, _DetailOnly(progress))
        book_ids = container.book_ids()
        progress.plan(["1/1 annotate books"])
        progress.begin_stage("1/1 annotate books", total=len(book_ids))
        totals = {"annotated": 0, "claims": 0, "concepts": 0}
        failed = {}
        failed_books_in_a_row = 0
        try:
            for book_id in book_ids:
                progress.detail(f"annotating book {book_id}")
                try:
                    outcome = annotator(book_id)
                    for key in totals:
                        totals[key] += outcome.get(key, 0)
                except (JobCancelled, AnnotatorUnavailable):
                    raise
                except Exception as error:                             # noqa: BLE001
                    failed[book_id] = str(error)
                else:
                    if outcome.get("annotated", 0) > 0:
                        failed_books_in_a_row = 0
                    elif outcome.get("failed", 0) > 0:
                        failed_books_in_a_row += 1
                        if failed_books_in_a_row >= _MAX_FAILED_BOOKS_IN_A_ROW:
                            raise AnnotatorUnavailable(
                                f"{failed_books_in_a_row} books in a row with every "
                                f"fragment failed (last: book {book_id})")
                progress.advance()
        finally:
            progress.end_stage()
        result = {"books": len(book_ids), **totals}
        if failed:
            result["failed"] = failed
        return result

    def resolve_concepts(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.resolve_concepts, progress)
        return use_case(dry_run=bool(job.params.get("dry_run", False)))

    def project_mind(job: Job, progress: JobProgress) -> dict:
        return _with_progress(container.project_mind, progress)()

    def relate(job: Job, progress: JobProgress) -> dict:
        use_case = _with_progress(container.relate_book, progress)
        return use_case(job.book_id, force=bool(job.params.get("force", False)))

    def relate_backfill(job: Job, progress: JobProgress) -> dict:
        """Every book, one at a time, in one stage this handler opens; the
        same stopping rules as `annotate_backfill`. A provider out of quota
        stops the loop and fails the job (pairs already judged stay, and a
        rerun skips them by fingerprint); any other failure is recorded per
        book. Three books in a row in which every pair sent failed (nothing
        judged, something failed) also stop it; a book with nothing to judge
        leaves the streak as it is. A pair between two books is judged once:
        the second book finds it done."""
        relater = _with_progress(container.relate_book_inline, _DetailOnly(progress))
        book_ids = container.book_ids()
        progress.plan(["1/1 relate books"])
        progress.begin_stage("1/1 relate books", total=len(book_ids))
        totals = {"judged": 0, "relations": 0}
        failed = {}
        failed_books_in_a_row = 0
        try:
            for book_id in book_ids:
                progress.detail(f"relating book {book_id}")
                try:
                    outcome = relater(book_id)
                    for key in totals:
                        totals[key] += outcome.get(key, 0)
                except (JobCancelled, AnnotatorUnavailable):
                    raise
                except Exception as error:                             # noqa: BLE001
                    failed[book_id] = str(error)
                else:
                    if outcome.get("judged", 0) > 0:
                        failed_books_in_a_row = 0
                    elif outcome.get("failed", 0) > 0:
                        failed_books_in_a_row += 1
                        if failed_books_in_a_row >= _MAX_FAILED_BOOKS_IN_A_ROW:
                            raise AnnotatorUnavailable(
                                f"{failed_books_in_a_row} books in a row with every "
                                f"pair failed (last: book {book_id})")
                progress.advance()
        finally:
            progress.end_stage()
        result = {"books": len(book_ids), **totals}
        if failed:
            result["failed"] = failed
        return result

    def growth_cycle(job: Job, progress: JobProgress) -> dict:
        """The daily cycle (clock or `POST /growth/run`): it owns its seven
        stages, rebinds the use cases inside to this reporter itself and
        writes each stage's diary. The job id keys the cycle's LLM budget
        and its diary."""
        return _with_progress(container.run_growth_cycle, progress)(cycle_id=job.id)

    def growth_followup(job: Job, progress: JobProgress) -> dict:
        """How a growth ingest ended, and what follows from it; the diary of
        a finished one goes under the cycle that queued it, also when quota
        or a cancellation stops it after the attempt ended (its `partial`)."""
        result: dict | None = None
        try:
            result = _with_progress(container.growth_followup, progress)(job.params)
            return result
        except (AnnotatorUnavailable, JobCancelled) as exc:
            result = exc.partial
            raise
        finally:
            if result is not None:
                container.growth_diary.write(job.params.get("cycle_id", ""),
                                             followup_events, result)

    def growth_mind(job: Job, progress: JobProgress) -> dict:
        """`GrowMind` owns the job's four stages. The use cases inside report
        through `_DetailOnly`: `ResolveConcepts` opens two stages of its own,
        and the others plan theirs, none of which belong on this panel. The
        diary gets one event per phase a book moved into in this run, also
        when quota or a cancellation stops it: those phases are written.
        The time box is `mind_max_minutes` as read at the job's start."""
        inner = _DetailOnly(progress)
        moved: dict[str, list[int]] = {}
        deadline = _deadline(container.growth_settings.get().mind_max_minutes)
        try:
            return GrowMind(
                books=container.growth_books,
                annotate=_with_progress(container.annotate_book_inline, inner),
                resolve=_with_progress(container.resolve_concepts, inner),
                relate=_with_progress(container.relate_book_inline, inner),
                project=_with_progress(container.project_mind_inline, inner),
                ingested=container.book_ids,
                progress=progress, moved=moved, deadline=deadline)()
        finally:
            container.growth_diary.write(job.params.get("cycle_id", ""), mind_events, moved)

    def tune_search(job: Job, progress: JobProgress) -> dict:
        """The manual tune (`POST /search/config/tune`): one stage of its own;
        the job id keys its LLM budget and names the run."""
        return _with_progress(container.tune_search_job, progress)(job.id)

    def gap_analysis(job: Job, progress: JobProgress) -> dict:
        """The day's gap analysis (spec 6.4): `AnalyseGaps` owns the job's
        three stages (the claim sync inside reports to this job too). The job
        id keys its LLM budget (`analysis_llm_calls`, role `judge`), names its
        `analysis` searches and its diary; the judge and the questions per gap
        are the growth settings' as read at the job's start."""
        gs = container.growth_settings.get()
        budget = LlmBudget(container.growth_ledger, job.id, gs.analysis_llm_calls)
        return _with_progress(container.analyse_gaps, progress)(
            container.judge_factory(gs), budget, max_questions=gs.diagnose_questions,
            job_id=job.id)

    def inherit_books(job: Job, progress: JobProgress) -> dict:
        """`POST /admin/inherit`: one ingest per book the source version holds
        and this one lacks; the use case owns its one stage. The job id is the
        `cycle_id` of the `growth_mind` it queues (its diary); the books it
        inherited are recorded under the source version, not the job id."""
        return _with_progress(container.inherit_books, progress)(
            job.params["from"], job_id=job.id)

    return {JobKind.INGEST: ingest, JobKind.REINDEX: reindex,
            JobKind.BACKFILL: backfill, JobKind.LINK: link,
            JobKind.GRAPH_REBUILD: graph_rebuild,
            JobKind.ANNOTATE: annotate,
            JobKind.ANNOTATE_BACKFILL: annotate_backfill,
            JobKind.RESOLVE_CONCEPTS: resolve_concepts,
            JobKind.RELATE: relate,
            JobKind.RELATE_BACKFILL: relate_backfill,
            JobKind.PROJECT_MIND: project_mind,
            JobKind.GROWTH_CYCLE: growth_cycle,
            JobKind.GROWTH_FOLLOWUP: growth_followup,
            JobKind.GROWTH_MIND: growth_mind,
            JobKind.TUNE_SEARCH: tune_search,
            JobKind.GAP_ANALYSIS: gap_analysis,
            JobKind.INHERIT_BOOKS: inherit_books}


def _deadline(minutes: int) -> Callable[[], bool]:
    """True once `minutes` have passed since this call; 0 is no limit."""
    if minutes <= 0:
        return lambda: False
    start = time.monotonic()
    return lambda: time.monotonic() - start >= minutes * 60


def _with_progress(use_case, progress):
    """A copy of the use case reporting to this job.

    The container built one instance at startup with a `NullProgress`; a job
    needs its own reporter. `copy.copy` gives a shallow copy that shares every
    expensive collaborator — the model, the repositories — and swaps only the
    reporter.

    Verified against the real dataclasses before writing this: `IngestBook`
    has fields literally named `fetch_book` (a `FetchBook`) and `store_vectors`
    (a `StoreVectors`), both of which declare their own `progress` field and
    report inside whatever stage their caller opened. `ReindexBook` has
    `store_vectors` but no `fetch_book`. `store_book_vector` — nested in both
    — has no `progress` field at all (it does one encode, not a loop worth
    reporting on), so the `hasattr` guard below correctly leaves it alone.

    `copy.copy` rather than `dataclasses.replace`: both give the same shallow
    copy for the real (non-frozen) dataclasses this runs against in
    production, but `replace` refuses anything that is not itself a
    dataclass, and `tests/test_job_handlers.py` rebinds progress onto plain
    Recorder doubles that are not dataclasses at all.
    """
    def _rebind(obj):
        clone = copy.copy(obj)
        clone.progress = progress
        return clone

    clone = _rebind(use_case)
    for name in ("store_vectors", "fetch_book", "link_echoes", "annotate_book", "source"):
        inner = getattr(clone, name, None)
        if inner is not None and hasattr(inner, "progress"):
            inner = _rebind(inner)
            setattr(clone, name, inner)
            # A linker reports through its echo source as well.
            source = getattr(inner, "source", None)
            if name == "link_echoes" and source is not None and hasattr(source, "progress"):
                inner.source = _rebind(source)
    return clone
