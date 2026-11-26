"""`tools/test_instance.py` creates and drops only throwaway `0.0.*` acervos:
the real ones (1.0, 1.0.1, 1.1.0) are refused before any connection opens."""
from __future__ import annotations

import pytest

import test_instance
from infrastructure.config.settings import settings


@pytest.fixture
def no_connections(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("opened a connection")

    monkeypatch.setattr(test_instance, "_up", refuse)
    monkeypatch.setattr(test_instance, "_down", refuse)


@pytest.mark.parametrize("version", ["1.0", "1.0.1", "1.1.0", "0.1.0", "10.0.98"])
@pytest.mark.parametrize("command", ["up", "down"])
def test_refuses_real_versions(monkeypatch, no_connections, command, version) -> None:
    monkeypatch.setenv("ACERVO_VERSION", version)
    settings.cache_clear()
    try:
        assert test_instance.main([command]) == 2
    finally:
        monkeypatch.delenv("ACERVO_VERSION")
        settings.cache_clear()


def test_accepts_a_throwaway_version(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(test_instance, "_up", lambda: calls.append("up"))
    monkeypatch.setattr(test_instance, "_down", lambda: calls.append("down"))
    monkeypatch.setenv("ACERVO_VERSION", "0.0.98")
    settings.cache_clear()
    try:
        assert test_instance.main(["up"]) == 0
        assert test_instance.main(["down"]) == 0
    finally:
        monkeypatch.delenv("ACERVO_VERSION")
        settings.cache_clear()
    assert calls == ["up", "down"]
