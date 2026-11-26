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

Needs the acervo up (`acervo infra start`) with the books the gold set names.
The cache carries the fingerprint of the corpus it was captured from, so
ingesting or re-chunking a book invalidates it on its own — `--refresh` is for
forcing a re-capture the fingerprint would not have asked for.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from application.retrieval.search_acervo import SearchAcervo          # noqa: E402
from domain.retrieval.filters import Filters                          # noqa: E402
from domain.retrieval.query import Query                              # noqa: E402
from domain.retrieval.result import Result                            # noqa: E402
from infrastructure.config.settings import settings                   # noqa: E402
from infrastructure.persistence.postgres.repositories.passage_hydration_repository import (  # noqa: E402,E501
    PassageHydrationRepository,
)
import by_book                                                        # noqa: E402
import gold                                                           # noqa: E402

CACHE = ROOT / ".cache_evaluation"
CAPTURE_LIMIT = 150          # matches settings().strategy_limit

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


# --------------------------------------------------------------------------
# matching a returned passage against what the gold set expects
# --------------------------------------------------------------------------

def _normalise(text: str) -> str:
    """Typographic quotes are an accident of the edition, not of the answer."""
    return text.translate(str.maketrans("’‘“”", "''\"\"")).casefold()


def satisfies(expect: dict, fragment, anchor_books: list[int]) -> bool:
    """Is this the passage the question meant — not merely one that matches.

    The book guard is what `contains` never had. A literal names no book, and
    at nineteen books several of them occur in more than one: `Aristophanes`
    is in 1600, 1656, 1658, 2680 and 57001, while `rt-aristophanes` was
    written about the Apology. Without this, a passage from Meditations scores
    as a hit.

    For `division` and `paths` the guard is redundant — they carry the book
    already, and `anchor_books` was derived from them — so it changes nothing
    there by construction.
    """
    if fragment.book_id not in anchor_books:
        return False
    if "contains" in expect:
        return _normalise(expect["contains"]) in _normalise(fragment.text)
    if "division" in expect:
        book_id, title = expect["division"]
        return (fragment.book_id == book_id
                and _normalise(fragment.division_title) == _normalise(title))
    if "paths" in expect:
        return f"{fragment.book_id}:{fragment.path}" in set(expect["paths"])
    raise ValueError(f"unknown expectation: {expect}")


def rank_of_hit(expect: dict, passages, anchor_books: list[int]) -> int | None:
    for position, passage in enumerate(passages, start=1):
        if satisfies(expect, passage.fragment, anchor_books):
            return position
    return None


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


def reusable(cache: dict, corpus: dict, queries: list[dict]) -> dict:
    """The cached rankings still worth replaying, by question id.

    A capture is reusable only if it saw this corpus and this exact wording;
    anything else gets queried again. Per entry rather than all-or-nothing, so
    adding a question to the gold set costs one capture, not forty-eight.
    """
    if cache.get("corpus") != corpus:
        return {}
    entries = cache.get("questions", {})
    return {
        entry["id"]: entries[entry["id"]]["rankings"]
        for entry in queries
        if entry["id"] in entries
        and entries[entry["id"]]["question"] == entry["question"]
    }


# --------------------------------------------------------------------------
# phase 1 — query the stores once per question
# --------------------------------------------------------------------------

def capture(queries: list[dict]) -> dict:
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

    captured: dict = {}
    for index, entry in enumerate(queries, start=1):
        print(f"  [{index:>2}/{len(queries)}] {entry['id']}", flush=True)
        dense, sparse = model.encode_query(entry["question"])
        query = Query(text=entry["question"], dense=dense, sparse=sparse)
        captured[entry["id"]] = {
            strategy.name: [
                [r.book_id, r.path, r.score]
                for r in strategy.execute(query, Filters(), CAPTURE_LIMIT)
            ]
            for strategy in strategies
        }
    return captured


# --------------------------------------------------------------------------
# phase 2 — replay each configuration through the real use case
# --------------------------------------------------------------------------

class _Replay:
    """A strategy that returns what the capture phase already saw."""

    def __init__(self, name: str, rows: list):
        self.name = name
        self._rows = rows

    def execute(self, query, filters, limit):
        return [Result(book_id=b, path=p, score=s, strategy=self.name)
                for b, p, s in self._rows[:limit]]


class _NoNeighbours:
    """Neighbour expansion costs queries and cannot change the ranking."""

    def expand(self, passages):
        return None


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


