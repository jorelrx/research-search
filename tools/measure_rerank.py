"""How fast, and how good, is the cross-encoder under each configuration?

Per theme of the gold set (`tests/gold/themes/themes.json`, the `en`
question), `GET /search?q=<en>&top=<candidates>&excerpt=0` gives the list the
cross-encoder would see: the fused order, without rerank. Then, per variant,
one `BgeReranker` with its overrides, one warm-up call, and `score()` timed
per theme, inside this process. Reported per variant: p50/p95 seconds,
passage@1, passage@8 and MRR (the anchor in the reordered top 8, the same
floor as `SearchAcervo`: every score below `RERANK_MIN_TOP_SCORE` keeps the
fused order), and the top-1 agreement with V0.

`--http` also times `GET /search?rerank=true` per theme on the running API,
which separates the model's cost from the cost of the API's path.

    python tools/measure_rerank.py --http --variants V0,V1,V2,V3,V4,V5,V6
    python tools/measure_rerank.py --variants V0,C1 --custom "C1:max_length=512,precision=int8"

Read-only against the API: only GETs.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import gc
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from evaluate_themes import (                                          # noqa: E402
    DEPTH, Client, _commit, _percentile, load_themes, rank, resolve_anchors,
)

# V0 is today's configuration; each other variant changes one thing.
VARIANTS: dict[str, dict] = {
    "V0": {"precision": "fp32", "max_length": 1024, "batch": 8, "candidates": 40,
           "sort_by_length": False, "threads": 0},
    "V1": {"candidates": 16},
    "V2": {"max_length": 512},
    "V3": {"precision": "bf16"},
    "V4": {"precision": "int8"},
    "V5": {"sort_by_length": True},
    "V6": {"threads": 16},
}
_INT = ("max_length", "batch", "candidates", "threads")


def variant(name: str, custom: dict[str, dict]) -> dict:
    spec = {**VARIANTS["V0"]}
    spec.update(VARIANTS.get(name) or custom[name])
    return spec


def parse_custom(items: list[str]) -> dict[str, dict]:
    """"NAME:key=value,key=value" -> {NAME: {key: value}}."""
    out = {}
    for item in items:
        name, _, body = item.partition(":")
        spec = {}
        for pair in filter(None, body.split(",")):
            key, _, value = pair.partition("=")
            key = key.strip()
            if key in _INT:
                spec[key] = int(value)
            elif key == "sort_by_length":
                spec[key] = value.strip().lower() in ("1", "true", "yes")
            elif key == "precision":
                spec[key] = value.strip()
            else:
                raise SystemExit(f"unknown knob {key!r} in {item!r}")
        out[name.strip()] = spec
    return out


def reorder(hits: list[dict], scores: list[float], floor: float) -> list[dict]:
    if not scores or max(scores) < floor:
        return hits
    return [h for _, h in sorted(zip(scores, hits), key=lambda x: -x[0])]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the reranker's variants.")
    parser.add_argument("--api", default=None)
    parser.add_argument("--variants", default="V0,V1,V2,V3,V4,V5,V6")
    parser.add_argument("--custom", action="append", default=[],
                        help='extra variant, "NAME:key=value,..." (repeatable)')
    parser.add_argument("--themes", type=int, default=None, help="only the first N themes")
    parser.add_argument("--http", action="store_true",
                        help="also time GET /search?rerank=true per theme")
    parser.add_argument("--reference", default="V0",
                        help="the variant top-1 agreement is measured against (run it first)")
    parser.add_argument("--out", default=None, help="append the report here (UTF-8)")
    args = parser.parse_args(argv)

    from infrastructure.config.settings import settings
    from infrastructure.embeddings.bge_reranker import BgeReranker

    s = settings()
    api = args.api or f"http://127.0.0.1:{s.api_port}"
    client = Client(api, 900)
    served = (client.get("/health").get("acervo") or {}).get("version")
    if served != s.acervo_version:
        print(f"{api} serves {served!r}, not {s.acervo_version!r}", file=sys.stderr)
        return 2

    custom = parse_custom(args.custom)
    names = [n.strip() for n in args.variants.split(",") if n.strip()] + \
        [n for n in custom if n not in args.variants.split(",")]
    themes, excluded = load_themes()
    if args.themes:
        themes = themes[:args.themes]
    anchors, empty = resolve_anchors(client, themes, excluded)
    if empty:
        print(f"anchors resolve to nothing: {empty}", file=sys.stderr)
        return 1

    deepest = max(variant(n, custom)["candidates"] for n in names)
    shortlists = {}
    for t in themes:
        body = client.get("/search", {"q": t["en"], "top": deepest, "excerpt": 0})
        shortlists[t["id"]] = body.get("passages", [])

    lines = []
    header = (f"# measure_rerank — {_dt.datetime.now():%Y-%m-%d %H:%M}, acervo "
              f"{s.acervo_version}, commit {_commit()}, {len(themes)} temas (en), "
              f"modelo {s.reranker_model}, segundos = score() dentro do processo")
    lines.append(header)
    lines.append(f"{'variant':8s} {'spec':60s} p50 s  p95 s  trecho@1 @8   MRR  "
                 f"top1={args.reference}")
    import torch
    default_threads = torch.get_num_threads()
    top1_v0: dict[str, tuple] = {}
    for name in names:
        spec = variant(name, custom)
        torch.set_num_threads(default_threads)   # `threads` is process-wide
        reranker = BgeReranker(max_length=spec["max_length"], batch=spec["batch"],
                               precision=spec["precision"], threads=spec["threads"],
                               sort_by_length=spec["sort_by_length"])
        reranker.score("warm-up", ["warm-up"])
        seconds, ranks, top1 = [], [], {}
        for t in themes:
            hits = shortlists[t["id"]][:spec["candidates"]]
            started = time.perf_counter()
            scores = reranker.score(t["en"], [h["text"] for h in hits])
            seconds.append(time.perf_counter() - started)
            ordered = reorder(hits, scores, s.rerank_min_top_score)[:DEPTH]
            triples = [(h["book_id"], h["path"], h.get("breadcrumb", "")) for h in ordered]
            ranks.append(rank(triples, t["book"], anchors[t["id"]][0]))
            top1[t["id"]] = triples[0][:2] if triples else None
        if name == args.reference:
            top1_v0 = top1
        agree = (sum(top1[k] == top1_v0.get(k) for k in top1) / len(top1)
                 if top1_v0 else float("nan"))
        n = len(themes)
        at1 = sum(1 for r in ranks if r == 1) / n
        at8 = sum(1 for r in ranks if r) / n
        mrr = sum(1 / r for r in ranks if r) / n
        described = ",".join(f"{k}={v}" for k, v in spec.items())
        line = (f"{name:8s} {described:60s} {statistics.median(seconds):5.2f} "
                f"{_percentile(seconds, 0.95):6.2f}  {at1:6.0%} {at8:5.0%} {mrr:5.2f}"
                f"  {agree:5.0%}")
        lines.append(line)
        print(line, flush=True)
        del reranker
        gc.collect()

    if args.http:
        took = []
        for t in themes:
            _, elapsed = client.timed("/search", {"q": t["en"], "top": DEPTH, "excerpt": 1,
                                                  "rerank": "true"})
            took.append(elapsed)
        line = (f"HTTP GET /search?rerank=true (config do processo): p50 "
                f"{statistics.median(took):.2f} s, p95 {_percentile(took, 0.95):.2f} s")
        lines.append(line)
        print(line, flush=True)

    text = "\n".join(lines) + "\n"
    if args.out:
        with open(args.out, "a", encoding="utf-8", newline="\n") as out:
            out.write("\n" + text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
