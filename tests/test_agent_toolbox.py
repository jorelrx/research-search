"""The invariants. These are the tests that make the difference between a 9B
model drifting and a 9B model damaging the acervo, so each one names the
damage it prevents.
"""
from __future__ import annotations

import pytest

from agent.acervo import AcervoError, AcervoUnavailable
from agent.state import State
from agent.toolbox import TOOLS, Toolbox


class FakeAcervo:
    """Records writes and replays canned reads."""

    def __init__(self, **canned):
        self.canned = canned
        self.calls = []

    def __getattr__(self, name):
        def method(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            value = self.canned.get(name, {})
            if isinstance(value, Exception):
                raise value
            return value
        return method


@pytest.fixture()
def state(tmp_path):
    return State(tmp_path / "state.db")


def box(acervo, state) -> Toolbox:
    return Toolbox(acervo=acervo, state=state, episode_id=state.start_episode())


# -- the allowlist -------------------------------------------------------


def test_ingest_of_a_book_discover_never_returned_is_refused(state):
    """Prevents: a hallucinated Gutenberg id reaching POST /books/{id}/ingest."""
    acervo = FakeAcervo()
    result = box(acervo, state).call("ingest", {"book_id": 999999})

    assert "error" in result
    assert "discover" in result["error"]
    assert acervo.calls == []


def test_discover_puts_its_candidates_on_the_allowlist(state):
    acervo = FakeAcervo(discover={"query": "stoicism", "candidates": [
        {"id": 2680, "title": "Meditations", "authors": ["Aurelius"],
         "languages": ["en"], "subjects": [], "ingested": False}]})
    toolbox = box(acervo, state)

    toolbox.call("discover", {"q": "stoicism", "limit": 10})
    assert state.is_allowed(2680) is True

    toolbox.acervo = FakeAcervo(ingest={"job_id": "j1", "state": "queued"})
    assert toolbox.call("ingest", {"book_id": 2680}) == {
        "job_id": "j1", "state": "queued"}


def test_parse_book_is_gated_by_the_same_allowlist(state):
    """Prevents: burning seconds of HTML fetch on an id the model invented."""
    acervo = FakeAcervo()
    result = box(acervo, state).call("parse_book", {"book_id": 424242})

    assert "error" in result
    assert acervo.calls == []


# -- removal -------------------------------------------------------------


def test_delete_of_a_book_the_agent_did_not_ingest_is_refused(state):
    """Prevents: the agent removing a book a human ingested."""
    acervo = FakeAcervo(get_book={"id": 11, "dense": "ok", "coverage": 0.99})
    result = box(acervo, state).call("delete_book", {"book_id": 11})

    assert "error" in result
    assert "did not ingest" in result["error"]
    assert acervo.calls == []


def test_delete_of_a_healthy_book_the_agent_ingested_is_refused(state):
    """Prevents: the agent churning its own good work."""
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "ok", "coverage": 0.97})

    result = box(acervo, state).call("delete_book", {"book_id": 2680})

    assert "error" in result
    assert "healthy" in result["error"]
    assert all(call[0] != "delete_book" for call in acervo.calls)


def test_delete_is_allowed_when_the_dense_index_is_dead(state):
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "DEAD", "coverage": 0.97},
                        delete_book={"book_id": 2680, "removed": True})

    result = box(acervo, state).call("delete_book", {"book_id": 2680})

    assert result == {"book_id": 2680, "removed": True}
    assert state.agent_ingested(2680) is False


def test_delete_is_allowed_when_coverage_is_below_the_gate(state):
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "ok", "coverage": 0.62},
                        delete_book={"book_id": 2680, "removed": True})

    assert box(acervo, state).call("delete_book", {"book_id": 2680})["removed"]


def test_reindex_is_limited_to_books_the_agent_ingested(state):
    acervo = FakeAcervo()
    result = box(acervo, state).call("reindex", {"book_id": 11})

    assert "error" in result
    assert acervo.calls == []


# -- search and the 503 contract -----------------------------------------


def test_an_empty_result_is_not_reported_as_a_failure(state):
    acervo = FakeAcervo(search={"question": "x", "passages": [], "warnings": []})
    result = box(acervo, state).call("search", {"q": "x"})

    assert "error" not in result
    assert result["passages"] == []


def test_a_503_is_reported_as_an_unhealthy_acervo_not_as_missing_coverage(state):
    """Prevents: the agent concluding the acervo lacks a subject when in fact
    every strategy failed."""
    acervo = FakeAcervo(search=AcervoUnavailable(503, "every strategy warned"))
    toolbox = box(acervo, state)

    result = toolbox.call("search", {"q": "x"})

    assert "error" in result
    assert "unavailable" in result["error"].lower()
    assert "no coverage" not in result["error"].lower()
    assert toolbox.unavailable_streak == 1


def test_the_unavailable_streak_resets_on_a_good_search(state):
    acervo = FakeAcervo(search=AcervoUnavailable(503, "down"))
    toolbox = box(acervo, state)
    toolbox.call("search", {"q": "x"})
    assert toolbox.unavailable_streak == 1

    toolbox.acervo = FakeAcervo(search={"passages": [], "warnings": []})
    toolbox.call("search", {"q": "y"})
    assert toolbox.unavailable_streak == 0


def test_an_api_error_becomes_a_readable_tool_error(state):
    acervo = FakeAcervo(get_book=AcervoError(404, "book 99 not ingested"))
    result = box(acervo, state).call("get_book", {"book_id": 99})

    assert result["error"] == "404: book 99 not ingested"


# -- bookkeeping tools ---------------------------------------------------


def test_record_writes_the_question_and_its_verdict(state):
    toolbox = box(FakeAcervo(), state)

    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "empty",
                            "note": "nothing yet"})

    assert state.counts()["questions"] == 1
    assert state.open_questions()[0].last_verdict == "empty"


def test_record_reuses_the_question_row_when_the_text_repeats(state):
    toolbox = box(FakeAcervo(), state)
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    toolbox.call("record", {**args, "verdict": "answered", "note": "found it"})

    assert state.counts() == {"questions": 1, "answered": 1, "open": 0,
                              "books_ingested": 0, "books_removed": 0}


def test_end_episode_sets_the_closing_note_and_finishes(state):
    toolbox = box(FakeAcervo(), state)

    toolbox.call("end_episode", {"note": "ingested 2680, verify next"})

    assert toolbox.finished is True
    assert toolbox.closing_note == "ingested 2680, verify next"


# -- schema hygiene ------------------------------------------------------


def test_every_declared_tool_is_callable_and_every_callable_is_declared(state):
    toolbox = box(FakeAcervo(), state)
    declared = {tool["function"]["name"] for tool in TOOLS}

    assert declared == set(toolbox.handlers)
    assert len(declared) == 14


def test_an_unknown_tool_name_is_an_error_not_a_crash(state):
    assert "error" in box(FakeAcervo(), state).call("rm_rf", {})


def test_every_call_is_logged_as_a_decision(state):
    toolbox = box(FakeAcervo(search={"passages": []}), state)
    toolbox.call("search", {"q": "x"})
    toolbox.call("ingest", {"book_id": 1})

    assert state.decision_counts() == {"search": 1, "ingest": 1}
