"""ConceptReader against the real Postgres, read-only: the stored
`label_pt_key` of every concept, and positions grouped by who holds them
(56852). The tests that write synthetic concepts live in
`test_concepts_isolated_live.py`, against the throwaway acervo."""
from __future__ import annotations

import pytest

pytestmark = pytest.mark.live

from domain.annotation.anchor import concept_key
from domain.thoughts.mind import author_name
from infrastructure.persistence.postgres.connection import connect
from infrastructure.persistence.postgres.repositories.concept_reader import ConceptReader

def test_label_pt_keys_match_python_everywhere() -> None:
    """After the backfill, every concept's stored `label_pt_key` is what
    `concept_key` computes from its `label_pt` (read-only)."""
    with connect() as connection:
        rows = connection.execute(
            "SELECT id, label_pt, label_pt_key FROM concept").fetchall()
    assert rows
    wrong = [(cid, pt, stored) for cid, pt, stored in rows
             if stored != concept_key(pt or "")]
    assert wrong == [], wrong[:5]


def test_positions_group_by_holder() -> None:
    with connect() as connection:
        row = connection.execute(
            "SELECT c.id, c.speaker_name, cc.concept_id FROM claim c"
            " JOIN claim_concept cc ON cc.claim_id = c.id"
            " WHERE c.book_id = 56852 AND c.speaker = 'quoted'"
            "   AND c.speaker_name ILIKE 'zen%' ORDER BY c.id LIMIT 1").fetchone()
    if row is None:
        pytest.skip("56852 has no quoted claim of Zeno with a concept")
    claim_id, speaker_name, concept_id = row
    reader = ConceptReader()
    groups = reader.positions(reader.canonical(concept_id), limit=10_000)
    holder = next(g for g in groups if claim_id in {c["id"] for c in g["claims"]})
    assert holder["author"] == author_name(speaker_name)
    assert "Bergson" not in holder["author"] and holder["book_id"] == 56852
