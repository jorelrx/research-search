"""The sample a person reads before resolving concepts for real."""
from __future__ import annotations

from measure_concepts import sample_merges


def _merges(method: str, n: int) -> list[dict]:
    return [{"method": method, "score": 0.9 + i / 1000, "kept": f"k{i}",
             "gone": f"g{i}"} for i in range(n)]


def test_sample_is_per_method_reproducible_and_bounded() -> None:
    merges = _merges("vector", 50) + _merges("judge", 4)
    first = sample_merges(merges, 30, seed=7)
    assert len(first["vector"]) == 30 and len(first["judge"]) == 4
    assert sample_merges(merges, 30, seed=7) == first
    assert [m["score"] for m in first["vector"]] == sorted(
        (m["score"] for m in first["vector"]), reverse=True)


def test_no_judge_keeps_the_judge_band(monkeypatch, capsys) -> None:
    import measure_concepts
    from application.annotation import resolve_concepts
    from infrastructure.config.settings import settings

    built, called = [], []

    class Spy:
        def __init__(self, **kwargs):
            built.append(kwargs)

        def __call__(self, **kwargs):
            called.append(kwargs)
            return {"pending_judge": 0}

    class Dummy:
        def __init__(self, *args, **kwargs):
            pass

    monkeypatch.setattr(resolve_concepts, "ResolveConcepts", Spy)
    import infrastructure.embeddings.bge_m3 as bge_m3
    import infrastructure.persistence.postgres.repositories.annotation_repository as ar
    import infrastructure.persistence.qdrant.repositories.concept_vector_repository as cvr
    monkeypatch.setattr(bge_m3, "BgeM3", Dummy)
    monkeypatch.setattr(ar, "AnnotationRepository", Dummy)
    monkeypatch.setattr(cvr, "ConceptVectorRepository", Dummy)

    assert measure_concepts.main(["--dry-run", "--no-judge"]) == 0
    assert built[0]["judge_min"] == settings().concept_judge_min
    assert built[0]["merge_score"] == settings().concept_merge_score
    assert called == [{"dry_run": True, "on_merge": called[0]["on_merge"],
                       "ask_judge": False}]
