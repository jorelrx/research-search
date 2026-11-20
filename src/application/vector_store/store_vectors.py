"""Use case: store fragment vectors in Qdrant, encoding only what is missing."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json

from application.chunking.slice_windows import SliceWindows
from domain.chunking.embedding_input import embedding_text
from domain.chunking.fragment import Fragment
from domain.embeddings.ports import EmbeddingModel
from domain.vector_store.ports import VectorInventory, VectorWriter
from shared.contracts.progress import NullProgress, ProgressReporter
from shared.exceptions import ZeroDenseVector

def _reject_zero_vectors(path: str, dense_vectors: list[list[float]]) -> None:
    """Refuse a dense vector of zero norm before anything is written.

    Nothing downstream can tell one apart from a real vector: cosine against
    zeros is a low score, not an error, so the search answers the wrong
    passage with confidence and every count still adds up. The index died that
    way twice — see ZeroDenseVector. Checking here costs one pass over what
    the model just produced, next to nothing beside the forward pass itself.
    """
    for index, vector in enumerate(dense_vectors):
        if not any(vector):
            raise ZeroDenseVector(
                f"{path} window {index}: the embedder returned a dense vector "
                f"of zero norm ({len(vector)} dimensions). Refusing to write "
                "it — stored, it would read as a low score and never as a "
                "fault.")

@dataclass
class StoreVectors:
    vector_writer: VectorWriter
    embedding_model: EmbeddingModel
    slicer: SliceWindows
    # Reports inside the stage its caller opened — never opens one itself.
    progress: ProgressReporter = field(default_factory=NullProgress)
    # Without one, every window is encoded again: the behaviour before this
    # was resumable. `upsert_fragments` no longer wipes the book, so that path
    # wipes explicitly below.
    inventory: VectorInventory | None = None
    model_version: str = ""

    def __call__(self, fragments: list[Fragment], *, force: bool = False) -> int:
        """Encode the windows that are missing and store them.

        Returns the number of points written by *this* call — a fragment whose
        vectors were already there is reported separately, not counted here.
        """
        if not fragments:
            return 0

        indexable = [f for f in fragments if f.indexable]
        if not indexable:
            return 0

        # Every fragment of one call belongs to one book.
        book_id = indexable[0].book_id

        # Slicing is pure text work — no model — so running it for every
        # fragment before deciding what to encode costs almost nothing.
        sliced = [(fragment, self.slicer(fragment.text)) for fragment in indexable]
        wanted = {fragment.path: len(windows)
                  for fragment, windows in sliced if windows}
        fingerprints = {
            fragment.path: self._fingerprint(fragment, windows)
            for fragment, windows in sliced if windows}

        stored = self._reconcile(book_id, wanted, fingerprints, force)

        # Only the encoding loop is measured. `upsert_fragments` below is
        # batched, so the bar sits at 100% during the upload — accepted,
        # encoding dominates the stage.
        self.progress.set_total(len(indexable))
        prepared_fragments = []
        windows_total = 0
        reused = 0

        for fragment, windows in sliced:
            if not windows:
                self.progress.advance()
                continue

            if stored.get(fragment.path) == len(windows):
                reused += 1
                self.progress.detail(
                    f"reusing {fragment.path} · {len(windows)} window(s) "
                    "already in Qdrant")
                self.progress.advance()
                continue

            # Encode windows. Each one is prefixed with the fragment's
            # breadcrumb — after slicing, never before, or only window 0 would
            # carry it and the rest would embed as anonymous prose.
            window_texts = [embedding_text(fragment.breadcrumb, window.text)
                            for window in windows]
            windows_total += len(window_texts)
            self.progress.detail(
                f"encoding {fragment.path} · {len(window_texts)} window(s) · "
                f"{windows_total} encoded so far")
            dense_vectors, sparse_vectors = self.embedding_model.encode_documents(
                window_texts)
            _reject_zero_vectors(fragment.path, dense_vectors)

            prepared_fragments.append({
                "book_id": fragment.book_id,
                "key": fragment.key,
                "path": fragment.path,
                "work_key": fragment.work_key,
                "breadcrumb": fragment.breadcrumb,
                "language": fragment.language,
                "authors": fragment.authors,
                "role": fragment.role,
                "voice": fragment.voice,
                "type": fragment.type,
                "global_order": fragment.global_order,
                "year": fragment.year,
                "windows": window_texts,
                "dense_vectors": dense_vectors,
                "sparse_vectors": sparse_vectors,
                "fingerprint": fingerprints[fragment.path],
            })
            self.progress.advance()

        if reused:
            self.progress.note(
                f"{reused} fragment(s) already vectorised · reused")
        if not prepared_fragments:
            return 0

        # The repository reports its own batches from here on — the bar is at
        # 100% by now, and the upload is not instant.
        self.progress.detail(f"uploading {windows_total} points to Qdrant")
        return self.vector_writer.upsert_fragments(prepared_fragments)

    def _fingerprint(self, fragment: Fragment, windows) -> str:
        """Identity of the actual model inputs and searchable point metadata."""
        identity = {
            "model": self.model_version,
            "windows": [embedding_text(fragment.breadcrumb, w.text) for w in windows],
            "metadata": {name: getattr(fragment, name) for name in (
                "book_id", "path", "work_key", "breadcrumb", "language", "authors",
                "role", "voice", "type", "global_order", "year")},
        }
        encoded = json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _reconcile(self, book_id: int, wanted: dict[str, int],
                   fingerprints: dict[str, str], force: bool) -> dict[str, int]:
        """What is already stored and still valid, after removing what is not.

        Two kinds of point have to go before anything is written: one whose
        fragment no longer exists in this parse, and one whose fragment now
        slices into fewer windows — five windows becoming three would leave
        windows 3 and 4 alive, since no new id overwrites them.
        """
        if self.inventory is None:
            # The upsert stopped wiping the book, so the guarantee that no
            # orphan survives has to be stated here instead.
            self.vector_writer.delete_for_book(book_id)
            return {}

        stored = self.inventory.existing_windows(book_id)
        matching = {} if force else self.inventory.matching_windows(book_id, fingerprints)
        stale = {path: count for path, count in stored.items()
                 if wanted.get(path) != count or matching.get(path) != count}
        if stale:
            self.progress.detail(
                f"dropping {len(stale)} stale fragment(s) from Qdrant")
            self.vector_writer.delete_windows(book_id, stale)
            for path in stale:
                del stored[path]
        return stored
