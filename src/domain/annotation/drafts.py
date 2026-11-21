"""What an annotator proposes for a fragment, before anchoring is checked."""
from __future__ import annotations

from dataclasses import dataclass

STANCES = ("asserts", "rejects", "reports", "hypothesis", "reductio", "example")
SPEAKERS = ("author", "editor", "translator", "quoted", "character")
ANNOTATED_ROLES = frozenset({
    "content", "preface", "introduction", "prologue", "epilogue",
    "afterword", "appendix", "notes", "glossary", "biography",
})


@dataclass(frozen=True)
class AnnotationInput:
    """One fragment sent to the annotator. `key` is the fragment's `path`."""

    key: str
    text: str
    breadcrumb: str
    role: str
    voice: str
    language: str
    authors: tuple[str, ...]


@dataclass(frozen=True)
class ConceptDraft:
    label_en: str
    label_pt: str
    aliases_pt: tuple[str, ...]
    quote: str


@dataclass(frozen=True)
class ClaimDraft:
    text_pt: str
    stance: str
    speaker: str
    speaker_name: str
    quote: str
    concepts: tuple[str, ...]  # `label_en` of the concepts the claim involves


@dataclass(frozen=True)
class FragmentDraft:
    key: str
    concepts: tuple[ConceptDraft, ...]
    claims: tuple[ClaimDraft, ...]
