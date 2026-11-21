"""AnnotateBook: batches, literal anchor gate, resume by text sha, pruning."""
from __future__ import annotations

import pytest

from application.annotation.annotate_book import AnnotateBook
from domain.annotation.anchor import text_sha
from domain.annotation.drafts import ClaimDraft, ConceptDraft, FragmentDraft
from domain.chunking.fragment import Fragment
from shared.contracts.progress import NullProgress
from shared.exceptions import AnnotatorUnavailable, JobCancelled

BOOK = 7
QUOTE = "the soul is immortal and eternal"


def frag(path, words=50, text=None, **kw):
    body = text if text is not None else (QUOTE + " " + "word " * words)
    n = len(body.split())
    return Fragment(book_id=BOOK, path=path, work_key="w",
                    global_order=int(path.split(".")[0]),
                    text=body, word_count=kw.pop("word_count", n), **kw)


class Reader:
    def __init__(self, fragments):
        self.fragments = fragments

    def for_book(self, book_id):
        return list(self.fragments)


class Store:
    def __init__(self):
        self.saved, self.failed, self.runs, self.finished = {}, {}, [], []
        self.done_map = {}

    def done(self, book_id, prompt_version):
        return dict(self.done_map)

    def start_run(self, book_id, provider, model, prompt_version, total):
        self.runs.append(total)
        return len(self.runs)

    def save_fragment(self, run_id, book_id, path, sha, concepts, claims):
        self.saved[path] = (sha, list(concepts), list(claims))
        self.done_map[path] = sha

    def mark_failed(self, run_id, book_id, path, sha, error):
        self.failed[path] = error
        self.saved.pop(path, None)
        self.done_map.pop(path, None)

    def prune(self, book_id, keep):
        gone = {p for p, s in self.done_map.items() if keep.get(p) != s}
        gone |= {p for p in self.saved if p not in keep}
        for p in gone:
            self.done_map.pop(p, None)
            self.saved.pop(p, None)
        return len(gone)

    def finish_run(self, run_id, status, counters, error=None):
        self.finished.append((status, counters, error))


class Annotator:
    provider, model, prompt_version = "fake", "m", "v1"

    def __init__(self, fn=None):
        self.calls = []
        self.fn = fn

    def annotate(self, inputs):
        self.calls.append([i.key for i in inputs])
        if self.fn:
            return self.fn(len(self.calls), inputs)
        return [FragmentDraft(i.key, (), ()) for i in inputs]


def concept(quote=QUOTE):
    return ConceptDraft("soul", "alma", (), quote)


def claim(quote=QUOTE, stance="asserts", speaker="author"):
    return ClaimDraft("a alma e imortal", stance, speaker, "", quote, ("soul",))


def make(fragments, annotator, store=None, **kw):
    store = store or Store()
    return AnnotateBook(Reader(fragments), annotator, store, **kw), store


def test_keeps_only_anchored_quotes():
    f = frag("1.p1")
    ann = Annotator(lambda n, ins: [FragmentDraft(
        "1.p1", (concept(),), (claim(), claim(quote="the soul lives on forever")))])
    uc, store = make([f], ann)
    r = uc(BOOK)
    sha, concepts, claims = store.saved["1.p1"]
    assert (len(concepts), len(claims)) == (1, 1)
    assert r["concepts"] == 1 and r["claims"] == 1
    assert r["quotes_rejected"] == 1
    assert r["anchor_rate"] == pytest.approx(2 / 3)
    assert sha == text_sha(f.text)
    assert store.finished[0][0] == "completed"


def test_run_counters_use_the_annotation_run_column_names():
    # `finish_run` writes fragments_done/fragments_failed/concepts_kept/
    # claims_kept; without them the run stores zeros and the anchor rate of
    # tools/evaluate_annotations.py reads 0 kept.
    ann = Annotator(lambda n, ins: [FragmentDraft(
        "1.p1", (concept(),), (claim(), claim(quote="the soul lives on forever")))])
    uc, store = make([frag("1.p1"), frag("2.p1")], ann)
    uc(BOOK)
    _, counters, _ = store.finished[0]
    assert counters["fragments_done"] == 1 and counters["fragments_failed"] == 1
    assert counters["concepts_kept"] == 1 and counters["claims_kept"] == 1
    assert counters["quotes_rejected"] == 1


def test_gate_rejects_bad_vocabulary_and_non_string_quote():
    ann = Annotator(lambda n, ins: [FragmentDraft("1.p1", (concept(None),), (
        claim(stance="bogus"), claim(speaker="god"), claim()))])
    uc, store = make([frag("1.p1")], ann)
    r = uc(BOOK)
    assert r["claims"] == 1 and r["concepts"] == 0
    assert r["quotes_rejected"] == 3


def test_anchor_rate_none_without_quotes():
    uc, _ = make([frag("1.p1")], Annotator())
    assert uc(BOOK)["anchor_rate"] is None


def test_selects_eligible_fragments():
    fs = [frag("1.p1"), frag("2.p1", text="short " * 39),
          frag("3.p1", indexable=False), frag("4.p1", role="index")]
    ann = Annotator()
    uc, _ = make(fs, ann)
    r = uc(BOOK)
    assert ann.calls == [["1.p1"]]
    assert r["eligible"] == 1


def _ten():
    return [frag(f"{i}.p1", text=("w " * 400).strip()) for i in range(1, 11)]


