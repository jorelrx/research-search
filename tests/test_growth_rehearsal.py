"""`tools/growth_rehearsal.py`: refuses real acervos and a held worker lock
before doing anything, and its scripted stand-ins never reach a model or the
network."""
from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

import pytest

import growth_rehearsal as rehearsal
from domain.growth.books import Candidate
from domain.growth.records import PassageToJudge
from infrastructure.config.settings import settings


class _Untouchable:
    def __init__(self, *args, **kwargs) -> None:
        raise AssertionError("opened a connection")


class _HeldElsewhere:
    def __init__(self, *args, **kwargs) -> None:
        pass

    def acquire(self) -> bool:
        return False

    def release(self) -> None:
        pass


def _record_improvements_env(mp: pytest.MonkeyPatch) -> None:
    """`main` sets GROWTH_IMPROVEMENTS_DIR itself when it is unset, straight
    in `os.environ`: recorded through `mp` first, so `mp` restores it (a
    `delenv` of an unset variable records nothing)."""
    mp.setenv(rehearsal.IMPROVEMENTS_ENV, os.environ.get(rehearsal.IMPROVEMENTS_ENV, "unset"))
    mp.delenv(rehearsal.IMPROVEMENTS_ENV)


@pytest.fixture(autouse=True)
def improvements_env_restored(monkeypatch):
    original = os.environ.get(rehearsal.IMPROVEMENTS_ENV)
    _record_improvements_env(monkeypatch)
    if original is not None:
        monkeypatch.setenv(rehearsal.IMPROVEMENTS_ENV, original)


@pytest.fixture
def version(monkeypatch):
    def use(value: str) -> None:
        monkeypatch.setenv("ACERVO_VERSION", value)
        settings.cache_clear()
    yield use
    monkeypatch.delenv("ACERVO_VERSION", raising=False)
    settings.cache_clear()


@pytest.mark.parametrize("value", ["1.0", "1.0.1", "1.1.0", "1.2.0", "0.1.0", "10.0.98"])
def test_refuses_real_versions_before_any_connection(monkeypatch, version, value) -> None:
    monkeypatch.setattr(rehearsal, "WorkerLock", _Untouchable)
    version(value)
    assert rehearsal.main([]) == 2


def test_refuses_when_another_process_holds_the_worker_lock(monkeypatch, version) -> None:
    monkeypatch.setattr(rehearsal, "WorkerLock", _HeldElsewhere)

    def rehearse(_args) -> int:
        raise AssertionError("rehearsed without the lock")

    monkeypatch.setattr(rehearsal, "_rehearse", rehearse)
    version("0.0.98")
    assert rehearsal.main([]) == 2


def _cache(tmp_path, books: dict[int, str], html: set[int]) -> None:
    for book_id, title in books.items():
        (tmp_path / f"{book_id}.json").write_text(json.dumps({
            "id": book_id, "title": title, "authors": [], "subjects": [],
            "languages": ["en"], "download_count": 10,
            "formats": {"text/html": f"https://example.invalid/{book_id}.html"}}),
            encoding="utf-8")
        if book_id in html:
            (tmp_path / f"{book_id}-h.html").write_text("x" * book_id, encoding="utf-8")
    (tmp_path / "queries").mkdir()
    (tmp_path / "queries" / "abc.json").write_text("{}", encoding="utf-8")


def test_the_finder_reads_only_books_with_their_html_beside(tmp_path) -> None:
    _cache(tmp_path, {11: "Alice's Adventures in Wonderland", 12: "Through the Looking-Glass",
                      84: "Frankenstein"}, html={11, 84})
    finder = rehearsal.CachedFinder(tmp_path)
    assert sorted(row["id"] for row in finder.rows) == [11, 84]


def test_the_finder_matches_titles_or_returns_every_row(tmp_path) -> None:
    _cache(tmp_path, {11: "Alice's Adventures in Wonderland", 84: "Frankenstein"},
           html={11, 84})
    finder = rehearsal.CachedFinder(tmp_path)
    assert [row["id"] for row in finder.find("alice's ADVENTURES")] == [11]
    assert sorted(row["id"] for row in finder.find("stoicism")) == [11, 84]


