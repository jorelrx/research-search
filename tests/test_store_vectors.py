"""StoreVectors: what the embedder actually receives.

A window is a few hundred words lifted out of the middle of a chapter. On its
own it carries no clue which book it belongs to — a passage about a queen, a
trial and a knave in chains embeds indistinguishably from the trial of
Socrates. Measured on 2026-07-31 (docs/medicoes/2026-07-31-ablacao-4-livros.txt
§3): a Portuguese question about Alice returned Dom Casmurro at #1.

The breadcrumb ("Alice's Adventures in Wonderland › Who Stole the Tarts?") is
the fragment's documentary identity and is already computed at chunking time.
These tests pin that it reaches the embedder, on every window rather than the
first — prefixing before slicing would leave windows 1..n anonymous, which is
the failure mode this is meant to remove.
"""
from __future__ import annotations

import pytest

from application.chunking.slice_windows import SliceWindows
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.fragment import Fragment
from shared.exceptions import ZeroDenseVector

BREADCRUMB = "Alice's Adventures in Wonderland › Who Stole the Tarts?"

# Long enough that a 40-word target splits it into several windows: the point of
# the test is what happens to the windows after the first.
LONG_TEXT = " ".join([
    "The King and Queen of Hearts were seated upon their throne when they arrived.",
    "A great crowd was assembled about them, all manner of little birds and beasts.",
    "The Knave was standing before them, in chains, a soldier on either side.",
    "Near the King was the White Rabbit, a trumpet in one hand and a scroll in the other.",
    "In the very middle of the court was a table with a large dish of tarts upon it.",
    "They looked so good that it made Alice quite hungry to look at them.",
])


