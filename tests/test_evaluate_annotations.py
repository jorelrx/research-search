"""`tools/evaluate_annotations.py`: the gold set of annotated fragments, and the
report that measures the LLM annotation against it.

Precision is measured over pairs: a gold claim is paired with a predicted one
when their quotes `match`. A gold claim with no pair counts against coverage,
never against precision, so the two numbers answer different questions — did
the annotator find the claim, and when it did, did it read it right.
"""
from __future__ import annotations

from collections import Counter

import pytest

from domain.annotation.drafts import SPEAKERS, STANCES
from evaluate_annotations import (
    GOLD, GoldError, check_anchors, load_gold, match, pair, render, report,
)


def test_match_rules():
    # one contains the other, after normalisation (case, quotes, spaces)
    assert match("the interest of the stronger", "justice is nothing else than "
                 "the interest of the stronger")
    assert match("Justice is nothing else than the INTEREST of the stronger, "
                 "he said", "justice is nothing else than the interest")
    assert match("“Being is  evidently\nnot a real predicate”",
                 '"being is evidently not a real predicate"')
    # >= 50% of the smaller one's words in common, in any order
    assert match("habit is the fly-wheel of society", "society has habit as its "
                 "enormous fly-wheel")
    assert not match("habit keeps the miner in darkness", "the world has no "
                     "beginning in time")
    # disjoint, and empty quotes never pair
    assert not match("free will is a fact", "the soul is immortal")
    assert not match("", "anything at all")


def test_containment_is_on_word_boundaries():
    # "is immortal" sits inside "this immortal" as characters, not as words:
    # containment no longer fires, only the word overlap is left to decide
    from evaluate_annotations import _closeness
    assert _closeness("this immortal soul", "is immortal") < 1.0
    assert _closeness("the soul is immortal, he said", "is immortal") == 1.0
    # character containment alone would pair these; as words they share 1 of 3
    assert "is mortal man" in "this mortal manifold"
    assert not match("this mortal manifold", "is mortal man")
    assert match("the soul, he said, is mortal man", "is mortal man")


def _gold(book_id, *fragments):
    return {"book_id": book_id, "source": "claude-draft",
            "fragments": [{"path": p, "claims": claims, "concepts": [], "note": ""}
                          for p, claims in fragments]}


def _claim(anchor, stance="asserts", speaker="author"):
    return {"anchor": anchor, "stance": stance, "speaker": speaker}


def _pred(quote, stance="asserts", speaker="author"):
    return {"quote": quote, "stance": stance, "speaker": speaker, "speaker_name": ""}


def _run(kept_concepts, kept_claims, rejected, done=1, failed=0, finished=True,
         ok=1):
    return {"book_id": 1, "concepts_kept": kept_concepts, "claims_kept": kept_claims,
            "quotes_rejected": rejected, "fragments_done": done,
            "fragments_failed": failed, "finished": finished, "ok_fragments": ok}


def test_pair_is_one_to_one_and_prefers_the_closer_quote():
    gold = [_claim("the self is already determined"), _claim("symbolism ends in "
                                                             "proving necessity")]
    predicted = [_pred("the same rough symbolism ends in proving its absolute "
                       "necessity"),
                 _pred("if the self is already determined in one direction"),
                 _pred("if the self is already determined")]
    pairs = pair(gold, predicted)
    assert len(pairs) == 2
    assert {g["anchor"] for g, _ in pairs} == {c["anchor"] for c in gold}
    assert len({id(p) for _, p in pairs}) == 2
    # the predicted quote that contains the anchor wins over a 50% overlap
    by_anchor = {g["anchor"]: p["quote"] for g, p in pairs}
    assert "determined" in by_anchor["the self is already determined"]