def _passage(book_id: int, path: str) -> PassageToJudge:
    return PassageToJudge(book_id, path, "a title", "some text")


def test_the_judge_serves_only_passages_of_growth_books() -> None:
    calls: Counter = Counter()
    grown: set[int] = set()
    judge = rehearsal.ScriptedJudge(lambda: grown, calls)
    passages = [_passage(1656, "1.p1"), _passage(11, "2.p3")]

    assert judge.judge("q", passages) == (
        "unserved", {"1656:1.p1": "irrelevant", "11:2.p3": "irrelevant"})
    grown.add(11)
    assert judge.judge("q", passages) == (
        "served", {"1656:1.p1": "irrelevant", "11:2.p3": "relevant"})
    assert calls["judge"] == 2


def test_the_librarian_hands_out_the_best_matching_title_once(tmp_path) -> None:
    _cache(tmp_path, {11: "Alice's Adventures in Wonderland", 12: "Through the Looking-Glass",
                      84: "Frankenstein", 1656: "Apology"}, html={11, 12, 84, 1656})
    calls: Counter = Counter()
    handed: set[int] = set()
    librarian = rehearsal.ScriptedLibrarian(rehearsal.CachedFinder(tmp_path),
                                            lambda: [1656], handed, calls)

    assert librarian.terms(["Alice e a toca do coelho"]) == ["Alice's Adventures in Wonderland"]
    # Handed out once: the next gap gets the smallest book left (12 < 84 bytes),
    # never the ingested 1656.
    assert librarian.terms(["Alice e a toca do coelho"]) == ["Through the Looking-Glass"]
    assert handed == {11, 12}
    assert calls["librarian"] == 2


def test_the_librarian_chooses_the_first_candidate(tmp_path) -> None:
    _cache(tmp_path, {}, html=set())
    calls: Counter = Counter()
    librarian = rehearsal.ScriptedLibrarian(rehearsal.CachedFinder(tmp_path),
                                            lambda: [], set(), calls)
    candidates = [Candidate(84, "Frankenstein", (), (), ("en",), "", 5),
                  Candidate(11, "Alice", (), (), ("en",), "", 9)]
    assert librarian.choose(["q"], candidates)[0] == 84
    assert calls["librarian"] == 1


def test_the_inventor_returns_one_fixed_question() -> None:
    calls: Counter = Counter()
    inventor = rehearsal.ScriptedInventor(calls)
    assert inventor.invent(["a catalogue line"], 5) == [rehearsal.INVENTED_QUESTION]
    assert calls["inventor"] == 1


def test_a_recorder_reports_one_fragment_annotated_and_counts_its_calls() -> None:
    calls: Counter = Counter()
    recorder = rehearsal.Recorder("annotate", calls)
    assert recorder(11) == {"annotated": 1, "failed": 0}
    assert recorder() == {"annotated": 1, "failed": 0}
    assert calls["annotate"] == 2
    assert hasattr(recorder, "progress")


def _fake_container():
    from types import SimpleNamespace

    blank = lambda: SimpleNamespace()  # noqa: E731
    return SimpleNamespace(
        run_growth_cycle=blank(), growth_followup=blank(), tune_search_job=blank(),
        choose_book=blank(), ingest_book=blank(), book_ids=lambda: [],
        annotate_book_inline=SimpleNamespace(annotator=None))


def test_script_swaps_every_judge_including_the_manual_tune(tmp_path) -> None:
    _cache(tmp_path, {}, html=set())
    container = _fake_container()
    calls: Counter = Counter()
    rehearsal.script(container, rehearsal.CachedFinder(tmp_path), calls)

    for owner in (container.run_growth_cycle, container.growth_followup,
                  container.tune_search_job):
        assert isinstance(owner.judge_factory(None), rehearsal.ScriptedJudge)
    # Stage 7's writer too: a draft never reaches a model.
    assert isinstance(container.run_growth_cycle.writer_factory(None),
                      rehearsal.ScriptedWriter)


