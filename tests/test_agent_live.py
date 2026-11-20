"""One episode against the live test API on 8001, with a scripted LLM.

Marked `live` and skipped unless the API answers, in the same spirit as the
repo's other live tests: the value is proving the tool layer speaks to the
real server, not re-testing the server.
"""
from __future__ import annotations

import json

import pytest

from agent.acervo import Acervo, AcervoError
from agent.episode import run_episode
from agent.state import State
from agent.toolbox import Toolbox

API = "http://127.0.0.1:8001"


def api_is_up() -> bool:
    try:
        Acervo(base=API, timeout=3).list_books()
        return True
    except AcervoError:
        return False


pytestmark = pytest.mark.live


@pytest.fixture(autouse=True)
def require_api():
    if not api_is_up():
        pytest.skip(f"no acervo-api on {API}")


def call(name, args, call_id="c1"):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": call_id, "type": "function",
         "function": {"name": name, "arguments": json.dumps(args)}}]}


class ScriptedLLM:
    def __init__(self, script):
        self.script = list(script)

    def chat(self, messages, tools):
        return self.script.pop(0)


def test_a_scripted_episode_reaches_the_real_api(tmp_path):
    state = State(tmp_path / "state.db")
    toolbox = Toolbox(Acervo(base=API), state, state.start_episode())
    llm = ScriptedLLM([
        call("search", {"q": "amor fati", "top": 3}),
        call("record", {"question": "amor fati", "language": "en",
                        "kind": "concept", "verdict": "empty",
                        "note": "acervo may be empty"}),
        call("discover", {"q": "stoicism", "limit": 3}),
        call("end_episode", {"note": "live smoke"}),
    ])

    note = run_episode(llm, toolbox, state)

    assert note == "live smoke"
    assert state.decision_counts()["discover"] == 1
    assert state.counts()["questions"] == 1


def test_ingest_of_a_book_discover_never_returned_is_refused_against_the_real_api(
        tmp_path):
    """The invariant, proven against the live server: nothing was written."""
    state = State(tmp_path / "state.db")
    acervo = Acervo(base=API)
    toolbox = Toolbox(acervo, state, state.start_episode())
    before = acervo.list_books()["total"]

    result = toolbox.call("ingest", {"book_id": 99999999})

    assert "error" in result
    assert acervo.list_books()["total"] == before
