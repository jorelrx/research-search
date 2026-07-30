"""Use case: assertion[] -> Entity nodes + MENTIONS/RELATES edges in the graph.

Purely derived from what is already in Postgres: calls no LLM, can be rerun
at any time (the model tier catalogue or the formula changed) without
spending a token.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.knowledge.consolidation import noisy_or, weights_by_model
from domain.knowledge.entity import Entity
from domain.knowledge.ports import AssertionRepository, KnowledgeGraphWriter
from shared.contracts.progress import NullProgress, ProgressReporter


@dataclass
class Consolidate:
    assertions: AssertionRepository
    graph: KnowledgeGraphWriter
    # Left at NullProgress on purpose for the instances `ExtractEntities` and
    # `Enrich` hold: those call this from inside a stage they do not own, and
    # a `set_total` here would reset that stage's bar. Only the instance the
    # `acervo consolidate` command drives gets a real reporter.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_ids: list[int]) -> dict:
        keys = self.assertions.affected_entities(book_ids)
        rows_by_entity = {key: self.assertions.mention_rows(key) for key in keys}
        relation_groups = self.assertions.relation_groups(book_ids)

        self.progress.set_total(len(rows_by_entity) + len(relation_groups))
        for key, rows in rows_by_entity.items():
            if rows:
                self._store_entity(key, rows)
            self.progress.advance()
        for (subject, predicate, object_), rows in relation_groups.items():
            self._store_relation(subject, predicate, object_, rows)
            self.progress.advance()

        return {"entities": len(keys)}

    def _store_entity(self, key: str, rows: list[dict]) -> None:
        weights = weights_by_model(rows)
        canonical_name = rows[0]["content"].get("nome", key)
        type_ = rows[0]["content"].get("tipo", "conceito")
        aliases = sorted({row["content"].get("nome", "") for row in rows} - {canonical_name, ""})
        entity = Entity(key=key, canonical_name=canonical_name, type=type_, aliases=aliases)
        self.graph.store_entity(entity, weight=noisy_or(weights.values()),
                                 agreement=len(weights),
                                 max_tier=max(row["tier"] for row in rows),
                                 models=sorted(weights))

        by_fragment: dict[str, list[dict]] = {}
        for row in rows:
            by_fragment.setdefault(f"{row['book_id']}:{row['source_path']}", []).append(row)
        for fragment_key, group in by_fragment.items():
            group_weights = weights_by_model(group)
            self.graph.store_mention(fragment_key, key, weight=noisy_or(group_weights.values()),
                                      agreement=len(group_weights),
                                      max_tier=max(row["tier"] for row in group),
                                      models=sorted(group_weights))

    def _store_relation(self, subject: str, predicate: str, object_: str,
                         rows: list[dict]) -> None:
        weights = weights_by_model(rows)
        self.graph.store_relation(
            subject, predicate, object_,
            weight=noisy_or(weights.values()), agreement=len(weights),
            max_tier=max(row["tier"] for row in rows), models=sorted(weights),
            origins=sorted({row["source_path"] for row in rows}),
        )