def test_report_counts():
    gold = [
        _gold(1, ("1.f1", [_claim("alpha beta gamma delta", "reductio"),
                           _claim("epsilon zeta eta theta", "reports")]),
                 ("1.f2", [_claim("iota kappa lambda mu", "asserts", "editor")])),
        _gold(2, ("2.f1", [_claim("nu xi omicron pi")])),
    ]
    predicted = {
        (1, "1.f1"): [_pred("alpha beta gamma delta and more", "asserts"),
                      _pred("epsilon zeta eta theta", "reports"),
                      _pred("something nobody asked about")],
        (1, "1.f2"): [_pred("iota kappa lambda mu", "asserts", "author")],
    }
    annotated = {(1, "1.f1"), (1, "1.f2")}
    runs = [_run(6, 4, 1, done=1), _run(3, 2, 0, done=1)]

    r = report(gold, predicted, annotated, runs)

    assert r["anchor_rate"] == pytest.approx(15 / 16)
    assert r["gold_claims"] == 3              # book 2 is not annotated: left out
    assert r["paired"] == 3 and r["coverage"] == pytest.approx(1.0)
    assert r["stance_precision"] == pytest.approx(2 / 3)
    assert r["speaker_precision"] == pytest.approx(2 / 3)
    assert r["unannotated_books"] == [2]
    assert (r["ok_fragments_counted"], r["ok_fragments_annotated"]) == (2, 2)
    kinds = Counter(d["field"] for d in r["disagreements"])
    assert kinds == {"stance": 1, "speaker": 1}
    stance = next(d for d in r["disagreements"] if d["field"] == "stance")
    assert (stance["gold"], stance["predicted"], stance["path"]) == (
        "reductio", "asserts", "1.f1")
    assert r["missed"] == []

    text = render(r)
    assert "anchor_rate" in text and "reductio" in text


def test_report_counts_a_missed_claim_against_coverage_only():
    gold = [_gold(1, ("1.f1", [_claim("alpha beta gamma delta"),
                               _claim("epsilon zeta eta theta")]))]
    predicted = {(1, "1.f1"): [_pred("alpha beta gamma delta")]}
    r = report(gold, predicted, {(1, "1.f1")}, [])
    assert r["coverage"] == pytest.approx(0.5)
    assert r["stance_precision"] == pytest.approx(1.0)
    assert [m["anchor"] for m in r["missed"]] == ["epsilon zeta eta theta"]
    assert r["anchor_rate"] is None           # no runs, no rate


def test_anchor_rate_leaves_unfinished_runs_out():
    # counters are written by finish_run: a running (or killed) run is all zeros
    runs = [_run(3, 1, 1, done=4, ok=4),
            _run(0, 0, 0, done=0, finished=False, ok=7)]
    r = report([], {}, {(1, f"1.f{i}") for i in range(11)}, runs)
    assert r["anchor_rate"] == pytest.approx(4 / 5)
    assert (r["runs_counted"], r["runs_unfinished"]) == (1, 1)
    assert (r["ok_fragments_counted"], r["ok_fragments_annotated"]) == (4, 11)


def test_anchor_rate_leaves_out_finished_runs_without_fragment_counters():
    # before 55190a1 a finished run stored 0 kept and 0 fragments next to its
    # real rejections: counting it would pull the rate toward 0
    runs = [_run(8, 2, 0, done=5, ok=5),
            _run(0, 0, 30, done=0, failed=0, ok=12)]
    r = report([], {}, set(), runs)
    assert r["anchor_rate"] == pytest.approx(1.0)
    assert (r["runs_counted"], r["runs_without_counters"]) == (1, 1)
    assert r["quotes_rejected"] == 0
    # a run whose every fragment failed did record counters and still counts
    r = report([], {}, set(), [_run(0, 0, 0, done=0, failed=3, ok=0)])
    assert r["runs_counted"] == 1 and r["anchor_rate"] is None


def test_report_without_annotations_says_so():
    gold = [_gold(1, ("1.f1", [_claim("alpha beta gamma delta")]))]
    r = report(gold, {}, set(), [])
    assert r["gold_claims"] == 0 and r["paired"] == 0
    assert r["coverage"] is None and r["stance_precision"] is None
    assert r["unannotated_books"] == [1]
    assert "no annotations for these books" in render(r)


