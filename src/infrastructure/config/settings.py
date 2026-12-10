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
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parents[3]

# The version of what ingestion stores. Bump it whenever a change to parsing,
# chunking or the schema changes the *shape* of an ingested book: each version
# gets its own Postgres database and its own trio of Qdrant collections, so
# re-ingesting under a new one never overwrites an older acervo. Select one
# with ACERVO_VERSION; without it, this one is used.
#   1.0   — everything ingested before versions existed (original names).
#   1.0.1 — bare text between <br>, titles in plain <p>, coverage in characters.
#             Kept, no process (the forge moved to 1.1.0 on 2026-11-28).
#   1.1.0 — a curated subset (the books the gold sets, the live tests and the
#             forge's control themes need), so annotating it costs hours, not
#             days. Same shape as 1.0.1. Production from 2026-11-28 to
#             2026-11-30; kept, no process, the rollback for 1.1.1.
#   1.1.1 — a copy of 1.1.0 (pg_dump of the database, every Qdrant point,
#             the graph rebuilt), made 2026-11-30 so the growth loop starts
#             from the curated subset without re-ingesting it. Production:
#             the forge reads it (port 8000) and growth is on; never write it
#             from development.
#   1.2.0 — development: inherits the 1.1.0 list (POST /admin/inherit); same
#             shape as 1.1.0.
ACERVO_VERSION = "1.2.0"
LEGACY_VERSION = "1.0"
# Throwaway acervos (`tools/test_instance.py`, the rehearsal) are `0.0.*`.
THROWAWAY_VERSION_PREFIX = "0.0."
RERANK_PRECISIONS = ("fp32", "bf16", "int8")
_VERSION = re.compile(r"\d+\.\d+(?:\.\d+)?")

# The model each RESEARCH_LLM_PROVIDER uses when RESEARCH_LLM_MODEL is unset.
# `gpt-6.2-sol` is the model the user chose for the acervo (spec D2).
LLM_DEFAULT_MODELS = {
    "codex": "gpt-6.2-sol",
    "lm-studio": "qwen3.8-9b-distill",
    "claude": "claude-opus-5-5",
}


def _text(key: str, default: str) -> str:
    return os.getenv(key, default)


def _integer(key: str, default: int) -> int:
    return int(os.getenv(key, str(default)))


