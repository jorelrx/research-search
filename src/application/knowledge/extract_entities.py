"""Use case: fragment -> spaCy (sentence groups) -> GLiNER (entity) -> GLiREL
(relation) -> assertion[]. Free, mandatory Layer 2: always runs on ingest,
never calls an LLM.

Same assertion shape as LLM enrichment (same `assertion` table, same
noisy-OR consolidation) — only who casts the vote and how differs. An error
in one fragment does not stop the others: the policy is "skip", same as the
LLM path. If, however, NO fragment succeeds, `__call__` raises — total
failure of the step (a model that failed to load, for instance) cannot
silently become a "book completed" with an empty Layer 2.

**Not resumable**, same as LLM enrichment: every call opens a new pass (a new
row in `enrichment`) and reprocesses every indexable fragment from scratch,
including the ones that already succeeded. State in `enrichment_batch` is a
historical record, never read to skip anything. Since the cost here is CPU
only (no tokens), repeating is cheap — but `Consolidate` aggregates by
`(provider, model)` precisely so these repetitions never count as
independent corroboration.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from domain.knowledge.assertion import RELATION_VERBS, Assertion
from domain.knowledge.entity import ENTITY_TYPES
from domain.knowledge.ports import AssertionRepository
from shared.contracts.progress import NullProgress, ProgressReporter
from .consolidate import Consolidate
from .resolve_entity import ResolveEntity

_PROVIDER = "local"
_MODEL = "gliner_glirel"


class SpacyGlinerGlirel(Protocol):
    """The three local models this use case drives — see
    infrastructure.nlp.spacy_gliner_glirel for the concrete implementation."""

    def spacy_for(self, language: str) -> Any: ...

    def gliner(self) -> Any: ...

    def glirel(self) -> Any: ...


def _sentence_groups(doc, word_limit: int) -> list:
    """Contiguous sentences up to ~word_limit — fits GLiNER/GLiREL's context
    window (much smaller than a whole Fragment)."""
    groups = []
    start_token: int | None = None
    end_token = 0
    words = 0
    for sentence in doc.sents:
        n = len(sentence)
        if start_token is not None and words + n > word_limit:
            groups.append(doc[start_token:end_token])
            start_token = None
            words = 0
        if start_token is None:
            start_token = sentence.start
        end_token = sentence.end
        words += n
    if start_token is not None:
        groups.append(doc[start_token:end_token])
    return groups


def _token_spans(group) -> list[tuple[int, int]]:
    """(start, end) in characters of each token in the group, relative to
    `group.text` — same base as `group.start_char`, since `Span.text` is
    exactly `doc.text[group.start_char:group.end_char]`."""
    base = group.start_char
    return [(token.idx - base, token.idx - base + len(token.text)) for token in group]


def _token_indices_for_entity(spans: list[tuple[int, int]], start: int, end: int
                               ) -> tuple[int, int] | None:
    """Token indices (start, end — BOTH INCLUSIVE, GLiREL's `ner` parameter
    convention) whose character range overlaps [start, end) of the entity
    returned by GLiNER."""
    indices = [i for i, (tok_start, tok_end) in enumerate(spans)
               if tok_end > start and tok_start < end]
    return (indices[0], indices[-1]) if indices else None


@dataclass
class ExtractEntities:
    nlp: SpacyGlinerGlirel
    resolve_entity: ResolveEntity
    assertions: AssertionRepository
    consolidate: Consolidate
    gliner_word_limit: int
    gliner_threshold: float
    glirel_threshold: float
    glirel_top_k: int
    tier: float
    tier_label: str
    # Reports inside the stage its caller opened — never opens one itself.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_id: int) -> dict:
        ok, failed = 0, 0

        fragments = self.assertions.fragments_for_book(book_id)
        # The caller opened this stage without knowing the count: only the
        # repository knows how many fragments this book has.
        self.progress.set_total(len(fragments))
        enrichment_id = self.assertions.start_pass(
            book_id, _PROVIDER, _MODEL, self.tier, self.tier_label)

        cache: dict[str, str] = {}
        names_by_key: dict[str, str] = {}
        for number, (path, text, language) in enumerate(fragments, start=1):
            self.assertions.register_batch(enrichment_id, number, path, path)
            self.progress.detail(
                f"{path} · {len(text.split())} words · {language} · "
                f"{len(names_by_key)} distinct entities so far")
            try:
                self._process_fragment(enrichment_id, book_id, number, path, text,
                                        language, cache, names_by_key)
                self.assertions.mark_batch(enrichment_id, number, "ok")
                ok += 1
            except Exception as error:                                 # noqa: BLE001
                self.assertions.mark_batch(enrichment_id, number, "error", str(error))
                failed += 1
            self.progress.advance()

        self.assertions.finish_pass(enrichment_id, ok, failed)
        self.progress.detail(f"consolidating {len(names_by_key)} entities into the graph")

        # Total failure is not "completed with zero results": if there was a
        # fragment to process and none succeeded, the fault is the whole step
        # (spaCy model that failed to load, GLiNER weights not downloaded,
        # database down), not one hard fragment. Without this raise, ingest
        # would mark the 'knowledge' stage ok and the book 'completed' with an
        # empty Layer 2, with no signal. A book with no indexable fragment
        # (`fragments` empty) is still a legitimate success.
        if fragments and ok == 0:
            raise RuntimeError(
                f"knowledge extraction failed on all {len(fragments)} fragments "
                f"of book {book_id} ({failed} errors). Check that the models are "
                f"installed (python -m spacy download pt_core_news_sm "
                f"en_core_web_sm) and see enrichment_batch.error for the exact "
                f"reason of each fragment."
            )

        self.consolidate([book_id])
        return {"book_id": book_id, "fragments": len(fragments), "ok": ok, "error": failed}

    def _process_fragment(self, enrichment_id: int, book_id: int, number: int,
                           path: str, text: str, language: str,
                           cache: dict[str, str], names_by_key: dict[str, str]) -> None:
        doc = self.nlp.spacy_for(language)(text)

        for group in _sentence_groups(doc, self.gliner_word_limit):
            group_text = group.text
            entities = self.nlp.gliner().predict_entities(
                group_text, ENTITY_TYPES, threshold=self.gliner_threshold
            )
            if not entities:
                continue

            spans = _token_spans(group)
            ner: list[list] = []
            keys_by_span: dict[tuple[int, int], str] = {}
            for entity in entities:
                indices = _token_indices_for_entity(spans, entity["start"], entity["end"])
                if indices is None:
                    continue
                key = self.resolve_entity(entity["text"], entity["label"], cache, names_by_key)
                if not key:
                    continue
                ner.append([indices[0], indices[1], entity["label"], entity["text"]])
                keys_by_span[indices] = key
                self.assertions.save(enrichment_id, book_id, number, Assertion(
                    type="mention", subject=key, predicate=None, object=None,
                    source_path=path, confidence=float(entity["score"]),
                    weight=self.tier * float(entity["score"]),
                    content={"nome": entity["text"], "tipo": entity["label"]},
                ))

            if len(ner) < 2:
                continue
            tokens = [token.text for token in group]
            relations = self.nlp.glirel().predict_relations(
                tokens, RELATION_VERBS, threshold=self.glirel_threshold,
                ner=ner, top_k=self.glirel_top_k,
            )
            for relation in relations:
                # head_pos/tail_pos come with EXCLUSIVE end (slice); keys_by_span
                # was indexed with INCLUSIVE end — subtract 1 to match (see the
                # index-convention note at the top of this use case).
                subject_span = (relation["head_pos"][0], relation["head_pos"][-1] - 1)
                object_span = (relation["tail_pos"][0], relation["tail_pos"][-1] - 1)
                subject_key = keys_by_span.get(subject_span)
                object_key = keys_by_span.get(object_span)
                if not subject_key or not object_key:
                    continue
                self.assertions.save(enrichment_id, book_id, number, Assertion(
                    type="relation", subject=subject_key, predicate=relation["label"],
                    object=object_key, source_path=path,
                    confidence=float(relation["score"]),
                    weight=self.tier * float(relation["score"]),
                    content=relation,
                ))
