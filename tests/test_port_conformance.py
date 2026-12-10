"""A Protocol nobody checks is a comment.

`domain/vector_store/ports.py` declared `upsert_points(collection, points)`
and `delete_for_book(collection, book_id)` while the only adapter had
`upsert_fragments(fragments)` and `delete_for_book(book_id)`. Both files were
edited over months, neither ever failed a test. This is that test.

Parameter names are compared, not annotations: `from __future__ import
annotations` turns every annotation into a string, and comparing strings would
flag cosmetic differences as drift.
"""
from __future__ import annotations

import inspect

import pytest

from domain.documents.ports import (
    BookMetadataReader,
    BookWriter,
    FragmentReader,
    FragmentWriter,
    IngestionStateReader,
    IngestionStateWriter,
    NoteReader,
)
from domain.annotation.ports import ConceptLexicon, ConceptVectorIndex
from domain.evaluation.ports import GoldCorpus
from domain.growth.ports import (
    GrowthEventStore, ImprovementMirror, ImprovementStore, ImprovementWriter, InheritSource,
)
from infrastructure.growth.improvement_files import ImprovementFiles
from infrastructure.growth.llm_improvement_writer import LLMImprovementWriter
from domain.jobs.ports import JobStore
from domain.retrieval.ports import SearchConfigStore
from domain.vector_store.ports import BookVectorWriter, VectorInventory, VectorWriter
from infrastructure.persistence.postgres.repositories.book_repository import (
    BookRepository,
)
from infrastructure.persistence.postgres.repositories.fragment_repository import (
    FragmentRepository,
)
from infrastructure.persistence.postgres.repositories.gold_corpus import (
    PostgresGoldCorpus,
)
from infrastructure.persistence.postgres.repositories.ingestion_repository import (
    IngestionStateRepository,
)
from infrastructure.persistence.postgres.repositories.growth_event_repository import (
    GrowthEventRepository,
)
from infrastructure.persistence.postgres.repositories.improvement_repository import (
    ImprovementRepository,
)
from infrastructure.persistence.postgres.repositories.inherit_source import (
    PostgresInheritSource,
)
from infrastructure.persistence.postgres.repositories.job_repository import (
    JobRepository,
)
from infrastructure.persistence.postgres.repositories.search_config_repository import (
    SearchConfigRepository,
)
from infrastructure.persistence.postgres.repositories.note_repository import (
    NoteRepository,
)
from infrastructure.persistence.postgres.repositories.concept_reader import ConceptReader
from infrastructure.persistence.qdrant.repositories.concept_vector_repository import (
    ConceptVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.book_vector_repository import (
    BookVectorRepository,
)
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import (
    FragmentVectorRepository,
)

PAIRS = [
    (VectorWriter, FragmentVectorRepository),
    (VectorInventory, FragmentVectorRepository),
    (IngestionStateReader, IngestionStateRepository),
    (IngestionStateWriter, IngestionStateRepository),
    (BookWriter, BookRepository),
    (FragmentWriter, FragmentRepository),
    (FragmentReader, FragmentRepository),
    (NoteReader, NoteRepository),
    (BookVectorWriter, BookVectorRepository),
    (JobStore, JobRepository),
    (BookMetadataReader, BookRepository),
    (ConceptLexicon, ConceptReader),
    (ConceptVectorIndex, ConceptVectorRepository),
    (GoldCorpus, PostgresGoldCorpus),
    (SearchConfigStore, SearchConfigRepository),
    (GrowthEventStore, GrowthEventRepository),
    (ImprovementStore, ImprovementRepository),
    (ImprovementWriter, LLMImprovementWriter),
    (ImprovementMirror, ImprovementFiles),
    (InheritSource, PostgresInheritSource),
]


def _declared_methods(protocol) -> list[str]:
    return sorted(name for name in vars(protocol)
                  if not name.startswith("_") and callable(vars(protocol)[name]))


@pytest.mark.parametrize(
    "protocol,adapter", PAIRS,
    ids=[f"{p.__name__}-{a.__name__}" for p, a in PAIRS])
def test_the_adapter_implements_the_port_it_claims(protocol, adapter) -> None:
    for name in _declared_methods(protocol):
        assert hasattr(adapter, name), (
            f"{adapter.__name__} does not implement "
            f"{protocol.__name__}.{name}")
        expected = list(inspect.signature(getattr(protocol, name)).parameters)
        actual = list(inspect.signature(getattr(adapter, name)).parameters)
        assert expected == actual, (
            f"{adapter.__name__}.{name}({', '.join(actual)}) does not match "
            f"{protocol.__name__}.{name}({', '.join(expected)})")