def _real(key: str, default: float) -> float:
    return float(os.getenv(key, str(default)))


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT

    # databases. POSTGRES_DSN names the server and the *base* database; the one
    # actually used is `postgres_dsn` below, suffixed by the acervo version.
    postgres_base_dsn: str = field(default_factory=lambda: _text(
        "POSTGRES_DSN", "postgresql://acervo:acervo@localhost:5432/acervo"))
    # A search fans out three strategies plus hydration plus neighbours, so one
    # request can hold four connections at once. Postgres' own default ceiling
    # is 100.
    postgres_pool_size: int = field(default_factory=lambda: _integer(
        "POSTGRES_POOL_SIZE", 16))
    qdrant_url: str = field(default_factory=lambda: _text(
        "QDRANT_URL", "http://localhost:6333"))
    # Neo4j is a third, *derived* store: everything in it can be rebuilt from
    # Postgres and Qdrant. Nodes carry `v` (the acervo version), so one Neo4j
    # serves every version without mixing them.
    neo4j_uri: str = field(default_factory=lambda: _text(
        "NEO4J_URI", "bolt://localhost:7687"))
    neo4j_user: str = field(default_factory=lambda: _text("NEO4J_USER", "neo4j"))
    neo4j_password: str = field(default_factory=lambda: _text(
        "NEO4J_PASSWORD", "acervo123"))
    # Echoes: how many neighbours to look for, and the floors below which a
    # candidate (by score, or by fragment length in words) is not an echo.
    echo_k: int = field(default_factory=lambda: _integer("ECHO_K", 5))
    echo_min_score: float = field(default_factory=lambda: _real("ECHO_MIN_SCORE", 0.55))
    echo_min_words: int = field(default_factory=lambda: _integer("ECHO_MIN_WORDS", 40))

    # Concept resolution (Fase 3): how many label neighbours to look at, the
    # score from which a pair goes to the judge, and the score from which it
    # merges without one. Starting points, measured before a real run.
    concept_neighbours_k: int = field(default_factory=lambda: _integer(
        "CONCEPT_NEIGHBOURS_K", 8))
    # 0.84 since 2026-11-25: on 1.1.0, 40 sampled pairs per band gave the
    # judge's `same` in 5% of 0.80-0.84 (7,773 pairs, ~389 calls), 12% of
    # 0.84-0.88 and 42% of 0.88-0.92 (docs/medicoes/2026-11-25-*).
    concept_judge_min: float = field(default_factory=lambda: _real(
        "CONCEPT_JUDGE_MIN", 0.84))
    # 0.94 since 2026-11-25: read on 1.1.0, 3 or 4 of 30 sampled vector
    # merges were wrong, all between 0.921 and 0.925 (same words reordered or
    # one qualifier swapped); the 166 pairs of 0.92-0.94 now go to the judge.
    concept_merge_score: float = field(default_factory=lambda: _real(
        "CONCEPT_MERGE_SCORE", 0.94))

    # `/concepts/search` (Fase 4a): the cosine from which a label vector counts
    # as a match of the query, and how many live concepts the vector layer
    # gathers before the literal and vector hits are merged. 0.60 since
    # 2026-11-26: over the 20 themes' keys, 0.55, 0.60 and 0.65 found the same
    # anchors with the pt keys (12/20) and 0.65 lost one with the en keys
    # (13 -> 12); 0.60 drops the one off-topic first that 0.55 had ("os
    # outros" -> Outdoing Others, 0.58). The off-topic firsts left score 0.65+
    # and no floor in that range removes them
    # (docs/medicoes/2026-11-26-busca-de-conceitos.txt).
    concept_search_min_score: float = field(default_factory=lambda: _real(
        "CONCEPT_SEARCH_MIN_SCORE", 0.60))
    concept_search_vector_limit: int = field(default_factory=lambda: _integer(
        "CONCEPT_SEARCH_VECTOR_LIMIT", 20))

    # Relations between claims (Fase 3): the echo score from which a fragment
    # pair is judged (a starting point, measured before the backfill), and
    # the batch limits of the relation judge (pairs, words of both sides).
    relate_min_echo: float = field(default_factory=lambda: _real(
        "RELATE_MIN_ECHO", 0.65))
    relate_batch_max: int = field(default_factory=lambda: _integer(
        "RELATE_BATCH_MAX", 4))
    relate_batch_words: int = field(default_factory=lambda: _integer(
        "RELATE_BATCH_WORDS", 2400))

    # Annotation (concepts and claims by LLM). On by default: stage 7 of the
    # ingest; a provider outage never fails an ingest.
    annotate_on_ingest: bool = field(default_factory=lambda: _text(
        "ANNOTATE_ON_INGEST", "true").lower() not in ("", "0", "false", "no"))
    annotate_min_words: int = field(default_factory=lambda: _integer(
        "ANNOTATE_MIN_WORDS", 40))
    annotate_batch_words: int = field(default_factory=lambda: _integer(
        "ANNOTATE_BATCH_WORDS", 1800))
    annotate_batch_max: int = field(default_factory=lambda: _integer(
        "ANNOTATE_BATCH_MAX", 6))

    # Generative model for the annotation jobs — never the read path. The
    # provider is the user's choice (spec D2); `codex` goes over the same HTTP
    # transport forge-videos uses, on the official Codex login file.
    llm_provider: str = field(default_factory=lambda: _text(
        "RESEARCH_LLM_PROVIDER", "codex"))
    llm_model: str = field(default_factory=lambda: _text("RESEARCH_LLM_MODEL", ""))
    llm_timeout: float = field(default_factory=lambda: _real("RESEARCH_LLM_TIMEOUT", 180.0))
    codex_auth_file: Path = field(default_factory=lambda: Path(_text(
        "RESEARCH_CODEX_AUTH_FILE", str(Path.home() / ".codex" / "auth.json"))))
    lm_studio_url: str = field(default_factory=lambda: _text(
        "LM_STUDIO_URL", "http://localhost:1234/v1"))
    claude_bin: str = field(default_factory=lambda: _text("CLAUDE_BIN", "claude"))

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

    # retrieval windows (window = "trecho": retrieval slice, overlapping)
    window_target: int = field(default_factory=lambda: _integer("WINDOW_TARGET", 150))
    window_overlap_sentences: int = field(default_factory=lambda: _integer(
        "WINDOW_OVERLAP_SENTENCES", 1))

    @property
    def chunker_version(self) -> str:
        """Resume identity includes every policy that changes indexed fragments."""
        return (f"2.0/f{self.fragment_target}-{self.fragment_ceiling}-{self.fragment_minimum}"
                f"/w{self.window_target}-o{self.window_overlap_sentences}")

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
    # 12 since 2026-11-26: 40 pairs of up to 1024 tokens cost ~70 s per
    # request on this CPU; with int8 and 16 threads, 12 candidates keep the
    # themes' passage@1 and MRR of 40 (75%, 0.80) with 95% top-1 agreement at
    # ~11 s (docs/medicoes/2026-11-26-rerank-latencia.txt).
    rerank_candidates: int = field(
        default_factory=lambda: _integer("RERANK_CANDIDATES", 12))
    # How the cross-encoder runs (Fase 4a, Task 4). `rerank_max_length`: tokens
    # per (question, passage) pair; `rerank_batch`: pairs per forward pass;
    # `rerank_precision`: fp32 | bf16 | int8 (dynamic quantisation of the
    # Linear layers); `rerank_threads`: torch threads, 0 = torch's default
    # (process-wide: it also applies to BGE-M3). Fragments run to ~700 words
    # at the ceiling; 1024 tokens covered that plus the question without paying
    # for the model's 8192 context on every pair.
    rerank_max_length: int = field(
        default_factory=lambda: _integer("RERANK_MAX_LENGTH", 1024))
    rerank_batch: int = field(default_factory=lambda: _integer("RERANK_BATCH", 8))
    # int8 and 16 threads since 2026-11-26 (measured: fp32 71 s -> int8 40 s
    # at 40 candidates, same themes; 16 threads on 8 cores/16 logical ~10%;
    # bf16 is slower than fp32 on this CPU). See
    # docs/medicoes/2026-11-26-rerank-latencia.txt.
    rerank_precision: str = field(
        default_factory=lambda: _text("RERANK_PRECISION", "int8"))
    rerank_threads: int = field(default_factory=lambda: _integer("RERANK_THREADS", 16))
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
    # The lifespan encodes one query (and, with PRELOAD_RERANKER, scores one
    # pair) before serving, so the first search does not pay for loading the
    # model. On by default; WARMUP=0 or false turns it off.
    warmup: bool = field(default_factory=lambda: _text(
        "WARMUP", "1") not in ("0", "false", "False"))

    # paths
    data_dir: Path = field(default_factory=lambda: ROOT / "dados")
    gaps_file: Path = field(default_factory=lambda: ROOT / "dados" / "unanswered_questions.txt")
    # Where generated gold for growth books goes (default: per version, under
    # `data_dir`, never in the repository's hand-written `tests/gold/`).
    growth_gold_dir_override: str = field(default_factory=lambda: _text("GROWTH_GOLD_DIR", ""))
    # Where the markdown mirror of the improvement proposals goes (default:
    # `docs/melhorias` in the repository).
    growth_improvements_dir_override: str = field(
        default_factory=lambda: _text("GROWTH_IMPROVEMENTS_DIR", ""))

    # Which ingestion version this process reads and writes — see
    # ACERVO_VERSION above. Validated in __post_init__.
    acervo_version: str = field(default_factory=lambda: _text(
        "ACERVO_VERSION", ACERVO_VERSION))

    def __post_init__(self) -> None:
        if self.rerank_precision not in RERANK_PRECISIONS:
            raise ValueError(
                f"RERANK_PRECISION must be one of {', '.join(RERANK_PRECISIONS)}, "
                f"got {self.rerank_precision!r}")
        if not _VERSION.fullmatch(self.acervo_version or ""):
            raise ValueError(
                f"ACERVO_VERSION must look like 1.0 or 1.0.1, got "
                f"{self.acervo_version!r}")

    @property
    def hand_gold_dir(self) -> Path:
        return ROOT / "tests" / "gold" / "books"

    @property
    def growth_gold_dir(self) -> Path:
        if self.growth_gold_dir_override:
            return Path(self.growth_gold_dir_override)
        return self.data_dir / "gold" / self.acervo_version / "books"

    @property
    def growth_improvements_dir(self) -> Path:
        if self.growth_improvements_dir_override:
            return Path(self.growth_improvements_dir_override)
        if self.acervo_version.startswith(THROWAWAY_VERSION_PREFIX):
            # A throwaway acervo (live tests, rehearsals) never writes the
            # repository's `docs/melhorias`: under `dados/`, gitignored.
            return self.data_dir / "melhorias" / self.acervo_version
        return ROOT / "docs" / "melhorias"

    @property
    def llm_resolved_model(self) -> str:
        """`RESEARCH_LLM_MODEL`, or the provider's default when unset."""
        return self.llm_model or LLM_DEFAULT_MODELS.get(self.llm_provider, "")

    @property
    def _store_suffix(self) -> str:
        """'' for the legacy version, '_v1_0_1' for 1.0.1."""
        if self.acervo_version == LEGACY_VERSION:
            return ""
        return "_v" + self.acervo_version.replace(".", "_")

    @property
    def postgres_database(self) -> str:
        base = urlsplit(self.postgres_base_dsn).path.lstrip("/") or "acervo"
        return base + self._store_suffix

    @property
    def postgres_dsn(self) -> str:
        """The base DSN, pointed at this version's database."""
        return _with_database(self.postgres_base_dsn, self.postgres_database)

    @property
    def postgres_admin_dsn(self) -> str:
        """Same server, maintenance database: where CREATE DATABASE runs."""
        return _with_database(self.postgres_base_dsn, "postgres")

    # Qdrant collections, one pair per version
    @property
    def fragments_collection(self) -> str:
        return "fragments" + self._store_suffix

    @property
    def books_collection(self) -> str:
        return "books" + self._store_suffix

    @property
    def concepts_collection(self) -> str:
        """One point per concept label (Fase 3): where resolution finds the
        labels close enough to be the same notion."""
        return "concepts" + self._store_suffix

    @property
    def claims_collection(self) -> str:
        """One point per claim (`claim.text_pt`): the `claim` retrieval path
        through the mind (spec 6.3, B2)."""
        return "claims" + self._store_suffix


def _with_database(dsn: str, database: str) -> str:
    parts = urlsplit(dsn)
    return urlunsplit(parts._replace(path="/" + database))


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()