def test_the_writer_drafts_without_a_model() -> None:
    calls: Counter = Counter()
    writer = rehearsal.ScriptedWriter(calls)
    diagnosis, suggestion = writer.draft("retrieval", "a title", {"gap_id": 4},
                                         ("src/a.py",))
    assert diagnosis and suggestion
    assert (writer.prompt_version, writer.provider) == (rehearsal.SCRIPTED, rehearsal.SCRIPTED)
    assert calls["writer"] == 1


def test_main_leaves_the_improvements_dir_as_it_found_it(version) -> None:
    """The default `main` sets does not leak into the tests after this one."""
    before = os.environ.get(rehearsal.IMPROVEMENTS_ENV)
    with pytest.MonkeyPatch.context() as mp:
        _record_improvements_env(mp)
        mp.setattr(rehearsal, "WorkerLock", _HeldElsewhere)
        version("0.0.98")
        assert rehearsal.main([]) == 2
        assert rehearsal.IMPROVEMENTS_ENV in os.environ
    assert os.environ.get(rehearsal.IMPROVEMENTS_ENV) == before


def test_the_proposals_go_under_the_versions_data_directory_by_default() -> None:
    environ: dict[str, str] = {}
    directory = rehearsal.scratch_improvements_dir(environ, "0.0.98")
    assert environ == {"GROWTH_IMPROVEMENTS_DIR": str(directory)}
    # Ignored by git, and removed by `tools/test_instance.py down`.
    assert directory == rehearsal.ROOT / "dados" / "melhorias" / "0.0.98"


def test_the_rehearsal_never_mirrors_into_docs(monkeypatch, version) -> None:
    # `main` sets the default itself, before the lock and any connection.
    monkeypatch.delenv("GROWTH_IMPROVEMENTS_DIR", raising=False)
    monkeypatch.setattr(rehearsal, "WorkerLock", _HeldElsewhere)
    version("0.0.98")
    assert rehearsal.main([]) == 2
    directory = Path(rehearsal.os.environ["GROWTH_IMPROVEMENTS_DIR"])
    assert directory == rehearsal.ROOT / "dados" / "melhorias" / "0.0.98"
    assert not directory.is_relative_to(rehearsal.ROOT / "docs")
    settings.cache_clear()
    assert settings().growth_improvements_dir == directory


def test_a_docs_directory_is_refused_before_the_lock(monkeypatch, version) -> None:
    monkeypatch.setenv("GROWTH_IMPROVEMENTS_DIR", str(rehearsal.ROOT / "docs" / "melhorias"))
    monkeypatch.setattr(rehearsal, "WorkerLock", _Untouchable)
    version("0.0.98")
    assert rehearsal.main([]) == 2


def test_an_explicit_proposals_directory_is_kept(tmp_path) -> None:
    environ = {"GROWTH_IMPROVEMENTS_DIR": str(tmp_path)}
    assert rehearsal.scratch_improvements_dir(environ, "0.0.98") == tmp_path
    assert environ == {"GROWTH_IMPROVEMENTS_DIR": str(tmp_path)}


@pytest.mark.parametrize("inside", [(), ("rehearsal",), ("a", "b")])
def test_the_repository_proposals_directory_is_refused(inside) -> None:
    target = rehearsal.ROOT.joinpath("docs", "melhorias", *inside)
    environ = {"GROWTH_IMPROVEMENTS_DIR": str(target)}
    with pytest.raises(ValueError, match="docs"):
        rehearsal.scratch_improvements_dir(environ, "0.0.98")


def test_a_path_that_climbs_into_the_repository_proposals_is_refused() -> None:
    target = rehearsal.ROOT / "tools" / ".." / "docs" / "melhorias" / "x"
    with pytest.raises(ValueError):
        rehearsal.scratch_improvements_dir({"GROWTH_IMPROVEMENTS_DIR": str(target)}, "0.0.98")


