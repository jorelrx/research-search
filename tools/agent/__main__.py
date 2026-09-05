"""The loop. Runs until the user stops it — Ctrl+C, or a STOP file.

Stopping never kills an ingestion in flight: the current tool call finishes,
the episode is closed with a note, and the id of any running job is written to
state so the next run picks the polling back up.
"""
from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path
from typing import Callable

from .acervo import Acervo
from .episode import run_episode
from .llm import LLMUnreachable, LMStudio
from .state import State
from .toolbox import Toolbox

DEFAULT_STATE = Path("dados/agent/state.db")
DEFAULT_STOP = Path("dados/agent/STOP")

_interrupted = False


def _on_signal(signum, frame) -> None:  # pragma: no cover - signal path
    global _interrupted
    _interrupted = True
    print("\nstop requested — finishing the current episode", file=sys.stderr)


def should_stop(stop_file: Path) -> bool:
    return _interrupted or Path(stop_file).exists()


def run_forever(llm, acervo, state: State, stop_file: Path,
                sleep: Callable[[float], None] = time.sleep,
                between_episodes: Callable[[], None] | None = None,
                max_calls: int = 200, pause: float = 2.0,
                backoff_start: float = 5.0, backoff_max: float = 300.0) -> int:
    """Run episodes back to back until told to stop. Returns episodes run.

    A dead LM Studio backs off exponentially instead of spinning: without it,
    an unreachable model turns into thousands of empty episode rows in
    minutes. The backoff resets as soon as one episode completes.
    """
    episodes = 0
    backoff = backoff_start
    while not should_stop(stop_file):
        episode_id = state.start_episode()
        toolbox = Toolbox(acervo=acervo, state=state, episode_id=episode_id)
        print(f"[agent] starting episode {episode_id}", flush=True)
        try:
            note = run_episode(llm, toolbox, state, max_calls=max_calls)
        except LLMUnreachable as error:
            print(f"LM Studio unreachable ({error}); retrying in {backoff:.0f}s",
                  file=sys.stderr)
            sleep(backoff)
            backoff = min(backoff * 2, backoff_max)
            continue
        backoff = backoff_start
        state.close_episode(episode_id, cycles=max_calls, closing_note=note)
        episodes += 1
        print(f"[agent] finished episode {episode_id}: {note}", flush=True)
        if between_episodes is not None:
            between_episodes()
        if should_stop(stop_file):
            break
        sleep(pause)
    return episodes


def render_report(state: State) -> str:
    counts = state.counts()
    answered, total = counts["answered"], counts["questions"]
    rate = f"{answered}/{total}" if total else "0/0"
    percent = f"{(100 * answered / total):.0f}%" if total else "n/a"
    lines = [
        "# Agent report",
        "",
        f"curriculum answered: {rate} ({percent})",
        f"books ingested: {counts['books_ingested']}   "
        f"removed: {counts['books_removed']}",
        "",
        "## Questions by language",
    ]
    coverage = state.language_coverage()
    if coverage:
        lines.extend(f"- {code}: {n}" for code, n in coverage.items())
    else:
        lines.append("- none")
    lines += ["", "## Books"]
    books = [book for book in state.books() if book["ingested_at"]]
    if books:
        for book in books:
            status = "removed" if book["removed_at"] else "ingested"
            coverage_text = ("" if book["parsed_coverage"] is None
                             else f", coverage {book['parsed_coverage']:.2f}")
            lines.append(f"- {book['id']} {book['title']} — {status}"
                         f"{coverage_text} (found via {book['discovered_by']!r})")
    else:
        lines.append("- none")
    lines += ["", "## Decisions by tool"]
    decisions = state.decision_counts()
    if decisions:
        lines.extend(f"- {tool}: {n}" for tool, n in decisions.items())
    else:
        lines.append("- none")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.agent",
        description="An LLM that curates the acervo on its own.")
    parser.add_argument("command", nargs="?", default="run",
                        choices=["run", "report"])
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--lm", default="http://localhost:1234/v1")
    parser.add_argument("--model", default="qwen3.8-9b-distill")
    parser.add_argument("--state", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--stop-file", type=Path, default=DEFAULT_STOP)
    parser.add_argument("--max-calls", type=int, default=200)
    args = parser.parse_args(argv)

    state = State(args.state)
    if args.command == "report":
        print(render_report(state))
        return 0

    if Path(args.stop_file).exists():
        Path(args.stop_file).unlink()
    signal.signal(signal.SIGINT, _on_signal)

    pending = state.pending_job()
    if pending:
        print(f"[agent] resuming from pending job: {pending}", file=sys.stderr)

    episodes = run_forever(
        llm=LMStudio(base_url=args.lm, model=args.model),
        acervo=Acervo(base=args.api), state=state,
        stop_file=args.stop_file, max_calls=args.max_calls)
    print(f"\nstopped after {episodes} episodes", file=sys.stderr)
    print(render_report(state))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
