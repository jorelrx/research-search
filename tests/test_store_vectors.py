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

from application.chunking.slice_windows import SliceWindows
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.fragment import Fragment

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
        return [[0.0] for _ in texts], [{} for _ in texts]

    def encode_query(self, text: str):
        return [0.0], {}


class NullWriter:
    def upsert_fragments(self, fragments: list[dict]) -> int:
        return sum(len(f["windows"]) for f in fragments)


def _encode(fragment: Fragment, target: int = 40) -> list[str]:
    """Runs the real use case and returns what the embedder was asked to encode."""
    embedder = RecordingEmbedder()
    StoreVectors(
        vector_writer=NullWriter(),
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
