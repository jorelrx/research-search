"""`tools/test_instance.py` creates and drops only throwaway `0.0.*` acervos:
the real ones (1.0, 1.0.1, 1.1.0, 1.2.0) are refused before any connection opens."""
from __future__ import annotations

import sys

import pytest

import test_instance
from infrastructure.config.settings import settings


@pytest.fixture
def no_connections(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("opened a connection")

    monkeypatch.setattr(test_instance, "_up", refuse)
    monkeypatch.setattr(test_instance, "_down", refuse)


@pytest.mark.parametrize("version", ["1.0", "1.0.1", "1.1.0", "1.2.0", "0.1.0", "10.0.98"])
@pytest.mark.parametrize("command", ["up", "down"])
def test_refuses_real_versions(monkeypatch, no_connections, command, version) -> None:
    monkeypatch.setenv("ACERVO_VERSION", version)
    settings.cache_clear()
    try:
        assert test_instance.main([command]) == 2
    finally:
        monkeypatch.delenv("ACERVO_VERSION")
        settings.cache_clear()


def test_down_removes_the_versions_gold_directory(tmp_path, monkeypatch) -> None:
    import types

    import psycopg

    from infrastructure.persistence.postgres import connection
    from infrastructure.persistence.qdrant import client as qdrant_client

    class _Admin:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *args, **kwargs):
            return None

    class _Qdrant:
        def collection_exists(self, name):
            return False

    monkeypatch.setenv("ACERVO_VERSION", "0.0.98")
    settings.cache_clear()
    try:
        import dataclasses

        from infrastructure.config import settings as settings_module
        pointed = dataclasses.replace(settings(), data_dir=tmp_path)
        monkeypatch.setattr(settings_module, "settings", lambda: pointed)
        gone = tmp_path / "gold" / "0.0.98" / "books"
        kept = tmp_path / "gold" / "1.1.0" / "books"
        for directory in (gone, kept):
            directory.mkdir(parents=True)
            (directory / "1.json").write_text("{}", encoding="utf-8")
        monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Admin())
        monkeypatch.setattr(connection, "close_pool", lambda: None)
        monkeypatch.setattr(qdrant_client, "client", lambda: _Qdrant())
        monkeypatch.setitem(sys.modules, "infrastructure.persistence.neo4j.driver",
                            types.SimpleNamespace(
                                driver=lambda: (_ for _ in ()).throw(RuntimeError("off"))))
        test_instance._down()
    finally:
        monkeypatch.delenv("ACERVO_VERSION")
        settings.cache_clear()
    assert not (tmp_path / "gold" / "0.0.98").exists()
    assert (tmp_path / "gold" / "1.1.0" / "books" / "1.json").exists()


def test_down_removes_the_versions_improvement_mirror(tmp_path, monkeypatch) -> None:
    import dataclasses
    import types

    import psycopg

    from infrastructure.config import settings as settings_module
    from infrastructure.persistence.postgres import connection
    from infrastructure.persistence.qdrant import client as qdrant_client

    class _Admin:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *args, **kwargs):
            return None

    class _Qdrant:
        def collection_exists(self, name):
            return False

    data = tmp_path / "dados"
    docs = tmp_path / "docs" / "melhorias"
    monkeypatch.setenv("ACERVO_VERSION", "0.0.98")
    monkeypatch.setenv("GROWTH_IMPROVEMENTS_DIR", str(docs))
    settings.cache_clear()
    try:
        pointed = dataclasses.replace(settings(), data_dir=data)
        monkeypatch.setattr(settings_module, "settings", lambda: pointed)
        mirrors = {v: data / "melhorias" / v for v in ("0.0.98", "1.1.0")}
        for directory in (*mirrors.values(), docs):
            directory.mkdir(parents=True)
            (directory / "x.md").write_text("# x", encoding="utf-8")
        monkeypatch.setattr(psycopg, "connect", lambda *a, **k: _Admin())
        monkeypatch.setattr(connection, "close_pool", lambda: None)
        monkeypatch.setattr(qdrant_client, "client", lambda: _Qdrant())
        monkeypatch.setitem(sys.modules, "infrastructure.persistence.neo4j.driver",
                            types.SimpleNamespace(
                                driver=lambda: (_ for _ in ()).throw(RuntimeError("off"))))
        test_instance._down()
    finally:
        monkeypatch.delenv("ACERVO_VERSION")
        settings.cache_clear()
    assert not mirrors["0.0.98"].exists()
    # Another version's mirror, and the configured mirror directory itself
    # (docs/melhorias in production), are never touched.
    assert (mirrors["1.1.0"] / "x.md").exists()
    assert (docs / "x.md").exists()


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
