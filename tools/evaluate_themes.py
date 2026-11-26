"""Does the acervo answer the channel's themes? Measured over HTTP.

The gold set is `tests/gold/themes/themes.json`: twenty themes of the channel,
each with the book that answers it, an `anchor` (a literal that sits in the
answering passage), the viewer's question in Portuguese (`pt`), an
affirmation the book could contain in its own language (`en`), and the
concept keys a reader would look up (`concept_keys.pt` / `.en`). The file
never stores `paths`: every anchor is resolved at run time against the
fragments the API serves (`GET /fragments`), so re-chunking a book does not
invalidate the gold set — an anchor that resolves to nothing stops the run.

Two routes are measured, both through the running `acervo-api`:

- the search route: `GET /search` with each configuration of `CONFIGS`
  (`--rerank`: `RERANK_CONFIGS`), reporting passage@1/@3/@8 and MRR over the
  top 8, chapter@8, book@1 and the client's wall-clock p50/p95;
- the concept route: per key, `GET /concepts/search?limit=3`, and per
  concept `GET /concepts/{id}/positions`; a hit is a claim of the target book
  on an anchor fragment. Run once with the `pt` keys and once with the `en`.

    python tools/evaluate_themes.py
    python tools/evaluate_themes.py --rerank --only pt+rerank,en+rerank
    python tools/evaluate_themes.py --concepts-only --show-concepts
    python tools/evaluate_themes.py --claims --only en,en+book --out m.txt --append

Read-only: only GETs. Refuses (exit 2) an API serving another acervo version
than this process's `ACERVO_VERSION`.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.annotation.anchor import normalise                       # noqa: E402

GOLD = ROOT / "tests" / "gold" / "themes" / "themes.json"
_REQUIRED = ("id", "book", "anchor", "pt", "en", "concept_keys")
DEPTH = 8


class ThemeError(ValueError):
    """The theme gold set on disk is malformed."""


# --------------------------------------------------------------------------
# the gold set
# --------------------------------------------------------------------------

def load_themes(path: Path = GOLD) -> tuple[list[dict], list[str]]:
    """(themes, excluded_sections), validated."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    themes = doc.get("themes")
    if not isinstance(themes, list) or not themes:
        raise ThemeError(f"{path}: no themes")
    seen: set[str] = set()
    for t in themes:
        missing = [k for k in _REQUIRED if k not in t]
        if missing:
            raise ThemeError(f"theme {t.get('id')!r}: missing {missing}")
        if t["id"] in seen:
            raise ThemeError(f"theme {t['id']!r} appears twice")
        seen.add(t["id"])
        if not isinstance(t["book"], int) or isinstance(t["book"], bool):
            raise ThemeError(f"theme {t['id']!r}: book must be an integer")
        keys = t["concept_keys"]
        if not isinstance(keys, dict) or not keys.get("pt") or not keys.get("en"):
            raise ThemeError(f"theme {t['id']!r}: concept_keys needs pt and en")
        if "paths" in t or "breadcrumbs" in t:
            raise ThemeError(f"theme {t['id']!r}: the gold set stores anchors, "
                             f"never paths (they are resolved at run time)")
    return themes, list(doc.get("excluded_sections", []))


# --------------------------------------------------------------------------
# scoring (pure)
# --------------------------------------------------------------------------

def _section(breadcrumb: str) -> str:
    return breadcrumb.split(" › ")[-1].strip()


def anchor_hits(fragments: list[dict], anchor: str,
                excluded: list[str]) -> tuple[set[str], set[str]]:
    """(paths, breadcrumbs) of the fragments whose text holds the anchor as
    whole words, skipping index-like sections."""
    rx = re.compile(r"\b" + re.escape(normalise(anchor)) + r"\b")
    skip = {e.upper() for e in excluded}
    paths, crumbs = set(), set()
    for f in fragments:
        section = _section(f.get("breadcrumb", ""))
        if section.upper() in skip or len(section) <= 1:
            continue
        if rx.search(normalise(f.get("text", ""))):
            paths.add(f["path"])
            crumbs.add(f["breadcrumb"])
    return paths, crumbs


