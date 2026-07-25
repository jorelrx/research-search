# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

A Python package, `gutendex_pro/`, that fetches public-domain books from the
[Gutendex API](https://gutendex.com/books) + Project Gutenberg (HTML `-h.zip` /
`-h.htm`) and parses them into a **standardized, JSON-serializable hierarchy that is
the same no matter how the source book was authored**. It is "version 4" of an
evolving tool (the docstring calls it *Versão 4*); earlier generations are not present
in this repo. It was originally a single `gutendex_pro.py` script and was split into
this package (see `docs/superpowers/`); behavior is byte-for-byte identical.

Code, comments, docstrings, identifiers, and CLI help are all in **Portuguese** —
match that when editing. The package is dependency-light (only `requests` +
`beautifulsoup4` + `lxml`); do not add dependencies without confirming.

### Package layout (`gutendex_pro/`)

Modules by responsibility, built bottom-up by dependency (each imports only from those
above it):

- `modelos.py` — all dataclasses (the JSON contract) + `_No` + `NOMES_NIVEL`. Includes
  `Marca` (in-text event) and the rich `Paragrafo` payload (`linhas`/`itens`/`celulas`/
  `marcas`).
- `texto.py` — label/text parsing (`romano_para_int`, `sem_acento`, `analisar_titulo`,
  `classificar_papel`, the `RE_*`/`ORDINAIS` families). Leaf: stdlib only.
- `html_util.py` — HTML utilities: `extrair_html_do_zip`, tag-text helpers
  (`_texto`/`_texto_com_marcas`/`_classes`/`_epub_type`/`_tipo_paragrafo`/`_ancora_de`/
  `_paragrafo_de`), verse/pre/list/table extraction (`_eh_container_verso`/`_linhas_de`/
  `_itens_de`/`_celulas_de`), `_headings_reais`, boilerplate removal, and the shared
  tag-set constants `HEADINGS`/`BLOCOS_CONTEUDO`/`TAGS_INLINE`/`SELETORES_BOILERPLATE`.
- `metadados.py` — `extrair_metadados_header`.
- `indice.py` — `extrair_indice` + `_indice_inverte_headings` and TOC-row helpers.
- `estrategias.py` — the segmentation cascade (`_estrategia_indice`,
  `_construir_por_headings`, `_reconciliar_com_indice`, `_estrategia_containers`,
  `_estrategia_pseudo`, `_estrategia_separadores`, …).
- `normalizar.py` — `normalizar` (V4) + the `_para_*`/`_preencher`/`_no_sintetico` builders.
- `modelos_v5.py` — V5 contract: `Divisao` (recursive) + `LivroV5`.
- `normalizar_v5.py` — `normalizar_v5`: collapses the `_No` tree into the single
  recursive `Divisao` list, with `papel`/`origem`/`confianca` **per node**.
- `parser.py` — `_parsear_estrutura` (shared pipeline → `_No` tree) feeding **two
  separately-callable entrypoints**: `parsear_html` (V4) and `parsear_html_v5` (V5);
  plus `coletar_notas`(`_v5`), `calcular_estatisticas`(`_v5`), `calcular_confianca`.
- `cliente.py` — `GutendexClient` (API paging + `.cache_gutendex/` cache + ZIP→HTM
  fallback); `obter`/`montar_livro` (V4) and `obter_v5`/`montar_livro_v5` (V5).
- `cli.py` / `__main__.py` — `main` + `python -m gutendex_pro` entrypoint (`--v5` flag).
- `__init__.py` — public API: `GutendexClient`, `Livro`, `LivroV5`, `Divisao`,
  `parsear_html`, `parsear_html_v5`.

**Cross-module helpers are imported explicitly by name** (no `import *`), even the
`_privados` (the `_` prefix marks "internal to the package"). `_headings_reais` and the
shared tag-set constants live in `html_util.py` so `indice` and `estrategias` share them
without a circular import.

## Commands

No build, test, or lint config exists. Run the package as a module:

