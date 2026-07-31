"""Terminal presentation. `search` uses no LLM — this is the final result."""
from __future__ import annotations

from domain.retrieval.passage import Passage


def _trim(text: str, words: int) -> str:
    if words <= 0:
        return text
    parts = text.split()
    return " ".join(parts[:words]) + ("…" if len(parts) > words else "")


def print_passages(question: str, passages: list[Passage], candidates: int,
                    milliseconds: int, excerpt: int = 120, explain: bool = False,
                    warnings: list[str] | None = None) -> None:
    print(f'\n"{question}"'
          f"          {len(passages)} passages · {candidates} candidates "
          f"· {milliseconds} ms\n")
    for warning in warnings or []:
        print(f"  ! {warning}")

    for position, passage in enumerate(passages, start=1):
        f = passage.fragment
        authors = ", ".join(passage.author_names) or "—"
        strategies = "+".join(passage.strategies)
        print(f"┌ {position} ─ score {passage.score:.3f} ─ {strategies} "
              + "─" * max(0, 40 - len(strategies)))
        print(f"│ {f.breadcrumb}")
        print(f"│ {passage.book_title} · {authors}")
        details = [f"path {f.path}"]
        if f.page:
            details.append(f"page {f.page}")
        details += [f"voice {f.voice}", f"confidence {f.confidence:.2f}"]
        if f.synthetic_division:
            details.append("synthetic title")
        print(f"│ {' · '.join(details)}")
        print("│")
        for line in _trim(f.text, excerpt).splitlines():
            print(f"│ {line}")
        if explain:
            print("│")
            for strategy, score in sorted(passage.scores_by_strategy.items()):
                print(f"│   {strategy:11s} raw score {score:.4f}")
            if passage.rerank_score is not None:
                print(f"│   {'rerank':11s} raw score {passage.rerank_score:.4f}")
        if passage.notes:
            for note in passage.notes:
                print(f"│ note [{note['label']}]: {_trim(note['text'], 30)}")
        if passage.neighbours:
            print(f"│ {len(passage.neighbours)} neighbouring fragment(s) — see --json")
        print(f"└ {passage.url}\n")
