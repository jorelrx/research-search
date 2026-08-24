"""Choosing what becomes a gold question, without a database.

Correctness of a generated anchor is guaranteed elsewhere (the corpus filter in
tools/generate_gold.py). What is pinned here is QUALITY: the prototype that
preceded this code offered "The Walter Scott Publishing Co., Ltd." and "With an
Introduction by W." as the first two questions for On Liberty. Each test below
is one of those failures.
"""
from __future__ import annotations

import gold_candidates

from domain.chunking.fragment import Fragment


def _fragment(text: str, role: str = "content", order: int = 0,
              indexable: bool = True) -> Fragment:
    return Fragment(
        book_id=34901, path=f"1.f{order}", work_key="on-liberty|mill",
        global_order=order, text=text, role=role, indexable=indexable,
        word_count=len(text.split()),
    )


def test_a_sentence_shorter_than_the_band_is_rejected() -> None:
    fragments = [_fragment("Too short here.")]

    assert gold_candidates.sentence_candidates(fragments) == []


def test_a_sentence_longer_than_the_band_is_rejected() -> None:
    long_text = " ".join(["word"] * 20) + "."
    fragments = [_fragment(long_text)]

    assert gold_candidates.sentence_candidates(fragments) == []


def test_the_final_punctuation_is_stripped() -> None:
    """Hand-written questions carry no trailing period, and the string stays a
    literal substring of the corpus either way."""
    fragments = [_fragment("The individual has no chance against the social organism.")]

    assert gold_candidates.sentence_candidates(fragments) == [
        "The individual has no chance against the social organism"]


def test_front_matter_is_not_a_source_of_questions() -> None:
    """`role` separates the book from the publisher's title page and the
    editor's introduction."""
    fragments = [
        _fragment("The Walter Scott Publishing Company sells this.", role="title_page"),
        _fragment("Mill was born on the twentieth of May in the year.", role="introduction"),
        _fragment("The individual has no chance against the social organism.", role="content"),
    ]

    assert gold_candidates.sentence_candidates(fragments) == [
        "The individual has no chance against the social organism"]


def test_a_non_indexable_fragment_is_not_a_source_of_questions() -> None:
    """Search never sees it, so a question anchored there could never be hit."""
    fragments = [_fragment("The individual has no chance against it.", indexable=False)]

    assert gold_candidates.sentence_candidates(fragments) == []


def test_a_sentence_truncated_by_an_abbreviation_is_rejected() -> None:
    """`split_sentences` breaks at 'Mr.', leaving a fragment nobody would search."""
    fragments = [_fragment("Mill was introduced to her at a dinner-party at Mr. "
                            "Taylor's house, where others were also present.")]

    candidates = gold_candidates.sentence_candidates(fragments)

    assert not any(c.endswith("Mr") for c in candidates)


def test_a_sentence_ending_in_a_single_initial_is_rejected() -> None:
    fragments = [_fragment("There were present, amongst several others, Roebuck and W. "
                            "Fox arrived later with Miss Harriet Martineau also.")]

    candidates = gold_candidates.sentence_candidates(fragments)

    assert not any(c.endswith(" W") for c in candidates)


def test_a_candidate_spanning_a_paragraph_break_is_rejected() -> None:
    """`chunk_book.py` joins paragraphs with '\\n\\n', and `split_sentences`
    only breaks on .!? followed by whitespace — a paragraph ending in closing
    punctuation ('."') skips that boundary, so its tail can fuse with the next
    paragraph's head into one candidate carrying a literal newline."""
    fused = "The organism died.\"\n\nThe next chapter opens on a Tuesday morning."
    fragments = [_fragment(fused)]

    assert gold_candidates.sentence_candidates(fragments) == []


def test_candidates_keep_reading_order() -> None:
    fragments = [
        _fragment("The very first sentence of the whole book here.", order=0),
        _fragment("The very last sentence of the whole book here.", order=1),
    ]

    assert gold_candidates.sentence_candidates(fragments) == [
        "The very first sentence of the whole book here",
        "The very last sentence of the whole book here",
    ]


def test_spread_samples_across_the_whole_range_not_the_start() -> None:
    """Taking the first n concentrates every question in the opening pages."""
    items = [str(i) for i in range(100)]

    assert gold_candidates.spread(items, 4) == ["12", "37", "62", "87"]


def test_spread_returns_everything_when_asked_for_more_than_exists() -> None:
    assert gold_candidates.spread(["a", "b"], 5) == ["a", "b"]


def test_spread_of_nothing_is_nothing() -> None:
    assert gold_candidates.spread([], 3) == []


def test_a_term_shorter_than_the_minimum_is_rejected() -> None:
    fragments = [_fragment("The cat sat upon the mat and slept all day.")]

    assert gold_candidates.term_candidates(fragments) == []


def test_terms_come_back_rarest_first() -> None:
    """`Carnuntum` appearing once beats a word appearing throughout the book."""
    fragments = [_fragment("Carnuntum appears once. Frequent frequent frequent frequent.")]

    assert gold_candidates.term_candidates(fragments)[0] == "Carnuntum"


def test_a_term_keeps_the_surface_form() -> None:
    """`Gryphon`, never `gryphon` — the gold set carries what the page carries."""
    fragments = [_fragment("The Gryphon spoke to Alice about the lobster dance.")]

    assert "Gryphon" in gold_candidates.term_candidates(fragments)
