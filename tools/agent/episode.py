"""One episode: a fresh conversation, seeded by a fixed-size digest.

The digest is what makes a long run possible on a small model. Context never
grows across episodes — each one starts from the same-sized summary of durable
state, so the loop can run for days without a compaction strategy.
"""
from __future__ import annotations

import json

from .llm import parse_tool_calls
from .state import State
from .toolbox import TOOLS, Toolbox

MAX_BROKEN = 3
MAX_UNAVAILABLE = 3

SYSTEM_PROMPT = """\
You curate a semantic library of public-domain books. Its niche is philosophy \
and personal development, in several languages.

You work alone, through tools. Your job, every episode:

1. Write questions a reader of this niche would actually ask. Ask in whichever \
language suits the material; the library is multilingual and you should not \
let one language dominate.
2. Search the library for each question.
3. Judge the answer and call `record` with your verdict: `answered` if a \
returned passage really answers it, `weak` if the passages are related but do \
not answer, `empty` if nothing came back.
4. Where the library falls short, `discover` books on Project Gutenberg, \
`parse_book` a candidate to see its text coverage, and `ingest` the ones worth \
having. Ingestion returns a job — poll it with `job_status` until it finishes.
5. After an ingestion finishes, search the same question AGAIN and record the \
new verdict. An ingestion you did not verify did not close anything. `record` \r
refuses a second verdict on a question you already asked while an ingest \r
or reindex job is still running, so poll `job_status` until it is done \r
first.
6. Remove what came in bad: `delete_book` works only on books you ingested \
that have low coverage or a dead dense index.

Rules the tools enforce, so do not fight them: you cannot ingest a book id \
that did not come from your own `discover` call, and you cannot remove a book \
you did not ingest or one that is healthy.

An empty search result means the library lacks the material. A tool error \
saying the acervo is unavailable means the store is broken — it says nothing \
about coverage, so do not record a verdict from it.

When you have done a useful stretch of work, call `end_episode` with a note to \
your future self: what you did, and what to pick up next. You will read that \
note at the start of the next episode.
"""


def build_digest(state: State) -> str:
    counts = state.counts()
    languages = state.language_coverage()
    lines = [
        "## Library state",
        f"books ingested: {counts['books_ingested']}   "
        f"removed: {counts['books_removed']}",
        f"curriculum: {counts['questions']} questions, "
        f"{counts['answered']} answered, {counts['open']} open",
    ]
    if counts["books_ingested"] == 0:
        lines.append("The library is empty. Nothing has been ingested yet.")
    lines.append("questions by language: " + (
        ", ".join(f"{code}={n}" for code, n in languages.items()) or "none yet"))

    opened = state.open_questions(limit=10)
    lines.append("")
    lines.append("## Open questions (oldest first)")
    if opened:
        lines.extend(
            f"- [{question.language}] {question.text} "
            f"(last verdict: {question.last_verdict or 'never probed'})"
            for question in opened)
    else:
        lines.append("- none")

    recent = state.recent_decisions(limit=10)
    lines.append("")
    lines.append("## Your last decisions (newest first)")
    if recent:
        lines.extend(f"- {line}" for line in recent)
    else:
        lines.append("- none")

    note = state.last_closing_note()
    lines.append("")
    lines.append("## Note you left at the end of your last episode")
    lines.append(note or "- none, this is your first episode")
    return "\n".join(lines)


def run_episode(llm, toolbox: Toolbox, state: State,
                max_calls: int = 40) -> str:
    """Drive one conversation to its end and return the closing note.

    `llm` only has to expose `chat(messages, tools) -> dict`, which is what
    lets the tests script it without touching LM Studio.
    """
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": build_digest(state) +
                                    "\n\nContinue the work. Use your tools."},
    ]
    calls_made = 0
    broken_streak = 0
    nudged = False

    while calls_made < max_calls and not toolbox.finished:
        message = llm.chat(messages, TOOLS)
        messages.append(_assistant_turn(message))
        tool_calls = parse_tool_calls(message)

        if not tool_calls:
            if nudged:
                return message.get("content", "") or "ended without a note"
            nudged = True
            print("[episode] model did not call a tool; nudging once", flush=True)
            messages.append({
                "role": "user",
                "content": "Answer with a tool call, or call end_episode with "
                           "a note if you are finished."})
            continue
        nudged = False

        for call in tool_calls:
            if call.broken:
                broken_streak += 1
                print(f"[episode] broken tool call: {call.name} args={call.args!r}",
                      flush=True)
                messages.append(_tool_result(
                    call.id, {"error": "your arguments were not valid JSON. "
                                       "Send one JSON object."}))
                continue
            broken_streak = 0
            print(f"[episode] -> {call.name}({call.args})", flush=True)
            result = toolbox.call(call.name, call.args)
            calls_made += 1
            summary = _short(result)
            print(f"[episode] <- {call.name}: {summary}", flush=True)
            messages.append(_tool_result(call.id, result))
            if toolbox.finished:
                break

        if broken_streak >= MAX_BROKEN:
            return "episode closed: three malformed tool calls in a row"
        if toolbox.unavailable_streak >= MAX_UNAVAILABLE:
            return "episode closed: the acervo was unavailable three times"

    return toolbox.closing_note or "episode closed at the call ceiling"


def _assistant_turn(message: dict) -> dict:
    """Echo back only what the API needs — `reasoning_content` is LM Studio's
    own field and re-sending it wastes the small context this model has."""
    turn: dict = {"role": "assistant", "content": message.get("content", "") or ""}
    if message.get("tool_calls"):
        turn["tool_calls"] = message["tool_calls"]
    return turn


def _tool_result(call_id: str, result: dict) -> dict:
    return {"role": "tool", "tool_call_id": call_id,
            "content": json.dumps(result, ensure_ascii=False)[:4000]}


def _short(result: dict, limit: int = 160) -> str:
    # Truthiness, not presence: `JobOut.error` is a field every healthy job
    # carries empty, so `"error" in result` read every successful poll as a
    # failure and printed `error:` with nothing after it.
    if result.get("error"):
        return f"error: {result['error']}"[:limit]
    if "state" in result and "kind" in result:
        return _job_summary(result)[:limit]
    for key in ("passages", "candidates", "books"):
        if key in result:
            return f"{len(result[key])} {key}"
    return json.dumps(result, ensure_ascii=False)[:limit]


def _job_summary(job: dict) -> str:
    """State, stage and counts — what a poll is actually asking for."""
    parts = [str(job.get("state", ""))]
    if job.get("stage"):
        parts.append(f": {job['stage']}")
    if job.get("total"):
        parts.append(f" {job.get('done', 0)}/{job['total']}")
    return "".join(parts)