def rank(hits: list[tuple[int, str, str]], book: int, paths: set[str],
         depth: int = DEPTH) -> int | None:
    """1-based position of the first hit on an anchor fragment of `book`."""
    for i, (b, p, _) in enumerate(hits[:depth], 1):
        if b == book and p in paths:
            return i
    return None


def chapter_rank(hits: list[tuple[int, str, str]], book: int,
                 breadcrumbs: set[str], depth: int = DEPTH) -> int | None:
    """1-based position of the first hit in an anchor chapter of `book`."""
    for i, (b, _, c) in enumerate(hits[:depth], 1):
        if b == book and c in breadcrumbs:
            return i
    return None


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def summarise(rows: list[dict]) -> dict:
    """Fractions over the rows; MRR over the top 8; seconds are client wall-clock."""
    n = len(rows)
    ranks = [r["rank"] for r in rows]
    seconds = [r["seconds"] for r in rows]
    return {
        "n": n,
        "at1": sum(1 for r in ranks if r == 1) / n,
        "at3": sum(1 for r in ranks if r and r <= 3) / n,
        "at8": sum(1 for r in ranks if r and r <= DEPTH) / n,
        "mrr": sum(1 / r for r in ranks if r and r <= DEPTH) / n,
        "chapter8": sum(1 for r in rows if r["chapter"]) / n,
        "book1": sum(1 for r in rows if r["book_first"]) / n,
        "p50_s": statistics.median(seconds) if seconds else 0.0,
        "p95_s": _percentile(seconds, 0.95),
    }


def concept_route_hit(book: int, keys: list[str], paths: set[str],
                      get: Callable[[str, dict], dict]) -> dict:
    """Whether a claim of a top-3 concept of some key sits on an anchor
    fragment of `book`."""
    hit, names, seen = False, [], set()
    for key in keys:
        for c in get("/concepts/search", {"q": key, "limit": 3}).get("concepts", []):
            if c["id"] in seen:
                continue
            seen.add(c["id"])
            names.append(c["label_en"])
            groups = get(f"/concepts/{c['id']}/positions", {"limit": 500}).get("positions", [])
            if any(g["book_id"] == book and cl["path"] in paths
                   for g in groups for cl in g["claims"]):
                hit = True
    return {"hit": hit, "concepts": names}


# --------------------------------------------------------------------------
# configurations
# --------------------------------------------------------------------------

def _base(q: str, **extra) -> dict:
    return {"q": q, "top": DEPTH, "excerpt": 1, **extra}


CONFIGS: dict[str, Callable[[dict], dict]] = {
    "pt": lambda t: _base(t["pt"]),
    "en": lambda t: _base(t["en"]),
    "pt+book": lambda t: _base(t["pt"], book=t["book"]),
    "en+book": lambda t: _base(t["en"], book=t["book"]),
}
RERANK_CONFIGS: dict[str, Callable[[dict], dict]] = {
    "pt+rerank": lambda t: _base(t["pt"], rerank="true"),
    "en+rerank": lambda t: _base(t["en"], rerank="true"),
}


def search_params(name: str, theme: dict, claims: bool = False) -> dict:
    """The `GET /search` parameters of configuration `name` for `theme`."""
    params = {**CONFIGS, **RERANK_CONFIGS}[name](theme)
    if claims:
        params["claims"] = "true"
    return params


# --------------------------------------------------------------------------
# HTTP (read-only)
# --------------------------------------------------------------------------

class Client:
    def __init__(self, api: str, timeout: float):
        self.api = api.rstrip("/")
        self.timeout = timeout

    def get(self, path: str, params: dict | None = None) -> dict:
        url = self.api + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                body = json.load(exc)
            except Exception:                                     # noqa: BLE001
                body = {}
            body = body if isinstance(body, dict) else {}
            body.setdefault("http_status", exc.code)
            return body

    def timed(self, path: str, params: dict) -> tuple[dict, float]:
        started = time.perf_counter()
        body = self.get(path, params)
        return body, time.perf_counter() - started

    def fragments(self, book: int) -> list[dict]:
        out, offset = [], 0
        while True:
            page = self.get("/fragments", {"book": book, "limit": 500, "offset": offset})
            items = page.get("items", [])
            out += items
            offset += len(items)
            if not items or offset >= page.get("total", 0):
                return out


