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


def supported(paraphrase: str, quote: str) -> bool:
    """False when a claim's paraphrase has far more words than its quote.

    A short quote stretched into a summary of the passage is literal but does
    not carry the claim: the rest came from elsewhere in the fragment. The
    limit is 2.5x the quote's words, or the quote's words + 12 for a short
    quote, whichever is larger (a Portuguese sentence restating a 3-word
    quote needs room). Measured on the a2 claims (2026-11-21): 1.3% of them
    pass the limit, and those read as summaries of the passage.
    """
    q = len(quote.split())
    return len(paraphrase.split()) <= max(2.5 * q, q + 12)


def concept_key(label: str) -> str:
    """Identity of a concept across books: accent-, case- and punctuation-blind."""
    decomposed = unicodedata.normalize("NFKD", label)
    bare = "".join(c for c in decomposed if not unicodedata.combining(c))
    spaced = re.sub(r"[^0-9a-z]+", " ", bare.casefold())
    return " ".join(spaced.split())


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
