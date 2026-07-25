"""Congela e compara snapshots do resultado de parsing dos HTMLs em .cache_gutendex/.

Roda 100% offline (usa parsear_html direto no cache, sem tocar na API). Serve de
rede de segurança: qualquer mudança de heurística que altere a saída aparece no diff.

Uso:
    python tools/snapshot.py --update      # (re)grava as baselines
    python tools/snapshot.py               # compara; sai !=0 se algo mudou
    python tools/snapshot.py --ids 11 1656 # subconjunto
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from gutendex_pro.parser import (parsear_html, parsear_html_v5,  # noqa: E402
                                 coletar_notas_v5)
from gutendex_pro.modelos_v5 import LivroV5  # noqa: E402

CACHE = RAIZ / ".cache_gutendex"
SNAP_DIR = RAIZ / "tests" / "snapshots"

# Descrição de cada família estrutural coberta pelo cache (só documentação).
FAMILIAS = {
    "11": "semântico moderno (div.chapter + p.poem)",
    "1656": "semântico raso (diálogo sem capítulos reais)",
    "2680": "semântico + notas div.footnote",
    "15877": "legado com âncoras FNanchor↔Footnote + TOC tabela",
    "52190": "aninhamento profundo h2→h5",
    "55752": "índice invertido (título h4 / capítulo h5)",
    "55201": "aparato crítico (sidenotes, Stephanus, smcap)",
    "43098": "coletânea heterogênea (poesia span-based)",
}


def ids_do_cache() -> List[str]:
    return sorted((p.stem.replace("-h", "") for p in CACHE.glob("*-h.html")),
                  key=lambda s: int(s) if s.isdigit() else s)


def parse_do_cache(livro_id: str) -> Dict[str, Any]:
    """Serializa só a parte estrutural do parse V4 (metadados vêm da API, irrelevantes)."""
    html = (CACHE / f"{livro_id}-h.html").read_text(encoding="utf-8")
    r = parsear_html(html)
    return {
        "indice_original": [asdict(e) for e in r["indice_original"]],
        "pre_textual": [asdict(c) for c in r["pre_textual"]],
        "capitulos": [asdict(c) for c in r["capitulos"]],
        "pos_textual": [asdict(c) for c in r["pos_textual"]],
        "diagnostico": asdict(r["diagnostico"]),
    }


def parse_do_cache_v5(livro_id: str) -> Dict[str, Any]:
    """Idem, contrato V5 (divisoes recursivas + notas ancoradas)."""
    html = (CACHE / f"{livro_id}-h.html").read_text(encoding="utf-8")
    r = parsear_html_v5(html)
    lv = LivroV5(id=int(livro_id) if livro_id.isdigit() else 0, titulo="")
    lv.divisoes = r["divisoes"]
    lv.notas_rodape = coletar_notas_v5(lv)
    return {
        "indice_original": [asdict(e) for e in r["indice_original"]],
        "divisoes": [asdict(d) for d in lv.divisoes],
        "notas_rodape": [asdict(n) for n in lv.notas_rodape],
        "diagnostico": asdict(r["diagnostico"]),
    }


def caminho_snap(livro_id: str, versao: str) -> Path:
    return SNAP_DIR / versao / f"{livro_id}.json"


def serializar(dados: Dict[str, Any]) -> str:
    return json.dumps(dados, ensure_ascii=False, indent=2, sort_keys=True)


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--update", action="store_true", help="(re)grava as baselines")
    ap.add_argument("--ids", nargs="*", help="subconjunto de ids (default: todos do cache)")
    args = ap.parse_args(argv)

    for fluxo in (sys.stdout, sys.stderr):     # árvore/avisos usam Unicode; força UTF-8
        reconfig = getattr(fluxo, "reconfigure", None)
        if reconfig is not None:
            try:
                reconfig(encoding="utf-8")
            except (ValueError, OSError):
                pass

    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    ids = args.ids or ids_do_cache()
    if not ids:
        print("nenhum HTML em .cache_gutendex/", file=sys.stderr)
        return 2

    versoes = {"v4": parse_do_cache, "v5": parse_do_cache_v5}
    divergentes: List[str] = []
    for versao, gerar in versoes.items():
        (SNAP_DIR / versao).mkdir(parents=True, exist_ok=True)
        for livro_id in ids:
            atual = serializar(gerar(livro_id))
            alvo = caminho_snap(livro_id, versao)
            fam = FAMILIAS.get(livro_id, "?")
            if args.update:
                alvo.write_text(atual, encoding="utf-8")
                print(f"  gravado {versao} {livro_id:>6}  [{fam}]")
                continue
            if not alvo.exists():
                print(f"  FALTA   {versao} {livro_id:>6}  (rode --update)")
                divergentes.append(f"{versao}/{livro_id}")
            elif alvo.read_text(encoding="utf-8") != atual:
                print(f"  DIFERE  {versao} {livro_id:>6}  [{fam}]")
                divergentes.append(f"{versao}/{livro_id}")
            else:
                print(f"  ok      {versao} {livro_id:>6}")

    if args.update:
        print(f"\n{2 * len(ids)} baselines gravadas em {SNAP_DIR}")
        return 0
    if divergentes:
        print(f"\n{len(divergentes)} divergência(s): {', '.join(divergentes)}")
        return 1
    print(f"\n{2 * len(ids)} snapshots conferem")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
