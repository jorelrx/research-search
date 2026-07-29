"""Fragment[] → BGE-M3 → Qdrant 'fragments' collection."""
from __future__ import annotations

from application.chunking.slice_windows import SliceWindows
from application.vector_store.store_vectors import StoreVectors
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.fragment import Fragment
from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import BgeM3
from infrastructure.persistence.qdrant.repositories.fragment_vector_repository import FragmentVectorRepository

LOTE = 32


def _slicer() -> SliceWindows:
    s = settings()
    return SliceWindows(WindowPolicy(
        target=s.window_target,
        overlap_sentences=s.window_overlap_sentences,
    ))


def gravar(fragmentos: list[Fragment]) -> int:
    """Encode the windows of indexable fragments and store vectors.

    A fragment becomes N points, one per window, all with the PARENT fragment's
    key in the payload — search retrieves windows but returns fragments, and
    nothing in `search/` after fusion needs to know that windows exist.

    Deletes the book's points before inserting. The relationship is 1:N and N can
    drop between ingestions (the parameter changed, or the text was reparsed).
    Without cleanup, high-index points would survive as orphans: vectors of text
    that no longer exists, still competing in the ranking.
    """
    # Initialize vector store
    vector_writer = FragmentVectorRepository()
    embedding_model = BgeM3()
    store_vectors = StoreVectors(vector_writer, embedding_model, _slicer())

    return store_vectors(fragmentos)


def remover(livro_id: int) -> None:
    """Delete all vectors for a book."""
    vector_writer = FragmentVectorRepository()
    vector_writer.delete_for_book(livro_id)