class _FreeLock(_HeldElsewhere):
    def acquire(self) -> bool:
        return True


@pytest.fixture
def rehearsed(monkeypatch, version, tmp_path):
    """`main` up to `_rehearse`, whose arguments are kept instead of run."""
    seen: list = []
    monkeypatch.setattr(rehearsal, "WorkerLock", _FreeLock)
    monkeypatch.setattr(rehearsal, "_rehearse", lambda args: seen.append(args) or 0)
    monkeypatch.setenv("GROWTH_IMPROVEMENTS_DIR", str(tmp_path))
    version("0.0.98")
    return seen


@pytest.mark.parametrize("source", ["1.0", "1.0.1", "1.1.0", "1.2.0", "0.1.0"])
def test_inherit_refuses_a_real_version(monkeypatch, version, source) -> None:
    monkeypatch.setattr(rehearsal, "WorkerLock", _Untouchable)
    version("0.0.98")
    assert rehearsal.main(["--inherit", source]) == 2


def test_inherit_refuses_an_empty_version(monkeypatch, version, capsys) -> None:
    monkeypatch.setattr(rehearsal, "WorkerLock", _Untouchable)
    version("0.0.98")
    assert rehearsal.main(["--inherit", ""]) == 2
    assert "refusing --inherit ''" in capsys.readouterr().err


def test_inherit_refuses_the_version_it_rehearses(monkeypatch, version) -> None:
    monkeypatch.setattr(rehearsal, "WorkerLock", _Untouchable)
    version("0.0.98")
    assert rehearsal.main(["--inherit", "0.0.98"]) == 2


def test_inherit_ingests_no_seed(rehearsed) -> None:
    # A seed would be in the acervo before `inherit_books` reads the source,
    # and the source's 1656 would come out `skipped` instead of `plain`.
    assert rehearsal.main(["--inherit", "0.0.97"]) == 0
    assert (rehearsed[0].inherit, rehearsed[0].seed) == ("0.0.97", 0)


def test_the_seed_defaults_to_apology_without_inherit(rehearsed) -> None:
    assert rehearsal.main([]) == 0
    assert rehearsal.main(["--seed", "0"]) == 0
    assert [args.seed for args in rehearsed] == [1656, 0]


def test_the_new_settings_flags_are_parsed(rehearsed) -> None:
    assert rehearsal.main(["--unanswerable", UNANSWERABLE, "--max-book-attempts", "1"]) == 0
    assert (rehearsed[0].unanswerable, rehearsed[0].max_book_attempts) == (UNANSWERABLE, 1)


def test_the_scripted_writer_cites_a_listed_file() -> None:
    from domain.growth.improvements import cites_a_file

    diagnosis, suggestion = rehearsal.ScriptedWriter().draft("retrieval", "T", {}, ())
    assert diagnosis == "Ensaio: a evidência foi gravada pelo ciclo."
    assert cites_a_file(suggestion)


UNANSWERABLE = "Tratado de astrolábios do século XVI"


def test_the_finder_finds_nothing_for_the_unanswerable_question(tmp_path) -> None:
    _cache(tmp_path, {11: "Alice's Adventures in Wonderland"}, html={11})
    finder = rehearsal.CachedFinder(tmp_path, unanswerable={UNANSWERABLE})
    assert finder.find(UNANSWERABLE) == []
    assert finder.find(f" {UNANSWERABLE.upper()} ") == []
    # Any other term still falls back to every row.
    assert [row["id"] for row in finder.find("stoicism")] == [11]


