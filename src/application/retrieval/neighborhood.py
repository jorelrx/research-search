"""Use case: context expansion — neighbours by global_order and cited notes.

Rerank is out of this sub-project's scope, so "top" here is straight
post-RRF-fusion, not post-rerank. Sidenotes already arrive inline in
`Fragment.marks` — they need no extra query. The parent division's title is
already in `Fragment.breadcrumb` — same.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.documents.ports import FragmentReader, NoteReader
from domain.retrieval.passage import Passage

_RADIUS = 1


@dataclass
class Neighborhood:
    fragments: FragmentReader
    notes: NoteReader

    def expand(self, passages: list[Passage]) -> None:
        """Fills `passage.neighbours`/`passage.notes` in place, only for the top-3."""
        for passage in passages[:3]:
            fragment = passage.fragment
            neighbours = self.fragments.neighbours(
                fragment.book_id, fragment.global_order, _RADIUS)
            passage.neighbours = [n for n in neighbours if n.path != fragment.path]

            note_ids = [m["value"] for m in fragment.marks if m.get("type") == "note"]
            if not note_ids:
                continue
            book_notes = {n.id: n for n in self.notes.get_many(fragment.book_id)}
            passage.notes = [
                {"label": book_notes[note_id].label, "text": book_notes[note_id].text}
                for note_id in note_ids if note_id in book_notes
            ]
