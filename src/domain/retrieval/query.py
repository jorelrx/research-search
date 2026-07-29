"""A question, turned into queryable representations. No LLM, all deterministic."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from shared.types import DenseVector, SparseVector

_STOPWORDS = {
    "a", "o", "os", "as", "de", "da", "do", "das", "dos", "e", "em", "um", "uma",
    "para", "por", "com", "que", "se", "não", "é", "são", "the", "an", "of", "in",
    "on", "at", "to", "and", "is", "are", "for", "with", "that", "this", "it",
    "as", "by", "or", "be", "was", "were",
}


@dataclass
class Query:
    text: str
    dense: DenseVector = field(default_factory=list)
    sparse: SparseVector = field(default_factory=dict)
    ngrams: list[str] = field(default_factory=list)


def ngrams(text: str, max_size: int = 3) -> list[str]:
    """1 to 3 words, no stopword — entity-name candidates for the graph strategy.

    Preserves the original CASE (only the stopword comparison is lowered).
    Whoever matches by name (`GraphStrategy._match_by_name`) normalises with
    `slug()`, which already lowers case — for that path it makes no
    difference. The similarity fallback, though, compares the BGE-M3 vector
    of the n-gram against the entity NAME vector, stored with its original
    case ("Aristophanes"): measured on this acervo, lowering the case costs
    0.05 to 0.40 of similarity and can even swap the nearest neighbour for a
    different entity ("Aristofanes" finds `entidade:aristophanes` at 0.94,
    but "aristofanes" finds `entidade:aeschines` at 0.53) — which alone
    already kept the fallback below the threshold.
    """
    words = [w for w in re.findall(r"[\wÀ-ÿ]+", text) if w.lower() not in _STOPWORDS]
    result = []
    for size in range(1, max_size + 1):
        for start in range(len(words) - size + 1):
            result.append(" ".join(words[start:start + size]))
    return result