```bash
pip install requests beautifulsoup4 lxml

python -m gutendex_pro --id 1497 --arvore            # print the tree
python -m gutendex_pro 1497 --arvore                 # positional id also works
python -m gutendex_pro "dom casmurro" --idioma pt --json saida.json
python -m gutendex_pro --id 11 --trechos 2           # 2 sample paragraphs per node in the tree
python -m gutendex_pro "alice" --sem-cache           # bypass disk cache
python -m gutendex_pro --id 55201 --v5 --arvore      # V5 recursive `divisoes[]` contract
```

- The positional `referencia` is treated as a Gutenberg **id** if it is all digits,
  otherwise as a **search term**. `--id` forces id mode.
- Downloads are cached in `.cache_gutendex/` (`{id}-h.html`); `--sem-cache` bypasses it.
- Importable too: `from gutendex_pro import GutendexClient; livro = GutendexClient().obter("dom casmurro")`.

**Snapshot regression harness** (offline; no API/network — parses the cached HTMLs):

```bash
python tools/snapshot.py            # compare against tests/snapshots/{v4,v5}/ (exit !=0 on diff)
python tools/snapshot.py --update   # (re)write baselines after an intended change
```

The 8 cached books cover the 5 observed HTML families (see `docs/modelo_estruturado_v5.md`).
It freezes **both** contracts (`tests/snapshots/v4/` and `.../v5/`), so a V4 diff is an
unintended regression while a V5 diff is expected when V5 heuristics change. Run it
before/after any heuristic change; only `--update` when the diff is expected.

## Two output contracts (V4 and V5), called separately

The pipeline runs once (`_parsear_estrutura` → recursive `_No` tree); **two builders
consume it, invoked independently**:

- **V4** (`parsear_html` / `obter` / no flag) — the fixed 4-level tree below. Unchanged;
  byte-for-byte stable (guarded by `tests/snapshots/v4/`).
- **V5** (`parsear_html_v5` / `obter_v5` / `--v5`) — a single recursive `divisoes[]`
  list (`Divisao`, free depth). pre/corpo/pós are **derived from each node's `papel`**,
  not separate lists. Each node adds `tipo` (capitulo|parte|livro|poema|carta… inferred
  from the label via `tipo_de_divisao`), `origem` (provenance), and a **per-node
  `confianca`**. `_validar_sequencia` drops confidence + warns on gaps in sibling
  `numero_detectado` (a missing division). Both contracts share the same rich
  `Paragrafo`/`Marca`/`NotaRodape` payloads described below.

### V4 output contract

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

**Rich `Paragrafo` payload (zero-loss).** Beyond `texto` (plain, always present,
search-ready), a paragraph carries structure by `tipo`:
- `verso`/`pre` → `linhas[]` (poetry lines preserved; span-based poems in
  `div.poem>div.stanza>span` and `<br>`-separated `p.poem` no longer flatten; `<pre>`
  keeps indentation — see `_eh_container_verso`/`_linhas_de` in `html_util.py`).
- `lista` → `itens[]`; `tabela` → `celulas[][]`.
- `marcas[]` (`Marca`: `offset_palavra`, `tipo` = `nota|pagina|sidenote`, `valor`) —
  events that used to be silently dropped from `_texto`: footnote calls, printed page
  numbers (Stephanus/folio → canonical citation), and sidenotes/margin notes (their
  text is preserved). Emitted by `_texto_com_marcas`.

**`NotaRodape`** now carries `id`, `rotulo`, `texto`, and `referencias[]` — the
`caminho`s of the paragraphs whose `marcas` (`tipo=nota`) point at this note id, so a
note is **reinsertable** at its call sites (`coletar_notas` links call↔body via the
`FNanchor_X`↔`Footnote_X` pair).

**`diagnostico.cobertura_texto`** = `palavras_capturadas / palavras_miolo` (visible
words of the body after boilerplate + TOC removal). Below ~0.9 the parser appends a
warning — it is the guard that catches whole-block content loss (it flagged Voltairine
dropping every span-based poem: 88% → 99% after the fix).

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

## Parsing pipeline (`parsear_html`, in `parser.py`)

