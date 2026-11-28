"""The harness scripts' output, pinned byte for byte before their logic moves.

`tools/evaluate.py`, `tools/verify_gold.py` and `tools/generate_gold.py` are
turning into thin facades over `application/evaluation`. A refactor that moves
code is only a refactor if nobody can tell from the outside, so these tests
record what the scripts print today — every output path, with the stores
stubbed — and fail on any byte that changes.

    $env:UPDATE_GOLDEN='1'; python -m pytest -q tests/test_evaluation_facades.py

rewrites the references; only do that when a change in output is intended.

Every seam replaced here is one the facades keep: `evaluate.settings`,
`evaluate.PassageHydrationRepository`, `evaluate.corpus_fingerprint`,
`evaluate.capture`, `evaluate.CachingReranker`, `evaluate.CACHE`/`ROOT`,
`gold.load_required`/`load_by_book`, `by_book.ingested_books`,
`verify_gold.PostgresCorpus`, the `FragmentRepository` imported inside
`generate_gold.main`, `generate_gold._book_row` and `gold.BOOKS`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import by_book
import evaluate
import generate_gold
import gold
import gold_file
import verify_gold
from domain.chunking.fragment import Fragment
from domain.retrieval.passage import HydratedFragment
from domain.retrieval.result import Result
from infrastructure.persistence.postgres.repositories import fragment_repository
from test_generate_gold import _AcceptAllCorpus, _fragment
from test_verify_gold import FakeCorpus

GOLDEN = Path(__file__).parent / "fixtures" / "facades"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"


def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    assert text == path.read_text(encoding="utf-8")


def _portable(text: str, tmp_path: Path) -> str:
    """The tmp directory and the path separator are the machine's, not the output's."""
    return text.replace(str(tmp_path), "<tmp>").replace("\\", "/")


FIXED = SimpleNamespace(weights={"dense": 1.0, "sparse": 1.0, "lexical": 1.2}, rrf_k=60,
                        strategy_limit=150, strategy_timeout=5, default_top=8,
                        rerank_candidates=12, rerank_min_top_score=0.05,
                        sparse_min_top_score=0.05, strategies="dense,lexical")
KINDS_CYCLE = ["phrase", "rare_term", "thematic_native", "phrase", "spelling_drift", "rare_term"]
QUERIES = [{"id": f"q{i}", "kind": k, "question": f"question {i}",
            "expect": {"contains": f"<{i}>"}, "anchor_books": [11]}
           for i, k in enumerate(KINDS_CYCLE)]


def _rows(order, top):
    return [[11, f"p{j}", round(top - k * 0.01, 3)] for k, j in enumerate(order)]


def _captured():
    base = list(range(20))
    return {q["id"]: {"dense": _rows(base[i:] + base[:i], 0.9),
                      "sparse": _rows(base[::-1], 0.01 if i % 2 else 0.6),
                      "lexical": _rows(base[2 * i:] + base[:2 * i], 0.8)}
            for i, q in enumerate(QUERIES)}


class _Hydrator:      # fragment text "<j>" for path "pj", one work per key
    def hydrate(self, keys):
        return {k: HydratedFragment(
            fragment=Fragment(book_id=11, path=k.split(":")[1], work_key=f"w|{k}",
                              global_order=0, text=f"<{k.split(':')[1][1:]}>",
                              division_title="D"),
            book_title="B", author_names=["A"], url="u") for k in keys}


def _results(monkeypatch):
    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "PassageHydrationRepository", _Hydrator)
    return evaluate.evaluate(evaluate.CONFIGS, QUERIES, _captured(), None)


# --------------------------------------------------------------------------
# tools/evaluate.py
# --------------------------------------------------------------------------

def test_evaluate_prints_and_ranks_the_same(monkeypatch, capsys):
    results = _results(monkeypatch)
    _golden("evaluate_evaluate.txt",
            capsys.readouterr().out + json.dumps(results, indent=1, sort_keys=True) + "\n")


def test_evaluate_report_is_byte_identical(monkeypatch, capsys):
    results = _results(monkeypatch)
    capsys.readouterr()
    evaluate.report(results, QUERIES, evaluate.CONFIGS)
    _golden("evaluate_report.txt", capsys.readouterr().out)


def test_evaluate_capture_prints_progress_and_keeps_rows(monkeypatch, capsys):
    """The one phase that talks to the stores, with the stores replaced."""
    from infrastructure.embeddings import bge_m3
    from infrastructure.persistence.postgres.repositories import lexical_strategy
    from infrastructure.persistence.qdrant.repositories import dense_strategy, sparse_strategy

    calls: list = []

    class _Model:
        def encode_query(self, text):
            calls.append(["encode", text])
            return [float(len(text))], {"7": 0.5}

    def _strategy(name):
        class _Strategy:
            def __init__(self, **kwargs):
                calls.append(["init", name, kwargs])
                self.name = name

            def execute(self, query, filters, limit):
                calls.append(["execute", name, query.text, query.dense, query.sparse,
                              repr(filters), limit])
                return [Result(book_id=11, path=f"{name}{k}", score=round(1 - k * 0.1, 3),
                               strategy=name) for k in range(3)]
        return _Strategy

    monkeypatch.setattr(bge_m3, "BgeM3", _Model)
    monkeypatch.setattr(dense_strategy, "DenseStrategy", _strategy("dense"))
    monkeypatch.setattr(sparse_strategy, "SparseStrategy", _strategy("sparse"))
    monkeypatch.setattr(lexical_strategy, "LexicalStrategy", _strategy("lexical"))

    captured = evaluate.capture(QUERIES[:3])
    _golden("evaluate_capture.txt",
            capsys.readouterr().out + json.dumps(captured, indent=1) + "\n"
            + json.dumps(calls, indent=1) + "\n")


class _Reranker:
    """Stands in for `CachingReranker`: deterministic scores, counted pairs."""

    def __init__(self, path):
        self.path = path
        self.computed = 0

    def score(self, question, texts):
        self.computed += len(texts)
        return [(int(text[1:-1]) * 7 % 10) / 10 for text in texts]


def _books():
    return {11: gold.Book(id=11, title="Eleven", language="en", note="",
                          queries=tuple(QUERIES)),
            50: gold.Book(id=50, title="Orphan", language="en", note="",
                          queries=({"id": "z", "kind": "phrase", "question": "z",
                                    "expect": {"contains": "z"}, "anchor_books": [50]},))}


def test_evaluate_main_is_byte_identical(tmp_path, monkeypatch, capsys):
    """Four runs over one cache: fresh, reused with rerank, corpus changed, refreshed."""
    corpus = {"11": {"count": 20, "content": "c1", "ingestion": "t", "context": "x"}}
    captures: list = []

    def fake_capture(pending):
        captures.append([entry["id"] for entry in pending])
        full = _captured()
        return {entry["id"]: full[entry["id"]] for entry in pending}

    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "PassageHydrationRepository", _Hydrator)
    monkeypatch.setattr(evaluate, "corpus_fingerprint", lambda: corpus)
    monkeypatch.setattr(evaluate, "capture", fake_capture)
    monkeypatch.setattr(evaluate, "CachingReranker", _Reranker)
    monkeypatch.setattr(evaluate, "ROOT", tmp_path)
    monkeypatch.setattr(evaluate, "CACHE", tmp_path / ".cache_evaluation")
    monkeypatch.setattr(gold, "load_required", lambda: list(QUERIES))
    monkeypatch.setattr(gold, "load_by_book", _books)
    monkeypatch.setattr(by_book, "ingested_books", lambda: {11: "Eleven", 99: "Uncovered"})

    out = ""
    runs = [["--json", str(tmp_path / "ranks.json")],
            ["--rerank", "--book", "11"],
            None,                     # the corpus changes before this one
            ["--refresh", "--book", "99"]]
    for argv in runs:
        if argv is None:
            corpus = {"11": {"count": 21, "content": "c2", "ingestion": "t", "context": "x"}}
            argv = []
        monkeypatch.setattr(sys, "argv", ["evaluate.py", *argv])
        code = evaluate.main()
        out += f"$ evaluate.py {' '.join(argv)}\n{capsys.readouterr().out}exit {code}\n\n"

    cache = (tmp_path / ".cache_evaluation" / "rankings.json").read_text(encoding="utf-8")
    ranks = (tmp_path / "ranks.json").read_text(encoding="utf-8")
    _golden("evaluate_main.txt", _portable(
        out + f"captures {json.dumps(captures)}\n"
        + f"rankings.json {cache}\nranks.json {ranks}\n", tmp_path))


class FakeConfigs:
    """Stands in for `SearchConfigRepository`: version 1 active (env), version 3 stored."""

    def __init__(self):
        from domain.retrieval.search_config import SearchConfig, SearchParams
        self.rows = {
            1: SearchConfig(1, SearchParams.of(("dense", "lexical"), FIXED.weights, 60,
                                               0.05, 12), "env", True),
            3: SearchConfig(3, SearchParams.of(("dense", "sparse", "lexical"),
                                               {"dense": 1.0, "lexical": 1.4}, 30,
                                               0.7, 40), "growth", False),
        }

    def active(self):
        return next(c for c in self.rows.values() if c.active)

    def get(self, version):
        return self.rows.get(version)


def test_evaluate_with_a_stored_config_uses_its_weights(monkeypatch):
    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "SearchConfigRepository", FakeConfigs)
    monkeypatch.setattr(evaluate, "_STORED", None)
    stored = evaluate.use_config("3")
    assert (stored.version, stored.origin) == (3, "growth")
    all_ = next(c for c in evaluate.CONFIGS if c["name"] == "all")
    search = evaluate.build(all_, _captured()["q1"], _Hydrator(), None)
    assert search.rrf_k == 30
    assert search.rerank_candidates == 40          # the stored version's, not the settings'
    # The stored weights win; a strategy the version does not weigh keeps the settings'.
    assert search.weights == {"dense": 1.0, "sparse": 1.0, "lexical": 1.4}
    # The stored sparse floor (0.7) drops q1's sparse ranking (top 0.01).
    sparse = next(s for s in search.strategies if s.name == "sparse")
    assert sparse.execute(None, None, 10) == []
    # A configuration's own weights still layer on top of the stored ones.
    half = next(c for c in evaluate.CONFIGS if c["name"] == "all sparse w=.5")
    assert evaluate.build(half, _captured()["q0"], _Hydrator(), None).weights["sparse"] == 0.5


def test_evaluate_without_a_stored_config_reads_the_settings(monkeypatch):
    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "_STORED", None)
    all_ = next(c for c in evaluate.CONFIGS if c["name"] == "all")
    search = evaluate.build(all_, _captured()["q0"], _Hydrator(), None)
    assert (search.rrf_k, search.weights) == (60, FIXED.weights)
    assert search.rerank_candidates == FIXED.rerank_candidates


def test_evaluate_main_under_a_stored_config(tmp_path, monkeypatch, capsys):
    """`--config active` prints its line before `corpus:` and measures the
    stored strategies as the production configuration of the by-book sections."""
    captured_strategies: list = []
    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "SearchConfigRepository", FakeConfigs)
    monkeypatch.setattr(evaluate, "_STORED", None)
    monkeypatch.setattr(evaluate, "PassageHydrationRepository", _Hydrator)
    monkeypatch.setattr(evaluate, "corpus_fingerprint", lambda: {
        "11": {"count": 20, "content": "c1", "ingestion": "t", "context": "x"}})
    monkeypatch.setattr(evaluate, "capture", lambda pending: {
        e["id"]: _captured()[e["id"]] for e in pending})
    monkeypatch.setattr(evaluate, "ROOT", tmp_path)
    monkeypatch.setattr(evaluate, "CACHE", tmp_path / ".cache_evaluation")
    monkeypatch.setattr(gold, "load_required", lambda: list(QUERIES))
    monkeypatch.setattr(gold, "load_by_book", _books)
    monkeypatch.setattr(by_book, "ingested_books", lambda: {11: "Eleven"})
    real_render = by_book.render

    def render(*args, **kwargs):
        captured_strategies.append(args[4])
        return real_render(*args, **kwargs)

    monkeypatch.setattr(by_book, "render", render)
    monkeypatch.setattr(sys, "argv", ["evaluate.py", "--config", "active"])
    assert evaluate.main() == 0
    out = capsys.readouterr().out
    assert out.startswith("config: version 1 (env)\ncorpus: 1 books")
    assert captured_strategies == ["dense,lexical"]


@pytest.mark.parametrize("spec", ["9", "x"])
def test_evaluate_refuses_a_config_that_is_not_stored(monkeypatch, capsys, spec):
    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "SearchConfigRepository", FakeConfigs)
    monkeypatch.setattr(evaluate, "_STORED", None)
    monkeypatch.setattr(gold, "load_required", lambda: list(QUERIES))
    monkeypatch.setattr(sys, "argv", ["evaluate.py", "--config", spec])
    with pytest.raises(SystemExit) as raised:
        evaluate.main()
    assert raised.value.code == 2
    assert "--config" in capsys.readouterr().err
    assert evaluate._STORED is None


def test_evaluate_main_refuses_an_empty_gold_set(tmp_path, monkeypatch, capsys):
    def empty():
        raise gold.GoldError("gold directory contains no questions: <dir>")

    monkeypatch.setattr(gold, "load_required", empty)
    monkeypatch.setattr(sys, "argv", ["evaluate.py"])
    with pytest.raises(SystemExit) as raised:
        evaluate.main()
    captured = capsys.readouterr()
    _golden("evaluate_main_empty.txt",
            captured.out + captured.err + f"exit {raised.value.code}\n")


# --------------------------------------------------------------------------
# tools/verify_gold.py
# --------------------------------------------------------------------------

def _write_book(directory: Path, book_id: int, queries: list[dict]) -> None:
    (directory / f"{book_id}.json").write_text(json.dumps(
        {"book": book_id, "title": f"T{book_id}", "language": "en", "queries": queries}),
        encoding="utf-8")


def _query(qid: str, kind: str, expect: dict) -> dict:
    return {"id": qid, "kind": kind, "question": qid, "expect": expect}


def _verify(tmp_path, monkeypatch, capsys, corpus, *flags) -> str:
    monkeypatch.setattr(verify_gold, "PostgresCorpus", lambda: corpus)
    monkeypatch.setattr(sys, "argv", ["verify_gold.py", "--books", str(tmp_path), *flags])
    code = verify_gold.main()
    return capsys.readouterr().out + f"exit {code}\n"


def test_verify_gold_output_is_byte_identical(tmp_path, monkeypatch, capsys):
    # tmp_path/11.json: q "a" contains "alpha" (book 11 only), "b" contains "beta" (11 and 12),
    # "c" division [11, "Nowhere"], "d" paths ["11:gone"]; tmp_path/12.json: one "phrase" "gamma"
    _write_book(tmp_path, 11, [
        _query("a", "phrase", {"contains": "alpha"}),
        _query("b", "phrase", {"contains": "beta"}),
        _query("c", "thematic_native", {"division": [11, "Nowhere"]}),
        _query("d", "thematic_native", {"paths": ["11:gone"]}),
    ])
    _write_book(tmp_path, 12, [_query("e", "phrase", {"contains": "gamma"})])
    corpus = FakeCorpus(texts={11: ["alpha beta"], 12: ["beta gamma"], 13: ["x"]})
    _golden("verify_gold.txt", _verify(tmp_path, monkeypatch, capsys, corpus))


def test_verify_gold_every_anchor_holds(tmp_path, monkeypatch, capsys):
    _write_book(tmp_path, 11, [
        _query("a", "phrase", {"contains": "alpha"}),
        _query("c", "thematic_native", {"division": [11, "Chapter"]}),
        _query("d", "thematic_cross", {"paths": ["11:1.f1", "11:1.f2"]}),
    ])
    corpus = FakeCorpus(texts={11: ["alpha"]}, titles={11: ["Chapter"]},
                        paths={"11:1.f1", "11:1.f2"})
    _golden("verify_gold_holds.txt", _verify(tmp_path, monkeypatch, capsys, corpus))


def test_verify_gold_quiet_with_warnings_only(tmp_path, monkeypatch, capsys):
    _write_book(tmp_path, 11, [
        _query("c", "thematic_native", {"division": [11, "Twice"]}),
        _query("b", "phrase", {"contains": "beta"}),
    ])
    corpus = FakeCorpus(texts={11: ["beta"], 12: ["beta"]}, titles={11: ["Twice", "Twice"]})
    _golden("verify_gold_quiet.txt",
            _verify(tmp_path, monkeypatch, capsys, corpus, "--quiet"))


def test_verify_gold_names_a_covered_book_not_ingested(tmp_path, monkeypatch, capsys):
    _write_book(tmp_path, 11, [_query("a", "phrase", {"contains": "alpha"})])
    _write_book(tmp_path, 12, [_query("e", "phrase", {"contains": "gamma"})])
    corpus = FakeCorpus(texts={11: ["alpha"]})
    _golden("verify_gold_orphaned.txt", _verify(tmp_path, monkeypatch, capsys, corpus))


def test_verify_gold_refuses_an_empty_gold_set(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(verify_gold, "PostgresCorpus", lambda: FakeCorpus())
    monkeypatch.setattr(sys, "argv", ["verify_gold.py", "--books", str(tmp_path)])
    with pytest.raises(SystemExit) as raised:
        verify_gold.main()
    captured = capsys.readouterr()
    _golden("verify_gold_empty.txt", _portable(
        captured.out + captured.err + f"exit {raised.value.code}\n", tmp_path))


# --------------------------------------------------------------------------
# tools/generate_gold.py
# --------------------------------------------------------------------------

class _Fragments:
    def __init__(self, fragments):
        self._fragments = fragments

    def for_book(self, book_id):
        return self._fragments


FRAGMENTS = [_fragment(f"Sentence number {i} speaks of Wordx{chr(97 + i)} beside the "
                       f"quiet harbour today. The tide turned slowly near Wordy{chr(97 + i)} "
                       f"this evening.", order=i) for i in range(26)]


def _generate(tmp_path, monkeypatch, capsys, fragments, *argv) -> str:
    monkeypatch.setattr(verify_gold, "PostgresCorpus", _AcceptAllCorpus)
    monkeypatch.setattr(fragment_repository, "FragmentRepository", lambda: _Fragments(fragments))
    monkeypatch.setattr(gold, "BOOKS", tmp_path)
    monkeypatch.setattr(sys, "argv", ["generate_gold.py", *argv])
    code = generate_gold.main()
    return _portable(capsys.readouterr().out + f"exit {code}\n", tmp_path)


def test_generate_gold_dry_run_is_byte_identical(tmp_path, monkeypatch, capsys):
    (tmp_path / "1.json").write_text(json.dumps(gold_file.empty(1, "T", "en")), encoding="utf-8")
    out = _generate(tmp_path, monkeypatch, capsys, FRAGMENTS, "1", "--dry-run")
    _golden("generate_gold_dry_run.txt", out)


def test_generate_gold_writes_a_new_file_then_adds_nothing(tmp_path, monkeypatch, capsys):
    """No file yet: the title comes from `_book_row`, the file is written, and
    a second run over the same book finds every candidate already present."""
    monkeypatch.setattr(generate_gold, "_book_row", lambda book_id: (f"Book {book_id}", "pt"))
    out = _generate(tmp_path, monkeypatch, capsys, FRAGMENTS, "1", "--phrase", "2",
                    "--rare-term", "1")
    written = (tmp_path / "1.json").read_text(encoding="utf-8")
    out += _generate(tmp_path, monkeypatch, capsys, FRAGMENTS, "1", "--phrase", "2",
                     "--rare-term", "1")
    again = (tmp_path / "1.json").read_text(encoding="utf-8")
    _golden("generate_gold_write.txt",
            out + "1.json\n" + written + f"unchanged by the second run: {written == again}\n")


def test_generate_gold_refuses_a_book_without_fragments(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit) as raised:
        _generate(tmp_path, monkeypatch, capsys, [], "7")
    _golden("generate_gold_no_fragments.txt",
            capsys.readouterr().out + f"{raised.value.code}\n")
