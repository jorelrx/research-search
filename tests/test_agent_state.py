"""Durable state for the agent. Every assertion here is a round trip through
a real SQLite file — the store is small enough that faking it would only test
the fake.
"""
from __future__ import annotations

import pytest

from agent.state import State


@pytest.fixture()
def state(tmp_path):
    return State(tmp_path / "state.db")


def test_a_question_comes_back_open_until_a_probe_answers_it(state):
    question_id = state.add_question("What is amor fati?", "en", "concept")

    assert [q.id for q in state.open_questions()] == [question_id]

    state.record_probe(question_id, top1_book=None, top1_path=None,
                       verdict="empty", note="nothing ingested yet")
    assert [q.id for q in state.open_questions()] == [question_id]

    state.record_probe(question_id, top1_book=1656, top1_path="ch3/p2",
                       verdict="answered", note="Epictetus, Discourses")
    assert state.open_questions() == []


def test_open_questions_report_their_latest_verdict_and_are_oldest_first(state):
    first = state.add_question("Q1", "en", "concept")
    second = state.add_question("Q2", "pt", "concept")
    state.record_probe(first, None, None, "weak", "wrong book")

    opened = state.open_questions(limit=10)
    assert [q.id for q in opened] == [first, second]
    assert opened[0].last_verdict == "weak"
    assert opened[1].last_verdict == ""


def test_open_questions_respects_the_limit(state):
    for index in range(5):
        state.add_question(f"Q{index}", "en", "concept")

    assert len(state.open_questions(limit=2)) == 2


def test_counts_and_language_coverage_summarise_the_curriculum(state):
    english = state.add_question("Q1", "en", "concept")
    state.add_question("Q2", "en", "concept")
    state.add_question("Q3", "pt", "concept")
    state.record_probe(english, 11, "ch1/p1", "answered", "")

    assert state.counts() == {"questions": 3, "answered": 1, "open": 2,
                              "books_ingested": 0, "books_removed": 0}
    assert state.language_coverage() == {"en": 2, "pt": 1}


def test_the_allowlist_only_admits_what_discover_returned(state):
    assert state.is_allowed(2680) is False

    state.allow(2680, query="stoicism")
    assert state.is_allowed(2680) is True


def test_a_book_is_agent_ingested_only_between_ingest_and_removal(state):
    state.note_book(2680, "Meditations", discovered_by="stoicism",
                    parsed_coverage=0.97)
    assert state.agent_ingested(2680) is False

    state.mark_ingested(2680)
    assert state.agent_ingested(2680) is True

    state.mark_removed(2680)
    assert state.agent_ingested(2680) is False
    assert state.counts()["books_removed"] == 1


def test_marking_a_book_ingested_does_not_erase_what_discover_learned(state):
    """`note_book` is called again with blanks by `mark_ingested`; the title
    and the query that found the book must survive that."""
    state.note_book(2680, "Meditations", discovered_by="stoicism",
                    parsed_coverage=0.97)

    state.mark_ingested(2680)

    stored = state.books()[0]
    assert stored["title"] == "Meditations"
    assert stored["discovered_by"] == "stoicism"
    assert stored["parsed_coverage"] == 0.97


def test_a_later_note_book_still_fills_in_what_was_blank(state):
    state.note_book(2680, "", "stoicism")

    state.note_book(2680, "Meditations", "", parsed_coverage=0.97)

    stored = state.books()[0]
    assert stored["title"] == "Meditations"
    assert stored["discovered_by"] == "stoicism"


def test_find_question_returns_the_row_id_or_none(state):
    assert state.find_question("What is amor fati?") is None

    question_id = state.add_question("What is amor fati?", "en", "concept")
    assert state.find_question("What is amor fati?") == question_id


def test_decisions_are_logged_newest_first_and_counted_by_tool(state):
    episode = state.start_episode()
    state.log_decision(episode, "search", {"q": "fate"}, "0 passages")
    state.log_decision(episode, "discover", {"q": "stoicism"}, "10 candidates")
    state.log_decision(episode, "search", {"q": "virtue"}, "3 passages")

    recent = state.recent_decisions(limit=2)
    assert len(recent) == 2
    assert "virtue" in recent[0]
    assert state.decision_counts() == {"search": 2, "discover": 1}


def test_the_closing_note_of_the_last_finished_episode_is_what_seeds_the_next(state):
    assert state.last_closing_note() == ""

    first = state.start_episode()
    state.close_episode(first, cycles=4, closing_note="ingested 2680, verify next")
    second = state.start_episode()
    assert state.last_closing_note() == "ingested 2680, verify next"

    state.close_episode(second, cycles=1, closing_note="verified 2680")
    assert state.last_closing_note() == "verified 2680"


def test_a_pending_job_survives_a_restart(state, tmp_path):
    episode = state.start_episode()
    state.set_pending_job(episode, "job-abc")

    assert State(tmp_path / "state.db").pending_job() == "job-abc"


def test_reopening_the_same_file_keeps_everything(state, tmp_path):
    state.add_question("Q1", "en", "concept")

    assert State(tmp_path / "state.db").counts()["questions"] == 1


def test_a_book_the_agent_ingested_is_in_the_acervo(tmp_path):
    """Prevents: the agent queueing a second ingest job for a book it brought
    in itself an hour ago."""
    state = State(tmp_path / "state.db")
    state.mark_ingested(2680)

    assert state.already_in_acervo(2680) is True


def test_a_book_the_acervo_already_had_is_in_the_acervo(tmp_path):
    """Prevents: the same waste for a book a human ingested — `preexisting`
    books never get `ingested_at`, so a check on that column alone misses
    them."""
    state = State(tmp_path / "state.db")
    state.mark_preexisting(1656)

    assert state.already_in_acervo(1656) is True


def test_a_book_the_agent_removed_is_not_in_the_acervo(tmp_path):
    """A book removed for bad coverage must be ingestable again — otherwise a
    bad parse would lock the acervo out of that book forever."""
    state = State(tmp_path / "state.db")
    state.mark_ingested(2680)
    state.mark_removed(2680)

    assert state.already_in_acervo(2680) is False


def test_a_merely_discovered_book_is_not_in_the_acervo(tmp_path):
    """`discover` writes a row per candidate. A row is not an ingestion."""
    state = State(tmp_path / "state.db")
    state.allow(11, "alice")
    state.note_book(11, "Alice", "alice")

    assert state.already_in_acervo(11) is False
