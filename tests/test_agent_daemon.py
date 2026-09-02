"""The loop's own behaviour: it stops when told, and it reports."""
from __future__ import annotations

import json

import pytest

from agent.__main__ import render_report, run_forever, should_stop
from agent.llm import LLMUnreachable
from agent.state import State


class FakeAcervo:
    def __getattr__(self, name):
        return lambda *a, **k: {}


def end_episode_message(note):
    return {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c", "type": "function", "function": {
            "name": "end_episode", "arguments": json.dumps({"note": note})}}]}


class EndingLLM:
    """Ends every episode immediately, counting how many it was asked for."""

    def __init__(self):
        self.episodes = 0

    def chat(self, messages, tools):
        self.episodes += 1
        return end_episode_message(f"episode {self.episodes}")


def test_the_stop_file_stops_the_loop(tmp_path):
    stop = tmp_path / "STOP"
    assert should_stop(stop) is False

    stop.write_text("", encoding="utf-8")
    assert should_stop(stop) is True


def test_the_loop_stops_as_soon_as_the_stop_file_appears(tmp_path):
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    llm = EndingLLM()

    def after_each():
        stop.write_text("", encoding="utf-8")

    episodes = run_forever(llm, FakeAcervo(), state, stop, sleep=lambda _: None,
                           between_episodes=after_each)

    assert episodes == 1
    assert llm.episodes == 1


def test_each_episode_closes_with_its_note_so_the_next_one_reads_it(tmp_path):
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    calls = {"n": 0}

    def after_each():
        calls["n"] += 1
        if calls["n"] == 2:
            stop.write_text("", encoding="utf-8")

    run_forever(EndingLLM(), FakeAcervo(), state, stop, sleep=lambda _: None,
                between_episodes=after_each)

    assert state.last_closing_note() == "episode 2"


def test_lm_studio_being_down_backs_off_instead_of_burning_episodes(tmp_path):
    """Prevents: a dead LM Studio turning into thousands of empty episodes."""
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    slept = []
    attempts = {"n": 0}

    class FlakyLLM:
        def chat(self, messages, tools):
            attempts["n"] += 1
            if attempts["n"] <= 3:
                raise LLMUnreachable("connection refused")
            stop.write_text("", encoding="utf-8")
            return end_episode_message("recovered")

    episodes = run_forever(FlakyLLM(), FakeAcervo(), state, stop,
                           sleep=slept.append, backoff_start=5.0)

    assert slept[:3] == [5.0, 10.0, 20.0]
    assert episodes == 1
    assert state.last_closing_note() == "recovered"


def test_a_failed_episode_is_not_counted_and_leaves_no_closing_note(tmp_path):
    state = State(tmp_path / "state.db")
    stop = tmp_path / "STOP"
    attempts = {"n": 0}

    class FailingOnceLLM:
        def chat(self, messages, tools):
            attempts["n"] += 1
            if attempts["n"] == 1:
                raise LLMUnreachable("down")
            stop.write_text("", encoding="utf-8")
            return end_episode_message("first real episode")

    run_forever(FailingOnceLLM(), FakeAcervo(), state, stop,
                sleep=lambda _: None)

    assert state.last_closing_note() == "first real episode"


def test_the_report_names_what_was_ingested_and_the_curriculum(tmp_path):
    state = State(tmp_path / "state.db")
    question = state.add_question("What is amor fati?", "en", "concept")
    state.record_probe(question, 2680, "ch1/p1", "answered", "")
    state.add_question("O que e' ataraxia?", "pt", "concept")
    state.allow(2680, "stoicism")
    state.note_book(2680, "Meditations", "stoicism", 0.97)
    state.mark_ingested(2680)
    episode = state.start_episode()
    state.log_decision(episode, "search", {"q": "x"}, "0 passages")

    report = render_report(state)

    assert "2680" in report and "Meditations" in report
    assert "1/2" in report or "50" in report
    assert "en" in report and "pt" in report
    assert "search" in report