def test_check_anchors_flags_what_is_not_literal():
    gold = [_gold(1, ("1.f1", [_claim("the soul is immortal"),
                               _claim("the soul lives forever"),
                               _claim("is immortal")]),
                 ("1.f9", [_claim("whatever it is here")]))]
    texts = {(1, "1.f1"): "Socrates said: the soul is immortal, and the soul "
                          "is immortal."}
    problems = check_anchors(gold, texts)
    assert any("1.f9" in p and "no such fragment" in p for p in problems)
    assert any("lives forever" in p and "not in the fragment" in p for p in problems)
    assert any("'is immortal'" in p and "words" in p for p in problems)
    assert any("'the soul is immortal'" in p and "more than once" in p
               for p in problems)


def test_gold_files_are_well_formed():
    gold = load_gold(GOLD)
    books = Counter()
    for entry in gold:
        assert entry["source"] in ("claude-draft", "human")
        for fragment in entry["fragments"]:
            books[entry["book_id"]] += 1
            assert fragment["claims"], fragment["path"]
            assert fragment["note"].strip(), fragment["path"]
            for claim in fragment["claims"]:
                assert claim["stance"] in STANCES
                assert claim["speaker"] in SPEAKERS
                assert 3 <= len(claim["anchor"].split()) <= 25, claim["anchor"]
    assert sum(books.values()) == 30
    assert books[56852] >= 6 and books[60333] >= 6
    assert set(books) == {56852, 60333, 57628, 4280, 4363, 55201, 55761}


def test_load_gold_rejects_a_file_named_for_another_book(tmp_path):
    (tmp_path / "7.json").write_text(
        '{"book_id": 8, "source": "human", "fragments": []}', encoding="utf-8")
    with pytest.raises(GoldError):
        load_gold(tmp_path)


@pytest.mark.live
def test_gold_anchors_are_literal():
    from evaluate_annotations import fetch_fragments

    gold = load_gold(GOLD)
    texts = fetch_fragments(sorted({entry["book_id"] for entry in gold}))
    assert check_anchors(gold, texts) == []


# --------------------------------------------------------------------------
# --annotate-gold: requests built, HTTP faked
# --------------------------------------------------------------------------

def _openapi(with_paths=True):
    props = {"force": {"type": "boolean"}}
    if with_paths:
        props["paths"] = {"type": "array"}
    return {"components": {"schemas": {"AnnotateIn": {"properties": props}}}}


def _api(with_paths=True, worker="running", version="1.1.0"):
    """A fake GET over /openapi.json and /health."""
    def get(url):
        if url.endswith("/health"):
            return {"status": "ok", "worker": worker,
                    "acervo": {"version": version}}
        return _openapi(with_paths)
    return get


def test_gold_requests_one_post_per_book_with_its_gold_paths():
    from evaluate_annotations import gold_requests
    gold = [_gold(3, ("1.f1", []), ("2.f4", [])), _gold(9, ("7.f2", [])),
            _gold(12)]                                # no fragments: no request
    assert gold_requests(gold, "http://h:9/") == [
        ("http://h:9/books/3/annotate", {"paths": ["1.f1", "2.f4"]}),
        ("http://h:9/books/9/annotate", {"paths": ["7.f2"]}),
    ]


def test_annotate_gold_posts_and_prints_the_job_ids(capsys):
    from evaluate_annotations import annotate_gold
    posted, got = [], []

    def post(url, body):
        posted.append((url, body))
        return {"job_id": f"job-{len(posted)}", "state": "queued"}

    def get(url):
        got.append(url)
        return _api()(url)

    gold = [_gold(3, ("1.f1", [])), _gold(9, ("7.f2", []), ("8.f1", []))]
    assert annotate_gold(gold, "http://api", post=post, get=get) == 0
    assert got == ["http://api/openapi.json", "http://api/health"]
    assert posted == [("http://api/books/3/annotate", {"paths": ["1.f1"]}),
                      ("http://api/books/9/annotate", {"paths": ["7.f2", "8.f1"]})]
    out = capsys.readouterr().out
    assert "job job-1" in out and "job job-2" in out


def test_annotate_gold_sends_nothing_to_an_api_without_paths(capsys):
    # an older process ignores the unknown field and annotates whole books
    from evaluate_annotations import annotate_gold
    posted = []
    status = annotate_gold([_gold(3, ("1.f1", []))], "http://api",
                           post=lambda u, b: posted.append(u),
                           get=_api(with_paths=False))
    assert status == 2 and posted == []
    assert "whole books" in capsys.readouterr().err


