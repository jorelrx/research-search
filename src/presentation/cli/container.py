"""The only place that instantiates concrete adapters and reads settings."""
from __future__ import annotations

from dataclasses import dataclass

from application.chunking.chunk_book import ChunkBook
from application.chunking.slice_windows import SliceWindows
from application.documents.discover_books import DiscoverBooks
from application.documents.fetch_book import FetchBook
from application.graph.remove_graph import RemoveGraph
from application.graph.store_graph import StoreGraph
from application.ingestion.ingest_book import IngestBook
from application.ingestion.remove_book import RemoveBook
from application.knowledge.consolidate import Consolidate
from application.knowledge.enrich import Enrich
from application.knowledge.extract_entities import ExtractEntities
from application.knowledge.resolve_entity import ResolveEntity
from application.parsing.parse_document import ParseDocument
from application.retrieval.log_unanswered import LogUnanswered
from application.retrieval.neighborhood import Neighborhood
from application.retrieval.prepare_query import PrepareQuery
from application.retrieval.search_acervo import SearchAcervo
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.chunking_policy import ChunkingPolicy, WindowPolicy
from shared.contracts.progress import NullProgress, ProgressReporter
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.gutendex.client import GutendexSource
from infrastructure.llm.openai_client import get_completion_model, model_tier
from infrastructure.logging.unanswered_log import FileUnansweredLog
import infrastructure.nlp.spacy_gliner_glirel as nlp
from infrastructure.parsing.gutenberg_parser import GutenbergParser
from infrastructure.persistence.neo4j.repositories.graph_strategy import GraphStrategy
from infrastructure.persistence.neo4j.repositories.knowledge_graph_repository import (
    KnowledgeGraphRepository,
)
from infrastructure.persistence.neo4j.repositories.structure_graph_repository import (
    StructureGraphRepository,
)
from infrastructure.persistence.postgres.repositories.assertion_repository import (
    AssertionRepository,
)
from infrastructure.persistence.postgres.repositories.book_repository import BookRepository
from infrastructure.persistence.postgres.repositories.fragment_repository import (
    FragmentRepository,
)
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)
from infrastructure.persistence.postgres.repositories.note_repository import NoteRepository
from infrastructure.persistence.postgres.repositories.passage_hydration_repository import (
    PassageHydrationRepository,
)
from infrastructure.persistence.qdrant.repositories.dense_strategy import DenseStrategy
from infrastructure.persistence.qdrant.repositories.entity_index_repository import (
    EntityIndexRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.sparse_strategy import SparseStrategy


@dataclass
class Container:
    ingest_book: IngestBook
    remove_book: RemoveBook
    search_acervo: SearchAcervo
    parse_document: ParseDocument
    discover_books: DiscoverBooks
    enrich: Enrich
    consolidate: Consolidate
    source: GutendexSource
    log_unanswered: LogUnanswered


def build(progress: ProgressReporter | None = None) -> Container:
    """`progress` reaches the use cases that loop over something worth
    watching: ingestion, enrichment, consolidation. The rest ignore it."""
    s = settings()
    progress = progress or NullProgress()

    source = GutendexSource()
    parser = GutenbergParser()
    embedding_model = BgeM3(progress=progress)

    fragments = FragmentRepository()
    books = BookRepository()
    assertions = AssertionRepository()
    notes = NoteRepository()

    resolve_entity = ResolveEntity(embedding_model, EntityIndexRepository())
    extraction_tier, extraction_label = s.model_tier.get(
        "local:gliner_glirel", s.default_tier)
    extract_entities = ExtractEntities(
        nlp=nlp, resolve_entity=resolve_entity, assertions=assertions,
        consolidate=Consolidate(assertions, KnowledgeGraphRepository()),
        gliner_word_limit=s.gliner_word_limit, gliner_threshold=s.gliner_threshold,
        glirel_threshold=s.glirel_threshold, glirel_top_k=s.glirel_top_k,
        tier=extraction_tier, tier_label=extraction_label,
        progress=progress,
    )

    llm_tier, llm_label = model_tier()
    enrich = Enrich(
        completion_model=get_completion_model(), resolve_entity=resolve_entity,
        assertions=assertions, consolidate=Consolidate(assertions, KnowledgeGraphRepository()),
        provider=s.llm_provider, model=s.llm_model, tier=llm_tier, tier_label=llm_label,
        token_budget=s.extraction_batch,
        progress=progress,
    )

    ingest_book = IngestBook(
        fetch_book=FetchBook(source=source, parser=parser, progress=progress),
        chunk_book=ChunkBook(ChunkingPolicy(
            target=s.fragment_target, ceiling=s.fragment_ceiling, minimum=s.fragment_minimum)),
        books=books, structure_writer=books, fragments=fragments,
        store_vectors=StoreVectors(
            FragmentVectorRepository(progress=progress), embedding_model,
            SliceWindows(WindowPolicy(
                target=s.window_target, overlap_sentences=s.window_overlap_sentences)),
            progress=progress),
        store_graph=StoreGraph(StructureGraphRepository(progress=progress)),
        extract_entities=extract_entities,
        state=IngestionStateRepository(), min_coverage=s.min_coverage,
        progress=progress,
    )

    remove_book = RemoveBook(
        graph=StructureGraphRepository(), vectors=FragmentVectorRepository(),
        fragments=fragments, books=books,
    )

    search_acervo = SearchAcervo(
        strategies=[DenseStrategy(), SparseStrategy(), GraphStrategy(embedding_model)],
        prepare_query=PrepareQuery(embedding_model),
        hydrator=PassageHydrationRepository(),
        neighborhood=Neighborhood(fragments, notes),
        weights=s.weights, rrf_k=s.rrf_k, strategy_limit=s.strategy_limit,
        strategy_timeout=s.strategy_timeout, default_top=s.default_top,
    )

    return Container(
        ingest_book=ingest_book,
        remove_book=remove_book,
        search_acervo=search_acervo,
        parse_document=ParseDocument(source=source, parser=parser),
        discover_books=DiscoverBooks(source=source),
        enrich=enrich,
        # The only Consolidate with a reporter: the two above run nested
        # inside a stage owned by ExtractEntities'/Enrich's caller.
        consolidate=Consolidate(assertions, KnowledgeGraphRepository(), progress=progress),
        source=source,
        log_unanswered=LogUnanswered(FileUnansweredLog()),
    )
