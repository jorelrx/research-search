"""Turning a curriculum question into terms Gutendex can actually match.

Gutendex ANDs every word of `search=` against author and title, and of
`topic=` against subject and shelf. A whole question therefore matches nothing
— not "few results", zero — and the agent read that as "Project Gutenberg does
not have this material". These tests pin the ladder that runs after that zero.
"""
from __future__ import annotations

from agent.terms import MAX_PROBES, probes


def test_a_portuguese_question_yields_its_proper_noun_then_its_content_word():
    assert probes("O que é o dever segundo Kant?") == ["Kant", "dever"]


def test_an_english_question_drops_its_interrogative_and_its_stopwords():
    assert probes("What is virtue according to Aristotle?") == [
        "Aristotle", "virtue"]


def test_adjacent_capitalised_words_stay_one_probe():
    """`Marcus` and `Aurelius` asked separately are two worse queries than the
    name asked whole."""
    assert probes("Marcus Aurelius on discipline") == [
        "Marcus Aurelius", "discipline"]


def test_a_single_term_query_has_no_ladder_below_it():
    """The caller already asked Gutendex this exact string and got nothing;
    handing it back would spend a request to learn the same thing twice."""
    assert probes("stoicism") == []


def test_a_question_made_only_of_stopwords_yields_nothing():
    assert probes("O que é isso?") == []


def test_the_ladder_is_capped():
    """Every rung costs a round trip to the API, which costs two to Gutendex."""
    question = ("Como a virtude, a coragem, a prudência, a justiça e a "
                "temperança formam o caráter?")

    assert len(probes(question)) <= MAX_PROBES


def test_the_longest_words_are_tried_first():
    """No corpus statistics here, so length stands in for rarity: `eudaimonia`
    is a better first probe than `vida`."""
    assert probes("qual a relação entre vida e eudaimonia?") == [
        "eudaimonia", "relação", "vida"]