def test_batches_by_words_and_count():
    ann = Annotator()
    make(_ten(), ann)[0](BOOK)
    assert [len(c) for c in ann.calls] == [4, 4, 2]
    ann = Annotator()
    make(_ten(), ann, batch_max=3)[0](BOOK)
    assert [len(c) for c in ann.calls] == [3, 3, 3, 1]


def test_oversized_fragment_goes_alone():
    fs = [frag("1.p1", text=("w " * 50).strip()),
          frag("2.p1", text=("w " * 3000).strip()),
          frag("3.p1", text=("w " * 50).strip())]
    ann = Annotator()
    make(fs, ann)[0](BOOK)
    assert ann.calls == [["1.p1"], ["2.p1"], ["3.p1"]]


def test_reannotates_only_changed_text_and_prunes_vanished_paths():
    fs = [frag("1.p1"), frag("2.p1"), frag("3.p1")]
    ann = Annotator()
    uc, store = make(fs, ann)
    uc(BOOK)
    ann.calls.clear()
    store.runs.clear()
    r = uc(BOOK)
    assert ann.calls == [] and store.runs == []
    assert r["skipped"] == 3 and r["annotated"] == 0 and r["pruned"] == 0
    fs[1] = frag("2.p1", text=QUOTE + " changed text " * 20)
    del fs[2]
    r = uc(BOOK)
    assert ann.calls == [["2.p1"]]
    assert r["annotated"] == 1
    assert r["pruned"] == 2  # 2.p1 (stale sha) and 3.p1 (vanished)


def test_vanished_path_is_pruned_without_reannotating():
    fs = [frag("1.p1"), frag("2.p1")]
    ann = Annotator()
    uc, store = make(fs, ann)
    uc(BOOK)
    ann.calls.clear()
    del fs[1]
    r = uc(BOOK)
    assert r["pruned"] == 1 and ann.calls == []


def test_force_reannotates_everything():
    ann = Annotator()
    uc, _ = make([frag("1.p1")], ann)
    uc(BOOK)
    uc(BOOK, force=True)
    assert len(ann.calls) == 2


def test_unknown_and_missing_keys():
    fs = [frag("1.p1"), frag("2.p1")]
    ann = Annotator(lambda n, ins: [FragmentDraft("1.p1", (), ()),
                                    FragmentDraft("9.p9", (), ())])
    uc, store = make(fs, ann)
    r = uc(BOOK)
    assert "9.p9" not in store.saved and "1.p1" in store.saved
    assert store.failed["2.p1"].endswith("no annotation returned")
    assert r["failed"] == 1 and r["annotated"] == 1
    assert store.finished[0][0] == "partial"


def test_unavailable_stops_and_keeps_progress():
    def fn(n, ins):
        if n == 2:
            raise AnnotatorUnavailable("quota")
        return [FragmentDraft(i.key, (), ()) for i in ins]
    uc, store = make(_ten(), Annotator(fn))
    with pytest.raises(AnnotatorUnavailable):
        uc(BOOK)
    assert len(store.saved) == 4
    status, counters, error = store.finished[0]
    assert status == "failed" and "quota" in error and counters["annotated"] == 4


def test_batch_failure_marks_batch_and_continues():
    def fn(n, ins):
        if n == 1:
            raise ValueError("boom")
        return [FragmentDraft(i.key, (), ()) for i in ins]
    uc, store = make(_ten(), Annotator(fn))
    r = uc(BOOK)
    assert r["failed"] == 4 and r["annotated"] == 6
    assert all("boom" in store.failed[f"{i}.p1"] for i in range(1, 5))
    assert store.finished[0][0] == "partial"


def test_three_failed_batches_in_a_row_stop():
    def fn(n, ins):
        raise ValueError("boom")
    uc, store = make(_ten(), Annotator(fn))
    with pytest.raises(AnnotatorUnavailable):
        uc(BOOK)
    assert store.finished[0][0] == "failed"


def test_success_between_failures_resets_count():
    def fn(n, ins):
        if n in (1, 2, 4, 5):
            raise ValueError("boom")
        return [FragmentDraft(i.key, (), ()) for i in ins]
    fs = [frag(f"{i}.p1", text=("w " * 400).strip()) for i in range(1, 7)]
    uc, store = make(fs, Annotator(fn), batch_max=1)
    r = uc(BOOK)  # six batches: F F S F F S, never three failures in a row
    assert r["failed"] == 4 and r["annotated"] == 2


def test_cancel_propagates():
    class P(NullProgress):
        def advance(self, amount=1):
            raise JobCancelled("stop")
    uc, store = make(_ten(), Annotator(), progress=P())
    with pytest.raises(JobCancelled):
        uc(BOOK)
    assert store.finished[0][0] == "cancelled"
    assert len(store.saved) == 4


def test_own_stages_flag():
    events = []

    class P(NullProgress):
        def begin_stage(self, label, total=None):
            events.append(("begin", label, total))

        def set_total(self, total):
            events.append(("total", total))

    make([frag("1.p1")], Annotator(), progress=P())[0](BOOK)
    assert events == [("begin", "1/1 annotate", 1)]
    events.clear()
    make([frag("1.p1")], Annotator(), progress=P(), own_stages=False)[0](BOOK)
    assert events == [("total", 1)]
