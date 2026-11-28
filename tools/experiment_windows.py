"""Does the size of what we index change what search finds?

The acervo indexes a fragment as several overlapping **windows** and delivers
the whole fragment ("small-to-big"): the window is what the embedding sees, the
fragment is what the reader gets. `WINDOW_TARGET` (150 words) and
`WINDOW_OVERLAP_SENTENCES` (1) were chosen by reasoning, never measured against
a gold set. This measures them.

Each configuration is indexed into its OWN throwaway Qdrant collection, so
production's is never touched and a failed run destroys nothing. The gold set
then runs through the real `SearchAcervo` pointed at that collection — same
fusion, same floors, same dedup as `tools/evaluate.py`.

    python tools/experiment_windows.py            # the default sweep
    python tools/experiment_windows.py --keep     # leave the collections behind

Needs the acervo up and ingested. Costs one encoding pass per configuration;
the 85 question vectors are encoded once and reused, since they do not depend
on how documents were sliced.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from qdrant_client import models                                     # noqa: E402

from application.chunking.slice_windows import SliceWindows          # noqa: E402
from application.retrieval.search_acervo import SearchAcervo         # noqa: E402
from domain.chunking.chunking_policy import WindowPolicy             # noqa: E402
from domain.chunking.embedding_input import embedding_text           # noqa: E402
from domain.retrieval.filters import Filters                         # noqa: E402
from domain.retrieval.query import Query                             # noqa: E402
from infrastructure.config.settings import settings                  # noqa: E402
from infrastructure.embeddings.bge_m3 import BgeM3, point_id         # noqa: E402
from infrastructure.persistence.postgres.connection import connect   # noqa: E402
from infrastructure.persistence.postgres.repositories.lexical_strategy import (  # noqa: E402,E501
    LexicalStrategy,
)
from infrastructure.persistence.postgres.repositories.passage_hydration_repository import (  # noqa: E402,E501
    PassageHydrationRepository,
)
from infrastructure.persistence.qdrant.client import client          # noqa: E402
from infrastructure.persistence.qdrant.repositories.dense_strategy import DenseStrategy  # noqa: E402,E501

import evaluate                                                      # noqa: E402
import gold                                                           # noqa: E402

# `overlap` is in SENTENCES, `target` in words — that is the policy's own
# vocabulary, not a slip. A target of 0 means "do not slice": one point per
# fragment, which is the small-to-big design turned off.
CONFIGS = [
    {"name": "w80/o1",    "target": 80,  "overlap": 1},
    {"name": "w150/o1",   "target": 150, "overlap": 1, "production": True},
    {"name": "w150/o0",   "target": 150, "overlap": 0},
    {"name": "w150/o2",   "target": 150, "overlap": 2},
    {"name": "w250/o1",   "target": 250, "overlap": 1},
    {"name": "w400/o1",   "target": 400, "overlap": 1},
    {"name": "whole",     "target": 0,   "overlap": 0},
]
_ENCODE_BATCH = 32


def _progress(line: str) -> None:
    """Redraw in place on a terminal; one line every 25 batches in a log.

    `end="\\r"` against a redirected stream writes a carriage return into the
    file, which turns the whole run into a single unreadable line.
    """
    if sys.stdout.isatty():
        print(line, end="\r", flush=True)
    elif _progress.count % 25 == 0:                                # type: ignore[attr-defined]
        print(line, flush=True)
    _progress.count += 1                                           # type: ignore[attr-defined]


_progress.count = 0                                                # type: ignore[attr-defined]


def fragments() -> list[dict]:
    """Every indexable fragment, with the payload the production index carries."""
    with connect() as conn, conn.cursor() as cursor:
        rows = cursor.execute(
            """
            SELECT book_id, path, work_key, breadcrumb, language, authors,
                   role, voice, type, global_order, year, text
              FROM fragment
             WHERE indexable
             ORDER BY book_id, global_order
            """
        ).fetchall()
    columns = ["book_id", "path", "work_key", "breadcrumb", "language", "authors",
               "role", "voice", "type", "global_order", "year", "text"]
    return [dict(zip(columns, row)) for row in rows]


def slice_for(config: dict, row: dict) -> list[str]:
    """The windows of one fragment, exactly as `StoreVectors` would encode them.

    Takes the whole row rather than just the text so the breadcrumb prefix
    comes from the same function production uses — a harness that skipped it
    would be measuring an index the acervo does not have.
    """
    if not config["target"]:
        windows = [row["text"]]
    else:
        slicer = SliceWindows(WindowPolicy(target=config["target"],
                                           overlap_sentences=config["overlap"]))
        windows = [window.text for window in slicer(row["text"])]
    return [embedding_text(row["breadcrumb"], window) for window in windows]


def index(config: dict, rows: list[dict], model: BgeM3) -> tuple[str, int, float]:
    """Build the throwaway collection for one configuration."""
    name = f"experiment_{config['name'].replace('/', '_')}"
    qd = client()
    if qd.collection_exists(name):
        qd.delete_collection(name)
    qd.create_collection(
        collection_name=name,
        vectors_config={"dense": models.VectorParams(
            size=settings().dense_dim, distance=models.Distance.COSINE)},
        sparse_vectors_config={
            "sparse": models.SparseVectorParams(modifier=models.Modifier.IDF)},
    )

    # Batch ACROSS fragments, not within one. Slicing at 400 words leaves most
    # fragments with a single window, so a per-fragment batch is a batch of one
    # and the GPU/CPU pass is paid per item — the "whole" configuration ran ~15x
    # slower than ingestion for exactly that reason.
    work = [(row, index_in_fragment, text)
            for row in rows
            for index_in_fragment, text in enumerate(slice_for(config, row))]

    started = time.time()
    points: list[models.PointStruct] = []
    for start in range(0, len(work), _ENCODE_BATCH):
        batch = work[start:start + _ENCODE_BATCH]
        dense, sparse = model.encode_documents([text for _, _, text in batch])
        for (row, index_in_fragment, _), dense_vector, sparse_vector in zip(
                batch, dense, sparse):
            points.append(models.PointStruct(
                id=point_id(f"{row['book_id']}:{row['path']}#{index_in_fragment}"),
                vector={
                    "dense": dense_vector,
                    "sparse": models.SparseVector(
                        indices=list(sparse_vector.keys()),
                        values=list(sparse_vector.values())),
                },
                payload={k: row[k] for k in (
                    "book_id", "path", "work_key", "breadcrumb", "language",
                    "authors", "role", "voice", "type", "global_order",
                    "year")} | {"window_index": index_in_fragment},
            ))
        if len(points) >= 256:
            qd.upsert(collection_name=name, points=points)
            points = []
        _progress(f"    {start + len(batch)}/{len(work)} windows encoded")
    if points:
        qd.upsert(collection_name=name, points=points)
    return name, len(work), time.time() - started


class _Encoded:
    """Hands back a query vector encoded once, before any configuration ran."""

    def __init__(self, by_question: dict):
        self._by_question = by_question

    def __call__(self, question: str) -> Query:
        dense, sparse = self._by_question[question]
        return Query(text=question, dense=dense, sparse=sparse)


def measure(collection: str, queries: list[dict], prepare) -> dict:
    s = settings()
    search = SearchAcervo(
        strategies=[DenseStrategy(collection=collection), LexicalStrategy()],
        prepare_query=prepare,
        hydrator=PassageHydrationRepository(),
        neighborhood=evaluate._NoNeighbours(),
        weights=s.weights, rrf_k=s.rrf_k, strategy_limit=s.strategy_limit,
        strategy_timeout=s.strategy_timeout, default_top=s.default_top,
    )
    ranks = {}
    for entry in queries:
        passages, _, _ = search(entry["question"], Filters())
        ranks[entry["id"]] = evaluate.rank_of_hit(
            entry["expect"], passages, entry["anchor_books"])
    return ranks


def report(results: dict, sizes: dict, queries: list[dict]) -> None:
    kinds = sorted({q["kind"] for q in queries})
    print("\n" + "=" * 86)
    print("WINDOW SIZE — every configuration measured through the real SearchAcervo")
    print("=" * 86)
    print(f"{'config':<12}{'points':>8}{'idx s':>8}{'top-1':>8}{'top-3':>8}"
          f"{'recall@8':>10}{'MRR':>8}")
    for name, ranks in results.items():
        m = evaluate.metrics(ranks)
        points, seconds = sizes[name]
        print(f"{name:<12}{points:>8}{seconds:>8.0f}{m['top1']:>7.0%}"
              f"{m['top3']:>8.0%}{m['recall']:>9.0%}{m['mrr']:>8.3f}")

    print("\n" + "=" * 86)
    print("TOP-1 BY QUERY KIND")
    print("=" * 86)
    print(f"{'config':<12}" + "".join(f"{k[:13]:>15}" for k in kinds))
    for name, ranks in results.items():
        cells = ""
        for kind in kinds:
            ids = [q["id"] for q in queries if q["kind"] == kind]
            cells += f"{f'{sum(1 for i in ids if ranks[i] == 1)}/{len(ids)}':>15}"
        print(f"{name:<12}{cells}")

    baseline = next((c["name"] for c in CONFIGS if c.get("production")), None)
    if baseline and baseline in results:
        print("\n" + "=" * 86)
        print(f"CHANGES AGAINST THE PRODUCTION SLICING ({baseline})")
        print("=" * 86)
        by_id = {q["id"]: q for q in queries}
        for name, ranks in results.items():
            if name == baseline:
                continue
            moved = [(q, results[baseline][q], ranks[q]) for q in ranks
                     if results[baseline][q] != ranks[q]]
            won = [m for m in moved if m[2] == 1 and m[1] != 1]
            lost = [m for m in moved if m[1] == 1 and m[2] != 1]
            print(f"\n  {name}:  +{len(won)} to #1, -{len(lost)} from #1")
            for query_id, before, after in won + lost:
                fmt = lambda v: "not found" if v is None else f"#{v}"  # noqa: E731
                print(f"      {query_id:<22} {fmt(before):>10} -> {fmt(after):<10}"
                      f" [{by_id[query_id]['kind']}]")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true",
                        help="do not delete the throwaway collections")
    parser.add_argument("--only", default=None,
                        help="comma-separated config names to run")
    args = parser.parse_args()

    try:
        queries = gold.load_required()
    except gold.GoldError as error:
        parser.error(str(error))
    configs = CONFIGS
    if args.only:
        wanted = {name.strip() for name in args.only.split(",")}
        configs = [c for c in CONFIGS if c["name"] in wanted]

    rows = fragments()
    print(f"corpus: {len(rows)} indexable fragments · {len(queries)} questions")

    model = BgeM3()
    print("encoding the questions once (they do not depend on the slicing)")
    encoded = {}
    for entry in queries:
        encoded[entry["question"]] = model.encode_query(entry["question"])
    prepare = _Encoded(encoded)

    results, sizes = {}, {}
    for config in configs:
        print(f"\n[{config['name']}] indexing")
        collection, points, seconds = index(config, rows, model)
        sizes[config["name"]] = (points, seconds)
        print(f"    {points} points in {seconds:.0f}s — measuring")
        results[config["name"]] = measure(collection, queries, prepare)
        if not args.keep:
            client().delete_collection(collection)

    report(results, sizes, queries)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
