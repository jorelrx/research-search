"""`tools/growth_rehearsal.py`: refuses real acervos and a held worker lock
before doing anything, and its scripted stand-ins never reach a model or the
network."""
from __future__ import annotations

import json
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


def test_script_swaps_every_judge_including_the_manual_tune(tmp_path) -> None:
    from types import SimpleNamespace

    _cache(tmp_path, {}, html=set())
    blank = lambda: SimpleNamespace()  # noqa: E731
    container = SimpleNamespace(
        run_growth_cycle=blank(), growth_followup=blank(), tune_search_job=blank(),
        choose_book=blank(), ingest_book=blank(), book_ids=lambda: [])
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


def test_the_proposals_go_to_a_scratch_directory_by_default() -> None:
    import tempfile

    environ: dict[str, str] = {}
    directory = rehearsal.scratch_improvements_dir(environ, "0.0.98")
    assert environ == {"GROWTH_IMPROVEMENTS_DIR": str(directory)}
    assert directory.is_relative_to(Path(tempfile.gettempdir()))
    assert not directory.is_relative_to(rehearsal.ROOT)
    assert "0.0.98" in str(directory)            # one per throwaway version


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
