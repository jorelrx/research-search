"""Facade: the candidate selection lives in `application.evaluation.gold_candidates`."""
from application.evaluation.gold_candidates import (  # noqa: F401
    MAX_WORDS, MIN_TERM_LENGTH, MIN_WORDS, _SENTENCE_FINAL, _WORD,
    _truncated_by_abbreviation, sentence_candidates, spread, term_candidates, usable,
)