Each step names the module that owns it.

1. `extrair_metadados_header` (`metadados.py`) — bibliographic fields from
   `#pg-machine-header` (new HTML) or a `<pre>` header (legacy).
2. Strip boilerplate (`html_util.py`): `SELETORES_BOILERPLATE` CSS selectors, then
   `_remover_boilerplate_legado` (the `*** START/END OF … PROJECT GUTENBERG ***` markers).
3. `extrair_indice` (`indice.py`) — capture the published table of contents, then remove it from the
   tree. Handles three shapes: explicit TOC containers (`.toc`/`nav`/…), a **`<table>` or
   list that is a *sibling* of a TOC heading** (`<h4>INDICE</h4>` + following `<table>` —
   common in Gutenberg, often at the *end* of the book), and a "naked" link-heavy
   list/table. Per row (`<tr>`/`<li>`) it takes the first internal `href="#…"` as the
   anchor and the row text **minus page-number cells** as the title (so `I Do titulo` →
   title `Do titulo`, and `Analysis… Book I xvi` → drops `xvi`). Hierarchy from
   `<ul>/<ol>` nesting or `toc-level-N`; tables default flat.
4. **Strategy cascade (`estrategias.py`) — first that works wins, and it always returns
   something.** The
   index is consulted **first**, but only *guides* segmentation (`_estrategia_indice`)
   when the raw headings are untrustworthy: either **sparse** (`n_headings < 2`) or
   **inverted** (`_indice_inverte_headings` — all index anchors land on one heading level
   that sits *below* the shallowest level, e.g. chapter in `<h5>` with its title in an
   `<h4>` above it, as in Dom Casmurro). When headings are coherent (República: 44 real
   headings), they win and the index only confirms/corrects titles via anchor matching.
   `indice` → `headings` → `containers` (`div.chapter` etc., synthesizes headings) →
   `pseudo` (bold/centered paragraphs promoted) → `separadores` (`<hr>`) → `documento`
   (whole book = one chapter, never fails). Every inference is appended to
   `diagnostico.avisos`.
5. `normalizar` (`normalizar.py`) — collapse to the fixed 4-level contract: unwrap a single wrapper root,
   promote stray preamble paragraphs that precede real chapters to a front-matter
   division with forced `papel="rosto"` (title page → routed to `pre_textual`; see
   `_No.papel_forcado`), split into pre/corpo/pos by `papel`, and renumber `caminho`s
   (`_repropagar` fixes child paths). In index-guided mode `_estrategia_indice` also
   folds the leading title-page **headings** (book title, author, publisher) into that
   preamble so they land in `pre_textual` instead of vanishing.
6. `coletar_notas`, `calcular_estatisticas`, `calcular_confianca` (`parser.py`) — the
   confidence (0–1) is a function of which strategy won plus index-match rate minus a
   synthetic-node penalty.

Synthetic headings are tagged `data-sintetico="1"` so `_headings_reais` (`html_util.py`)
ignores them.

## Diagnostics

`livro.diagnostico` carries `estrategia`, `confianca`, `niveis_html`, index-match
counts, `nos_sinteticos`, and a human-readable `avisos[]` trail explaining every
inference the parser made. The CLI prints stats + all `avisos` after every run — read
them to understand why a given book parsed the way it did.

## Acervo semântico (research / search)

On top of `gutendex_pro/` the repository also has an **acervo semântico** (semantic
library) layer, built at the repo root as three independently-executable packages:
`infra`, `research`, `search`, plus a shared `comum/` module. This layer is **not**
Portuguese-package-name-exempt in its internals — only the package names themselves
(`research`, `search`, `infra`) are English (the commands the user asked for);
everything inside them is Portuguese, same as the rest of the repo.

**End of dependency-light.** `gutendex_pro/` itself stays dependency-light (only
`requests` + `beautifulsoup4` + `lxml` — see above), but `requirements.txt` at the repo
root now also pulls in, for the acervo layer:

- `psycopg[binary]` — Postgres driver (`comum/postgres.py`): the relational store of
  record for books/divisions/fragments/notes.
