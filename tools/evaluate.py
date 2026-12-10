"""Retrieval evaluation over the ingested acervo — ablation, not a single score.

The question this answers is not "how good is search?" but "does any method
make another one worse?". So it runs every combination of strategies over the
same gold set and prints, per query, where adding a method LOST a hit that a
smaller combination had.

How it stays honest and still finishes: each strategy is queried once per
question and its full ranking is cached. Every configuration then replays those
cached rankings through the real `SearchAcervo` — the same fusion, the same
floors, the same dedup, the same rerank — so what is measured is the production
path, not a reimplementation of it.

    python tools/evaluate.py                # ablation over the strategies
    python tools/evaluate.py --rerank       # also the cross-encoder configs
    python tools/evaluate.py --refresh      # re-query the stores
    python tools/evaluate.py --config active   # under a stored search_config
    python tools/evaluate.py --mind         # also the paths through the mind

Without `--config` every replay runs under the process settings. With it, the
weights, `rrf_k`, sparse floor and `rerank_candidates` of that `search_config`
version replace the settings' (each configuration's own weights still layer
on top), and its
strategy list is the production configuration of the per-book sections.

Needs the acervo up (`acervo infra start`) with the books the gold set names.
The cache carries the fingerprint of the corpus it was captured from, so
ingesting or re-chunking a book invalidates it on its own — `--refresh` is for
forcing a re-capture the fingerprint would not have asked for.

`--mind` also captures the two paths through the mind (`concept`, `claim`,
spec 6.3) and measures each alone and each added to the production list. They
are out of `KNOWN_STRATEGIES`, so no `search_config` can name them; this is
where they are measured. Their rankings depend on the annotation and on the
claim index rather than on the fragments, so the cache keeps a second
fingerprint for them (`mind_fingerprint`): annotating, resolving concepts or
syncing the claim index re-captures the questions on the next `--mind` run.
A mind strategy that fails while capturing (the claim index not synced yet)
warns and measures as empty, and nothing of it is cached.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Matching, capture, replay, metrics and degradation live in
# `application/evaluation`. The names below stay importable from here because
# other tools and tests reach for them (`experiment_windows.py` uses
# `_NoNeighbours`, `rank_of_hit` and `metrics`; the gold tests `satisfies`).
from application.evaluation import replay as _replay                  # noqa: E402
from application.evaluation.matching import (                          # noqa: E402,F401
    normalise as _normalise, rank_of_hit, satisfies,
)
from application.evaluation.metrics import (                           # noqa: E402,F401
    degradation, lost as _lost, metrics,
)
from application.evaluation.replay import (                            # noqa: E402,F401
    CAPTURE_LIMIT, NoNeighbours as _NoNeighbours, Replay as _Replay, ReplayDefaults,
    replay_search,
)
from application.retrieval.prepare_query import PrepareQuery          # noqa: E402
from application.retrieval.search_acervo import SearchAcervo          # noqa: E402
from domain.retrieval.filters import Filters                          # noqa: E402
from infrastructure.config.search_params import replay_defaults       # noqa: E402
from infrastructure.config.settings import settings                   # noqa: E402
from infrastructure.persistence.postgres.repositories.passage_hydration_repository import (  # noqa: E402,E501
    PassageHydrationRepository,
)
from infrastructure.persistence.postgres.repositories.search_config_repository import (  # noqa: E402,E501
    SearchConfigRepository,
)
import by_book                                                        # noqa: E402
import gold                                                           # noqa: E402

CACHE = ROOT / ".cache_evaluation"

# Every configuration worth comparing. `strategies` is what fans out; the
# flags below are the guards whose contribution we want to see isolated.
CONFIGS = [
    {"name": "dense",            "strategies": ["dense"]},
    {"name": "sparse",           "strategies": ["sparse"]},
    {"name": "lexical",          "strategies": ["lexical"]},
    {"name": "dense+sparse",     "strategies": ["dense", "sparse"]},
    {"name": "dense+lexical",    "strategies": ["dense", "lexical"]},
    {"name": "sparse+lexical",   "strategies": ["sparse", "lexical"]},
    {"name": "all (no floor)",   "strategies": ["dense", "sparse", "lexical"],
     "sparse_floor": False, "weaker_than": "all"},
    {"name": "all",              "strategies": ["dense", "sparse", "lexical"]},
    # The floor cannot separate a bad cross-lingual sparse ranking from a thin
    # but honest one (they overlap between 0.107 and 0.177), so the question
    # becomes how much that ranking should be trusted at all.
    {"name": "all sparse w=.5",  "strategies": ["dense", "sparse", "lexical"],
     "weights": {"sparse": 0.5}},
    {"name": "all sparse w=.3",  "strategies": ["dense", "sparse", "lexical"],
     "weights": {"sparse": 0.3}},
]
RERANK_CONFIGS = [
    # The rerank has to be measured on top of the DEFAULT, not only on top of
    # everything: `dense+lexical` is what ships, so `dense+lexical+rerank` is
    # the configuration a user actually gets from `GET /search?rerank=true`.
    {"name": "default+rerank",   "strategies": ["dense", "lexical"],
     "rerank": True, "adds_to": "dense+lexical"},
    {"name": "all+rerank",       "strategies": ["dense", "sparse", "lexical"],
     "rerank": True, "adds_to": "all"},
    {"name": "all+rerank(nofl)", "strategies": ["dense", "sparse", "lexical"],
     "rerank": True, "rerank_floor": False, "weaker_than": "all+rerank"},
]

# The paths through the mind (`--mind`): captured only when asked for.
MIND_STRATEGIES = ("concept", "claim")


def mind_configs(production: str) -> list[dict]:
    """Each mind path alone, and each added to the production list.

    Built at run time because the production list is the settings' (or the
    `--config` version's). Being supersets, the added ones join the
    degradation table against the production configuration on their own."""
    shipped = [name.strip() for name in production.split(",") if name.strip()]
    return ([{"name": name, "strategies": [name]} for name in MIND_STRATEGIES]
            + [{"name": "+".join([*shipped, name]), "strategies": [*shipped, name]}
               for name in MIND_STRATEGIES])


# --------------------------------------------------------------------------
# phase 0 — is the cache still about the corpus we have?
# --------------------------------------------------------------------------

def corpus_fingerprint() -> dict[str, dict]:
    """Content, ingestion generation, settings and code that produced rankings."""
    from infrastructure.persistence.postgres.connection import connect
    from dataclasses import asdict

    identity = hashlib.sha256(json.dumps(
        asdict(settings()), sort_keys=True, default=str).encode("utf-8"))
    # Conservative invalidation is cheap compared with publishing stale scores.
    for path in sorted((ROOT / "src").rglob("*.py")):
        identity.update(path.relative_to(ROOT).as_posix().encode("utf-8"))
        identity.update(path.read_bytes())
    context = identity.hexdigest()

    with connect() as conn, conn.cursor() as cursor:
        cursor.execute(
            "SELECT f.book_id, count(*), "
            "md5(string_agg(md5(to_jsonb(f)::text), '' ORDER BY f.path)), "
            "max(i.updated_at)::text "
            "FROM fragment f LEFT JOIN ingestion i ON i.book_id = f.book_id "
            "WHERE f.indexable GROUP BY f.book_id"
        )
        return {str(book_id): {"count": count, "content": checksum,
                              "ingestion": updated, "context": context}
                for book_id, count, checksum, updated in cursor.fetchall()}


def mind_fingerprint() -> dict:
    """What the mind rankings were captured from: the claims and concepts in
    Postgres, and the points of the claim index."""
    from infrastructure.persistence.postgres.connection import connect
    from infrastructure.persistence.qdrant.client import client

    with connect() as conn:
        claims, last_claim = conn.execute(
            "SELECT count(*), coalesce(max(id), 0) FROM claim").fetchone()
        concepts, last_concept = conn.execute(
            "SELECT count(*), coalesce(max(id), 0) FROM concept").fetchone()
        merges = conn.execute("SELECT count(*) FROM concept_merge").fetchone()[0]
    collection = settings().claims_collection
    try:
        points = client().count(collection, exact=True).count
    except Exception:                                              # noqa: BLE001
        points = None
    return {"claims": claims, "last_claim": last_claim, "concepts": concepts,
            "last_concept": last_concept, "merges": merges, "claim_points": points}


def reusable(cache: dict, corpus: dict, queries: list[dict],
             mind: dict | None = None) -> dict:
    """The cached rankings still worth replaying, by question id.

    A capture is reusable only if it saw this corpus and this exact wording;
    anything else gets queried again. Per entry rather than all-or-nothing, so
    adding a question to the gold set costs one capture, not forty-eight.
    With `mind` (the `--mind` run's `mind_fingerprint`), an entry must also
    hold the mind rankings, captured against that same mind.
    """
    if cache.get("corpus") != corpus:
        return {}
    if mind is not None and cache.get("mind") != mind:
        return {}
    entries = cache.get("questions", {})
    return {
        entry["id"]: entries[entry["id"]]["rankings"]
        for entry in queries
        if entry["id"] in entries
        and entries[entry["id"]]["question"] == entry["question"]
        and (mind is None
             or all(name in entries[entry["id"]]["rankings"] for name in MIND_STRATEGIES))
    }


# --------------------------------------------------------------------------
# phase 1 — query the stores once per question
# --------------------------------------------------------------------------

def mind_strategies(model) -> list:
    """The `concept` and `claim` adapters, over the same model."""
    from presentation.strategies import build_mind_strategies
    return build_mind_strategies(model)


class _Guarded:
    """A mind strategy whose failure costs its own ranking, not the run.

    `capture` queries the strategies directly (no `SearchAcervo` to turn an
    exception into a warning), and a claim index not synced yet must not stop
    the measure of the others. A failure is remembered, so the caller drops
    this strategy's rankings instead of caching an empty one as real."""

    def __init__(self, inner):
        self.inner = inner
        self.name = inner.name
        self.failed: str | None = None

    def execute(self, query, filters, limit):
        try:
            return self.inner.execute(query, filters, limit)
        except Exception as error:                                 # noqa: BLE001
            if self.failed is None:
                self.failed = str(error).strip().splitlines()[0] if str(error).strip() \
                    else type(error).__name__
                print(f"  {self.name}: failed ({self.failed}) — measured as empty, "
                      "not cached", flush=True)
            return []


def capture(queries: list[dict], mind: bool = False) -> dict:
    from infrastructure.embeddings.bge_m3 import BgeM3
    from infrastructure.persistence.postgres.repositories.lexical_strategy import (
        LexicalStrategy,
    )
    from infrastructure.persistence.qdrant.repositories.dense_strategy import DenseStrategy
    from infrastructure.persistence.qdrant.repositories.sparse_strategy import SparseStrategy

    model = BgeM3()
    # floor 0.0: the ablation needs the ranking the floor would have hidden,
    # and re-applies it per configuration below.
    strategies = [DenseStrategy(), SparseStrategy(min_top_score=0.0), LexicalStrategy()]
    guarded = [_Guarded(strategy) for strategy in mind_strategies(model)] if mind else []
    captured = _replay.capture(
        [(entry["id"], entry["question"]) for entry in queries],
        strategies + guarded, PrepareQuery(model), CAPTURE_LIMIT,
        on_question=lambda i, n, qid: print(f"  [{i:>2}/{n}] {qid}", flush=True))
    for strategy in guarded:
        if strategy.failed is not None:
            for rankings in captured.values():
                rankings.pop(strategy.name, None)
    return captured


# --------------------------------------------------------------------------
# phase 2 — replay each configuration through the real use case
# --------------------------------------------------------------------------

class CachingReranker:
    """Real cross-encoder, but every (question, passage) pair is paid once."""

    def __init__(self, path: Path):
        self.path = path
        self.cache: dict[str, float] = (
            json.loads(path.read_text(encoding="utf-8")) if path.exists() else {})
        self._model = None
        self.computed = 0

    @staticmethod
    def _key(question: str, text: str) -> str:
        """Keyed by the reranker's configuration too (`rerank_fingerprint`):
        a score computed under another model, length, precision, batch or
        number of candidates is never reused."""
        from infrastructure.embeddings.bge_reranker import rerank_fingerprint
        fingerprint = rerank_fingerprint(settings())
        return hashlib.sha1(f"{fingerprint}\x00{question}\x00{text}".encode("utf-8")
                            ).hexdigest()

    def score(self, question: str, texts: list[str]) -> list[float]:
        missing = [t for t in texts if self._key(question, t) not in self.cache]
        if missing:
            if self._model is None:
                from infrastructure.embeddings.bge_reranker import BgeReranker
                self._model = BgeReranker()
            fresh = self._model.score(question, missing)
            for text, score in zip(missing, fresh):
                self.cache[self._key(question, text)] = score
            self.computed += len(missing)
            self.path.write_text(json.dumps(self.cache), encoding="utf-8")
        return [self.cache[self._key(question, t)] for t in texts]


# The stored `search_config` that `--config` chose; `None` replays under the
# settings. Set by `use_config`, read by `build` through `_defaults`.
_STORED = None


def use_config(spec: str):
    """Replay under the stored `search_config` `spec` names ("active" or a version).

    Raises `LookupError` when no such version is stored; nothing changes then."""
    configs = SearchConfigRepository()
    if spec == "active":
        stored = configs.active()
    elif spec.isdigit():
        stored = configs.get(int(spec))
    else:
        raise LookupError(f"--config takes 'active' or a version number, not {spec!r}")
    if stored is None:
        raise LookupError(f"--config {spec}: no such search_config version")
    global _STORED
    _STORED = stored
    return stored


def _defaults():
    """The settings' replay defaults, with the stored version's weights, `rrf_k`,
    sparse floor and `rerank_candidates` swapped in under `--config`."""
    defaults = replay_defaults(settings())
    if _STORED is None:
        return defaults
    params = _STORED.params
    return replace(defaults, weights={**defaults.weights, **params.weight_map()},
                   rrf_k=params.rrf_k, sparse_min_top_score=params.sparse_min_top_score,
                   rerank_candidates=params.rerank_candidates)


def build(config: dict, rankings: dict, hydrator, reranker) -> SearchAcervo:
    defaults = _defaults()
    return replay_search(
        rankings, config["strategies"], defaults, hydrator,
        weights=config.get("weights"),
        sparse_floor=(defaults.sparse_min_top_score if config.get("sparse_floor", True)
                      else None),
        reranker=reranker if config.get("rerank") else None,
        rerank_floor=config.get("rerank_floor", True))


def evaluate(configs, queries, captured, reranker) -> dict:
    hydrator = PassageHydrationRepository()
    results: dict = {}
    for config in configs:
        per_query = {}
        for entry in queries:
            search = build(config, captured[entry["id"]], hydrator, reranker)
            passages, _, _ = search(entry["question"], Filters())
            per_query[entry["id"]] = rank_of_hit(
                entry["expect"], passages, entry["anchor_books"])
        results[config["name"]] = per_query
        print(f"  {config['name']:<18} done", flush=True)
    return results


# --------------------------------------------------------------------------
# reporting
# --------------------------------------------------------------------------

def report(results: dict, queries: list[dict], configs: list[dict]) -> None:
    by_id = {q["id"]: q for q in queries}
    kinds = sorted({q["kind"] for q in queries})

    print("\n" + "=" * 78)
    print("OVERALL")
    print("=" * 78)
    print(f"{'config':<18} {'top-1':>7} {'top-3':>7} {'recall@8':>9} {'MRR':>7}")
    for name, ranks in results.items():
        m = metrics(ranks)
        print(f"{name:<18} {m['top1']:>6.0%} {m['top3']:>6.0%} "
              f"{m['recall']:>8.0%} {m['mrr']:>7.3f}")

    print("\n" + "=" * 78)
    print("TOP-1 BY QUERY KIND")
    print("=" * 78)
    header = "".join(f"{k[:13]:>15}" for k in kinds)
    print(f"{'config':<18}{header}")
    for name, ranks in results.items():
        cells = ""
        for kind in kinds:
            ids = [q["id"] for q in queries if q["kind"] == kind]
            hits = sum(1 for i in ids if ranks[i] == 1)
            cells += f"{f'{hits}/{len(ids)}':>15}"
        print(f"{name:<18}{cells}")

    # The point of the whole exercise: adding a method must not cost a hit.
    print("\n" + "=" * 78)
    print("DEGRADATION — a hit that a SMALLER configuration had and this one lost")
    print("=" * 78)
    found_any = False
    for smaller, bigger, query_id, now in degradation(results, configs):
        found_any = True
        print(f"  {smaller:>16} -> {bigger:<16} {query_id:<20} "
              f"#1 -> {'not found' if now is None else f'#{now}'} "
              f"[{by_id[query_id]['kind']}]")
    if not found_any:
        print("  none — every configuration keeps every hit its subsets had.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true",
                        help="re-query the stores instead of using the cache")
    parser.add_argument("--rerank", action="store_true",
                        help="also evaluate the cross-encoder configurations")
    parser.add_argument("--json", type=Path, default=None,
                        help="write the raw per-query ranks here")
    parser.add_argument("--book", type=int, action="append", default=None,
                        help="restrict the per-book sections to this book "
                             "(repeatable)")
    parser.add_argument("--config", default=None, metavar="active|VERSION",
                        help="replay under this stored search_config version "
                             "instead of the settings")
    parser.add_argument("--mind", action="store_true",
                        help="also capture and evaluate the paths through the mind "
                             "(concept, claim), alone and added to production")
    args = parser.parse_args()

    try:
        queries = gold.load_required()
    except gold.GoldError as error:
        parser.error(str(error))
    global _STORED
    _STORED = None
    production = settings().strategies
    if args.config is not None:
        try:
            stored = use_config(args.config)
        except LookupError as error:
            parser.error(str(error))
        production = ",".join(stored.params.strategies)
        print(f"config: version {stored.version} ({stored.origin})")
    CACHE.mkdir(exist_ok=True)
    captured_path = CACHE / "rankings.json"

    corpus = corpus_fingerprint()
    print(f"corpus: {len(corpus)} books · "
          f"{sum(entry['count'] for entry in corpus.values())} indexable fragments")
    cache = (json.loads(captured_path.read_text(encoding="utf-8"))
             if captured_path.exists() else {})
    mind = mind_fingerprint() if args.mind else None
    kept = {} if args.refresh else reusable(cache, corpus, queries, mind)
    pending = [entry for entry in queries if entry["id"] not in kept]

    if kept:
        print(f"reusing {len(kept)} cached ranking(s) "
              f"({captured_path.relative_to(ROOT)})")
    if cache and not kept and not args.refresh:
        print("  cache discarded — it was captured against a different corpus")
    if pending:
        print(f"capturing {len(pending)} question(s) from the stores "
              "(loads BGE-M3, a few minutes)")
        captured = {**kept, **(capture(pending, mind=True) if args.mind
                                else capture(pending))}
        stored = {
            "corpus": corpus,
            "questions": {
                entry["id"]: {"question": entry["question"],
                              "rankings": captured[entry["id"]]}
                for entry in queries
            },
        }
        # The mind rankings a run without `--mind` kept were captured against
        # the cache's mind fingerprint; it travels with them.
        if args.mind or "mind" in cache:
            stored["mind"] = mind if args.mind else cache["mind"]
        captured_path.write_text(json.dumps(stored), encoding="utf-8")
    else:
        captured = kept

    configs = list(CONFIGS)
    reranker = None
    if args.rerank:
        reranker = CachingReranker(CACHE / "rerank.json")
        configs += RERANK_CONFIGS
    if args.mind:
        configs += mind_configs(production)

    print(f"\nevaluating {len(configs)} configurations over {len(queries)} questions")
    results = evaluate(configs, queries, captured, reranker)
    if reranker and reranker.computed:
        print(f"  ({reranker.computed} new cross-encoder pairs scored and cached)")

    report(results, queries, configs)

    print("\n" + by_book.render(
        gold.load_by_book(), by_book.ingested_books(), results, configs,
        production, only=args.book))

    if args.json:
        args.json.write_text(json.dumps(results, indent=1), encoding="utf-8")
        print(f"\nraw ranks -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
