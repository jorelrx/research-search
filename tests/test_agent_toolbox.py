"""The invariants. These are the tests that make the difference between a 9B
model drifting and a 9B model damaging the acervo, so each one names the
damage it prevents.
"""
from __future__ import annotations

import pytest

from agent.acervo import AcervoError, AcervoUnavailable
from agent.state import State
from agent.toolbox import MAX_CYCLES, TOOLS, Toolbox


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


def test_ingesting_a_book_the_acervo_already_has_is_refused(state):
    """Prevents: a wasted cycle. The API would no-op the job (`IngestBook`
    skips a `completed` book), but the agent would still spend a tool call, a
    job and a polling wait to find that out."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    state.mark_preexisting(2680)

    result = toolbox.call("ingest", {"book_id": 2680})

    assert "error" in result
    assert "another" in result["error"]
    assert acervo.calls == []


def test_ingesting_a_book_the_agent_itself_brought_in_is_refused(state):
    """Prevents: the agent re-ingesting its own earlier work — the same book,
    rediscovered by the same query in a later episode, would otherwise queue
    a second job and a second polling wait for text already sitting in
    Postgres, on top of a job the API would just no-op anyway."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)

    assert "error" in toolbox.call("ingest", {"book_id": 2680})


def test_a_removed_book_can_be_ingested_again(state):
    """A book removed for bad coverage must stay ingestable — a reparse may
    well succeed where the first one failed."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    state.mark_removed(2680)

    assert "error" not in toolbox.call("ingest", {"book_id": 2680})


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


def _discover_box(state, tmp_path, candidates):
    acervo = FakeAcervo(discover={"query": "stoicism", "candidates": candidates})
    return Toolbox(acervo=acervo, state=state,
                   episode_id=state.start_episode(),
                   unanswered_file=tmp_path / "unanswered.txt",
                   cache_dir=tmp_path / "cache")


def test_discover_marks_the_candidates_already_on_disk(state, tmp_path):
    """Prevents: the agent picking a 3MB download over a book already sitting
    in `.cache_gutendex/`. 51 of the 61 cached books had never been surfaced."""
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "2680-h.html").write_text("<html>", encoding="utf-8")
    toolbox = _discover_box(state, tmp_path, [
        {"id": 2680, "title": "Meditations", "download_count": 10},
        {"id": 1656, "title": "Mother Night", "download_count": 99},
    ])

    result = toolbox.call("discover", {"q": "stoicism"})

    by_id = {c["id"]: c["cached"] for c in result["candidates"]}
    assert by_id == {2680: True, 1656: False}


def test_discover_puts_the_cached_candidates_first(state, tmp_path):
    """Even against a much more popular uncached book — popularity is not what
    the agent is optimising when a book is already paid for."""
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "2680-h.html").write_text("<html>", encoding="utf-8")
    toolbox = _discover_box(state, tmp_path, [
        {"id": 1656, "title": "Mother Night", "download_count": 99},
        {"id": 2680, "title": "Meditations", "download_count": 10},
    ])

    result = toolbox.call("discover", {"q": "stoicism"})

    assert [c["id"] for c in result["candidates"]] == [2680, 1656]


def test_discover_sinks_the_books_the_acervo_already_has(state, tmp_path):
    """An ingested book is refused by `ingest`, so it is the least useful thing
    the model can look at — cached or not."""
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "2680-h.html").write_text("<html>", encoding="utf-8")
    toolbox = _discover_box(state, tmp_path, [
        {"id": 2680, "title": "Meditations", "download_count": 10,
         "ingested": True},
        {"id": 1656, "title": "Mother Night", "download_count": 99},
    ])

    result = toolbox.call("discover", {"q": "stoicism"})

    assert [c["id"] for c in result["candidates"]] == [1656, 2680]


def test_a_missing_cache_directory_is_not_an_error(state, tmp_path):
    """The agent may run before anything has ever been fetched."""
    toolbox = _discover_box(state, tmp_path, [
        {"id": 2680, "title": "Meditations", "download_count": 10}])

    result = toolbox.call("discover", {"q": "stoicism"})

    assert result["candidates"][0]["cached"] is False


# -- discovering with terms instead of a question ------------------------


class ScriptedAcervo:
    """A `discover` that answers per query, so a fallback ladder is visible."""

    def __init__(self, **by_query):
        self.by_query = by_query
        self.queries: list[str] = []

    def discover(self, q: str) -> dict:
        self.queries.append(q)
        return {"query": q,
                "candidates": self.by_query.get(q, []),
                "fronts": {}}


def _scripted_box(state, tmp_path, acervo):
    return Toolbox(acervo=acervo, state=state,
                   episode_id=state.start_episode(),
                   unanswered_file=tmp_path / "unanswered.txt",
                   cache_dir=tmp_path / "cache")


def test_discover_does_not_fall_back_when_the_question_already_matched(
        state, tmp_path):
    """A term the model got right is left alone — the ladder costs requests."""
    acervo = ScriptedAcervo(
        stoicism=[{"id": 2680, "title": "Meditations", "download_count": 10}])

    _scripted_box(state, tmp_path, acervo).call("discover", {"q": "stoicism"})

    assert acervo.queries == ["stoicism"]


def test_discover_retries_with_terms_when_the_question_matches_nothing(
        state, tmp_path):
    """Prevents: the agent reading Gutendex's AND-of-every-word as `Project
    Gutenberg does not have this material`, and ingesting nothing all episode."""
    acervo = ScriptedAcervo(
        **{"Kant": [{"id": 5684, "title": "Kritik", "download_count": 10}]})
    toolbox = _scripted_box(state, tmp_path, acervo)

    result = toolbox.call("discover", {"q": "O que é o dever segundo Kant?"})

    assert acervo.queries == ["O que é o dever segundo Kant?", "Kant"]
    assert [c["id"] for c in result["candidates"]] == [5684]
    assert result["searched_as"] == "Kant"


def test_the_fallback_stops_at_the_first_term_that_answers(state, tmp_path):
    """Merging every rung would mix subjects — `Kant` and `dever` are two
    different shelves — and pay for requests the agent does not need."""
    acervo = ScriptedAcervo(
        **{"Kant": [{"id": 5684, "title": "Kritik", "download_count": 10}],
           "dever": [{"id": 1, "title": "Duty", "download_count": 1}]})
    toolbox = _scripted_box(state, tmp_path, acervo)

    toolbox.call("discover", {"q": "O que é o dever segundo Kant?"})

    assert "dever" not in acervo.queries


def test_the_term_that_answered_is_the_provenance_recorded(state, tmp_path):
    """The digest tells the model how a book was found. The question that
    found nothing is a lie about that; the term that worked is not."""
    acervo = ScriptedAcervo(
        **{"Kant": [{"id": 5684, "title": "Kritik", "download_count": 10}]})
    toolbox = _scripted_box(state, tmp_path, acervo)

    toolbox.call("discover", {"q": "O que é o dever segundo Kant?"})

    assert state.is_allowed(5684) is True
    assert [b["discovered_by"] for b in state.books()] == ["Kant"]


def test_a_discover_that_finds_nothing_at_all_says_why(state, tmp_path):
    """An empty result alone teaches the model nothing, so it asks the next
    question the same way. The note is what changes the next call."""
    acervo = ScriptedAcervo()
    toolbox = _scripted_box(state, tmp_path, acervo)

    result = toolbox.call("discover", {"q": "O que é o dever segundo Kant?"})

    assert result["candidates"] == []
    assert "Kant" in result["note"]
    assert "searched_as" not in result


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
    """`_delete_book` reads coverage from a fresh `parse_book` call, not from
    `get_book` — `GET /books/{id}` stopped carrying it once the schema-5.0
    rewrite dropped parser-process state from `BookDetail`."""
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "ok"},
                        parse_book={"coverage": 0.62},
                        delete_book={"book_id": 2680, "removed": True})

    assert box(acervo, state).call("delete_book", {"book_id": 2680})["removed"]


def test_delete_refuses_every_dense_reading_that_is_not_evidence_of_death(state):
    """Prevents: a transient Qdrant outage ('unknown') or a book mid-ingest
    ('empty') reading as dead and licensing a delete. Names every value
    `_dense_of` can return besides the two dead ones — a narrower test is
    exactly how Critical 1 shipped green the first time."""
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)

    for dense in ("ok", "unknown", "empty", "0/64"):
        acervo = FakeAcervo(get_book={"id": 2680, "dense": dense, "coverage": 0.97})
        result = box(acervo, state).call("delete_book", {"book_id": 2680})

        assert "error" in result, f"dense={dense!r} must refuse the delete"
        assert all(call[0] != "delete_book" for call in acervo.calls)


def test_delete_is_allowed_when_the_sample_finds_zero_vectors(state):
    """The 'N/M' shape with N > 0 is the other dead reading besides 'DEAD'."""
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "3/64", "coverage": 0.97},
                        delete_book={"book_id": 2680, "removed": True})

    result = box(acervo, state).call("delete_book", {"book_id": 2680})

    assert result == {"book_id": 2680, "removed": True}


def test_ingesting_a_preexisting_book_confers_no_removal_rights(state):
    """Prevents: discovering a book a human already ingested, "ingesting" it
    as a no-op against the API, and inheriting removal rights over someone
    else's book. Walks the full discover -> ingest -> delete path."""
    acervo = FakeAcervo(
        discover={"query": "stoicism", "candidates": [
            {"id": 2680, "title": "Meditations", "ingested": True}]},
        ingest={"job_id": None, "state": "already ingested"},
        get_book={"id": 2680, "dense": "DEAD", "coverage": 0.99})
    toolbox = box(acervo, state)

    toolbox.call("discover", {"q": "stoicism", "limit": 10})
    toolbox.call("ingest", {"book_id": 2680})
    result = toolbox.call("delete_book", {"book_id": 2680})

    assert "error" in result
    assert all(call[0] != "delete_book" for call in acervo.calls)


def test_rediscovering_the_agents_own_book_does_not_strip_provenance(state):
    """Prevents: /discover reporting ingested: true for a book the agent
    itself brought in during an earlier episode — ordinary operation, since
    the agent re-runs discover queries to look for more material on a
    subject it already covers — permanently disowning that book."""
    acervo = FakeAcervo(
        discover={"query": "stoicism", "candidates": [
            {"id": 11, "title": "Meditations", "ingested": False}]},
        ingest={"job_id": "j1", "state": "queued"})
    toolbox = box(acervo, state)
    toolbox.call("discover", {"q": "stoicism", "limit": 10})
    toolbox.call("ingest", {"book_id": 11})

    # A later episode re-runs the same query; the acervo now reports the
    # book as already ingested, because the agent is the one who ingested it.
    toolbox.acervo = FakeAcervo(
        discover={"query": "stoicism", "candidates": [
            {"id": 11, "title": "Meditations", "ingested": True}]},
        get_book={"id": 11, "dense": "DEAD", "coverage": 0.97},
        delete_book={"book_id": 11, "removed": True},
        reindex={"job_id": "j2", "state": "queued"})
    toolbox.call("discover", {"q": "stoicism", "limit": 10})

    assert toolbox.call("reindex", {"book_id": 11})["job_id"] == "j2"
    assert toolbox.call("delete_book", {"book_id": 11})["removed"] is True


def test_discovering_a_humans_book_as_ingested_still_refuses_removal(state):
    """The other direction from the test above: a book the agent never
    ingested must stay refused for reindex and delete_book even after
    /discover reports it ingested: true — no call for either reaches the
    fake. This is the guard the preexisting flag exists for."""
    acervo = FakeAcervo(discover={"query": "stoicism", "candidates": [
        {"id": 2680, "title": "Meditations", "ingested": True}]})
    toolbox = box(acervo, state)
    toolbox.call("discover", {"q": "stoicism", "limit": 10})

    reindex_result = toolbox.call("reindex", {"book_id": 2680})
    delete_result = toolbox.call("delete_book", {"book_id": 2680})

    assert "error" in reindex_result
    assert "error" in delete_result
    assert all(call[0] not in ("reindex", "delete_book") for call in acervo.calls)


def test_an_inconclusive_dense_reading_is_not_described_as_healthy(state):
    """'unknown' means the health check itself failed (e.g. Qdrant
    unreachable during the sample); the refusal message must not call that
    healthy, only 'ok' or a confirmed-clean sample earns that word."""
    state.allow(2680, "stoicism")
    state.mark_ingested(2680)
    acervo = FakeAcervo(get_book={"id": 2680, "dense": "unknown", "coverage": 0.97})

    result = box(acervo, state).call("delete_book", {"book_id": 2680})

    assert "healthy" not in result["error"]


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


def test_call_never_raises_for_an_exception_outside_the_acervo_hierarchy(state):
    """Prevents: a failure past `acervo.py`'s own HTTPError/URLError handling
    (a read timeout, say) escaping `call` instead of becoming a tool error."""
    acervo = FakeAcervo(get_book=TimeoutError("read timed out"))
    result = box(acervo, state).call("get_book", {"book_id": 99})

    assert "error" in result
    assert "get_book" in result["error"]


def test_a_malformed_record_argument_is_an_error_not_a_crash(state):
    """Prevents: `call`'s "never raises" contract breaking on a shape a model
    produces naturally — a whole object where a bare id was asked for. Any
    exception this reaches (KeyError, TypeError, sqlite3.ProgrammingError...)
    must become a dict, not propagate out of `call`."""
    toolbox = box(FakeAcervo(), state)

    result = toolbox.call("record", {
        "question": "What is amor fati?", "language": "en", "kind": "concept",
        "verdict": "answered", "top1_book": {"id": 2680, "title": "Meditations"}})

    assert "error" not in result
    assert result["verdict"] == "answered"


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
    # Assigns a different episode question first so this question's own
    # second verdict is not the one Task 3 gates behind an ingestion — this
    # test is about row reuse, not about that gate.
    toolbox.assign_question("O que e ataraxia?")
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


# -- the pending job -----------------------------------------------------


def _mid_ingest(state, job_state: str):
    """A toolbox that has just started an ingest job in `job_state`."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": job_state, "kind": "ingest"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    toolbox.call("ingest", {"book_id": 2680})
    return toolbox, acervo


PROBE = {"question": "What is amor fati?", "language": "en",
         "kind": "concept", "verdict": "empty", "note": ""}


def test_a_second_verdict_on_the_same_question_is_refused_while_the_job_runs(state):
    """Prevents: the agent closing a question on a search that ran while the
    very book meant to answer it was still being written to the acervo."""
    toolbox, _ = _mid_ingest(state, "running")
    toolbox.call("record", PROBE)

    result = toolbox.call("record", {**PROBE, "verdict": "answered"})

    assert "error" in result
    assert "job-1" in result["error"]
    assert state.open_questions()[0].last_verdict == "empty"


def test_a_first_verdict_on_a_new_question_is_allowed_while_the_job_runs(state):
    """Prevents: the guard stalling the whole episode — probing questions the
    running ingestion has nothing to do with is real work."""
    toolbox, _ = _mid_ingest(state, "running")

    result = toolbox.call("record", {**PROBE, "question": "O que e ataraxia?",
                                     "language": "pt"})

    assert "error" not in result
    assert state.counts()["questions"] == 1


def test_a_second_verdict_is_allowed_once_the_job_finished(state):
    """The guard is a wait, not a ban: a completed job releases it, and the
    job stops being pending."""
    toolbox, _ = _mid_ingest(state, "completed")
    toolbox.call("record", PROBE)

    result = toolbox.call("record", {**PROBE, "verdict": "answered"})

    assert "error" not in result
    assert state.open_questions() == []
    assert state.pending_job() == ""


def test_polling_a_finished_job_clears_the_pending_job(state):
    """Prevents: `pending_job` never returning to empty — nothing ever wrote
    it back, so one ingest id stayed "pending" for the rest of the run and
    would refuse every re-verification after it."""
    toolbox, _ = _mid_ingest(state, "failed")

    toolbox.call("job_status", {"job_id": "job-1"})

    assert state.pending_job() == ""


def test_polling_a_running_job_keeps_it_pending(state):
    toolbox, _ = _mid_ingest(state, "running")

    toolbox.call("job_status", {"job_id": "job-1"})

    assert state.pending_job() == "job-1"


def test_an_unreachable_store_does_not_wedge_record_behind_a_pending_job(state):
    """Prevents: a broken store turning the guard into a permanent refusal —
    a poll that cannot be answered is not evidence the job is still running."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status=AcervoUnavailable(0, "connection refused"))
    toolbox = box(acervo, state)
    # A store this broken can never report a completed job either, so PROBE
    # is kept off the episode's own question — Task 3's ingestion gate is not
    # what this test is about.
    toolbox.assign_question("O que e ataraxia?")
    state.allow(2680, "stoicism")
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("record", PROBE)

    result = toolbox.call("record", {**PROBE, "verdict": "answered"})

    assert "error" not in result


# -- the episode's question ----------------------------------------------


def test_end_episode_is_refused_while_the_episode_question_is_open(state):
    """Prevents: the failure this whole change exists for — the model ingesting
    a book and closing the episode without ever checking whether that book
    answered the question it was brought in for."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("What is amor fati?")

    result = toolbox.call("end_episode", {"note": "done for now"})

    assert "error" in result
    assert "What is amor fati?" in result["error"]
    assert toolbox.finished is False


def test_end_episode_is_free_when_no_question_was_assigned(state):
    """An episode against an empty curriculum, or one where the model never
    recorded anything, must still be able to end — otherwise a broken LM
    Studio turns every episode into a run to the call ceiling."""
    toolbox = box(FakeAcervo(), state)

    result = toolbox.call("end_episode", {"note": "nothing to do"})

    assert "error" not in result
    assert toolbox.finished is True


def test_assigning_a_second_question_does_not_replace_the_first(state):
    """The assignment is the episode's contract. A later `record` of some other
    question must not quietly move the goalposts."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("What is amor fati?")
    toolbox.assign_question("O que e ataraxia?")

    assert toolbox.question_text == "What is amor fati?"


def _ingest_and_finish(toolbox, state, book_id=2680, job="job-1"):
    """Enqueue an ingest job and let the model see it complete."""
    state.allow(book_id, "stoicism")
    toolbox.call("ingest", {"book_id": book_id})
    toolbox.call("job_status", {"job_id": job})


def test_a_second_verdict_without_an_ingestion_is_refused(state):
    """Prevents: the model burning all ten cycles on re-runs of the same
    search. A cycle is supposed to cost a book, not a re-read."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" in result
    assert "ingest" in result["error"]
    assert toolbox.cycles == 0


def test_a_second_verdict_after_a_completed_ingestion_counts_a_cycle(state):
    """Prevents: the ingestion gate silently blocking every re-verdict forever
    — a completed ingestion must actually unlock the next verdict, not just
    keep refusing it under a different excuse."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" not in result
    assert toolbox.cycles == 1


def test_a_failed_ingestion_does_not_buy_a_verdict(state):
    """Prevents: a network blip counting as an attempt, so the agent gives up
    on a question it never actually tried to answer."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "failed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)

    assert "error" in toolbox.call("record", {**args, "verdict": "weak"})


def test_one_completed_job_buys_exactly_one_verdict(state):
    """Prevents: the model polling the same finished job ten times and
    spending ten cycles on one book."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)
    toolbox.call("record", {**args, "verdict": "weak"})
    toolbox.call("job_status", {"job_id": "job-1"})

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" in result
    assert toolbox.cycles == 1


def test_answering_the_question_does_not_count_a_cycle(state):
    """Cycles measure failure. An `answered` verdict ends the episode's work,
    so counting it would be nonsense."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    _ingest_and_finish(toolbox, state)

    toolbox.call("record", {**args, "verdict": "answered"})

    assert toolbox.cycles == 0
    assert toolbox.question_answered is True


def test_end_episode_is_allowed_once_the_question_is_answered(state):
    """Prevents: an `answered` verdict on the episode's question failing to
    lift the end-episode gate, leaving the agent stuck driving cycles against
    a question it already resolved."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "completed", "kind": "ingest"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "answered"})

    result = toolbox.call("end_episode", {"note": "closed it"})

    assert "error" not in result
    assert toolbox.finished is True


def test_a_verdict_on_another_question_does_not_count_a_cycle(state):
    """The counter belongs to the episode's question. Probing a different one
    is ordinary work, not an attempt at this one."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("What is amor fati?")

    toolbox.call("record", {"question": "O que e ataraxia?", "language": "pt",
                            "kind": "concept", "verdict": "empty"})

    assert toolbox.cycles == 0
    assert toolbox.question_answered is False


def test_the_first_question_recorded_becomes_the_episode_question(state):
    """Bootstrapping: an empty curriculum has nothing for `run_episode` to
    assign, so the model's own first question takes the slot — otherwise the
    first episode of a fresh acervo would have no obligation at all."""
    toolbox = box(FakeAcervo(), state)

    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "empty"})

    assert toolbox.question_text == "What is amor fati?"
    assert "error" in toolbox.call("end_episode", {"note": "bye"})


def test_bootstrapping_onto_a_question_probed_in_an_earlier_episode_does_not_buy_a_free_cycle(state):
    """Prevents: a question already probed (but not answered) in an earlier
    episode bootstrapping into this episode's question through a plain
    re-verdict, and that re-verdict spending a cycle for free. Because
    `is_episode_question` is computed before the bootstrap happens, it is
    False the moment the ingestion gate is checked — so without gating the
    cycle increment on it too, this path recorded a verdict, took the
    episode's slot, and counted a cycle in the same call, without the gate
    ever getting a chance to refuse it. One of the ten cycles gone for
    nothing ingested, every episode that starts against a question like this."""
    question_id = state.add_question("What is amor fati?", "en", "concept")
    state.record_probe(question_id, None, None, "weak", "from an earlier episode")
    toolbox = box(FakeAcervo(), state)

    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "weak", "note": ""})

    assert toolbox.cycles == 0


# -- giving up after ten cycles ------------------------------------------


def _exhaust(toolbox, state, question="What is amor fati?"):
    """Drive the episode's question through MAX_CYCLES failed cycles."""
    args = {"question": question, "language": "en", "kind": "concept",
            "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    for n in range(MAX_CYCLES):
        state.allow(1000 + n, "stoicism")
        toolbox.call("ingest", {"book_id": 1000 + n})
        toolbox.call("job_status", {"job_id": f"job-{n}"})
        toolbox.call("record", {**args, "verdict": "weak"})


def _exhausting_acervo(job_ids):
    """An acervo whose `ingest` hands out a fresh job id each time."""
    class _Acervo(FakeAcervo):
        def ingest(self, book_id, reingest=False):
            self.calls.append(("ingest", (book_id,), {}))
            return {"job_id": job_ids.pop(0)}
    return _Acervo(job_status={"state": "completed", "kind": "ingest"})


def test_ten_failed_cycles_release_the_episode(state, tmp_path):
    """The escape hatch: a question the acervo cannot answer must not hold the
    agent forever."""
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(),
                      unanswered_file=tmp_path / "unanswered.txt")
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert toolbox.cycles == MAX_CYCLES
    assert "error" not in toolbox.call("end_episode", {"note": "gave up"})


def test_a_question_written_off_lands_in_the_unanswered_file(state, tmp_path):
    """Prevents: the give-up being invisible. A `weak` verdict is never logged
    by the API — only an empty 200 is — so for those this write is the only
    record that the acervo was asked and could not answer."""
    path = tmp_path / "unanswered.txt"
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(), unanswered_file=path)
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert path.read_text(encoding="utf-8") == "What is amor fati?\n"


def test_the_written_off_question_stays_open_in_the_curriculum(state, tmp_path):
    """The acervo grows. What cannot be answered today may be answerable in
    twenty books, so giving up is not a terminal verdict."""
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(),
                      unanswered_file=tmp_path / "unanswered.txt")
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert [q.text for q in state.open_questions()] == ["What is amor fati?"]


def test_the_unanswered_file_does_not_repeat_a_question(state, tmp_path):
    """Same contract as `FileUnansweredLog`: one line per question, ever."""
    path = tmp_path / "unanswered.txt"
    path.write_text("What is amor fati?\n", encoding="utf-8")
    acervo = _exhausting_acervo([f"job-{n}" for n in range(MAX_CYCLES)])
    toolbox = Toolbox(acervo=acervo, state=state,
                      episode_id=state.start_episode(), unanswered_file=path)
    toolbox.assign_question("What is amor fati?")
    _exhaust(toolbox, state)

    assert path.read_text(encoding="utf-8") == "What is amor fati?\n"


# -- schema hygiene ------------------------------------------------------


# -- a failed ingest must not lock its book out of retry -------------------


def test_a_failed_ingest_does_not_lock_the_book_out_of_retry(state):
    """Prevents: `_ingest` calling `state.mark_ingested` on the 202, before any
    outcome is known, combined with the `already_in_acervo` refusal this
    branch added, permanently blocking a retry of a book whose job later
    failed. Before this branch the agent could simply call `ingest` again and
    the API would resume the work; `delete_book` cannot heal this either, so
    without a fix the book is stuck forever."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "failed", "kind": "ingest"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("job_status", {"job_id": "job-1"})

    result = toolbox.call("ingest", {"book_id": 2680})

    assert "error" not in result


def test_a_cancelled_ingest_does_not_lock_the_book_out_of_retry(state):
    """Same protection for the other terminal state that brought no text into
    the acervo — a cancelled job is as much "no attempt happened" as a failed
    one, and must not lock the book out of a future retry either."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "cancelled", "kind": "ingest"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("job_status", {"job_id": "job-1"})

    result = toolbox.call("ingest", {"book_id": 2680})

    assert "error" not in result


def test_a_completed_retry_relocks_the_book_against_further_ingestion(state):
    """The unlock is scoped to the failure: once a retried ingest genuinely
    completes, the book really is in the acervo again, so the ordinary
    already-in-acervo refusal must resume rather than staying lifted forever
    because of the earlier failure."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "failed", "kind": "ingest"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("job_status", {"job_id": "job-1"})

    toolbox.acervo = FakeAcervo(ingest={"job_id": "job-2"},
                                job_status={"state": "completed", "kind": "ingest"})
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("job_status", {"job_id": "job-2"})

    result = toolbox.call("ingest", {"book_id": 2680})

    assert "error" in result


def test_a_failed_job_for_a_different_book_does_not_unlock_this_one(state):
    """The retry unlock must be keyed to the book the failed job was actually
    enqueued for — a dict of job id to book id, not a bare set — otherwise
    any failure anywhere would incorrectly unlock every already-ingested
    book."""
    acervo = FakeAcervo(ingest={"job_id": "job-1"},
                        job_status={"state": "failed", "kind": "ingest"})
    toolbox = box(acervo, state)
    state.allow(2680, "stoicism")
    state.allow(11, "meditations")
    state.mark_preexisting(11)
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("job_status", {"job_id": "job-1"})

    result = toolbox.call("ingest", {"book_id": 11})

    assert "error" in result


# -- a cycle that ingests more than one book -------------------------------


class _TwoJobAcervo(FakeAcervo):
    """Hands out a fresh job id per `ingest` call and answers `job_status`
    differently per job id, the way the real API does — `FakeAcervo`'s own
    `__getattr__` ignores arguments and always replays the same canned value,
    which cannot express two jobs in two different states at once."""

    def __init__(self, job_ids, states):
        super().__init__()
        self._job_ids = list(job_ids)
        self._states = dict(states)

    def ingest(self, book_id, reingest=False):
        self.calls.append(("ingest", (book_id,), {}))
        return {"job_id": self._job_ids.pop(0)}

    def job_status(self, job_id):
        self.calls.append(("job_status", (job_id,), {}))
        return {"state": self._states.get(job_id, "unknown"), "kind": "ingest"}


def test_blocking_job_sees_every_job_a_cycle_enqueued_not_only_the_last(state):
    """Prevents: `_blocking_job` trusting `state.pending_job()`, a single
    column that a second `ingest` in the same cycle silently overwrites — the
    design explicitly sanctions ingesting more than one book per cycle.
    Ingest A then B and finish B first: the stale column reads empty, so a
    re-verdict would be wrongly allowed while A is still writing to the
    acervo, and the verdict would judge a search that missed A's text."""
    acervo = _TwoJobAcervo(["job-A", "job-B"],
                          {"job-A": "running", "job-B": "completed"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    state.allow(2680, "stoicism")
    state.allow(11, "meditations")
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("ingest", {"book_id": 11})
    toolbox.call("job_status", {"job_id": "job-B"})

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" in result
    assert "job-A" in result["error"]


def test_blocking_job_does_not_repoll_a_job_already_seen_terminal(state):
    """A job observed `completed` once must not be polled again by a later
    `_blocking_job` check — it is done being tracked, so the second cycle's
    re-verdict should see only the still-running job."""
    acervo = _TwoJobAcervo(["job-A", "job-B"],
                          {"job-A": "completed", "job-B": "running"})
    toolbox = box(acervo, state)
    toolbox.assign_question("What is amor fati?")
    args = {"question": "What is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)
    state.allow(2680, "stoicism")
    toolbox.call("ingest", {"book_id": 2680})
    toolbox.call("job_status", {"job_id": "job-A"})

    state.allow(11, "meditations")
    toolbox.call("ingest", {"book_id": 11})
    result = toolbox.call("record", {**args, "verdict": "weak"})
    polls_of_job_a = len([c for c in acervo.calls
                          if c[0] == "job_status" and c[1] == ("job-A",)])

    assert "error" in result
    assert "job-B" in result["error"]
    assert polls_of_job_a == 1


# -- case-insensitive matching on the episode's own question ---------------


def test_a_case_paraphrase_of_the_episode_question_answers_it(state):
    """Prevents: the model retyping its own assigned question with different
    case failing to register as answering the SAME question because the
    bottom-of-`_record` comparison was exact-string. `question_answered`
    would stay False forever, `end_episode` would keep refusing, and the
    episode would burn to the 200-call ceiling on a question it actually
    resolved."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("What is amor fati?")

    toolbox.call("record", {"question": "what IS   Amor Fati?",
                            "language": "en", "kind": "concept",
                            "verdict": "answered", "note": "found it"})

    assert toolbox.question_answered is True
    assert "error" not in toolbox.call("end_episode", {"note": "done"})


def test_a_case_paraphrase_of_the_episode_question_is_still_gated_like_a_re_verdict(state):
    """Prevents: `is_episode_question`'s exact-string comparison silently
    exempting a case-paraphrased re-verdict from the ingestion gate — the
    model could otherwise burn free re-verdicts on its own assigned question
    just by retyping its case differently each time, never once tripping the
    "ingest something first" refusal."""
    toolbox = box(FakeAcervo(), state)
    toolbox.assign_question("WHAT IS AMOR FATI?")
    args = {"question": "what is amor fati?", "language": "en",
            "kind": "concept", "verdict": "empty", "note": ""}
    toolbox.call("record", args)

    result = toolbox.call("record", {**args, "verdict": "weak"})

    assert "error" in result
    assert "ingest" in result["error"]


# -- blank question text --------------------------------------------------


def test_recording_a_blank_question_is_refused(state):
    """Prevents: an empty question creating a curriculum row. That row would
    become the oldest open question forever (never answerable to
    'answered'), so every later `run_episode` bootstraps onto it via
    `assign_question("")` — a no-op, since `question_text` starts falsy —
    which durably disables `_end_episode`'s gate (`if self.question_text and
    ...` is falsy for "") in every future episode."""
    toolbox = box(FakeAcervo(), state)

    result = toolbox.call("record", {"question": "", "language": "en",
                                     "kind": "concept", "verdict": "empty"})

    assert "error" in result
    assert state.counts()["questions"] == 0


def test_recording_a_whitespace_only_question_is_refused(state):
    """Same damage as the empty-string case: `"" == "   "` is False, but both
    are equally meaningless as a curriculum entry, and both leave
    `question_text` permanently falsy through `assign_question`."""
    toolbox = box(FakeAcervo(), state)

    result = toolbox.call("record", {"question": "   \t  ", "language": "en",
                                     "kind": "concept", "verdict": "empty"})

    assert "error" in result
    assert state.counts()["questions"] == 0


def test_record_normalises_incidental_whitespace_in_the_question_text(state):
    """Prevents: a question stored with stray leading/trailing/doubled
    whitespace creating a second curriculum row later when the model (or a
    human reading the digest back) retypes the same question with different
    incidental spacing — the same normalisation `_log_unanswered` already
    applies to the write-off file, extended to what gets stored."""
    toolbox = box(FakeAcervo(), state)

    toolbox.call("record", {"question": "  What   is amor fati?  ",
                            "language": "en", "kind": "concept",
                            "verdict": "empty"})

    assert state.open_questions()[0].text == "What is amor fati?"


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
