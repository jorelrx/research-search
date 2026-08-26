"""Central configuration: reads .env and exposes typed constants.

The only module allowed to read environment variables. Everything else imports
from here, so that changing a value is a one-place edit.

Direct port of `comum/config.py`, field names renamed per §6.6 of
`docs/superpowers/specs/2026-07-29-clean-architecture-design.md` (the
environment-variable glossary). Names not explicitly listed there follow the
same mechanical pt->en glossary (§6.1/§6.2) applied consistently.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[3]

_DICTIONARIES = {
    "pt": "portuguese", "en": "english", "es": "spanish",
    "fr": "french", "de": "german", "it": "italian",
}


def _text(key: str, default: str) -> str:
    return os.getenv(key, default)


def _integer(key: str, default: int) -> int:
    return int(os.getenv(key, str(default)))


def _real(key: str, default: float) -> float:
    return float(os.getenv(key, str(default)))


def fts_config_for(language: str) -> str:
    """Postgres full-text-search dictionary for a language code.

    An unmapped language falls back to 'simple' — no stemming, but also no
    error. Latin and Greek land here on purpose.
    """
    return _DICTIONARIES.get((language or "").lower()[:2], "simple")


def fts_config_case_sql(language_expr: str) -> str:
    """The same mapping as `fts_config_for`, as a per-row SQL `CASE`.

    For a query that can span several books at once (division title search
    with no `book_id` filter, say), a single language lookup done in Python
    ahead of the query would only be correct for one book — and doing it per
    row in Python means a round trip per row. This lets one query carry its
    own regconfig alongside every row, matching whatever `fts_config_for`
    would have picked for that row's language, with no extra round trip.

    `language_expr` should be a SQL expression evaluating to a language code
    (e.g. `"b.languages[1]"`); the result is a parenthesised `CASE` expression
    yielding a `TEXT` regconfig name, meant to be cast with `::regconfig`.
    """
    whens = " ".join(
        f"WHEN '{code}' THEN '{config}'" for code, config in _DICTIONARIES.items())
    return f"(CASE lower(left(coalesce({language_expr}, ''), 2)) {whens} ELSE 'simple' END)"


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT

    # databases
    postgres_dsn: str = field(default_factory=lambda: _text(
        "POSTGRES_DSN", "postgresql://acervo:acervo@localhost:5432/acervo"))
    # A search fans out three strategies plus hydration plus neighbours, so one
    # request can hold four connections at once. Postgres' own default ceiling
    # is 100.
    postgres_pool_size: int = field(default_factory=lambda: _integer(
        "POSTGRES_POOL_SIZE", 16))
    qdrant_url: str = field(default_factory=lambda: _text(
        "QDRANT_URL", "http://localhost:6333"))

    # models
    embedding_model: str = field(default_factory=lambda: _text(
        "EMBEDDING_MODEL", "BAAI/bge-m3"))
    reranker_model: str = field(default_factory=lambda: _text(
        "RERANKER_MODEL", "BAAI/bge-reranker-v2-m3"))
    models_dir: Path = field(default_factory=lambda: Path(
        _text("MODELS_DIR", "./dados/modelos")).resolve())
    device: str = field(default_factory=lambda: _text("DEVICE", "auto"))
    dense_dim: int = 1024

    # chunking
    fragment_target: int = field(default_factory=lambda: _integer("FRAGMENT_TARGET", 350))
    fragment_ceiling: int = field(default_factory=lambda: _integer("FRAGMENT_CEILING", 700))
    fragment_minimum: int = field(default_factory=lambda: _integer("FRAGMENT_MINIMUM", 25))
    min_coverage: float = field(default_factory=lambda: _real("MIN_COVERAGE", 0.90))
    chunker_version: str = "1.0"

    # retrieval windows (window = "trecho": retrieval slice, overlapping)
    window_target: int = field(default_factory=lambda: _integer("WINDOW_TARGET", 150))
    window_overlap_sentences: int = field(default_factory=lambda: _integer(
        "WINDOW_OVERLAP_SENTENCES", 1))

    # search
    answer_threshold: float = field(default_factory=lambda: _real("ANSWER_THRESHOLD", 0.35))
    default_top: int = field(default_factory=lambda: _integer("DEFAULT_TOP", 8))
    # How many results each strategy returns before fusion. With one point per
    # WINDOW, several results collapse into the same parent fragment — a
    # higher limit covers that loss of depth.
    strategy_limit: int = field(default_factory=lambda: _integer("STRATEGY_LIMIT", 150))
    strategy_timeout: int = field(default_factory=lambda: _integer("STRATEGY_TIMEOUT", 5))
    # Below this top score a sparse ranking carries no lexical information —
    # typically a question in a language the corpus does not share. RRF reads
    # positions only, so such a list would vote with full weight.
    sparse_min_top_score: float = field(
        default_factory=lambda: _real("SPARSE_MIN_TOP_SCORE", 0.05))
    # Shortlist handed to the cross-encoder under `--rerank`. Bigger means more
    # chances to rescue a buried passage, and one forward pass more per item.
    # 16 measured identically to 24 and 32 over four books, because everything
    # the fusion found was already inside the first eight. Over nineteen it is
    # not: six answers sit between #17 and #33, outside what the cross-encoder
    # ever saw. Raising it to 40 is worth +2pp top-1 and +2pp recall@8 on the
    # opt-in path, at 2.5x the cross-encoder passes.
    # See docs/medicoes/2026-08-03-ablacao-19-livros.txt §6.
    rerank_candidates: int = field(
        default_factory=lambda: _integer("RERANK_CANDIDATES", 40))
    # Measured 2026-07-31: a question in a language the corpus does not share
    # scored ~0.0004 across every candidate, while every answerable question
    # peaked above 0.71. The gap is wide enough for a blunt floor.
    rerank_min_top_score: float = field(
        default_factory=lambda: _real("RERANK_MIN_TOP_SCORE", 0.05))
    rrf_k: int = 60
    # Which strategies fan out. `sparse` is out of the default: measured over
    # books 11 and 1656, it wins one cross-lingual question and loses another
    # once `lexical` exists. See docs/medicoes/2026-07-31-ablacao.txt.
    strategies: str = field(
        default_factory=lambda: _text("STRATEGIES", "dense,lexical"))
    # RRF votes by position, never by score, so a strategy's weight decides how
    # loudly a plausible-but-wrong list argues against an exact match. `lexical`
    # sat at 0.8 while the acervo held 475 fragments; at 3466 the dense list
    # brings far more plausible-and-wrong candidates for a literal quotation,
    # and 150 of them drown the one exact hit — `phrase` fell to 14/18.
    #
    # Measured over nineteen books: 1.2 recovers four questions (three of them
    # from outside the returned eight) and costs not a single hit, taking top-1
    # from 74% to 79%. It saturates there — 1.5 and 2.0 measure identically —
    # so this is the edge of a plateau, not a tuned knife-edge.
    #
    # This is a property of the corpus, not a constant. Re-measure as it grows.
    # `structural` is gone: the strategy was prototyped, measured at a ceiling
    # of one or two questions, and not built.
    # See docs/medicoes/2026-08-03-ablacao-19-livros.txt §3.
    weights: dict = field(default_factory=lambda: {
        "dense": 1.0, "sparse": 1.0, "lexical": 1.2,
    })

    # api
    api_host: str = field(default_factory=lambda: _text("API_HOST", "127.0.0.1"))
    api_port: int = field(default_factory=lambda: _integer("API_PORT", 8000))
    # The cross-encoder is a second ~2GB model most requests never ask for, so
    # it loads on the first `rerank=true` instead of at boot. Set this to pay
    # the cost up front rather than on a user's first reranked search.
    preload_reranker: bool = field(default_factory=lambda: _text(
        "PRELOAD_RERANKER", "") not in ("", "0", "false", "False"))

    # paths
    data_dir: Path = field(default_factory=lambda: ROOT / "dados")
    gaps_file: Path = field(default_factory=lambda: ROOT / "dados" / "unanswered_questions.txt")

    # Qdrant collections
    fragments_collection: str = "fragments"
    books_collection: str = "books"


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()
