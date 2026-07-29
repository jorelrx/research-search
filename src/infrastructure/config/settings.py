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


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT

    # databases
    postgres_dsn: str = field(default_factory=lambda: _text(
        "POSTGRES_DSN", "postgresql://acervo:acervo@localhost:5432/acervo"))
    qdrant_url: str = field(default_factory=lambda: _text(
        "QDRANT_URL", "http://localhost:6333"))
    neo4j_uri: str = field(default_factory=lambda: _text(
        "NEO4J_URI", "bolt://localhost:7687"))
    neo4j_user: str = field(default_factory=lambda: _text("NEO4J_USER", "neo4j"))
    neo4j_password: str = field(default_factory=lambda: _text(
        "NEO4J_PASSWORD", "acervo123"))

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
    rrf_k: int = 60
    weights: dict = field(default_factory=lambda: {
        "dense": 1.0, "sparse": 1.0, "lexical": 0.8, "graph": 0.7, "structural": 0.5,
    })

    # paths
    data_dir: Path = field(default_factory=lambda: ROOT / "dados")
    gaps_file: Path = field(default_factory=lambda: ROOT / "dados" / "unanswered_questions.txt")

    # Qdrant collections
    fragments_collection: str = "fragments"
    divisions_collection: str = "divisions"
    entities_collection: str = "entities"

    # LLM (enrichment)
    llm_provider: str = field(default_factory=lambda: _text("LLM_PROVIDER", "local"))
    llm_model: str = field(default_factory=lambda: _text("LLM_MODEL", "qwen/qwen3.5-9b"))
    llm_base_url: str = field(default_factory=lambda: _text(
        "LLM_BASE_URL", "http://localhost:1234/v1"))
    llm_api_key: str = field(default_factory=lambda: _text("LLM_API_KEY", "lm-studio"))
    llm_timeout: int = field(default_factory=lambda: _integer("LLM_TIMEOUT", 120))
    extraction_window: int = field(default_factory=lambda: _integer("EXTRACTION_WINDOW", 3000))
    # On reasoning models (gpt-5*, o*) this ceiling covers reasoning + answer:
    # too low and the reasoning eats it all, returning content='' with
    # finish_reason='length'. 16000 gives headroom for a 3000-token window.
    max_output_tokens: int = field(default_factory=lambda: _integer(
        "MAX_OUTPUT_TOKENS", 16000))
    # 'minimal'|'low'|'medium'|'high' — only real OpenAI uses this; empty
    # disables sending the parameter (LM Studio and non-reasoning models
    # reject an unknown parameter).
    llm_reasoning_effort: str = field(default_factory=lambda: _text(
        "LLM_REASONING_EFFORT", "low"))

    model_tier: dict = field(default_factory=lambda: {
        "local:qwen/qwen3.5-9b": (0.40, "low"),
        "openai:gpt-4o-mini": (0.60, "medium"),
        "openai:gpt-4o": (0.85, "high"),
        "local:gliner_glirel": (0.35, "low"),
    })
    default_tier: tuple = (0.50, "medium")

    # free extraction (Layer 2, mandatory at ingest, no LLM)
    gliner_model: str = field(default_factory=lambda: _text(
        "GLINER_MODEL", "urchade/gliner_multi"))
    glirel_model: str = field(default_factory=lambda: _text(
        "GLIREL_MODEL", "jackboyla/glirel-large-v0"))
    spacy_model_pt: str = field(default_factory=lambda: _text(
        "SPACY_MODEL_PT", "pt_core_news_sm"))
    spacy_model_en: str = field(default_factory=lambda: _text(
        "SPACY_MODEL_EN", "en_core_web_sm"))

    gliner_word_limit: int = field(default_factory=lambda: _integer(
        "GLINER_WORD_LIMIT", 250))
    gliner_threshold: float = field(default_factory=lambda: _real("GLINER_THRESHOLD", 0.5))
    glirel_threshold: float = field(default_factory=lambda: _real("GLIREL_THRESHOLD", 0.3))
    glirel_top_k: int = field(default_factory=lambda: _integer("GLIREL_TOP_K", 1))


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()