def test_annotate_gold_sends_nothing_to_a_standby_process(capsys):
    # the job would run on the lock holder, which may be older code that
    # drops `paths` and annotates whole books
    from evaluate_annotations import annotate_gold
    posted = []
    status = annotate_gold(
        [_gold(3, ("1.f1", []))], "http://api",
        post=lambda u, b: posted.append(u),
        get=_api(worker="standby (another process holds the worker lock)"))
    assert status == 2 and posted == []
    assert "worker lock" in capsys.readouterr().err


def test_annotate_gold_sends_nothing_to_another_acervo_version(capsys):
    # the forge reads 1.0.1 on another port: a wrong --api must not spend
    # quota there, where the report does not even look
    from evaluate_annotations import annotate_gold
    posted = []
    status = annotate_gold(
        [_gold(3, ("1.f1", []))], "http://api",
        post=lambda u, b: posted.append(u), get=_api(version="1.0.1"),
        version="1.1.0")
    assert status == 2 and posted == []
    assert "1.0.1" in capsys.readouterr().err


def test_annotate_gold_sends_nothing_when_the_api_is_unreachable(capsys):
    from evaluate_annotations import annotate_gold
    posted = []

    def get(url):
        raise ConnectionError("refused")

    status = annotate_gold([_gold(3, ("1.f1", []))], "http://api",
                           post=lambda u, b: posted.append(u), get=get)
    assert status == 2 and posted == []
    assert "refused" in capsys.readouterr().err


def test_annotate_gold_reports_a_failed_post_and_sends_the_rest(capsys):
    from evaluate_annotations import annotate_gold
    posted = []

    def post(url, body):
        posted.append(url)
        if "/books/3/" in url:
            raise RuntimeError("404 Not Found")
        return {"job_id": "j9"}

    status = annotate_gold([_gold(3, ("1.f1", [])), _gold(9, ("7.f2", []))],
                           "http://api", post=post, get=_api())
    assert status == 1 and len(posted) == 2
    assert "404 Not Found" in capsys.readouterr().err


def test_the_real_api_accepts_paths():
    from evaluate_annotations import accepts_paths
    from presentation.api.main import app
    assert accepts_paths(app.openapi())


def test_main_annotate_gold_honours_book_and_api(monkeypatch):
    import evaluate_annotations as tool
    calls = []
    monkeypatch.setattr(tool, "annotate_gold",
                        lambda gold, api, version: calls.append((gold, api, version)) or 0)
    monkeypatch.setattr(tool, "fetch_fragments", lambda ids: pytest.fail(
        "--annotate-gold must not read the database"))
    assert tool.main(["--annotate-gold", "--book", "56852",
                      "--api", "http://x:1"]) == 0
    (gold, api, version), = calls
    assert api == "http://x:1"
    assert [e["book_id"] for e in gold] == [56852]
    from infrastructure.config.settings import settings
    assert version == settings().acervo_version


def test_main_annotate_gold_defaults_to_this_process_port(monkeypatch):
    import evaluate_annotations as tool
    from infrastructure.config.settings import settings
    calls = []
    monkeypatch.setattr(tool, "annotate_gold",
                        lambda gold, api, version: calls.append(api) or 0)
    monkeypatch.setenv("API_PORT", "8123")
    settings.cache_clear()
    try:
        assert tool.main(["--annotate-gold", "--book", "56852"]) == 0
    finally:
        monkeypatch.delenv("API_PORT")
        settings.cache_clear()
    assert calls == ["http://127.0.0.1:8123"]


# --------------------------------------------------------------------------
# the prompt must not teach the gold: no shared 4-word run
# --------------------------------------------------------------------------

# 4, not 5: "Fechner had already reduced", an a2 draft example copied from a
# gold anchor, is four words long.
SHINGLE = 4


def _shingles(text: str, n: int = SHINGLE) -> set[tuple[str, ...]]:
    import re
    from domain.annotation.anchor import normalise
    words = re.findall(r"\w+", normalise(text))
    return {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}


