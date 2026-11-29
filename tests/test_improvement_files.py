"""ImprovementFiles: the docs/melhorias markdown mirror."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from domain.growth.improvements import Improvement, mirror_name, render_markdown
from infrastructure.config.settings import ROOT, Settings
from infrastructure.growth.improvement_files import ImprovementFiles

IMP = Improvement(kind="parsing", title="Livro 99999 recusado", evidence={"a": 1},
                  id=12, created_at=datetime(2026, 11, 28, 12, tzinfo=timezone.utc))


def test_the_mirror_writes_one_markdown_file_per_improvement(tmp_path) -> None:
    path = ImprovementFiles(tmp_path / "melhorias", "1.2.0").write(IMP)
    assert Path(path).name == mirror_name(IMP, "1.2.0")
    assert Path(path).read_text(encoding="utf-8") == render_markdown(IMP)
    assert not list((tmp_path / "melhorias").glob("*.tmp"))


def test_rewriting_replaces_the_file_in_place(tmp_path) -> None:
    files = ImprovementFiles(tmp_path, "1.2.0")
    files.write(IMP)
    files.write(replace(IMP, status="accepted", note="ok"))
    [only] = list(tmp_path.glob("*.md"))
    assert "- estado: accepted" in only.read_text(encoding="utf-8")


def test_two_versions_never_overwrite_each_other(tmp_path) -> None:
    ImprovementFiles(tmp_path, "1.1.0").write(IMP)
    ImprovementFiles(tmp_path, "1.2.0").write(replace(IMP, note="other"))
    names = sorted(p.name for p in tmp_path.glob("*.md"))
    assert len(names) == 2 and "-v1.1.0-" in names[0] and "-v1.2.0-" in names[1]


def test_an_unwritable_directory_raises_oserror(tmp_path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(OSError):
        ImprovementFiles(blocker / "sub", "1.2.0").write(IMP)


def test_a_failed_replace_leaves_no_tmp_file(tmp_path, monkeypatch) -> None:
    def boom(src, dst):
        raise PermissionError("locked")
    monkeypatch.setattr("infrastructure.growth.improvement_files.os.replace", boom)
    with pytest.raises(OSError):
        ImprovementFiles(tmp_path, "1.2.0").write(IMP)
    assert list(tmp_path.iterdir()) == []


def test_each_write_uses_its_own_temp_file_in_the_same_directory(tmp_path, monkeypatch) -> None:
    """Two writers of the same row (the cycle and a `PATCH`) never share a
    temp file: a fixed `<name>.tmp` let one rename the other's half-written copy."""
    import infrastructure.growth.improvement_files as module

    sources: list[Path] = []
    real_replace = module.os.replace

    def spy(src, dst):
        sources.append(Path(src))
        assert Path(src).read_text(encoding="utf-8") == render_markdown(IMP)
        real_replace(src, dst)

    monkeypatch.setattr(module.os, "replace", spy)
    stale = tmp_path / (mirror_name(IMP, "1.2.0") + ".tmp")
    stale.write_text("another writer's half", encoding="utf-8")
    files = ImprovementFiles(tmp_path, "1.2.0")
    files.write(IMP)
    files.write(IMP)
    assert len(sources) == 2 and sources[0] != sources[1]
    assert all(src.parent == tmp_path and src != stale for src in sources)
    assert stale.read_text(encoding="utf-8") == "another writer's half"
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [mirror_name(IMP, "1.2.0"), stale.name])


def test_the_default_directory_is_docs_melhorias(monkeypatch) -> None:
    monkeypatch.delenv("GROWTH_IMPROVEMENTS_DIR", raising=False)
    for version in ("1.1.0", "1.2.0"):
        monkeypatch.setenv("ACERVO_VERSION", version)
        assert Settings().growth_improvements_dir == ROOT / "docs" / "melhorias"


def test_a_throwaway_version_mirrors_under_the_data_directory(monkeypatch) -> None:
    """A `0.0.*` acervo (a live test, a rehearsal) never writes `docs/melhorias`."""
    monkeypatch.delenv("GROWTH_IMPROVEMENTS_DIR", raising=False)
    monkeypatch.setenv("ACERVO_VERSION", "0.0.98")
    s = Settings()
    assert s.growth_improvements_dir == s.data_dir / "melhorias" / "0.0.98"


def test_the_directory_can_be_overridden(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("GROWTH_IMPROVEMENTS_DIR", str(tmp_path))
    assert Settings().growth_improvements_dir == tmp_path
