"""The vocabulary lives in Postgres; nothing keeps a second copy.

Two rules were written twice before this: the editorial role set (in the book
repository and in ChunkingPolicy) and the language -> FTS dictionary map (in
the book repository and in ChunkBook). Two copies of one rule in two layers
can diverge in silence.
"""
from __future__ import annotations

import pytest

from domain.chunking.chunking_policy import ChunkingPolicy
from infrastructure.persistence.postgres.repositories.vocabulary_repository import (
    VocabularyRepository,
)


def test_chunking_policy_requires_the_vocabulary() -> None:
    """No default: a stale in-memory copy must be impossible to construct."""
    with pytest.raises(TypeError):
        ChunkingPolicy(target=350, ceiling=700, minimum=250)  # type: ignore[call-arg]


def test_chunking_policy_takes_the_vocabulary_it_is_given() -> None:
    policy = ChunkingPolicy(target=350, ceiling=700, minimum=250,
                            editorial_roles=frozenset({"preface"}),
                            fts_configs={"pt": "portuguese"})
    assert policy.editorial_roles == frozenset({"preface"})
    assert policy.fts_configs["pt"] == "portuguese"


def test_the_module_no_longer_exports_a_hardcoded_role_set() -> None:
    import domain.chunking.chunking_policy as module
    assert not hasattr(module, "EDITORIAL_ROLES")


@pytest.mark.live
def test_editorial_roles_come_from_the_database() -> None:
    roles = VocabularyRepository().editorial_roles()
    assert "preface" in roles
    assert "content" not in roles, "content is the author's own voice"


@pytest.mark.live
def test_fts_configs_come_from_the_database() -> None:
    configs = VocabularyRepository().fts_configs()
    assert configs["pt"] == "portuguese"
    assert configs["en"] == "english"