def _prompt_shingles() -> set[tuple[str, ...]]:
    """Every LLM prompt that writes into the acervo: the annotator, the
    concept judge and the relation judge (Fase 3). Their examples are
    invented, never copied."""
    from infrastructure.annotation.llm_annotator import SYSTEM_PROMPT
    from infrastructure.annotation.llm_concept_judge import (
        SYSTEM_PROMPT as CONCEPT_JUDGE_PROMPT,
    )
    from infrastructure.relations.llm_relation_judge import (
        SYSTEM_PROMPT as RELATION_JUDGE_PROMPT,
    )
    return (_shingles(SYSTEM_PROMPT) | _shingles(CONCEPT_JUDGE_PROMPT)
            | _shingles(RELATION_JUDGE_PROMPT))


def test_prompt_shares_no_text_with_the_gold():
    # a2 is measured on the gold fragments only: an example copied from them
    # would be graded against itself
    prompt = _prompt_shingles()
    shared = {}
    for entry in load_gold(GOLD):
        for fragment in entry["fragments"]:
            for claim in fragment["claims"]:
                common = prompt & _shingles(claim["anchor"])
                if common:
                    shared[(entry["book_id"], fragment["path"])] = common
    assert shared == {}


@pytest.mark.live
def test_prompt_shares_no_text_with_the_gold_fragments():
    from evaluate_annotations import fetch_fragments
    gold = load_gold(GOLD)
    texts = fetch_fragments(sorted({entry["book_id"] for entry in gold}))
    prompt = _prompt_shingles()
    shared = {}
    for entry in gold:
        for fragment in entry["fragments"]:
            key = (entry["book_id"], fragment["path"])
            common = prompt & _shingles(texts.get(key, ""))
            if common:
                shared[key] = common
    assert shared == {}


# Capitalised mid-sentence ("as Avicenna would", "(Socrates,"): the prompt's
# proper names. Not names: the languages, and the quoted breadcrumb credit
# "Translated by ...".
_NOT_NAMES = {"English", "Brazilian", "Portuguese", "Translated"}


_NAME = r"(?:(?<=[a-z,;] )|(?<=[(\"]))([A-Z][a-z][\w'-]*)"


def _names(text: str) -> set[str]:
    import re
    # one line, so a name that starts a wrapped line is still mid-sentence
    return set(re.findall(_NAME, " ".join(text.split()))) - _NOT_NAMES


def _prompt_names() -> set[str]:
    from infrastructure.annotation.llm_annotator import SYSTEM_PROMPT
    return _names(SYSTEM_PROMPT)


def _names_in(text: str, names: set[str]) -> set[str]:
    import re
    return {n for n in names if re.search(r"\b" + re.escape(n) + r"\b", text)}


def test_prompt_names_are_found_by_the_check():
    # the check itself: the a2 draft's names would have been caught
    draft = 'a speaker in a dialogue (Socrates,\n  Thrasymachus) or ("Fechner had'
    assert _names(draft) == {"Socrates", "Thrasymachus", "Fechner"}
    assert "Avicenna" in _prompt_names()


def test_prompt_names_nobody_from_the_gold():
    names = _prompt_names()
    shared = set()
    for entry in load_gold(GOLD):
        for fragment in entry["fragments"]:
            shared |= _names_in(fragment.get("note", ""), names)
            for claim in fragment["claims"]:
                shared |= _names_in(claim["anchor"], names)
    assert shared == set()


@pytest.mark.live
def test_prompt_names_nobody_from_the_gold_books():
    # the whole books, not only the gold fragments
    from infrastructure.persistence.postgres.connection import connect
    names = _prompt_names()
    ids = sorted(entry["book_id"] for entry in load_gold(GOLD))
    with connect() as conn, conn.cursor() as cursor:
        cursor.execute("SELECT book_id, text FROM fragment WHERE book_id = ANY(%s)",
                       (ids,))
        rows = cursor.fetchall()
    assert rows
    shared = {(book, name) for book, text in rows for name in _names_in(text, names)}
    assert shared == set()
