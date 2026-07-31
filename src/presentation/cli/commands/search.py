"""`acervo search` — search the acervo. Uses no LLM: the result is the retrieved passages.

The only write allowed is logging an unanswered question.
"""
from __future__ import annotations

import argparse
import sys
import time
from typing import Any

from application.retrieval.log_unanswered import LogUnanswered
from application.retrieval.neighborhood import Neighborhood
from application.retrieval.prepare_query import PrepareQuery
from application.retrieval.search_acervo import SearchAcervo
from domain.retrieval.filters import Filters
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.embeddings.bge_reranker import BgeReranker
from infrastructure.logging.unanswered_log import FileUnansweredLog
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.fragment_repository import (
    FragmentRepository,
)
from infrastructure.persistence.postgres.repositories.lexical_strategy import LexicalStrategy
from infrastructure.persistence.postgres.repositories.note_repository import NoteRepository
from infrastructure.persistence.postgres.repositories.passage_hydration_repository import (
    PassageHydrationRepository,
)
from infrastructure.persistence.qdrant.repositories.dense_strategy import DenseStrategy
from infrastructure.persistence.qdrant.repositories.sparse_strategy import SparseStrategy
from presentation.formatters.console import print_passages
from presentation.formatters.json_output import as_json
from presentation.progress.rich_reporter import RichProgress
from shared.contracts.progress import NullProgress, ProgressReporter


def add_parser(subparsers: "argparse._SubParsersAction[Any]") -> None:
    parser = subparsers.add_parser("search", help="search the acervo. Uses no LLM.")
    parser.add_argument("question", nargs="?", default=None)
    parser.add_argument("--interactive", action="store_true",
                        help="load the models once and accept several questions")
    parser.add_argument("--book", type=int, action="append")
    parser.add_argument("--author", action="append")
    parser.add_argument("--language", default=None)
    parser.add_argument("--role", default=None)
    parser.add_argument("--voice", default=None)
    parser.add_argument("--top", type=int, default=None)
    parser.add_argument("--excerpt", type=int, default=120,
                        help="words shown per passage (0 = whole text)")
    parser.add_argument("--rerank", action="store_true",
                        help="reorder the top candidates with a cross-encoder. "
                             "More precise, and slower: it loads a second model")
    parser.add_argument("--explain", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.set_defaults(func=run)


def _build_search_acervo(progress: ProgressReporter | None = None,
                          rerank: bool = False) -> SearchAcervo:
    s = settings()
    embedding_model = BgeM3(progress=progress)
    fragments = FragmentRepository()
    return SearchAcervo(
        strategies=[DenseStrategy(), SparseStrategy(), LexicalStrategy()],
        prepare_query=PrepareQuery(embedding_model),
        hydrator=PassageHydrationRepository(),
        neighborhood=Neighborhood(fragments, NoteRepository()),
        weights=s.weights,
        rrf_k=s.rrf_k,
        strategy_limit=s.strategy_limit,
        strategy_timeout=s.strategy_timeout,
        default_top=s.default_top,
        reranker=BgeReranker(progress=progress) if rerank else None,
        rerank_candidates=s.rerank_candidates,
        rerank_min_top_score=s.rerank_min_top_score,
    )


def _acervo_empty() -> bool:
    with connect() as connection:
        total = connection.execute(
            "SELECT count(*) FROM ingestion WHERE stage = 'completed'"
        ).fetchone()[0]
    return total == 0


def _filters(args: argparse.Namespace) -> Filters:
    return Filters(
        books=args.book or [], authors=args.author or [], language=args.language,
        role=args.role, voice=args.voice,
    )


def _ask(search_acervo: SearchAcervo, log_unanswered: LogUnanswered,
          question: str, args: argparse.Namespace,
          progress: ProgressReporter | None = None) -> int:
    progress = progress or NullProgress()
    if _acervo_empty():
        log_unanswered(question)
        print("acervo empty — no book ingested.")
        print('run:  acervo discover "<term>"')
        return 1

    # A spinner, not a bar: the strategies fan out in parallel, so there is
    # nothing to count.
    start = time.perf_counter()
    label = "searching (dense + sparse + lexical)"
    if args.rerank:
        label += " + rerank"
    progress.begin_stage(label)
    try:
        passages, candidates, warnings = search_acervo(question, _filters(args), top=args.top)
    finally:
        progress.end_stage()
    milliseconds = int((time.perf_counter() - start) * 1000)

    if not passages:
        log_unanswered(question)
        print("\nfound nothing in the acervo for this question.")
        print(f"the question was logged to {settings().gaps_file}")
        print('to grow the acervo:  acervo discover "<term>"')
        return 1

    # The passages are the product: pause the panel so a redraw on stderr does
    # not interleave with them on stdout.
    with progress.paused():
        if args.json:
            print(as_json(question, passages, candidates, milliseconds, warnings))
        else:
            print_passages(question, passages, candidates, milliseconds,
                            excerpt=args.excerpt, explain=args.explain, warnings=warnings)
    return 0


def run(args: argparse.Namespace) -> int:
    with RichProgress() as progress:
        # BGE-M3 loads before the first question and dominates a cold search.
        progress.begin_stage("loading the embedding model")
        try:
            search_acervo = _build_search_acervo(progress, rerank=args.rerank)
        finally:
            progress.end_stage()
        log_unanswered = LogUnanswered(FileUnansweredLog())

        if args.interactive:
            print("interactive mode — Ctrl+C to exit\n")
            while True:
                try:
                    # The panel keeps redrawing after a stage ends, so it has
                    # to be paused explicitly around the prompt.
                    with progress.paused():
                        question = input("question> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 0
                if question:
                    _ask(search_acervo, log_unanswered, question, args, progress)

        if not args.question:
            print("[error] provide a question or use --interactive", file=sys.stderr)
            return 2
        return _ask(search_acervo, log_unanswered, args.question, args, progress)
