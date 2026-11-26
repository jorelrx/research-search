"""`tools/evaluate_themes.py`: the channel's theme gold set, measured over HTTP.

The gold file stores an anchor per theme, never `paths`: the anchor is
resolved against the fragments at run time, so re-chunking a book does not
invalidate the gold set.
"""
from __future__ import annotations

import json

import pytest

from evaluate_themes import (
    CONFIGS, GOLD, RERANK_CONFIGS, ThemeError, anchor_hits, chapter_rank,
    concept_route_hit, load_themes, rank, search_params, summarise,
)


def _write(tmp_path, themes, excluded=("INDEX",)):
    path = tmp_path / "themes.json"
    path.write_text(json.dumps({"source": "claude-draft", "acervo": "1.1.0",
                                "excluded_sections": list(excluded),
                                "themes": themes}), encoding="utf-8")
    return path


def _theme(**extra):
    theme = {"id": "t", "book": 1, "anchor": "a b", "pt": "p", "en": "e",
             "concept_keys": {"pt": ["x"], "en": ["y"]}}
    theme.update(extra)
    return theme


def test_gold_file_loads_twenty_themes():
    themes, excluded = load_themes(GOLD)
    assert len(themes) == 20
    assert len({t["id"] for t in themes}) == 20
    for t in themes:
        assert t["concept_keys"]["pt"] and t["concept_keys"]["en"]
    assert excluded == ["INDEX", "CONTENTS", "FOOTNOTES", "PARAGRAPHS WITH FIRST LINES"]


def test_gold_stores_no_paths(tmp_path):
    themes, _ = load_themes(GOLD)
    assert not any("paths" in t or "breadcrumbs" in t for t in themes)
    with pytest.raises(ThemeError):
        load_themes(_write(tmp_path, [_theme(paths=["1.f1"])]))


def test_load_themes_rejects_duplicates(tmp_path):
    with pytest.raises(ThemeError):
        load_themes(_write(tmp_path, [_theme(), _theme()]))


def test_load_themes_rejects_malformed(tmp_path):
    with pytest.raises(ThemeError):
        load_themes(_write(tmp_path, [_theme(book="1")]))
    with pytest.raises(ThemeError):
        load_themes(_write(tmp_path, [_theme(concept_keys={"pt": ["x"]})]))
    broken = _theme()
    del broken["anchor"]
    with pytest.raises(ThemeError):
        load_themes(_write(tmp_path, [broken]))


def test_anchor_hits_word_boundary_and_excluded_sections():
    excluded = ["INDEX", "CONTENTS"]
    fragments = [
        {"path": "1.f1", "breadcrumb": "Republic › BOOK VII", "text": "a golden age"},
        {"path": "1.f2", "breadcrumb": "Republic › BOOK VII", "text": "Behold the den, he said"},
        {"path": "9.f1", "breadcrumb": "Republic › INDEX", "text": "the den, 514"},
        {"path": "9.f2", "breadcrumb": "Republic › A", "text": "the den again"},
        {"path": "2.f3", "breadcrumb": "Meditations › THE NINTH BOOK",
         "text": "He that looks not to what his neighbour hath said"},
        {"path": "2.f4", "breadcrumb": "Meditations › THE NINTH BOOK",
         "text": "what his neighbour hath said"},
    ]
    paths, crumbs = anchor_hits(fragments, "den", excluded)
    assert paths == {"1.f2"}
    assert crumbs == {"Republic › BOOK VII"}
    fragments[4]["text"] = "He looks not to “what his neighbour hath said”"
    paths, _ = anchor_hits(fragments, "what his neighbour hath said", excluded)
    assert paths == {"2.f3", "2.f4"}


def test_rank_requires_the_target_book():
    hits = [(2, "3.f22", "x"), (1656, "3.f1", "Apology › APOLOGY"),
            (1656, "3.f22", "Apology › APOLOGY")]
    assert rank(hits, 1656, {"3.f22"}) == 3
    assert rank(hits, 1656, {"9.f9"}) is None
    assert chapter_rank(hits, 1656, {"Apology › APOLOGY"}) == 2
    late = [(1, f"x{i}", "c") for i in range(8)] + [(1656, "3.f22", "c")]
    assert rank(late, 1656, {"3.f22"}, depth=8) is None
    assert rank(late, 1656, {"3.f22"}, depth=9) == 9


def test_summarise_metrics():
    rows = [{"rank": r, "chapter": r, "book_first": r == 1, "seconds": s}
            for r, s in zip([1, 3, None, 8], [1.0, 2.0, 3.0, 4.0])]
    s = summarise(rows)
    assert s["n"] == 4
    assert s["at1"] == 0.25
    assert s["at3"] == 0.5
    assert s["at8"] == 0.75
    assert s["mrr"] == pytest.approx((1 + 1 / 3 + 1 / 8) / 4)
    assert s["chapter8"] == 0.75
    assert s["book1"] == 0.25
    assert s["p50_s"] == 2.5
    assert s["p95_s"] == 4.0


def test_concept_route_hit_uses_positions():
    def get_for(book_id):
        def get(path, params):
            if path == "/concepts/search":
                return {"concepts": [{"id": 7, "label_en": "Death", "match": "label",
                                      "score": 1.0}] if params["q"] == "death" else []}
            assert path == "/concepts/7/positions"
            return {"positions": [{"book_id": book_id, "author": "Plato",
                                   "claims": [{"path": "3.f22"}]}]}
        return get

    hit = concept_route_hit(1656, ["death", "fear of death"], {"3.f22"}, get_for(1656))
    assert hit["hit"] is True
    assert hit["concepts"] == ["Death"]
    miss = concept_route_hit(1656, ["death"], {"3.f22"}, get_for(1658))
    assert miss["hit"] is False


def test_claims_flag_reaches_every_config():
    theme = _theme()
    for name in list(CONFIGS) + list(RERANK_CONFIGS):
        params = search_params(name, theme, claims=True)
        assert params["claims"] == "true", name
        assert params["top"] == 8 and params["excerpt"] == 1
        assert "claims" not in search_params(name, theme, claims=False)
    assert search_params("pt+book", theme, claims=False)["book"] == 1
    assert search_params("en+rerank", theme, claims=False)["rerank"] == "true"
