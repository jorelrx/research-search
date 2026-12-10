"""`RelevanceJudge` on top of the selectable chat model (`infrastructure.llm`).

Given a question and the full text of the passages a search returned, says of
each passage whether it helps answer what was asked, and of the search
whether it served. This is the measure the growth loop trusts, so the
criterion is the one of the spec (6.3): relevant to the question, not merely
to its topic. Nothing it says is stored as text; verdicts about passages that
were not sent, or outside the vocabulary, are dropped.
"""
from __future__ import annotations

import json
from typing import Callable

from domain.growth.records import PASSAGE_VERDICTS, SEARCH_VERDICTS, PassageToJudge
from infrastructure.llm.base import (
    ChatModel, LLMAuthError, LLMError, LLMUsageLimitError, Message,
    unavailable,
)
from shared.exceptions import AnnotatorUnavailable

# j1 (2026-11-28): first version. Its examples are invented, never taken from
# the acervo or the gold sets.
PROMPT_VERSION = "j1"

SYSTEM_PROMPT = """\
You judge the results of a search over a library of public-domain books. You
receive a question and the passages the search returned, each headed by its
`passage` key and the title of its book. Say of each passage whether it helps answer
the question, and then whether the search as a whole served the question.

Each passage gets one verdict:

- `relevant`: the passage helps answer what was asked, not merely the topic
  it belongs to. For an open question ("What is courage?"), a passage that
  discusses the matter itself is relevant. For a claim to check ("The author
  holds that courage needs fear", "Confirmed: the author argues that cities
  grow from trade [The author, A Book on Cities, 1820]"), only a passage that
  supports or refutes the claim is relevant: it must decide the claim one way
  or the other.
- `partial`: the passage is on the same subject but does not answer the
  question: it mentions courage without saying what it is, or it discusses
  cities and trade without deciding whether one grew from the other.
- `irrelevant`: the passage does not touch what was asked: a passage on the
  weather of a harbour, returned for a question about courage.

The search gets one verdict, from the passages:

- `served` when at least one passage is `relevant`;
- `partial` when no passage is `relevant` and the best is `partial`;
- `unserved` otherwise.

Judge only the passages you were given, from their text alone; do not use
what you know of the books. Answer once per passage, with its `passage` key,
exactly as given, in `path`. Return only the JSON object required by the schema.
"""

JUDGEMENT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": list(SEARCH_VERDICTS)},
        "passages": {"type": "array", "items": {
            "type": "object",
            "properties": {
                # The passage key (`<book_id>:<path>`), as in the header.
                "path": {"type": "string"},
                "verdict": {"type": "string", "enum": list(PASSAGE_VERDICTS)},
            },
        }},
    },
}


class LLMRelevanceJudge:
    prompt_version = PROMPT_VERSION

    def __init__(self, chat: ChatModel | None = None, *,
                 factory: Callable[[], ChatModel] | None = None,
                 provider: str = "", model: str = "") -> None:
        """Either a ready `chat`, or a `factory` resolved on the first call,
        so a bad LLM setting fails the growth job, never the process."""
        self._chat = chat
        self._factory = factory
        self.provider = chat.provider if chat is not None else provider
        self.model = chat.model if chat is not None else model

    def _resolve(self) -> ChatModel:
        if self._chat is None:
            try:
                self._chat = self._factory()
            except LLMError as exc:
                raise AnnotatorUnavailable(str(exc)) from exc
            self.provider, self.model = self._chat.provider, self._chat.model
        return self._chat

    def judge(self, question: str,
              passages: list[PassageToJudge]) -> tuple[str, dict[str, str]]:
        messages = [Message("system", SYSTEM_PROMPT),
                    Message("user", _render(question, passages))]
        try:
            completion = self._resolve().complete(
                messages, schema=JUDGEMENT_SCHEMA)
        except (LLMUsageLimitError, LLMAuthError) as exc:
            raise unavailable(exc, "judge") from exc
        try:
            data = json.loads(completion.text)
            verdict = str(data["verdict"])
            answers = [(str(p["path"]), str(p["verdict"])) for p in data["passages"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"relevance judge reply is malformed: {exc!r}") from exc
        if verdict not in SEARCH_VERDICTS:
            raise ValueError(f"relevance judge verdict is unknown: {verdict!r}")
        sent = {p.key for p in passages}
        return verdict, {key: v for key, v in answers
                         if key in sent and v in PASSAGE_VERDICTS}


def _render(question: str, passages: list[PassageToJudge]) -> str:
    """Each passage is headed by its key, `<book_id>:<path>`: a path alone
    repeats across books."""
    blocks = "\n".join(f"=== passage={p.key} book={p.book_title}\n{p.text}\n"
                       for p in passages)
    return f"Question: {question}\n\n{blocks}"
