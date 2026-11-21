"""Literal anchoring: nothing an LLM said is kept unless its quote is in the text."""
from __future__ import annotations

import hashlib
import re
import string
import unicodedata

_QUOTE_MAP = str.maketrans({
    **dict.fromkeys("‘’‚‛′", "'"),
    **dict.fromkeys("“”„‟″«»", '"'),
    **dict.fromkeys("–—―‐‑", "-"),
})
_EDGE = string.punctuation + string.whitespace


def normalise(text: str) -> str:
    """NFKC, casefold, unified quotes and dashes, collapsed whitespace."""
    text = unicodedata.normalize("NFKC", text).casefold().translate(_QUOTE_MAP)
    return re.sub(r"\s+", " ", text).strip()


def anchored(quote: str, text: str, min_words: int = 3) -> bool:
    """True when `quote` is a normalised substring of `text` with enough words."""
    needle = normalise(quote).strip(_EDGE)
    if len(needle.split()) < min_words:
        return False
    return needle in normalise(text)


def concept_key(label: str) -> str:
    """Identity of a concept across books: accent-, case- and punctuation-blind."""
    decomposed = unicodedata.normalize("NFKD", label)
    bare = "".join(c for c in decomposed if not unicodedata.combining(c))
    spaced = re.sub(r"[^0-9a-z]+", " ", bare.casefold())
    return " ".join(spaced.split())


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
