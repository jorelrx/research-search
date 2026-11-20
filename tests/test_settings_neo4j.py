"""The Neo4j connection settings and the echo knobs must exist with defaults."""
from __future__ import annotations

import pytest

from infrastructure.config.settings import Settings

_VARS = ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD",
         "ECHO_K", "ECHO_MIN_SCORE", "ECHO_MIN_WORDS")


@pytest.fixture
def unset_env(monkeypatch):
    """A populated .env would otherwise assert its own values, not the defaults."""
    for name in _VARS:
        monkeypatch.delenv(name, raising=False)


def test_neo4j_defaults(unset_env):
    s = Settings()
    assert s.neo4j_uri == "bolt://localhost:7687"
    assert s.neo4j_user == "neo4j"
    assert s.neo4j_password == "acervo123"
    assert s.echo_k == 5
    assert s.echo_min_score == 0.55
    assert s.echo_min_words == 40


def test_neo4j_uri_comes_from_the_environment(unset_env, monkeypatch):
    monkeypatch.setenv("NEO4J_URI", "bolt://elsewhere:9999")
    assert Settings().neo4j_uri == "bolt://elsewhere:9999"
