"""The only place that instantiates concrete adapters and reads settings."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from application.annotation.annotate_book import AnnotateBook
from application.annotation.resolve_concepts import ResolveConcepts
from application.annotation.search_concepts import SearchConcepts
from application.relations.relate_book import RelateBook
from application.chunking.chunk_book import ChunkBook
from application.chunking.slice_windows import SliceWindows
from application.documents.discover_books import DiscoverBooks
from application.evaluation.generate_gold import GenerateGrowthGold
from application.documents.fetch_book import FetchBook
from application.ingestion.ingest_book import IngestBook
from application.ingestion.remove_book import RemoveBook
from application.parsing.parse_document import ParseDocument
from application.growth.analyse_gaps import AnalyseGaps
from application.growth.check_gap import CheckGap
from application.growth.choose_book import ChooseBook
from application.growth.close_and_propose import CloseAndPropose
from application.growth.concept_route import ConceptRoute
from application.growth.diagnose_gaps import DiagnoseGaps
from application.growth.diary import GrowthDiary
from application.growth.followup import GrowthFollowup
from application.growth.group_gaps import GroupGaps
from application.growth.grow_books import GrowBooks
from application.growth.import_backlog import ImportBacklog
from application.growth.inherit_books import InheritBooks
from application.growth.sync_claim_vectors import SyncClaimVectors
from application.growth.invent_questions import InventQuestions
from application.growth.judge_sample import JudgeSample
from application.growth.launch_ingest import LaunchIngest
from application.growth.propose import ProposeImprovements
from application.growth.record_search import RecordSearch
from application.growth.request_book import RequestBook
from application.growth.run_cycle import RunGrowthCycle
from application.growth.runs import GrowthRuns
from application.growth.search_and_judge import SearchAndJudge
from application.growth.tune_gaps import TuneGaps
from application.growth.tune_measure import TuneMeasure
from application.growth.tune_search import TuneSearch, TuneSearchJob
from application.retrieval.log_unanswered import LogUnanswered
from infrastructure.growth.improvement_files import ImprovementFiles
from infrastructure.growth.llm_improvement_writer import LLMImprovementWriter
from infrastructure.growth.llm_librarian import LLMLibrarian
from infrastructure.growth.llm_question_inventor import LLMQuestionInventor
from infrastructure.persistence.postgres.repositories.citation_repository import (
    CitationRepository,
)
from infrastructure.persistence.postgres.repositories.gap_analysis_repository import (
    GapAnalysisRepository,
)
from infrastructure.persistence.postgres.repositories.gap_repository import GapRepository
from infrastructure.persistence.postgres.repositories.growth_book_repository import (
    GrowthBookRepository,
)
from infrastructure.persistence.postgres.repositories.growth_event_repository import (
    GrowthEventRepository,
)
from infrastructure.persistence.postgres.repositories.growth_ledger_repository import (
    GrowthLedgerRepository,
)
from infrastructure.persistence.postgres.repositories.growth_settings_repository import (
    GrowthSettingsRepository,
)
from infrastructure.persistence.postgres.repositories.improvement_repository import (
    ImprovementRepository,
)
from infrastructure.persistence.postgres.repositories.inherit_source import (
    PostgresInheritSource,
)
from infrastructure.persistence.postgres.repositories.job_repository import JobRepository
from infrastructure.persistence.postgres.repositories.search_log_repository import (
    SearchLogRepository,
)
from infrastructure.persistence.postgres.repositories.search_config_repository import (
    SearchConfigRepository,
)
from infrastructure.config.search_params import env_search_params, replay_defaults
from application.thoughts.link_echoes import LinkEchoes
from application.thoughts.project_mind import ProjectMind
from application.retrieval.active_config import ActiveSearchConfig
from application.retrieval.neighborhood import Neighborhood
from application.retrieval.prepare_query import PrepareQuery
from application.retrieval.search_acervo import SearchAcervo
from application.vector_store.reindex_book import ReindexBook
from application.vector_store.store_book_vector import StoreBookVector
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.chunking_policy import ChunkingPolicy, WindowPolicy
from domain.embeddings.ports import EmbeddingModel
from domain.growth.settings import GrowthSettings
from domain.ingestion.ingestion_stage import COMPLETED, OK
from domain.retrieval.strategy import RetrievalStrategy
from shared.contracts.progress import NullProgress, ProgressReporter
from infrastructure.config.settings import settings
from infrastructure.evaluation.gold_files import GoldFiles
from infrastructure.persistence.postgres.repositories.gold_corpus import PostgresGoldCorpus
from infrastructure.annotation.llm_annotator import PROMPT_VERSION, LLMAnnotator
from infrastructure.annotation.llm_concept_judge import LLMConceptJudge
from infrastructure.relations.llm_relation_judge import LLMRelationJudge
from infrastructure.persistence.postgres.repositories.relation_repository import (
    RelationRepository,
)
from infrastructure.persistence.postgres.repositories.claim_source import PostgresClaimSource
from infrastructure.persistence.postgres.repositories.concept_reader import ConceptReader
from infrastructure.persistence.qdrant.repositories.claim_vector_repository import (
    ClaimVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.concept_vector_repository import (
    ConceptVectorRepository,
)
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.embeddings.bge_reranker import BgeReranker
from infrastructure.growth.llm_relevance_judge import LLMRelevanceJudge
from infrastructure.gutendex.client import GutendexSource
from infrastructure.llm.factory import chat_model
from infrastructure.logging.unanswered_log import FileUnansweredLog
from infrastructure.parsing.gutenberg_parser import GutenbergParser
from infrastructure.persistence.postgres.repositories.annotation_repository import (
    AnnotationRepository,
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
from infrastructure.persistence.postgres.repositories.vocabulary_repository import (
    VocabularyRepository,
)
from infrastructure.persistence.postgres.unit_of_work import PostgresUnitOfWork
from infrastructure.persistence.neo4j.repositories.graph_repository import (
    GraphRepository,
)
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.echo_source import QdrantEchoSource
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)
from presentation.strategies import (
    build_mind_strategies, build_strategies, parse_strategy_names,
)


class QuestionEncoder:
    """Implements domain.growth.ports.QuestionEncoder over the shared embedder."""

    def __init__(self, embedding_model: EmbeddingModel) -> None:
        self._model = embedding_model

    def dense(self, text: str) -> list[float]:
        return self._model.encode_query(text)[0]


class FragmentText:
    """Implements domain.growth.ports.PassageReader: the text the judge reads."""

    def __init__(self, fragments: FragmentRepository) -> None:
        self._fragments = fragments

    def text_of(self, book_id: int, path: str) -> str | None:
        fragment = self._fragments.one(book_id, path)
        return fragment.text if fragment is not None else None


class GutendexFinder:
    """Implements domain.growth.ports.BookFinder: the rows a Gutendex search returns."""

    def __init__(self, discover: DiscoverBooks) -> None:
        self._discover = discover

    def find(self, term: str) -> list[dict]:
        return self._discover(term)["results"]


def read_backlog() -> tuple[list[str], list[str]]:
    """The old unanswered questions and bad-answer reports, as lines; a file
    that does not exist is an empty backlog."""
    s = settings()

    def lines(path) -> list[str]:
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    return lines(s.gaps_file), lines(s.data_dir / "respostas_ruins.jsonl")


@dataclass
class Container:
    ingest_book: IngestBook
    remove_book: RemoveBook
    search_acervo: SearchAcervo
    parse_document: ParseDocument
    discover_books: DiscoverBooks
    source: GutendexSource
    log_unanswered: LogUnanswered
    reindex_book: ReindexBook
    store_book_vector: StoreBookVector
    book_vectors: BookVectorRepository
    embedding_model: EmbeddingModel
    book_ids: Callable[[], list[int]]
    # Two linkers over the same adapters: one opens its own three stages (the
    # `link` job), the other runs inside a stage its caller opened (stage 6 of
    # the ingest, and the rebuild loop).
    link_echoes: LinkEchoes
    link_echoes_inline: LinkEchoes
    echo_reader: GraphRepository
    # The same repository as a writer: the rebuild wipes the version with it.
    graph: GraphRepository
    # Same split as the linkers: the `annotate` job opens its own stage, stage 7
    # of the ingest and the backfill loop run inside one their caller opened.
    annotate_book: AnnotateBook
    annotate_book_inline: AnnotateBook
    annotations: AnnotationRepository
    # Fase 3: merges concepts across books (vector score, LLM for the doubts).
    resolve_concepts: ResolveConcepts
    # Fase 3: relations between claims of echoing books of different authors.
    # Same split as the annotators: the `relate` job opens its own stage, the
    # backfill loop runs inside one its handler opened.
    relate_book: RelateBook
    relate_book_inline: RelateBook
    relations: RelationRepository
    # Concepts, claims, authors and relations from Postgres into the graph:
    # the `project_mind` job, and stage 2 of the graph rebuild.
    project_mind: ProjectMind
    project_mind_inline: ProjectMind
    # Read-only, Postgres only: `/concepts/*` never touches Neo4j or a model.
    concepts: ConceptReader
    # `/concepts/search`: label, alias and label vectors. Encodes the query
    # with the embedding model; never Neo4j, never a generative model.
    search_concepts: SearchConcepts
    # Growth loop: every search is logged; clients attach feedback to it.
    search_log: SearchLogRepository
    record_search: RecordSearch
    # The daily cycle (import backlog, judge a sample, group gaps), its
    # settings row and the gaps it writes.
    growth_settings: GrowthSettingsRepository
    gaps: GapRepository
    run_growth_cycle: RunGrowthCycle
    # Fase 2: the books the growth brought in (the `growth_mind` job walks
    # their mind), the followup of a growth ingest, and the one book chooser
    # the cycle and the followups share.
    growth_books: GrowthBookRepository
    growth_followup: GrowthFollowup
    request_book: RequestBook
    choose_book: ChooseBook
    # Fase 3: the versioned search configurations and the cached reader the
    # search resolves; `invalidate()` it after activating a version.
    search_configs: SearchConfigRepository
    active_search_config: ActiveSearchConfig
    # The manual `tune_search` job (`POST /search/config/tune`): the cycle's
    # tune with a budget of its own.
    tune_search_job: TuneSearchJob
    # Fase 4: the diary every cycle stage, followup, launch and mind run
    # writes; the improvement proposals stage 7 writes and drafts, and the
    # use case that writes them (and stores a person's verdict).
    growth_diary: GrowthDiary
    growth_runs: GrowthRuns
    improvements: ImprovementRepository
    propose_improvements: ProposeImprovements
    # Another version's database, read only (`POST /admin/inherit` asks it
    # before queueing), and the `inherit_books` job that reads its books.
    inherit_source: PostgresInheritSource
    inherit_books: InheritBooks
    # The two paths through the mind (spec 6.3, B1 and B2). Out of
    # `KNOWN_STRATEGIES`: no search configuration names them yet. The claim
    # index they read and the sync that keeps it in step with `claim`.
    concept_strategy: RetrievalStrategy
    claim_strategy: RetrievalStrategy
    claim_vectors: ClaimVectorRepository
    sync_claim_vectors: SyncClaimVectors
    # The daily `gap_analysis` job (spec 6.4) and the rows it writes; the
    # handler builds its judge (`judge_factory`) and its budget (on
    # `growth_ledger`, keyed by the job id) from the settings read then.
    analyse_gaps: AnalyseGaps
    gap_analyses: GapAnalysisRepository
    judge_factory: Callable[[GrowthSettings], LLMRelevanceJudge]
    growth_ledger: GrowthLedgerRepository
    # The one cross-encoder of the process, loaded on first use and kept:
    # `/search?rerank=true` and the analysis' rerank paths share it.
    reranker: Callable[[], BgeReranker]


def build(progress: ProgressReporter | None = None,
          rerank: bool = False) -> Container:
    """`progress` reaches the use cases that loop over something worth
    watching: ingestion. The rest ignore it.

    `rerank` loads a second model, so it stays opt-in."""
    s = settings()
    progress = progress or NullProgress()

    source = GutendexSource()
    parser = GutenbergParser()
    embedding_model = BgeM3(progress=progress)

    fragments = FragmentRepository()
    books = BookRepository()
    notes = NoteRepository()

    # One repository instance, used as writer and as inventory: the same
    # object satisfies VectorWriter and VectorInventory.
    vectors = FragmentVectorRepository(progress=progress)
    state = IngestionStateRepository()

    book_vectors = BookVectorRepository()
    store_book_vector = StoreBookVector(
        metadata=books, vectors=book_vectors, embedding_model=embedding_model)

    # Derived store: one graph per acervo version, like the Qdrant collections.
    graph = GraphRepository()

    def linker(own_stages: bool) -> LinkEchoes:
        return LinkEchoes(
            fragments=fragments, books=books,
            source=QdrantEchoSource(progress=progress), graph=graph,
            k=s.echo_k, min_score=s.echo_min_score, min_words=s.echo_min_words,
            progress=progress, own_stages=own_stages)

    link_echoes = linker(own_stages=True)
    link_echoes_inline = linker(own_stages=False)

    # The chat model is resolved on the first annotation: a bad provider
    # setting must not stop the API (search never needs a model).
    annotations = AnnotationRepository()
    annotator = LLMAnnotator(factory=chat_model, provider=s.llm_provider,
                             model=s.llm_resolved_model)

    def annotator_use_case(own_stages: bool) -> AnnotateBook:
        return AnnotateBook(
            fragments=fragments, annotator=annotator, store=annotations,
            min_words=s.annotate_min_words, batch_words=s.annotate_batch_words,
            batch_max=s.annotate_batch_max, progress=progress,
            own_stages=own_stages)

    annotate_book = annotator_use_case(own_stages=True)
    resolve_concepts = ResolveConcepts(
        store=annotations, neighbours=ConceptVectorRepository(embedding_model),
        judge=LLMConceptJudge(factory=chat_model, provider=s.llm_provider,
                              model=s.llm_resolved_model),
        k=s.concept_neighbours_k, judge_min=s.concept_judge_min,
        merge_score=s.concept_merge_score, progress=progress)
    annotate_book_inline = annotator_use_case(own_stages=False)
    concept_reader = ConceptReader()

    relations = RelationRepository()
    relation_judge = LLMRelationJudge(factory=chat_model, provider=s.llm_provider,
                                      model=s.llm_resolved_model)

    def relater(own_stages: bool) -> RelateBook:
        return RelateBook(
            echoes=graph, store=relations, judge=relation_judge,
            min_echo=s.relate_min_echo, batch_max=s.relate_batch_max,
            batch_words=s.relate_batch_words, progress=progress,
            own_stages=own_stages)

    relate_book = relater(own_stages=True)
    relate_book_inline = relater(own_stages=False)
    project_mind = ProjectMind(source=relations, writer=graph, progress=progress)
    project_mind_inline = ProjectMind(source=relations, writer=graph,
                                      progress=progress, own_stages=False)

    remove_book = RemoveBook(
        vectors=FragmentVectorRepository(), fragments=fragments, books=books,
        book_vectors=book_vectors, graph=graph,
    )

    vocabulary = VocabularyRepository()
    try:
        editorial_roles = vocabulary.editorial_roles()
        fts_configs = vocabulary.fts_configs()
    except Exception as error:
        raise RuntimeError(
            "acervo-api cannot start: failed to read controlled vocabulary "
            "from Postgres (editorial roles / FTS configs). Postgres may be "
            "down or not yet on schema 5.0 — check `acervo infra status` "
            f"and, if needed, `acervo infra reset`. Original error: {error}"
        ) from error
    chunking_policy = ChunkingPolicy(
        target=s.fragment_target, ceiling=s.fragment_ceiling, minimum=s.fragment_minimum,
        editorial_roles=editorial_roles,
        fts_configs=fts_configs)

    # Stateless (each call opens its own connection). Built before the ingest:
    # completing a book writes its mind row (`book_mind`) through it.
    growth_books = GrowthBookRepository(min_words=s.annotate_min_words,
                                        prompt_version=PROMPT_VERSION)
    ingest_book = IngestBook(
        fetch_book=FetchBook(source=source, parser=parser, progress=progress),
        chunk_book=ChunkBook(chunking_policy),
        books=books, structure_writer=books, fragments=fragments,
        store_vectors=StoreVectors(
            vectors, embedding_model,
            SliceWindows(WindowPolicy(
                target=s.window_target, overlap_sentences=s.window_overlap_sentences)),
            progress=progress, inventory=vectors, model_version=s.embedding_model),
        store_book_vector=store_book_vector,
        state=state, state_reader=state,
        chunker_version=s.chunker_version, model_version=s.embedding_model,
        min_coverage=s.min_coverage, notes=notes, progress=progress,
        unit_of_work=PostgresUnitOfWork(),
        link_echoes=link_echoes_inline,
        annotate_book=annotate_book_inline if s.annotate_on_ingest else None,
        on_completed=growth_books.mind_ingested,
    )

    # A rebuild reads the text Postgres already holds and distrusts what
    # Qdrant holds, so it gets its own StoreVectors without an inventory:
    # with one, it would reuse exactly the windows it is meant to replace.
    reindex_book = ReindexBook(
        fragments=fragments,
        store_vectors=StoreVectors(
            vectors, embedding_model,
            SliceWindows(WindowPolicy(
                target=s.window_target, overlap_sentences=s.window_overlap_sentences)),
            progress=progress, model_version=s.embedding_model),
        store_book_vector=store_book_vector,
        progress=progress,
    )

    # The search reads the active `search_config` (cached, 30 s TTL; falls
    # back to the settings when the table is missing). The adapters are built
    # without their own sparse floor: the active config's is applied by
    # `SearchAcervo`. One factory for every site that builds them.
    def strategy_factory(names) -> list:
        return build_strategies(list(names), sparse_floor=0.0)

    search_configs = SearchConfigRepository()
    active_search_config = ActiveSearchConfig(search_configs, env_search_params(s))
    search_acervo = SearchAcervo(
        strategies=strategy_factory(parse_strategy_names(s.strategies)),
        prepare_query=PrepareQuery(embedding_model),
        hydrator=PassageHydrationRepository(),
        neighborhood=Neighborhood(fragments, notes),
        weights=s.weights, rrf_k=s.rrf_k, strategy_limit=s.strategy_limit,
        strategy_timeout=s.strategy_timeout, default_top=s.default_top,
        reranker=BgeReranker(progress=progress) if rerank else None,
        rerank_candidates=s.rerank_candidates,
        rerank_min_top_score=s.rerank_min_top_score,
        config=active_search_config, strategy_factory=strategy_factory,
    )

    search_log = SearchLogRepository()
    record_search = RecordSearch(search_log)
    growth_settings = GrowthSettingsRepository()
    gaps = GapRepository()

    def role_chat(provider: str, model: str) -> Callable:
        """A role's chat model; empty provider/model inherit
        RESEARCH_LLM_PROVIDER/RESEARCH_LLM_MODEL. Resolved on the role's first
        call, so a bad provider fails the job, never the startup."""
        return lambda: chat_model(provider=provider or None, model=model or None)

    def judge_factory(gs: GrowthSettings) -> LLMRelevanceJudge:
        """Built per cycle (and per followup) from the settings read then."""
        return LLMRelevanceJudge(
            factory=role_chat(gs.judge_provider, gs.judge_model),
            provider=gs.judge_provider or s.llm_provider, model=gs.judge_model)

    def librarian_factory(gs: GrowthSettings) -> LLMLibrarian:
        return LLMLibrarian(
            factory=role_chat(gs.librarian_provider, gs.librarian_model),
            provider=gs.librarian_provider or s.llm_provider, model=gs.librarian_model)

    def inventor_factory(gs: GrowthSettings) -> LLMQuestionInventor:
        return LLMQuestionInventor(
            factory=role_chat(gs.inventor_provider, gs.inventor_model),
            provider=gs.inventor_provider or s.llm_provider, model=gs.inventor_model)

    def writer_factory(gs: GrowthSettings) -> LLMImprovementWriter:
        """Stage 7's writer (prompt p1), built per cycle like the judge."""
        return LLMImprovementWriter(
            factory=role_chat(gs.writer_provider, gs.writer_model),
            provider=gs.writer_provider or s.llm_provider, model=gs.writer_model)

    def catalogue() -> list[str]:
        """One line per book, what the inventor reads to guess what is missing."""
        return [f"{m.title} — {'; '.join(m.authors)} — {'; '.join(m.subjects[:5])}"
                for i in books.all_ids() if (m := books.metadata_for(i))]

    judge_sample = JudgeSample(log=search_log, passages=FragmentText(fragments))
    group_gaps = GroupGaps(log=search_log, gaps=gaps,
                           encoder=QuestionEncoder(embedding_model))
    discover_books = DiscoverBooks(source=source)
    # Stateless (each call opens its own connection): the same table the
    # lifespan's `app.state.jobs` writes.
    jobs = JobRepository()
    ledger = GrowthLedgerRepository()
    choose_book = ChooseBook(finder=GutendexFinder(discover_books), ingested=books.all_ids,
                             books=growth_books)
    def already_ingested(book_id: int) -> bool:
        """Read at launch: is the book's ingestion `completed` now?"""
        current = state.state_of(book_id)
        return current is not None and current.stage == COMPLETED and current.status == OK

    # The diary never fails its caller: a store outage is a warning in the log.
    growth_events = GrowthEventRepository()
    growth_diary = GrowthDiary(growth_events)
    growth_runs = GrowthRuns(jobs, growth_events, ledger, growth_books)
    launch = LaunchIngest(jobs=jobs, books=growth_books, ingested=already_ingested,
                          diary=growth_diary)
    # The rerun of a gap's questions is recorded (`origin = rerun`) by
    # `record_search`; `search_acervo` itself never writes.
    check_gap = CheckGap(gaps=gaps, books=growth_books, search=search_acervo,
                         record=record_search, log=search_log, judge_sample=judge_sample)

    search_concepts = SearchConcepts(
        lexicon=concept_reader, vectors=ConceptVectorRepository(embedding_model),
        embedder=embedding_model, min_score=s.concept_search_min_score,
        vector_limit=s.concept_search_vector_limit)
    claim_vectors = ClaimVectorRepository()
    concept_strategy, claim_strategy = build_mind_strategies(
        embedding_model, concept_reader=concept_reader,
        search_concepts=search_concepts, claim_index=claim_vectors)
    # Runs inside a stage its job opens; reports only its count.
    sync_claim_vectors = SyncClaimVectors(
        claims=PostgresClaimSource(), index=claim_vectors, embedder=embedding_model,
        progress=progress)
    # The tune captures every strategy once, without a sparse floor of its
    # own (each configuration's is applied on replay), with the same factory
    # the search uses.
    gold_files = GoldFiles(s.hand_gold_dir, s.growth_gold_dir)
    tune_measure = TuneMeasure(
        gold=gold_files, book_ids=books.completed_ids,
        gaps=gaps, log=search_log, strategy_factory=strategy_factory,
        prepare_query=PrepareQuery(embedding_model), hydrator=PassageHydrationRepository(),
        defaults=replay_defaults(s))
    search_and_judge = SearchAndJudge(search_acervo, record_search, search_log, judge_sample)
    tune_search = TuneSearch(
        tune_measure, search_configs, active_search_config, search_and_judge, gaps)
    # The `resolve_concepts` it may queue spends LLM outside the cycle budget,
    # like `growth_mind` (Q13).
    concept_route = ConceptRoute(find_concepts=search_concepts,
                                 positions=concept_reader.positions, gaps=gaps, jobs=jobs)
    # Stage 7: the rows are the record; the markdown mirror (one file per
    # row, the acervo version in its name) is a reading copy.
    improvements = ImprovementRepository()
    propose_improvements = ProposeImprovements(
        gaps, growth_books, improvements,
        ImprovementFiles(s.growth_improvements_dir, s.acervo_version))

    run_growth_cycle = RunGrowthCycle(
        import_backlog=ImportBacklog(search=search_acervo, record=record_search,
                                     log=search_log),
        judge_sample=judge_sample,
        group_gaps=group_gaps,
        settings=growth_settings, judge_factory=judge_factory,
        read_backlog=read_backlog,
        # Aware: `search_log.ts` is TIMESTAMPTZ, and a naive local time would
        # be read in the session's time zone.
        now=lambda: datetime.now().astimezone(),
        # The plain search: a diagnosis is a probe, never a `search_log` row (R4).
        diagnose_gaps=DiagnoseGaps(gaps=gaps, search=search_acervo,
                                   book_ids=books.completed_ids),
        grow_books=GrowBooks(
            gaps=gaps, books=growth_books, choose_book=choose_book, launch=launch,
            check_gap=check_gap, citations=CitationRepository(),
            invent=InventQuestions(search=search_acervo, record=record_search,
                                   log=search_log, judge_sample=judge_sample,
                                   group_gaps=group_gaps, catalogue=catalogue),
            ledger=ledger, today=date.today),
        ledger=ledger, librarian_factory=librarian_factory,
        inventor_factory=inventor_factory, jobs=jobs,
        tune_gaps=TuneGaps(gaps=gaps, tune=tune_search, concept_route=concept_route,
                           check_gap=check_gap, active=active_search_config),
        close_and_propose=CloseAndPropose(gaps, check_gap, propose_improvements,
                                          active_search_config),
        writer_factory=writer_factory, diary=growth_diary,
        progress=progress)

    generate_growth_gold = GenerateGrowthGold(
        corpus=PostgresGoldCorpus(), fragments=fragments.for_book,
        metadata=lambda i: ((m.title, (m.languages or ["en"])[0])
                            if (m := books.metadata_for(i)) else None),
        files=gold_files)

    growth_followup = GrowthFollowup(
        jobs=jobs, books=growth_books, gaps=gaps, check_gap=check_gap,
        choose_book=choose_book, launch=launch, settings=growth_settings, ledger=ledger,
        judge_factory=judge_factory, librarian_factory=librarian_factory,
        today=date.today, generate_gold=generate_growth_gold, progress=progress)

    request_book = RequestBook(search=search_acervo, record=record_search, gaps=gaps,
                               encoder=QuestionEncoder(embedding_model))

    # The process' one cross-encoder (`Container.reranker`): the search's own
    # when it was built with one, else loaded once, on first use.
    reranker_lock = threading.Lock()
    loaded_reranker: list = [search_acervo.reranker] if search_acervo.reranker else []

    def lazy_reranker() -> BgeReranker:
        with reranker_lock:
            if not loaded_reranker:
                loaded_reranker.append(BgeReranker(progress=progress))
            return loaded_reranker[0]

    gap_analyses = GapAnalysisRepository()
    analyse_gaps = AnalyseGaps(
        gaps=gaps, books=growth_books, store=gap_analyses, log=search_log,
        judge_search=search_and_judge,
        base_strategies=lambda: strategy_factory(("dense", "lexical", "sparse")),
        mind_strategies=lambda: [concept_strategy, claim_strategy],
        prepare_query=PrepareQuery(embedding_model), hydrator=PassageHydrationRepository(),
        defaults=replay_defaults(s), active=active_search_config, reranker=lazy_reranker,
        sync_claims=sync_claim_vectors, diary=growth_diary,
        now=lambda: datetime.now().astimezone(), progress=progress)

    inherit_source = PostgresInheritSource()
    inherit_books = InheritBooks(inherit_source, jobs, growth_books, state.completed_ids,
                                 s.acervo_version, progress=progress)

    return Container(
        ingest_book=ingest_book,
        remove_book=remove_book,
        search_acervo=search_acervo,
        parse_document=ParseDocument(source=source, parser=parser),
        discover_books=discover_books,
        source=source,
        log_unanswered=LogUnanswered(FileUnansweredLog()),
        reindex_book=reindex_book,
        store_book_vector=store_book_vector,
        book_vectors=book_vectors,
        embedding_model=embedding_model,
        book_ids=books.all_ids,
        link_echoes=link_echoes,
        link_echoes_inline=link_echoes_inline,
        echo_reader=graph,
        graph=graph,
        annotate_book=annotate_book,
        annotate_book_inline=annotate_book_inline,
        annotations=annotations,
        resolve_concepts=resolve_concepts,
        relate_book=relate_book,
        relate_book_inline=relate_book_inline,
        relations=relations,
        project_mind=project_mind,
        project_mind_inline=project_mind_inline,
        concepts=concept_reader,
        search_concepts=search_concepts,
        search_log=search_log,
        record_search=record_search,
        growth_settings=growth_settings,
        gaps=gaps,
        run_growth_cycle=run_growth_cycle,
        growth_books=growth_books,
        growth_followup=growth_followup,
        request_book=request_book,
        choose_book=choose_book,
        search_configs=search_configs,
        active_search_config=active_search_config,
        tune_search_job=TuneSearchJob(tune_search, growth_settings, ledger, judge_factory),
        growth_diary=growth_diary,
        growth_runs=growth_runs,
        improvements=improvements,
        propose_improvements=propose_improvements,
        inherit_source=inherit_source,
        inherit_books=inherit_books,
        concept_strategy=concept_strategy,
        claim_strategy=claim_strategy,
        claim_vectors=claim_vectors,
        sync_claim_vectors=sync_claim_vectors,
        analyse_gaps=analyse_gaps,
        gap_analyses=gap_analyses,
        judge_factory=judge_factory,
        growth_ledger=ledger,
        reranker=lazy_reranker,
    )
