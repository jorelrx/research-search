"""Sentence boundaries in a fragment's prose. Pure function, stdlib only.

Two callers must agree on this: `application.chunking.SliceWindows` cuts the
windows the embedder sees, and `tools/generate_gold.py` lifts literal questions
out of the same prose. A boundary that moved in one and not the other would let
a generated gold question name a string no window ever carries.
"""
from __future__ import annotations

import re

_BOUNDARY = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    """Sentence boundary: .!? followed by whitespace.

    Deliberately simple heuristic. Abbreviation ("Mr. Smith") generates an
    extra boundary — the cost is a slightly smaller window, never lost text,
    because no character is discarded along the way.
    """
    parts = _BOUNDARY.split((text or "").strip())
    return [part for part in parts if part]