def resolve_anchors(client: Client, themes: list[dict], excluded: list[str]
                    ) -> tuple[dict[str, tuple[set[str], set[str]]], list[str]]:
    cache: dict[int, list[dict]] = {}
    resolved, empty = {}, []
    for t in themes:
        fragments = cache.setdefault(t["book"], client.fragments(t["book"]))
        paths, crumbs = anchor_hits(fragments, t["anchor"], excluded)
        resolved[t["id"]] = (paths, crumbs)
        if not paths:
            empty.append(t["id"])
    return resolved, empty


def run_search(client: Client, themes: list[dict], anchors: dict, names: Iterable[str],
               claims: bool) -> dict[str, dict]:
    report = {}
    for name in names:
        rows = []
        for t in themes:
            body, seconds = client.timed("/search", search_params(name, t, claims))
            hits = [(p["book_id"], p["path"], p.get("breadcrumb", ""))
                    for p in body.get("passages", [])]
            paths, crumbs = anchors[t["id"]]
            rows.append({"theme": t["id"], "rank": rank(hits, t["book"], paths),
                         "chapter": chapter_rank(hits, t["book"], crumbs),
                         "book_first": bool(hits) and hits[0][0] == t["book"],
                         "seconds": seconds, "status": body.get("http_status", 200)})
            print(f"  {name:10s} {t['id']:18s} rank={rows[-1]['rank']} "
                  f"{seconds:.2f}s", file=sys.stderr, flush=True)
        report[name] = {"summary": summarise(rows), "rows": rows}
    return report


def run_concepts(client: Client, themes: list[dict], anchors: dict,
                 show: bool) -> tuple[dict[str, dict], list[str]]:
    report, shown = {}, []
    for lang in ("pt", "en"):
        rows = []
        for t in themes:
            keys = t["concept_keys"][lang]
            hit = concept_route_hit(t["book"], keys, anchors[t["id"]][0], client.get)
            rows.append({"theme": t["id"], **hit})
            if show:
                for key in keys:
                    body, seconds = client.timed("/concepts/search", {"q": key, "limit": 3})
                    found = ", ".join(
                        f"{c['label_en']} / {c.get('label_pt', '')} "
                        f"[{c.get('match', '?')} {c.get('score', float('nan')):.2f}]"
                        for c in body.get("concepts", [])) or "-"
                    shown.append(f"  {lang} {t['id']:18s} {key!r:28s} {seconds:.3f}s  {found}")
        report[lang] = {"hits": sum(r["hit"] for r in rows), "n": len(rows), "rows": rows}
    return report, shown


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:                                             # noqa: BLE001
        return "?"


def header(api: str, version: str | None, n: int) -> str:
    now = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    return (f"# Temas do canal pela HTTP — {now}, acervo {version}, commit {_commit()}, "
            f"API {api}\n"
            f"# n = {n} temas: um tema vale 5 pp, e a margem de amostragem é ±11 pp.\n"
            f"# trecho = o fragmento da âncora; capítulo = a divisão dela; "
            f"livro@1 = o 1º resultado é do livro-alvo; segundos = relógio do cliente.\n")


