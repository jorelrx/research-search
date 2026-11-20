"""Only published baselines define the default regression corpus."""
import json

import snapshot


def test_default_compares_the_manifest_not_every_downloaded_book(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    baselines = tmp_path / "snapshots"
    cache.mkdir()
    baselines.mkdir()
    for book in (11, 99):
        (cache / f"{book}-h.html").write_text("cached", encoding="utf-8")
    (baselines / "manifest.json").write_text(json.dumps({"books": [11]}), encoding="utf-8")
    (baselines / "11.json").write_text(snapshot.serialize({"book": "11"}), encoding="utf-8")
    monkeypatch.setattr(snapshot, "CACHE", cache)
    monkeypatch.setattr(snapshot, "SNAP_DIR", baselines)
    monkeypatch.setattr(snapshot, "parse_from_cache", lambda book: {"book": book})
    assert snapshot.main([]) == 0


def test_a_missing_manifest_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(snapshot, "SNAP_DIR", tmp_path)
    monkeypatch.setattr(snapshot, "CACHE", tmp_path)
    assert snapshot.main([]) == 2