class RecordingEmbedder:
    """Implements domain.embeddings.ports.EmbeddingModel, recording its input."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode_documents(self, texts: list[str]):
        self.seen.extend(texts)
        return [[1.0] for _ in texts], [{} for _ in texts]

    def encode_query(self, text: str):
        return [1.0], {}


class RecordingWriter:
    """Implements domain.vector_store.ports.VectorWriter, recording every call."""

    def __init__(self) -> None:
        self.upserted: list[dict] = []
        self.wiped_books: list[int] = []
        self.deleted_windows: list[tuple[int, dict[str, int]]] = []

    def upsert_fragments(self, fragments: list[dict]) -> int:
        self.upserted.extend(fragments)
        return sum(len(f["windows"]) for f in fragments)

    def delete_for_book(self, book_id: int) -> None:
        self.wiped_books.append(book_id)

    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None:
        self.deleted_windows.append((book_id, dict(windows)))


class FakeInventory:
    """Implements domain.vector_store.ports.VectorInventory."""

    def __init__(self, stored: dict[str, int]) -> None:
        self.stored = dict(stored)
        self.calls = 0

    def existing_windows(self, book_id: int) -> dict[str, int]:
        self.calls += 1
        return {path: value["count"] if isinstance(value, dict) else value
                for path, value in self.stored.items()}

    def matching_windows(self, book_id: int,
                         fingerprints: dict[str, str]) -> dict[str, int]:
        return {path: value["count"] for path, value in self.stored.items()
                if isinstance(value, dict)
                and value["fingerprint"] == fingerprints.get(path)}


def _encode(fragment: Fragment, target: int = 40) -> list[str]:
    """Runs the real use case and returns what the embedder was asked to encode."""
    embedder = RecordingEmbedder()
    StoreVectors(
        vector_writer=RecordingWriter(),
        embedding_model=embedder,
        slicer=SliceWindows(WindowPolicy(target=target, overlap_sentences=1)),
    )([fragment])
    return embedder.seen


def _fragment(text: str = LONG_TEXT, breadcrumb: str = BREADCRUMB) -> Fragment:
    return Fragment(
        book_id=11, path="11.f1", work_key="alice|carroll", global_order=0,
        text=text, breadcrumb=breadcrumb, word_count=len(text.split()),
    )


def test_every_window_carries_the_breadcrumb() -> None:
    windows = _encode(_fragment())

    assert len(windows) > 1, "test needs several windows to be meaningful"
    missing = [i for i, window in enumerate(windows) if BREADCRUMB not in window]
    assert not missing, (
        f"windows {missing} reached the embedder without the breadcrumb — "
        "they embed as anonymous prose")


def test_the_breadcrumb_comes_before_the_passage() -> None:
    """BGE-M3 pools on [CLS], which sits at the front; a suffix is worth less."""
    for window in _encode(_fragment()):
        assert window.startswith(BREADCRUMB)


def test_the_passage_survives_intact() -> None:
    """The prefix is added, never at the cost of the words being indexed."""
    windows = _encode(_fragment())

    stripped = [window[len(BREADCRUMB):].strip() for window in windows]
    assert " ".join(stripped[0].split()[:6]) == "The King and Queen of Hearts"
    assert all(part for part in stripped)


def test_a_fragment_without_a_breadcrumb_gets_no_stray_separator() -> None:
    """Root-level or unparsed divisions can leave the breadcrumb empty."""
    windows = _encode(_fragment(breadcrumb=""))

    assert windows
    for window in windows:
        assert window == window.strip()
        assert not window.startswith("\n")


def _run(fragments: list[Fragment], stored: dict[str, int] | None = None,
         target: int = 40, model_version: str = "test-model"
         ) -> tuple[RecordingEmbedder, RecordingWriter]:
    """Runs the real use case; `stored` None means no inventory at all."""
    embedder = RecordingEmbedder()
    writer = RecordingWriter()
    StoreVectors(
        vector_writer=writer,
        embedding_model=embedder,
        slicer=SliceWindows(WindowPolicy(target=target, overlap_sentences=1)),
        inventory=None if stored is None else FakeInventory(stored),
        model_version=model_version,
    )(fragments)
    return embedder, writer


def _second_fragment() -> Fragment:
    text = " ".join([
        "Alice took up the fan and gloves, and, as the hall was very hot,",
        "she kept fanning herself all the time she went on talking to nobody.",
        "How queer everything is to-day, she said, and yesterday things went on as usual.",
    ])
    return Fragment(
        book_id=11, path="11.f2", work_key="alice|carroll", global_order=1,
        text=text, breadcrumb=BREADCRUMB, word_count=len(text.split()),
    )


def _stored_from(writer: RecordingWriter) -> dict[str, dict]:
    return {f["path"]: {"count": len(f["windows"]), "fingerprint": f["fingerprint"]}
            for f in writer.upserted}


def test_the_second_run_over_an_unchanged_book_encodes_nothing() -> None:
    """The bug this exists for: ingesting book 1656 twice cost twice."""
    fragment = _fragment()
    _, first = _run([fragment], stored={})

    second_embedder, second_writer = _run([fragment], stored=_stored_from(first))

    assert second_embedder.seen == []
    assert second_writer.upserted == []


def test_changed_text_with_the_same_window_count_is_encoded_again() -> None:
    fragment = _fragment()
    _, first = _run([fragment], stored={})
    stored = _stored_from(first)
    fragment.text = fragment.text.replace("King", "Duke")

    embedder, writer = _run([fragment], stored=stored)

    assert embedder.seen
    assert writer.upserted


def test_changed_breadcrumb_is_encoded_again() -> None:
    fragment = _fragment()
    _, first = _run([fragment], stored={})
    stored = _stored_from(first)
    fragment.breadcrumb = "A corrected documentary identity"

    embedder, _ = _run([fragment], stored=stored)

    assert embedder.seen


def test_a_different_model_never_reuses_the_old_vectors():
    fragment = _fragment()
    _, first = _run([fragment], stored={}, model_version="first-model")
    embedder, _ = _run([fragment], stored=_stored_from(first), model_version="new-model")
    assert embedder.seen


def test_legacy_points_without_fingerprints_are_encoded_again():
    fragment = _fragment()
    _, first = _run([fragment], stored={})
    count = _stored_from(first)[fragment.path]["count"]
    embedder, _ = _run([fragment], stored={fragment.path: count})
    assert embedder.seen


def test_only_the_missing_fragment_is_encoded() -> None:
    first, second = _fragment(), _second_fragment()
    _, complete = _run([first, second], stored={})
    stored = _stored_from(complete)
    del stored[second.path]

    embedder, writer = _run([first, second], stored=stored)

    assert embedder.seen, "the missing fragment should have been encoded"
    assert {f["path"] for f in writer.upserted} == {second.path}


def test_a_path_that_no_longer_exists_is_deleted() -> None:
    fragment = _fragment()
    _, complete = _run([fragment], stored={})
    stored = _stored_from(complete) | {"11.f99": 2}

    _, writer = _run([fragment], stored=stored)

    assert writer.deleted_windows == [(11, {"11.f99": 2})]


def test_a_fragment_whose_window_count_changed_is_deleted_and_rewritten() -> None:
    """Five windows becoming three would leave windows 3 and 4 alive: no new
    id overwrites them."""
    fragment = _fragment()
    _, complete = _run([fragment], stored={})
    real = _stored_from(complete)[fragment.path]["count"]
    stored = {fragment.path: real + 2}

    embedder, writer = _run([fragment], stored=stored)

    assert writer.deleted_windows == [(11, {fragment.path: real + 2})]
    assert embedder.seen, "the fragment must be encoded again"
    assert {f["path"] for f in writer.upserted} == {fragment.path}


def test_without_an_inventory_the_book_is_wiped_before_writing() -> None:
    """`upsert_fragments` no longer wipes; the guarantee moved here."""
    _, writer = _run([_fragment()], stored=None)

    assert writer.wiped_books == [11]
    assert writer.upserted


def test_with_an_inventory_the_book_is_never_wiped_wholesale() -> None:
    _, writer = _run([_fragment()], stored={})

    assert writer.wiped_books == []


def test_what_ends_up_stored_is_exactly_what_the_parse_asks_for() -> None:
    """The invariant `delete_for_book` used to enforce by brute force."""
    first, second = _fragment(), _second_fragment()
    _, complete = _run([first, second], stored={})
    wanted = _stored_from(complete)
    stale = {"11.f99": 3}

    _, writer = _run([first, second], stored=wanted | stale)

    counts = {path: value["count"] if isinstance(value, dict) else value
              for path, value in (wanted | stale).items()}
    survived = {path: value for path, value in (wanted | stale).items()
                if (11, {path: counts[path]}) not in writer.deleted_windows}
    written = _stored_from(writer)
    assert survived | written == wanted


class ZeroingEmbedder:
    """An embedder that returns a dense vector of zero norm on `window`.

    Not a hypothetical: this is what the index looked like on 2026-08-03 and
    again on 2026-08-24, both times in whole upsert batches, both times
    silently.
    """

    def __init__(self, window: int = 0) -> None:
        self.window = window

    def encode_documents(self, texts: list[str]):
        dense = [[0.0] * 1024 if i == self.window else [1.0] * 1024
                 for i in range(len(texts))]
        return dense, [{} for _ in texts]

    def encode_query(self, text: str):
        return [1.0], {}


def test_a_zero_dense_vector_stops_the_stage() -> None:
    """A zeroed vector is not an error downstream — cosine against it is just a
    low score. It has to be refused where it is still recognisable."""
    writer = RecordingWriter()
    store = StoreVectors(
        vector_writer=writer, embedding_model=ZeroingEmbedder(),
        slicer=SliceWindows(WindowPolicy(target=40, overlap_sentences=1)),
    )

    with pytest.raises(ZeroDenseVector) as raised:
        store([_fragment()])

    assert "11.f1" in str(raised.value), "the message must name the fragment"
    assert writer.upserted == [], "nothing may reach Qdrant"


def test_the_guard_names_the_window_that_is_zeroed() -> None:
    """Whole batches came back zeroed, never the whole book — the index
    matters for diagnosing which."""
    store = StoreVectors(
        vector_writer=RecordingWriter(), embedding_model=ZeroingEmbedder(window=2),
        slicer=SliceWindows(WindowPolicy(target=40, overlap_sentences=1)),
    )

    with pytest.raises(ZeroDenseVector) as raised:
        store([_fragment()])

    assert "window 2" in str(raised.value)


def test_payload_carries_no_parser_confidence() -> None:
    """Nothing filters on it, and it is parser provenance (spec §5)."""
    import inspect

    from application.vector_store import store_vectors

    source = inspect.getsource(store_vectors)
    assert '"confidence"' not in source
