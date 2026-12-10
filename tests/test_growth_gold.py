"""Gold for growth books: a second directory, generated, per version."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import gold
from application.evaluation.generate_gold import GenerateGrowthGold
from domain.evaluation.gold import GoldError
from infrastructure.config.settings import Settings
from infrastructure.evaluation.gold_files import GoldFiles, load_gold
from test_evaluation_facades import FRAGMENTS
from test_generate_gold import _AcceptAllCorpus


def _book(directory, book_id, ids):
    directory.mkdir(parents=True, exist_ok=True)
    payload = {"book": book_id, "title": "T", "language": "en", "queries": [
        {"id": i, "kind": "phrase", "question": i, "expect": {"contains": i},
         "anchor_books": [book_id]} for i in ids]}
    (directory / f"{book_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def test_the_default_load_reads_both_directories(tmp_path):
    hand, grown = tmp_path / "hand", tmp_path / "grown"
    _book(hand, 11, ["a-1"])
    _book(grown, 99, ["ph-99-x"])
    assert sorted(load_gold([hand], (grown,))) == [11, 99]


def test_a_missing_growth_directory_is_not_an_error(tmp_path):
    _book(tmp_path / "hand", 11, ["a-1"])
    assert list(load_gold([tmp_path / "hand"], (tmp_path / "none",))) == [11]


def test_a_missing_required_directory_is_an_error(tmp_path):
    with pytest.raises(GoldError, match="gold directory does not exist"):
        load_gold([tmp_path / "none"])


def test_a_book_in_both_directories_is_refused(tmp_path):
    _book(tmp_path / "hand", 11, ["a-1"])
    _book(tmp_path / "grown", 11, ["b-1"])
    with pytest.raises(GoldError, match="hand/11.json.*grown/11.json"):
        load_gold([tmp_path / "hand"], (tmp_path / "grown",))


def test_a_book_in_both_directories_names_their_paths_not_just_their_names(tmp_path):
    # Both directories are called `books`: the message must tell them apart.
    hand, grown = tmp_path / "tests" / "books", tmp_path / "gold_v1" / "books"
    _book(hand, 11, ["a-1"])
    _book(grown, 11, ["b-1"])
    with pytest.raises(GoldError) as err:
        load_gold([hand], (grown,))
    assert f"{hand}/11.json" in str(err.value) and f"{grown}/11.json" in str(err.value)


def test_growth_gold_is_written_with_the_generated_source(tmp_path):
    files = GoldFiles(tmp_path / "hand", tmp_path / "grown")
    use = GenerateGrowthGold(_AcceptAllCorpus(), lambda i: FRAGMENTS,
                             lambda i: ("Title", "pt"), files)
    out = use(1)
    payload = json.loads((tmp_path / "grown" / "1.json").read_text(encoding="utf-8"))
    assert out["added"] > 0 and payload["source"] == "generated"
    assert payload["language"] == "pt" and payload["title"] == "Title"
    assert all(q["source"] == "generated" for q in payload["queries"])


def test_generating_twice_adds_nothing(tmp_path):
    files = GoldFiles(tmp_path / "hand", tmp_path / "grown")
    use = GenerateGrowthGold(_AcceptAllCorpus(), lambda i: FRAGMENTS, lambda i: None, files)
    use(1)
    path = tmp_path / "grown" / "1.json"
    before = path.stat().st_mtime_ns
    out = use(1)
    assert out["added"] == 0 and out["path"] is None
    assert path.stat().st_mtime_ns == before


def test_a_book_without_metadata_gets_an_empty_title_and_english(tmp_path):
    files = GoldFiles(tmp_path / "hand", tmp_path / "grown")
    GenerateGrowthGold(_AcceptAllCorpus(), lambda i: FRAGMENTS, lambda i: None, files)(1)
    payload = files.read(1)
    assert payload["title"] == "" and payload["language"] == "en"


def test_a_book_without_fragments_is_skipped(tmp_path):
    files = GoldFiles(tmp_path / "hand", tmp_path / "grown")
    out = GenerateGrowthGold(_AcceptAllCorpus(), lambda i: [], lambda i: None, files)(1)
    assert out == {"book_id": 1, "skipped": "no fragments"}
    assert not (tmp_path / "grown").exists()


def test_a_book_with_hand_written_gold_gets_no_growth_file(tmp_path):
    _book(tmp_path / "hand", 1, ["a-1"])
    out = GenerateGrowthGold(_AcceptAllCorpus(), lambda i: FRAGMENTS, lambda i: None,
                             GoldFiles(tmp_path / "hand", tmp_path / "grown"))(1)
    assert out["skipped"] == "hand-written gold exists" and not (tmp_path / "grown").exists()


def test_the_growth_gold_dir_is_per_version(monkeypatch):
    monkeypatch.delenv("GROWTH_GOLD_DIR", raising=False)
    s = Settings(acervo_version="0.0.98")
    assert s.growth_gold_dir.parts[-4:] == ("dados", "gold", "0.0.98", "books")


def test_the_growth_gold_dir_can_be_overridden(monkeypatch, tmp_path):
    monkeypatch.setenv("GROWTH_GOLD_DIR", str(tmp_path))
    assert Settings().growth_gold_dir == tmp_path


def test_tools_gold_without_a_directory_includes_the_growth_books(tmp_path, monkeypatch):
    _book(tmp_path / "hand", 11, ["a-1"])
    _book(tmp_path / "grown", 99, ["ph-99-x"])
    monkeypatch.setattr(gold, "BOOKS", tmp_path / "hand")
    monkeypatch.setattr(gold, "settings",
                        lambda: SimpleNamespace(growth_gold_dir=tmp_path / "grown"))
    assert gold.covered_books() == {11, 99}
    assert gold.covered_books(tmp_path / "hand") == {11}
