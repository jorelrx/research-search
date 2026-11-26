"""What would concept resolution do? A dry run over the acervo's concepts.

Runs `ResolveConcepts(dry_run=True)` against the version this process serves
(`ACERVO_VERSION`): the label vectors are synced (a derived index), the judge
is called for the pairs in doubt (that costs quota, once: its verdicts are
kept in `concept_judgement`, and the real run applies them without asking
again), and no concept is merged or linked. Prints the counters and a fixed-seed sample of the merges, by
method, for a person to read before the real run:

    python tools/measure_concepts.py --dry-run
    python tools/measure_concepts.py --dry-run --no-judge   # vector merges only, no quota
    python tools/measure_concepts.py --dry-run --merge-score 0.94 --sample 30

If more than 3 of the 30 vector merges read wrong, raise `CONCEPT_MERGE_SCORE`
by 0.02 and measure again (plan 2026-11-22, Task 3 step 5).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from domain.annotation.resolution import ConceptLabel  # noqa: E402


def sample_merges(merges: list[dict], n: int, seed: int) -> dict[str, list[dict]]:
    """Up to `n` merges per method, drawn with a fixed seed so two runs over
    the same decisions show the same pairs."""
    rng = random.Random(seed)
    out: dict[str, list[dict]] = {}
    for method in ("vector", "judge"):
        group = [m for m in merges if m["method"] == method]
        out[method] = sorted(rng.sample(group, min(n, len(group))),
                             key=lambda m: -m["score"])
    return out


def _show(label: ConceptLabel) -> str:
    text = " — ".join(p for p in (label.label_en, label.label_pt) if p)
    return f"{text} [{label.books} livro(s), {label.fragments} frag.]"


class _NoJudge:
    """Never called (`ask_judge=False`); carries the real judge's prompt
    version so the verdicts already recorded under it still apply."""
    provider, model = "none", "none"

    @property
    def prompt_version(self) -> str:
        from infrastructure.annotation.llm_concept_judge import PROMPT_VERSION
        return PROMPT_VERSION

    def judge(self, pairs):
        return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="the only mode: this tool never merges or links concepts")
    parser.add_argument("--no-judge", action="store_true",
                        help="vector merges only: nothing goes to the LLM, and the "
                             "pairs that would go to it are counted (pending_judge)")
    parser.add_argument("--merge-score", type=float, default=None)
    parser.add_argument("--judge-min", type=float, default=None)
    parser.add_argument("--sample", type=int, default=30)
    parser.add_argument("--seed", type=int, default=20261124)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    from application.annotation.resolve_concepts import ResolveConcepts
    from infrastructure.annotation.llm_concept_judge import LLMConceptJudge
    from infrastructure.config.settings import settings
    from infrastructure.embeddings.bge_m3 import BgeM3
    from infrastructure.llm.factory import chat_model
    from infrastructure.persistence.postgres.repositories.annotation_repository import (
        AnnotationRepository,
    )
    from infrastructure.persistence.qdrant.repositories.concept_vector_repository import (
        ConceptVectorRepository,
    )

    s = settings()
    merge_score = args.merge_score if args.merge_score is not None else s.concept_merge_score
    judge_min = args.judge_min if args.judge_min is not None else s.concept_judge_min
    if args.no_judge:
        judge = _NoJudge()
    else:
        judge = LLMConceptJudge(factory=chat_model, provider=s.llm_provider,
                                model=s.llm_resolved_model)
    merges: list[dict] = []

    def record(kept: ConceptLabel, gone: ConceptLabel, score: float, method: str) -> None:
        merges.append({"method": method, "score": round(score, 3),
                       "kept": _show(kept), "gone": _show(gone)})

    resolve = ResolveConcepts(
        store=AnnotationRepository(), neighbours=ConceptVectorRepository(BgeM3()),
        judge=judge, k=s.concept_neighbours_k, judge_min=judge_min,
        merge_score=merge_score)
    counters = resolve(dry_run=True, on_merge=record, ask_judge=not args.no_judge)
    sampled = sample_merges(merges, args.sample, args.seed)

    if args.json:
        print(json.dumps({"version": s.acervo_version, "merge_score": merge_score,
                          "judge_min": judge_min, "counters": counters,
                          "sample": sampled}, ensure_ascii=False, indent=2))
        return 0
    print(f"acervo {s.acervo_version} · merge_score {merge_score} · judge_min {judge_min}")
    for key, value in counters.items():
        print(f"  {key:18} {value}")
    for method, rows in sampled.items():
        print(f"\n=== {len(rows)} fusões por {method} (semente {args.seed})")
        for row in rows:
            print(f"  {row['score']:.3f}  {row['gone']}\n         -> {row['kept']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
