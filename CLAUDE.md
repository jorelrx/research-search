# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

A single standalone Python CLI script, `gutendex_pro.py`, that fetches public-domain
books from the [Gutendex API](https://gutendex.com/books) + Project Gutenberg (HTML
`-h.zip` / `-h.htm`) and parses them into a **standardized, JSON-serializable
hierarchy that is the same no matter how the source book was authored**. It is
"version 4" of an evolving tool (the docstring calls it *Versão 4*); earlier
generations are not present in this repo.

Code, comments, docstrings, identifiers, and CLI help are all in **Portuguese** —
match that when editing. The file is intentionally single-file and dependency-light
(only `requests` + `beautifulsoup4` + `lxml`); do not extract shared modules or add
dependencies without confirming.

## Commands

No build, test, or lint config exists. Run the script directly:

```bash
pip install requests beautifulsoup4 lxml

python gutendex_pro.py --id 1497 --arvore            # print the tree
python gutendex_pro.py 1497 --arvore                 # positional id also works
python gutendex_pro.py "dom casmurro" --idioma pt --json saida.json
python gutendex_pro.py --id 11 --trechos 2           # 2 sample paragraphs per node in the tree
python gutendex_pro.py "alice" --sem-cache           # bypass disk cache
```

- The positional `referencia` is treated as a Gutenberg **id** if it is all digits,
  otherwise as a **search term**. `--id` forces id mode.
- Downloads are cached in `.cache_gutendex/` (`{id}-h.html`); `--sem-cache` bypasses it.
- Importable too: `from gutendex_pro import GutendexClient; livro = GutendexClient().obter("dom casmurro")`.

## Output contract (the whole point of the script)

Every book — regardless of how its HTML was structured — normalizes to the **same**
shape (`Livro` dataclass, serialized via `asdict`):

- `indice_original[]` — the book's own table of contents (title + anchor + level).
- `pre_textual[Capitulo]` — preface, dedication, introduction, epigraph… (before the body).
- `capitulos[Capitulo]` — the body/miolo.
- `pos_textual[Capitulo]` — appendix, notes, glossary, index… (after the body).
- `notas_rodape[]`, `diagnostico`, `estatisticas`.

Nesting is fixed and named: **Capítulo → Subcapítulo → Seção (→ recursive Subseção) →
Parágrafo** (`NOMES_NIVEL`). Every node carries a dotted `caminho` (`2.1`, paragraph
`2.1.p3`; pre/pos get `pre.`/`pos.` prefixes). Pre/pos-textual nodes are `Capitulo`
objects too — the split is by semantic `papel`, not by type.

**The dataclass field names ARE the JSON schema** consumers depend on. Preserve them
when editing (`_Base` fields: `numero`, `caminho`, `titulo`, `rotulo`,
`numero_detectado`, `papel`, `ancora`, `sintetico`, `confirmado_pelo_indice`, …).

### Key semantic distinctions

- **Level is positional, never keyword-driven.** A node's depth (Capítulo vs
  Subcapítulo vs Seção) comes only from its rank in the tag/index tree. Detected
  `rotulo` / `numero_detectado` (parsed by `analisar_titulo`) are **informational
  only** and never move a node.
- **`papel`** (`classificar_papel`) is the semantic role — `conteudo`, `prefacio`,
  `introducao`, `apendice`, `notas`, `glossario`, `indice_remissivo`, etc. It, plus
  position relative to the body, decides pre/corpo/pos placement in `normalizar`.
- **`sintetico`** marks headings the parser invented (a node with no real title).
- **`confirmado_pelo_indice`** marks nodes whose title was verified against the book's
  own index by matching anchors.

## Parsing pipeline (`parsear_html`)

1. `extrair_metadados_header` — bibliographic fields from `#pg-machine-header` (new
   HTML) or a `<pre>` header (legacy).
2. Strip boilerplate: `SELETORES_BOILERPLATE` CSS selectors, then
   `_remover_boilerplate_legado` (the `*** START/END OF … PROJECT GUTENBERG ***` markers).
3. `extrair_indice` — capture the published table of contents **with hierarchy** (from
   `<ul>/<ol>` nesting or `toc-level-N` classes), then remove it from the tree.
4. **Strategy cascade — first that works wins, and it always returns something.** The
   index competes with headings: it guides segmentation only when it is *richer* than
   the document's real headings (`n_headings < len(entradas_indice)`); otherwise
   headings win and the index only confirms/corrects titles.
   `indice` → `headings` → `containers` (`div.chapter` etc., synthesizes headings) →
   `pseudo` (bold/centered paragraphs promoted) → `separadores` (`<hr>`) → `documento`
   (whole book = one chapter, never fails). Every inference is appended to
   `diagnostico.avisos`.
5. `normalizar` — collapse to the fixed 4-level contract: unwrap a single wrapper root,
   promote stray preamble paragraphs to a `Preâmbulo`, split into pre/corpo/pos by
   `papel`, and renumber `caminho`s (`_repropagar` fixes child paths).
6. `coletar_notas`, `calcular_estatisticas`, `calcular_confianca` — the confidence
   (0–1) is a function of which strategy won plus index-match rate minus a synthetic-node
   penalty.

Synthetic headings are tagged `data-sintetico="1"` so `_headings_reais` ignores them.

## Diagnostics

`livro.diagnostico` carries `estrategia`, `confianca`, `niveis_html`, index-match
counts, `nos_sinteticos`, and a human-readable `avisos[]` trail explaining every
inference the parser made. The CLI prints stats + all `avisos` after every run — read
them to understand why a given book parsed the way it did.

## Conventions

- Portuguese identifiers, docstrings, and CLI help throughout — **do not translate to English**.
- Keep the script single-file and copy-pasteable; new shared code or new dependencies
  break that intent — confirm first.
- Helper families to know: `romano_para_int`, `sem_acento`, the `RE_ORD`/`RE_NUM`/
  `ORDINAIS`/`RE_DIVISAO` label parsing, and `GutendexClient` (API paging +
  `.cache_gutendex/` disk cache, with ZIP→HTM URL fallback in `obter_html`).