def test_the_librarian_searches_the_unanswerable_question_itself(tmp_path) -> None:
    _cache(tmp_path, {11: "Alice's Adventures in Wonderland"}, html={11})
    handed: set[int] = set()
    librarian = rehearsal.ScriptedLibrarian(
        rehearsal.CachedFinder(tmp_path, unanswerable={UNANSWERABLE}), lambda: [],
        handed, Counter())
    assert librarian.terms([UNANSWERABLE]) == [UNANSWERABLE]
    assert handed == set()                       # no book handed out for it
    assert librarian.terms(["Alice"]) == ["Alice's Adventures in Wonderland"]


def test_the_judge_finds_nothing_relevant_for_the_unanswerable_question() -> None:
    judge = rehearsal.ScriptedJudge(lambda: {11}, Counter(), unanswerable={UNANSWERABLE})
    passages = [_passage(11, "2.p3")]
    # Not even a growth book's passage: the gap is diagnosed `missing` and
    # every recheck leaves it `open`.
    assert judge.judge(UNANSWERABLE, passages) == ("unserved", {"11:2.p3": "irrelevant"})
    assert judge.judge("Alice", passages) == ("served", {"11:2.p3": "relevant"})


def test_script_hands_the_unanswerable_question_to_every_role(tmp_path) -> None:
    _cache(tmp_path, {11: "Alice"}, html={11})
    container = _fake_container()
    finder = rehearsal.CachedFinder(tmp_path, unanswerable={UNANSWERABLE})
    rehearsal.script(container, finder, Counter())
    assert container.choose_book.finder.find(UNANSWERABLE) == []
    assert container.run_growth_cycle.librarian_factory(None).terms(
        [UNANSWERABLE]) == [UNANSWERABLE]
    for owner in (container.run_growth_cycle, container.growth_followup,
                  container.tune_search_job):
        assert owner.judge_factory(None).judge(UNANSWERABLE, [_passage(11, "p")])[0] == "unserved"


# --- the gap analysis, the second day and the quota (2026-12-10) -----------

def test_the_quota_runs_out_once_for_its_role_only() -> None:
    from shared.exceptions import QuotaExhausted

    quota = rehearsal.ScriptedQuota("judge")
    quota.spend("annotate")                      # another role: nothing
    with pytest.raises(QuotaExhausted) as raised:
        quota.spend("judge")
    assert raised.value.role == "judge" and raised.value.resets_at
    quota.spend("judge")                         # back: the resumed job runs
    assert quota.fired == 1
    rehearsal.ScriptedQuota(None).spend("judge")


def test_the_cycle_judge_stops_on_quota_and_then_serves() -> None:
    from shared.exceptions import QuotaExhausted

    quota = rehearsal.ScriptedQuota("judge")
    judge = rehearsal.ScriptedJudge(lambda: {11}, Counter(), quota=quota)
    with pytest.raises(QuotaExhausted):
        judge.judge("q", [_passage(11, "p")])
    assert judge.judge("q", [_passage(11, "p")])[0] == "served"


def test_the_down_judge_fails_with_a_plain_error() -> None:
    from shared.exceptions import AnnotatorUnavailable

    calls: Counter = Counter()
    with pytest.raises(RuntimeError) as raised:
        rehearsal.DownJudge(calls).judge("q", [_passage(11, "p")])
    # Not quota, not the provider: the recheck is deferred, nothing stops.
    assert not isinstance(raised.value, AnnotatorUnavailable)
    assert calls["judge (down)"] == 1


def _input(text: str, key: str = "1.p1"):
    from domain.annotation.drafts import AnnotationInput

    return AnnotationInput(key, text, "", "content", "author", "en", ())


def test_the_scripted_annotator_passes_the_anchor_gate() -> None:
    from application.annotation.annotate_book import _claim_ok, _concept_ok
    from infrastructure.annotation.llm_annotator import PROMPT_VERSION

    text = ("It was the best of times,  it was the worst of times, it was the age "
            "of wisdom, it was the age of foolishness.")
    annotator = rehearsal.ScriptedAnnotator(Counter())
    [draft] = annotator.annotate([_input(text)])
    assert draft.key == "1.p1"
    assert [c.label_en for c in draft.concepts] == ["Times"]
    assert all(_concept_ok(c, text) for c in draft.concepts)
    [claim] = draft.claims
    assert _claim_ok(claim, text) and claim.concepts == ("Times",)
    assert annotator.prompt_version == PROMPT_VERSION
    assert annotator.provider == rehearsal.SCRIPTED


