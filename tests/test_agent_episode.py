"""One episode, driven by a scripted LLM. No network, no LM Studio."""
from __future__ import annotations

import json

import pytest

from agent.episode import _short, build_digest, run_episode
from agent.state import State
from agent.toolbox import Toolbox


class ScriptedLLM:
    """Replays a list of assistant messages, one per chat() call."""

    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    def chat(self, messages, tools):
        # Copy: `run_episode` mutates one list in place, so storing the
        # reference would make every recorded turn look identical.
        self.seen.append(list(messages))
        return self.script.pop(0) if self.script else {
            "role": "assistant", "content": "nothing left"}


def tool_call(name, args, call_id="c1"):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function", "function": {
            "name": name, "arguments": json.dumps(args)}}]}


class FakeAcervo:
    def __init__(self, **canned):
        self.canned = canned

    def __getattr__(self, name):
        return lambda *a, **k: self.canned.get(name, {})


@pytest.fixture()
def state(tmp_path):
    return State(tmp_path / "state.db")


def test_the_digest_reports_counts_open_questions_and_the_last_note(state):
    state.add_question("What is amor fati?", "en", "concept")
    episode = state.start_episode()
    state.close_episode(episode, cycles=2, closing_note="ingest Seneca next")

    digest = build_digest(state)

    assert "What is amor fati?" in digest
    assert "ingest Seneca next" in digest
    assert "en" in digest


def test_the_digest_of_an_empty_state_says_the_acervo_is_empty(state):
    digest = build_digest(state)

    assert "0" in digest
    assert "empty" in digest.lower()


def test_the_digest_names_the_question_this_episode_must_resolve(state):
    """The model has to be told which question it is being held to, or the
    `end_episode` refusal reads as arbitrary."""
    toolbox = Toolbox(acervo=FakeAcervo(), state=state,
                      episode_id=state.start_episode())
    toolbox.call("record", {"question": "What is amor fati?", "language": "en",
                            "kind": "concept", "verdict": "empty"})

    digest = build_digest(state, state.open_questions(limit=1)[0])

    assert "This episode's question" in digest
    assert "What is amor fati?" in digest


def test_the_digest_of_an_empty_curriculum_asks_for_a_question(state):
    digest = build_digest(state, None)

    assert "write one" in digest


def test_running_an_episode_assigns_the_oldest_open_question(state):
    """Prevents: the episode holding the model to a question it never saw."""
    seed = Toolbox(acervo=FakeAcervo(), state=state,
                   episode_id=state.start_episode())
    seed.call("record", {"question": "What is amor fati?", "language": "en",
                         "kind": "concept", "verdict": "empty"})
    toolbox = Toolbox(acervo=FakeAcervo(), state=state,
                      episode_id=state.start_episode())

    run_episode(ScriptedLLM([tool_call("end_episode", {"note": "bye"})]),
                toolbox, state, max_calls=2)

    assert toolbox.question_text == "What is amor fati?"


def test_an_episode_runs_tools_until_the_model_answers_and_ends_it(state):
    """`run_episode` drives tool calls until the model ends the episode and
    hands back the closing note. The scripted verdict has to be "answered":
    under Task 3's contract, the very first `record` call on a fresh
    curriculum becomes the episode's own question, and `end_episode` refuses
    to close while that question is unanswered — a verdict of "empty" here
    would (correctly) be rejected rather than end the episode, which is the
    behaviour this whole plan exists to enforce."""
    llm = ScriptedLLM([
        tool_call("search", {"q": "amor fati"}),
        tool_call("record", {"question": "amor fati", "language": "en",
                             "kind": "concept", "verdict": "answered"}),
        tool_call("end_episode", {"note": "answered it"}),
    ])
    toolbox = Toolbox(FakeAcervo(search={"passages": []}), state,
                      state.start_episode())

    note = run_episode(llm, toolbox, state)

    assert note == "answered it"
    assert state.decision_counts()["search"] == 1
    assert state.counts()["questions"] == 1


def test_an_episode_stops_at_the_call_ceiling(state):
    llm = ScriptedLLM([tool_call("list_books", {}) for _ in range(20)])
    toolbox = Toolbox(FakeAcervo(list_books={"books": []}), state,
                      state.start_episode())

    run_episode(llm, toolbox, state, max_calls=3)

    assert state.decision_counts()["list_books"] == 3


def test_a_reply_with_no_tool_call_is_nudged_once_then_ends_the_episode(state):
    llm = ScriptedLLM([{"role": "assistant", "content": "I think I am done."},
                       {"role": "assistant", "content": "Still done."}])
    toolbox = Toolbox(FakeAcervo(), state, state.start_episode())

    note = run_episode(llm, toolbox, state, max_calls=10)

    assert "Still done." in note or "done" in note.lower()
    assert len(llm.seen) == 2


def test_three_malformed_tool_calls_in_a_row_close_the_episode(state):
    broken = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c", "type": "function",
         "function": {"name": "search", "arguments": "{\"q\": "}}]}
    llm = ScriptedLLM([broken] * 10)
    toolbox = Toolbox(FakeAcervo(), state, state.start_episode())

    run_episode(llm, toolbox, state, max_calls=20)

    assert len(llm.seen) == 3


def test_tool_results_are_fed_back_with_the_matching_call_id(state):
    llm = ScriptedLLM([tool_call("list_books", {}, call_id="abc"),
                       tool_call("end_episode", {"note": "done"})])
    toolbox = Toolbox(FakeAcervo(list_books={"books": []}), state,
                      state.start_episode())

    run_episode(llm, toolbox, state)

    second_turn = llm.seen[1]
    results = [m for m in second_turn if m.get("role") == "tool"]
    assert results and results[0]["tool_call_id"] == "abc"


def test_a_healthy_job_status_is_not_reported_as_an_error() -> None:
    """`JobOut.error` is always present and empty while the job is fine, so a
    presence check turned every successful poll into `error:` with nothing
    after it — the log lying about a job that was merely queued."""
    healthy = {"id": "j1", "kind": "ingest", "state": "running",
               "stage": "4/5 vectors to Qdrant", "done": 812, "total": 1204,
               "error": ""}
    summary = _short(healthy)
    assert not summary.startswith("error:")
    assert "4/5 vectors to Qdrant" in summary
    assert "812/1204" in summary


def test_a_job_that_really_failed_is_still_reported_as_an_error() -> None:
    failed = {"id": "j1", "kind": "ingest", "state": "failed",
              "error": "coverage 0.71 below MIN_COVERAGE"}
    assert _short(failed).startswith("error: coverage 0.71")


def test_a_job_with_no_stage_yet_reports_its_state_alone() -> None:
    queued = {"id": "j1", "kind": "ingest", "state": "queued", "error": ""}
    assert _short(queued) == "queued"