def render(search: dict, concepts: dict | None, shown: list[str], claims: bool) -> str:
    lines = []
    if search:
        suffix = " (claims=true)" if claims else ""
        lines.append(f"{'config':14s} trecho@1  @3   @8   MRR  | capítulo@8 | livro@1 |"
                     f" p50 s  p95 s{suffix}")
        for name, entry in search.items():
            s = entry["summary"]
            lines.append(f"{name:14s} {s['at1']:6.0%} {s['at3']:4.0%} {s['at8']:4.0%} "
                         f"{s['mrr']:5.2f} | {s['chapter8']:8.0%}   | {s['book1']:5.0%}   |"
                         f" {s['p50_s']:6.2f} {s['p95_s']:6.2f}")
        lines.append("")
        lines.append("por tema (posição do trecho no top-8):")
        names = list(search)
        for i, row in enumerate(search[names[0]]["rows"]):
            cells = " ".join(f"{n}={search[n]['rows'][i]['rank']}" for n in names)
            lines.append(f"  {row['theme']:18s} {cells}")
    if concepts:
        if lines:
            lines.append("")
        for lang, entry in concepts.items():
            lines.append(f"rota por conceito (chaves {lang}): {entry['hits']}/{entry['n']}")
        lines.append("por tema (pt / en): conceitos visitados")
        for pt, en in zip(concepts["pt"]["rows"], concepts["en"]["rows"]):
            lines.append(f"  {pt['theme']:18s} {'HIT ' if pt['hit'] else 'miss'} / "
                         f"{'HIT ' if en['hit'] else 'miss'} | pt: {', '.join(pt['concepts'][:6])}"
                         f" | en: {', '.join(en['concepts'][:6])}")
    if shown:
        lines.append("")
        lines.append("os 3 primeiros conceitos por chave (match, score):")
        lines.extend(shown)
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure the theme gold set over HTTP.")
    parser.add_argument("--api", default=None, help="default http://127.0.0.1:API_PORT")
    parser.add_argument("--rerank", action="store_true", help="the rerank configurations")
    parser.add_argument("--only", default=None, help="comma-separated configuration names")
    parser.add_argument("--claims", action="store_true", help="claims=true on every search")
    parser.add_argument("--concepts-only", action="store_true", help="only the concept route")
    parser.add_argument("--show-concepts", action="store_true",
                        help="print the top-3 concepts of every key")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    parser.add_argument("--timeout", type=float, default=600.0, help="seconds per request")
    parser.add_argument("--out", default=None, help="also write the report here (UTF-8)")
    parser.add_argument("--append", action="store_true", help="append to --out")
    args = parser.parse_args(argv)

    from infrastructure.config.settings import settings
    version = settings().acervo_version
    api = args.api or f"http://127.0.0.1:{settings().api_port}"
    client = Client(api, args.timeout)

    try:
        health = client.get("/health")
    except Exception as exc:                                      # noqa: BLE001
        print(f"{api}: {exc}", file=sys.stderr)
        return 2
    served = (health.get("acervo") or {}).get("version")
    if served != version:
        print(f"{api} serves acervo {served!r}, not {version!r}: point --api at the "
              f"process of this version (API_PORT), or set ACERVO_VERSION.", file=sys.stderr)
        return 2

    themes, excluded = load_themes()
    anchors, empty = resolve_anchors(client, themes, excluded)
    if empty:
        print(f"anchors that resolve to no fragment (the corpus changed): "
              f"{', '.join(empty)}", file=sys.stderr)
        return 1

    pool = RERANK_CONFIGS if args.rerank else CONFIGS
    names = list(pool)
    if args.only:
        wanted = [n.strip() for n in args.only.split(",") if n.strip()]
        unknown = [n for n in wanted if n not in {**CONFIGS, **RERANK_CONFIGS}]
        if unknown:
            print(f"unknown configuration(s): {unknown}", file=sys.stderr)
            return 2
        names = wanted

    search = {} if args.concepts_only else run_search(client, themes, anchors, names, args.claims)
    concepts, shown = (None, [])
    if args.concepts_only or not (args.rerank or args.only):
        concepts, shown = run_concepts(client, themes, anchors, args.show_concepts)

    if args.json:
        text = json.dumps({"version": version, "api": api, "search": search,
                           "concepts": concepts, "shown": shown},
                          ensure_ascii=False, indent=2) + "\n"
    else:
        text = header(api, version, len(themes)) + render(search, concepts, shown, args.claims)
    print(text, end="")
    if args.out:
        mode = "a" if args.append else "w"
        with open(args.out, mode, encoding="utf-8", newline="\n") as out:
            if args.append:
                out.write("\n")
            out.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
