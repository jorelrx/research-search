"""Choosing which literals from a book could become gold questions.

Pure selection, no database: it takes fragments and returns strings. Whether a
string is a VALID anchor is decided in `generate_gold.py`, against the corpus.
What is decided here is whether it is a question worth asking at all.

Every rule below is a failure the first prototype produced against On Liberty
(34901), where the opening candidates were the publisher's imprint and the
editor's introduction rather than a word Mill wrote.
"""
from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.chunking.fragment import Fragment          # noqa: E402
from domain.chunking.sentences import split_sentences  # noqa: E402

# The band the hand-written questions occupy. The shortest in use is "the
# unexamined life is not worth living" at 7 words; the ceiling keeps a question
# from being a paragraph.
MIN_WORDS = 5
MAX_WORDS = 16

# Below this a token is too common to be rare anywhere. The real examples —
# Carnuntum, Matacavallos, Aeantodorus — are all well above it.
MIN_TERM_LENGTH = 6

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_SENTENCE_FINAL = ".!?"


def usable(fragments: list[Fragment]) -> list[Fragment]:
    """The fragments a question may be drawn from, in reading order.

    `indexable` because search never returns anything else — a question
    anchored outside it could never be hit. `role` because the title page and
    the editor's introduction are not the book.
    """
    return sorted(
        (f for f in fragments if f.indexable and f.role == "content"),
        key=lambda f: f.global_order,
    )


def _truncated_by_abbreviation(sentence: str) -> bool:
    """Whether the boundary fell inside 'Mr. Taylor' rather than after a stop.

    `split_sentences` breaks at any '.' followed by space, so an abbreviation
    or an initial ends a "sentence" that reads as a fragment. A short final
    word starting with a capital is what those all have in common, and it costs
    no list of abbreviations to spot.
    """
    words = sentence.rstrip(_SENTENCE_FINAL).split()
    if not words:
        return True
    last = words[-1]
    return len(last) <= 3 and last[:1].isupper()


def sentence_candidates(fragments: list[Fragment]) -> list[str]:
    """Every sentence that could be a question, in reading order, unpunctuated."""
    candidates: list[str] = []
    for fragment in usable(fragments):
        for sentence in split_sentences(fragment.text):
            sentence = sentence.strip()
            if not MIN_WORDS <= len(sentence.split()) <= MAX_WORDS:
                continue
            if _truncated_by_abbreviation(sentence):
                continue
            if "\n" in sentence:
                # `split_sentences` only breaks on .!? followed by whitespace;
                # a paragraph ending in closing punctuation (`."`, `!"`) skips
                # that boundary, so its tail can fuse across the "\n\n" that
                # `chunk_book.py` joins paragraphs with into the next
                # paragraph's head. Reject rather than normalise: normalising
                # the whitespace would stop the candidate being a literal
                # substring of the fragment, which `books_containing` needs.
                continue
            # Stripped of its full stop to match the hand-written style, and
            # still a literal substring of the fragment either way.
            candidates.append(sentence.rstrip(_SENTENCE_FINAL).strip())
    return candidates


def term_candidates(fragments: list[Fragment]) -> list[str]:
    """Tokens of the book, rarest first, in the surface form the page carries.

    Rarity inside the book is only a pre-filter; what makes a term a good
    question is being absent from every OTHER book, and that is a corpus
    question `generate_gold.py` asks next.
    """
    counts: collections.Counter[str] = collections.Counter()
    for fragment in usable(fragments):
        for token in _WORD.findall(fragment.text):
            if len(token) >= MIN_TERM_LENGTH:
                counts[token] += 1
    return [term for term, _ in sorted(counts.items(), key=lambda p: (p[1], p[0]))]


def spread(items: list[str], n: int) -> list[str]:
    """`n` items sampled across the whole list, never the first `n`.

    Taking from the front concentrates every question in the opening pages,
    which is where a book keeps its dedication and its preface. Midpoints of n
    equal bands avoid both ends.
    """
    if n <= 0 or not items:
        return []
    if len(items) <= n:
        return list(items)
    return [items[(2 * i + 1) * len(items) // (2 * n)] for i in range(n)]
