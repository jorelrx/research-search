"""Use case: BookStructure -> list[Fragment]. Pure logic, no I/O."""
from __future__ import annotations

from dataclasses import dataclass

from domain.chunking.chunking_policy import ChunkingPolicy
from domain.chunking.fragment import Fragment
from domain.chunking.ports import Chunker
from domain.parsing.book_structure import BookStructure, Division
from domain.parsing.paragraph import Paragraph
from shared.utils.text import slug


@dataclass
class ChunkBook:
    policy: ChunkingPolicy

    def __call__(self, structure: BookStructure) -> list[Fragment]:
        """Traverse the tree in reading order and return numbered fragments."""
        work_key = self._work_key_from(structure)
        has_translator = bool(structure.translators)
        authors = [slug(a.name) for a in structure.authors]
        language = (structure.languages or ["en"])[0]
        fts = self._fts_config_from(language)

        fragments: list[Fragment] = []
        global_order = 0

        def descend(division: Division, ancestors: list[str]) -> None:
            nonlocal global_order
            title = division.title or division.label or division.type
            breadcrumb_parts = [structure.title, *ancestors, title]
            breadcrumb = " › ".join(p for p in breadcrumb_parts if p)
            voice = self._voice_from(division.role, has_translator)

            groups = self._merge_short(self._group_paragraphs(division.paragraphs))
            index = 0
            for group in groups:
                text = "\n\n".join(p.text for p in group if p.text).strip()
                word_count = sum(p.word_count for p in group)
                if not text:
                    continue
                index += 1
                path = f"{division.path}.f{index}"
                fragments.append(Fragment(
                    book_id=structure.id,
                    path=path,
                    work_key=work_key,
                    global_order=global_order,
                    text=text,
                    indexed_text=f"{breadcrumb}\n\n{text}",
                    structure=self._structure_from(group),
                    marks=self._marks_from(group),
                    breadcrumb=breadcrumb,
                    division_path=division.path,
                    division_title=title,
                    anchor=division.anchor,
                    type=group[0].type,
                    role=division.role,
                    voice=voice,
                    language=language,
                    fts_config=fts,
                    authors=authors,
                    year=structure.publication_year,
                    word_count=word_count,
                    page=self._page_from(group),
                    confidence=division.confidence,
                    synthetic_division=division.synthetic,
                    indexable=word_count >= self.policy.minimum,
                ))
                global_order += 1

            for child in division.divisions:
                descend(child, [*ancestors, title])

        for root in structure.divisions:
            descend(root, [])
        return fragments

    def _work_key_from(self, book: BookStructure) -> str:
        """Identity of the WORK, not the edition — collapses duplicates in search."""
        author = slug(book.authors[0].name) if book.authors else "anonymous"
        return f"{slug(book.title)}|{author}"

    def _fts_config_from(self, language: str) -> str:
        """Full-text search dictionary for a language code.

        Unmapped language falls back to 'simple' — which does no stemming, but
        also never errs. Latin and Greek fall here on purpose.
        """
        dictionaries = {
            "pt": "portuguese", "en": "english", "es": "spanish",
            "fr": "french", "de": "german", "it": "italian",
        }
        return dictionaries.get((language or "").lower()[:2], "simple")

    def _voice_from(self, role: str, has_translator: bool) -> str:
        """Who speaks in this passage.

        In Jowett's Republic, Analysis and Introduction are by the translator —
        attributing them to Plato would be a serious error. Deterministic rule by role.
        """
        if role == "content":
            return "author"
        if role == "title_page":
            return "editor"
        if role in self.policy.editorial_roles:
            return "translator" if has_translator else "editor"
        return "unknown"

    def _page_from(self, paragraphs: list[Paragraph]) -> str | None:
        """First canonical page mark found (Stephanus, folio)."""
        for paragraph in paragraphs:
            for mark in paragraph.marks:
                if mark.type == "page":
                    return mark.value
        return None

    def _structure_from(self, paragraphs: list[Paragraph]) -> dict:
        """Consolidated structured payload from the group (lines, items, cells)."""
        structure: dict[str, list] = {}
        for paragraph in paragraphs:
            if paragraph.lines:
                structure.setdefault("lines", []).extend(paragraph.lines)
            if paragraph.items:
                structure.setdefault("items", []).extend(paragraph.items)
            if paragraph.cells:
                structure.setdefault("cells", []).extend(paragraph.cells)
        return structure

    def _marks_from(self, paragraphs: list[Paragraph]) -> list[dict]:
        """Marks with offset recalculated for the fragment's concatenated text.

        The offset always starts at 0: `text` is recomposed from scratch for each
        fragment (only with the paragraphs of that group), so the offset must be
        relative to the fragment itself — never to the entire division.
        """
        marks: list[dict] = []
        offset = 0
        for paragraph in paragraphs:
            for mark in paragraph.marks:
                marks.append({
                    "word_offset": offset + mark.word_offset,
                    "type": mark.type,
                    "value": mark.value,
                })
            offset += paragraph.word_count
        return marks

    def _group_paragraphs(self, paragraphs: list[Paragraph]) -> list[list[Paragraph]]:
        """Groups paragraphs into chunks of ~target words.

        Verse, pre and table are never split: they become their own group even if
        they exceed the ceiling — visual form is meaning.
        """
        groups: list[list[Paragraph]] = []
        current: list[Paragraph] = []
        words = 0

        for paragraph in paragraphs:
            if paragraph.type in ("verse", "pre", "table"):
                if current:
                    groups.append(current)
                    current, words = [], 0
                groups.append([paragraph])
                continue

            if current and words + paragraph.word_count > self.policy.ceiling:
                groups.append(current)
                current, words = [], 0

            current.append(paragraph)
            words += paragraph.word_count

            if words >= self.policy.target:
                groups.append(current)
                current, words = [], 0

        if current:
            groups.append(current)
        return groups

    def _merge_short(self, groups: list[list[Paragraph]]) -> list[list[Paragraph]]:
        """Group with fewer than minimum words merges into the next one."""
        if len(groups) < 2:
            return groups
        merged: list[list[Paragraph]] = []
        pending: list[Paragraph] = []
        for group in groups:
            candidate = pending + group
            words = sum(p.word_count for p in candidate)
            if words < self.policy.minimum:
                pending = candidate
                continue
            merged.append(candidate)
            pending = []
        if pending:
            if merged:
                merged[-1].extend(pending)
            else:
                merged.append(pending)
        return merged