- `qdrant-client` — Qdrant driver (`comum/qdrant.py`): vector store for dense+sparse
  embeddings, one point per fragment.
- `neo4j` — Neo4j driver (`comum/neo4j.py`): graph store for structural/entity
  relationships (constraints are created by `infra`; the graph itself stays empty in
  this plan — populated starting Plano 2).
- `FlagEmbedding` + `torch` — the `BAAI/bge-m3` embedding model (`comum/bge.py`):
  encodes dense (1024-dim, cosine) + sparse vectors in the same forward pass, for both
  documents (`research`) and queries (`search`).
- `openai` — generic LLM client, reserved for `comum/llm.py` (enrichment, Plano 3);
  unused by the fundação plan.
- `python-dotenv` — reads `.env` into `comum/config.py`, the single module authorized
  to read environment variables.

Fixed versions: `postgres:16`, `qdrant/qdrant:v1.12.4`, `neo4j:5.26` (see
`docker-compose.yml`).

**Three executable packages, one hard rule: `research` writes, `search` reads.**

- `python -m infra {start|stop|status|reset}` — brings the three databases up/down,
  applies the Postgres schema and Neo4j constraints, creates the Qdrant collections
  (`fragmentos`, `divisoes`, `entidades`). `reset` is destructive and requires typing
  `APAGAR` to confirm.
- `python -m research {descobrir|ingerir|listar|remover}` — the **only** layer that
  writes to the acervo. `descobrir` searches Gutendex (title/author **and**
  topic/shelf); `ingerir` parses via `gutendex_pro` (V5 contract), fragments,
  writes text to Postgres, then embeds+writes vectors to Qdrant, gated by a minimum
  text-coverage threshold (`COBERTURA_MINIMA`, default 90%, `--forcar` to bypass).
- `python -m search "<pergunta>"` — the **only** layer that reads to answer a
  question. No LLM involved: it fans out across retrieval strategies (dense + sparse
  in this plan; lexical/graph/structural in Plano 2), fuses with RRF, hydrates from
  Postgres, and prints/serializes passages. Its **only** write permission is appending
  unanswered questions to `dados/perguntas_sem_resposta.txt`
  (`search/lacuna.py`) — never to the acervo itself.

`research` and `search` never import from each other (acyclic dependency rule); both
import from `comum`, never the reverse.

**`gutendex_pro/` is unchanged and remains the sole source of book structure.** The
acervo layer never re-implements HTML parsing or segmentation — `research/fonte.py` is
the only bridge, calling `GutendexClient.obter_v5` and consuming the V5 `LivroV5`/
`Divisao` contract described above (recursive `divisoes[]`, `papel`/`tipo`/`origem`/
`confianca` per node, rich `Paragrafo`/`Marca`/`NotaRodape` payloads). Fragmentation,
storage, and search are all built downstream of that contract, not a replacement for
it.

Full design spec: `docs/superpowers/specs/2026-07-25-acervo-semantico-design.md`.
Implementation plan (task briefs + reports for this "acervo semântico — fundação"
milestone): `.superpowers/sdd/2026-07-25-acervo-fundacao/`. User-facing docs:
`README.md` (quickstart), `docs/COMO_USAR.md` (walkthrough), `docs/COMANDOS.md`
(command/flag reference).

## Conventions

- Portuguese identifiers, docstrings, and CLI help throughout — **do not translate to English**.
- Respect the package layout: put new code in the module that owns that responsibility,
  and import cross-module helpers explicitly by name (no `import *`). New dependencies
  break the dependency-light intent — confirm first.
- Keep the module dependency order acyclic (see Package layout). Shared HTML helpers and
  tag-set constants belong in `html_util.py` so lower modules don't import upward.
- Helper families to know: `romano_para_int`, `sem_acento`, the `RE_ORD`/`RE_NUM`/
  `ORDINAIS`/`RE_DIVISAO` label parsing (`texto.py`), and `GutendexClient` (`cliente.py`;
  API paging + `.cache_gutendex/` disk cache, with ZIP→HTM URL fallback in `obter_html`).