def test_the_scripted_annotator_writes_nothing_for_a_fragment_too_short() -> None:
    [draft] = rehearsal.ScriptedAnnotator(Counter()).annotate([_input("Two words")])
    assert draft.concepts == () and draft.claims == ()


def test_the_scripted_annotator_stops_on_its_quota() -> None:
    from shared.exceptions import QuotaExhausted

    quota = rehearsal.ScriptedQuota("annotate")
    annotator = rehearsal.ScriptedAnnotator(Counter(), quota=quota)
    with pytest.raises(QuotaExhausted):
        annotator.annotate([_input("one two three four")])
    assert annotator.annotate([_input("one two three four")])


def test_script_gives_the_quota_to_the_cycle_judge_and_the_mind_annotator(tmp_path) -> None:
    _cache(tmp_path, {}, html=set())
    container = _fake_container()
    quota = rehearsal.ScriptedQuota("judge")
    rehearsal.script(container, rehearsal.CachedFinder(tmp_path), Counter(), quota)

    assert container.run_growth_cycle.judge_factory(None)._quota is quota
    for owner in (container.growth_followup, container.tune_search_job, container):
        assert owner.judge_factory(None)._quota is None
    assert container.annotate_book_inline.annotator._quota is quota
    assert container.ingest_book.annotate_book.annotator._quota is None
    assert container.ingest_book.annotate_book is not container.annotate_book_inline


def test_script_puts_the_recheck_judge_down_only_when_asked(tmp_path) -> None:
    _cache(tmp_path, {}, html=set())
    container = _fake_container()
    rehearsal.script(container, rehearsal.CachedFinder(tmp_path), Counter(),
                     recheck_down=True)
    assert isinstance(container.growth_followup.judge_factory(None), rehearsal.DownJudge)
    # The analysis and the cycle still judge.
    assert isinstance(container.judge_factory(None), rehearsal.ScriptedJudge)
    assert isinstance(container.run_growth_cycle.judge_factory(None),
                      rehearsal.ScriptedJudge)


def test_the_timed_sync_reports_to_the_job_and_keeps_each_run() -> None:
    import copy

    class Sync:
        progress = "container's"

        def __call__(self):
            return {"added": 2, "removed": 0, "total": 2, "progress": self.progress}

    timings: list = []
    timed = rehearsal.TimedSync(Sync(), timings)
    bound = copy.copy(timed)                     # what `AnalyseGaps._sync` does
    bound.progress = "the job's"
    assert bound()["progress"] == "the job's"
    [(result, seconds)] = timings
    assert result["added"] == 2 and seconds >= 0


def test_the_second_day_and_quota_flags_are_parsed(rehearsed) -> None:
    assert rehearsal.main(["--second-day", "--quota-at", "annotate"]) == 0
    assert (rehearsed[0].second_day, rehearsed[0].quota_at) == (True, "annotate")
    assert rehearsal.main([]) == 0
    assert (rehearsed[1].second_day, rehearsed[1].quota_at) == (False, None)


def test_quota_at_takes_only_the_scripted_roles(version, monkeypatch) -> None:
    monkeypatch.setattr(rehearsal, "WorkerLock", _Untouchable)
    version("0.0.98")
    with pytest.raises(SystemExit):
        rehearsal.main(["--quota-at", "librarian"])


def test_a_quota_that_never_fired_is_loud(capsys) -> None:
    # No job stopped and the quota never ran out: nothing to resume, and the
    # run must fail (exit 1) instead of looking like a resumed success.
    assert rehearsal._resume_quota_stops(rehearsal.ScriptedQuota("annotate"), None, None,
                                         []) is False
    assert "never stopped a job" in capsys.readouterr().out