def build(config: dict, rankings: dict, hydrator, reranker) -> SearchAcervo:
    s = settings()
    rows = {}
    for name in config["strategies"]:
        ranking = rankings.get(name, [])
        if name == "sparse" and config.get("sparse_floor", True):
            if not ranking or ranking[0][2] < s.sparse_min_top_score:
                ranking = []
        rows[name] = ranking
    return SearchAcervo(
        strategies=[_Replay(name, rows[name]) for name in config["strategies"]],
        prepare_query=lambda question: Query(text=question),
        hydrator=hydrator,
        neighborhood=_NoNeighbours(),
        weights={**s.weights, **config.get("weights", {})},
        rrf_k=s.rrf_k, strategy_limit=s.strategy_limit,
        strategy_timeout=s.strategy_timeout, default_top=s.default_top,
        reranker=reranker if config.get("rerank") else None,
        rerank_candidates=s.rerank_candidates,
        rerank_min_top_score=(
            s.rerank_min_top_score if config.get("rerank_floor", True) else 0.0),
    )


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

def metrics(ranks: dict) -> dict:
    total = len(ranks)
    found = [r for r in ranks.values() if r]
    return {
        "top1": sum(1 for r in found if r == 1) / total,
        "top3": sum(1 for r in found if r <= 3) / total,
        "recall": len(found) / total,
        "mrr": sum(1 / r for r in found) / total,
    }


def _lost(results: dict, smaller: str, bigger: str) -> list[tuple[str, int | None]]:
    return [(q, results[bigger][q]) for q in results[bigger]
            if results[smaller][q] == 1 and results[bigger][q] != 1]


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
    # Two ways one configuration can contain another: it fans out a superset of
    # the strategies, or it adds a stage/guard on top of the same ones. The
    # second is declared, because no naming convention can infer it.
    by_name = {c["name"]: c for c in configs}
    pairs: list[tuple[str, str]] = []
    for name, config in by_name.items():
        others = {n: set(c["strategies"]) for n, c in by_name.items()}
        for other in others:
            if other != name and others[other] < others[name]:
                pairs.append((other, name))
        if config.get("adds_to"):
            pairs.append((config["adds_to"], name))
        if config.get("weaker_than"):
            pairs.append((name, config["weaker_than"]))

    found_any = False
    for smaller, bigger in pairs:
        for query_id, now in _lost(results, smaller, bigger):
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
    args = parser.parse_args()

    try:
        queries = gold.load_required()
    except gold.GoldError as error:
        parser.error(str(error))
    CACHE.mkdir(exist_ok=True)
    captured_path = CACHE / "rankings.json"

    corpus = corpus_fingerprint()
    print(f"corpus: {len(corpus)} books · "
          f"{sum(entry['count'] for entry in corpus.values())} indexable fragments")
    cache = (json.loads(captured_path.read_text(encoding="utf-8"))
             if captured_path.exists() else {})
    kept = {} if args.refresh else reusable(cache, corpus, queries)
    pending = [entry for entry in queries if entry["id"] not in kept]

    if kept:
        print(f"reusing {len(kept)} cached ranking(s) "
              f"({captured_path.relative_to(ROOT)})")
    if cache and not kept and not args.refresh:
        print("  cache discarded — it was captured against a different corpus")
    if pending:
        print(f"capturing {len(pending)} question(s) from the stores "
              "(loads BGE-M3, a few minutes)")
        captured = {**kept, **capture(pending)}
        captured_path.write_text(json.dumps({
            "corpus": corpus,
            "questions": {
                entry["id"]: {"question": entry["question"],
                              "rankings": captured[entry["id"]]}
                for entry in queries
            },
        }), encoding="utf-8")
    else:
        captured = kept

    configs = list(CONFIGS)
    reranker = None
    if args.rerank:
        reranker = CachingReranker(CACHE / "rerank.json")
        configs += RERANK_CONFIGS

    print(f"\nevaluating {len(configs)} configurations over {len(queries)} questions")
    results = evaluate(configs, queries, captured, reranker)
    if reranker and reranker.computed:
        print(f"  ({reranker.computed} new cross-encoder pairs scored and cached)")

    report(results, queries, configs)

    print("\n" + by_book.render(
        gold.load_by_book(), by_book.ingested_books(), results, configs,
        settings().strategies, only=args.book))

    if args.json:
        args.json.write_text(json.dumps(results, indent=1), encoding="utf-8")
        print(f"\nraw ranks -> {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
