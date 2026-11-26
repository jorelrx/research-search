# Mente de conhecimento — Fase 4a: o lado da API que a Fase 4 precisa — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** O forge passa a achar conceitos pela palavra em português e pelo sentido, a receber as afirmações (`speaker`, `stance`, `quote`) junto de cada passagem, e a usar o rerank dentro do seu timeout de 30 s — com um gabarito de temas do canal que mede cada uma dessas mudanças pela HTTP.

**Architecture:** Primeiro a régua: os 20 temas do estudo de 2026-11-25 viram gabarito versionado (`tests/gold/themes/themes.json`) e ferramenta (`tools/evaluate_themes.py`), e tudo o que vem depois é medido nela. Depois, quatro consertos de leitura, todos sem LLM: `/concepts/search` em três camadas (igualdade de rótulo em inglês **e** português, alias, e vizinhança densa nos vetores de rótulo que já existem em `concepts_<versão>`), as afirmações do fragmento em `/search` e na rota de citação (uma consulta por pedido, só Postgres), o rerank medido e acelerado na CPU, e um aquecimento no lifespan. Por fim, dois consertos de dado derivado: uma segunda passada da resolução de conceitos (pares com `label_pt` idêntico) e a unificação dos nomes de quem fala, ambos recomputáveis.

**Tech Stack:** Python 3.12, FastAPI, Postgres 18 (psycopg 3), Qdrant 1.19, BGE-M3 (`infrastructure/embeddings/bge_m3.py`), `BAAI/bge-reranker-v2-m3` via `transformers` 5.15 (`infrastructure/embeddings/bge_reranker.py`), torch 2.13 **CPU** (`2.13.0+cpu`), pytest (`-m live` para os testes que precisam dos bancos).

**Spec:** `docs/superpowers/specs/2026-11-20-mente-de-conhecimento-design.md` (6.2, 6.4 — "`GET /search` + as afirmações do fragmento", 7 "Fase 4"). Medições que motivam cada task: `docs/medicoes/2026-11-25-forge-como-usar-o-research.md` (R2, R3, R4, R7) e `docs/medicoes/2026-11-25-prod-vs-dev.md` (pontos negativos 1, 2, 5, 6, 7, 10).

## Estado de partida (2026-11-25)

- Acervo **1.1.0** na porta **8001** (29 livros, 9.398 conceitos, 22.726 afirmações em 3.505 fragmentos, 268 relações), servido por um processo em segundo plano **deste checkout**. A **1.0.1** na porta **8000** é do forge.
- Suíte offline: `1187 passed, 111 deselected`.
- `concepts_v1_1_0` no Qdrant tem **10.092 pontos para 9.398 conceitos**: os 694 a mais são de conceitos fundidos depois do último `sync`. Os vetores de rótulo só são sincronizados dentro de `ResolveConcepts`; conceitos criados depois disso não têm ponto. `concept_merge.into_id` é sempre um conceito vivo (a fusão em cadeia reaponta as linhas anteriores), mas linhas fundidas antes da coluna `from_id` têm `from_id IS NULL` e não dizem de qual id vieram.
- `fragment_concept` e `claim_concept` não têm índice por `concept_id` (as chaves primárias começam por outra coluna), e `_CONCEPT_SELECT` faz duas contagens correlacionadas por conceito.
- `RERANK_CANDIDATES` vale **40** em `settings.py` (o CLAUDE.md ainda diz 16: está velho). São 40 pares de até 1024 tokens por pedido, em fp32, na CPU — é o que leva 58–73 s. `tools/evaluate.py --rerank` guarda os scores em `.cache_evaluation/rerank.json` com chave só de pergunta e texto (`CachingReranker._key`), e `--refresh` não limpa esse cache.
- `torch.cuda.is_available()` é `False`, `torch_directml` não está instalado, `torch.get_num_threads()` = 8 de 16 CPUs lógicas.
- `PRELOAD_RERANKER=true` hoje só **constrói** o `BgeReranker`; o modelo continua carregando no primeiro `rerank=true` (`_load_model` é preguiçoso). E `/health` diz `embedder: loaded` sempre que existe um container, carregado ou não.
- `GET /fragments` filtra sempre `indexable`; a 1.1.0 tem 32 fragmentos não indexáveis.
- `openapi.json` versionado está velho: sem `/concepts/search`, sem `claims`, com o `summary` antigo.
- Chave de conceito: `concept_key` (Python) contra `lower(unaccent(...))` do Postgres, comparados em todos os 45.327 rótulos e aliases da 1.1.0: **2 diferem** ("Kinæsthetic imagery", "Delbœuf": ligaduras), e `ß` também diverge. Por isso a chave do `label_pt` é calculada em Python e guardada (Task 2), não derivada em SQL.
- Rótulos `label_pt` idênticos entre conceitos distintos: 50 grupos, 100 conceitos ("vontade": Will e Volition). Nomes de quem fala: 626 distintos; variantes medidas — "Friedrich Nietzsche" 607 / "Friedrich Wilhelm Nietzsche" 168 (o catálogo do 4363 diz "Nietzsche, Friedrich Wilhelm"), "Jonathan Edwards" 236 / "Edwards" 20, "Fechner" 21 / "Gustav Theodor Fechner" 8 / "Gustav Fechner" 7 / "G. T. Fechner" 2 / "Volkmann e Fechner" 3, "Wilhelm Wundt" 36 / "Wundt" 50.

## Contrato com o forge (o plano do forge é escrito contra isto — não mudar)

- `GET /search?...&claims=true` → `PassageOut.claims: list[{id: int, speaker: str, speaker_name: str, stance: str, quote: str, text_pt: str, concepts: list[{id: int, label_en: str, label_pt: str}]}] | null`. Lista vazia quando o fragmento não foi anotado; `null` quando `claims=false` (o padrão) ou quando a leitura das afirmações falhou (com um `warnings`).
- `GET /books/{id}/fragments/{path}?claims=true` → o mesmo campo `claims` no fragmento.
- `GET /concepts/search?q=&limit=` → `{"concepts": [ConceptOut + "match": str + "score": float], "warnings": [str]}`. Os campos de `ConceptOut` (`id`, `label_en`, `label_pt`, `aliases`, `books`, `claims`) continuam; `match` ∈ `"label" | "alias" | "vector"`; `warnings` é aditivo (vazio no caso normal).
- `GET /concepts/{id}/positions` e `/debate`: mesma forma de hoje (a Task 7 só muda o **valor** de `author` quando dois nomes são a mesma pessoa).

## Global Constraints

- **Nunca escrever no acervo 1.0.1 nem na porta 8000.** No máximo um `GET`. Nenhum teste, ferramenta ou passo deste plano aponta para ela. O processo da 8000 roda código deste checkout: ele só pega o código novo se alguém o reiniciar, e este plano não o reinicia.
- **Nunca `acervo infra reset`, nunca `docker compose down`.** Schema novo se aplica só ao database da versão com `.venv\Scripts\python.exe -c "from infrastructure.provisioning.schema import apply_postgres_schema; apply_postgres_schema()"` (com `ACERVO_VERSION` **não** definida, para valer a 1.1.0).
- **Testes live que escrevem rodam na instância de teste, nunca na 1.1.0** (AGENTS.md: "usar uma instância de teste, pois há testes que gravam e removem registros"). Os testes novos que gravam usam a fixture `isolated_instance` (Task 2) e ficam em `tests/test_concepts_isolated_live.py`; contra a 1.1.0 eles se **pulam**. Testes live só de leitura (os que leem 56852, 57628, a coleção inteira) rodam contra a 1.1.0. `tests/test_mind_derivable_live.py` reescreve o grafo derivado da 1.1.0 e **não** roda neste plano.
- **D1:** nenhuma LLM na busca nem nas rotas de leitura. Codificar a pergunta com o BGE-M3 no momento da leitura é permitido (`/search` já faz); chamar modelo gerativo, não. Os dois únicos passos com cota estão marcados **QUOTA** e pedem a autorização do usuário antes.
- **Schema só aditivo:** `ADD COLUMN IF NOT EXISTS`, `CREATE INDEX IF NOT EXISTS`; `schema_version` continua `'5.0'`; `ACERVO_VERSION` não sobe.
- **Derivado continua derivado:** a unificação de nomes e os vetores de rótulo são recomputáveis do Postgres; nenhuma tabela nova guarda decisão que não se reproduza.
- Nenhum teste chama gutendex.com ou gutenberg.org (`tests/conftest.py::no_external_calls`).
- Regra de dependência: `domain/` só stdlib; `application/` importa só `domain` e `shared`; `tests/test_dependency_rule.py` e `tests/test_stores.py` passam em toda task.
- Identificadores, docstrings e comentários em inglês; prosa de docs em português.
- **Shell:** todo comando deste plano é **PowerShell**, salvo os marcados **(Git Bash)**. Em PowerShell, `curl` é alias de `Invoke-WebRequest`: usar sempre `curl.exe`. Ferramentas que gravam medição recebem `--out <arquivo>` (UTF-8); a saída de `tools/evaluate.py` vai por `| Out-File -Encoding utf8`.
- **Suíte offline, ao fim de toda task:** `.venv\Scripts\python.exe -m pytest -q` → Expected: `N passed` com N ≥ 1187 mais os testes novos, `0 failed`.
- Commits no branch `feat/mente-de-conhecimento`, mensagem terminando com `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

### Procedimento: reiniciar a 8001

Necessário quando um passo diz **(reinicia a 8001)**. Antes, `curl.exe -s "http://127.0.0.1:8001/jobs?limit=5"`: se houver job `running` ou `queued`, esperar ou avisar o usuário (um job interrompido volta à fila, mas um `annotate` em andamento gasta cota de novo ao recomeçar o lote).

```powershell
$p = (Get-NetTCPConnection -LocalPort 8001 -State Listen).OwningProcess   # conferir que é o PID da 8001, não o da 8000
Stop-Process -Id $p
Remove-Item Env:ACERVO_VERSION -ErrorAction SilentlyContinue               # vale a 1.1.0 do código; API_PORT=8001 vem do .env
Start-Process -WindowStyle Hidden -FilePath .venv\Scripts\acervo-api.exe `
  -RedirectStandardOutput dados\acervo-api-8001.log -RedirectStandardError dados\acervo-api-8001.err
```

Pronto quando `curl.exe -s http://127.0.0.1:8001/health` disser `"version":"1.1.0"` e `"worker":"running"`.

**Teste que sobe um lifespan da 1.1.0** (`tests/test_api_live.py`): exige a 8001 **parada** durante o teste — com ela de pé o processo do teste não pega o advisory lock da versão, fica standby, e `"worker": "running"` falha por desenho. Sequência: fila vazia (`/jobs`) → `Stop-Process` acima → o teste → `Start-Process` acima.

### Procedimento: instância de teste (`0.0.98`)

```powershell
$env:ACERVO_VERSION = '0.0.98'
.venv\Scripts\python.exe tools\test_instance.py up      # provision(): database acervo_v0_0_98, schema, coleções *_v0_0_98
.venv\Scripts\python.exe -m pytest -q -m live tests\test_concepts_isolated_live.py
.venv\Scripts\python.exe tools\test_instance.py down    # DROP DATABASE ... WITH (FORCE), as coleções e os nós v='0.0.98'
Remove-Item Env:ACERVO_VERSION
```

`tools/test_instance.py` (Task 2) recusa, com saída 2, qualquer versão que não comece por `0.0.` — `1.0`, `1.0.1` e `1.1.0` nunca são criadas nem apagadas por ela.

## Review Focus

- **Vetor de rótulo de um conceito que já não existe** (694 pontos órfãos hoje), inclusive ocupando todo o topo da vizinhança: o id fundido vira o sobrevivente, o id sem rastro é descartado, a busca pede a próxima página até ter `vector_limit` conceitos vivos, e o sobrevivente aparece uma vez só, com o melhor score. Testes na Task 2: `test_vector_hits_of_merged_or_deleted_concepts`, `test_stale_points_at_the_top_do_not_starve_the_shortlist`.
- **Qdrant fora, ou `concepts_<versão>` ausente, durante `/concepts/search`:** a camada léxica responde 200 com um `warnings`, nunca 503. Teste na Task 2: `test_vector_failure_degrades_to_lexical`.
- **Postgres falhando só na leitura das afirmações** em `/search?claims=true`: as passagens voltam, `claims` fica `null` (não `[]`, que diria "não anotado") e vem um `warnings`. Teste na Task 3: `test_claims_failure_degrades_to_a_warning`.
- **Lotes ordenados por tamanho no rerank:** os scores têm de voltar na ordem de entrada, ou o rerank reordena as passagens erradas em silêncio. Teste na Task 4: `test_scores_come_back_in_input_order`.
- **Nome que são duas pessoas ou sobrenome ambíguo** ("Volkmann e Fechner"; "Mill" com "John Stuart Mill" e "James Mill"), nas posições e no grafo: nada se funde. Testes na Task 7: `test_compound_and_ambiguous_names_stay_apart`, `test_ambiguous_and_compound_speakers_stay_separate_nodes`.

---

### Task 1: Gabarito de temas e `tools/evaluate_themes.py`

**Files:**
- Create: `tests/gold/themes/themes.json`, `tools/evaluate_themes.py`, `tests/test_evaluate_themes.py`, `docs/medicoes/2026-11-26-temas-linha-de-base.txt`
- Delete: `tools/themes_scratch_import/` (não versionado; o conteúdo útil vai para os arquivos acima)

**Interfaces:**
- Produces: `tests/gold/themes/themes.json`, um arquivo só:
  ```json
  {"source": "claude-draft", "acervo": "1.1.0",
   "excluded_sections": ["INDEX", "CONTENTS", "FOOTNOTES", "PARAGRAPHS WITH FIRST LINES"],
   "themes": [{"id": "morte-sono", "book": 1656, "anchor": "undisturbed even by dreams",
               "pt": "Por que não deveríamos ter medo da morte?",
               "en": "Death is either a deep sleep without dreams or a journey to another place, and neither is to be feared",
               "concept_keys": {"pt": ["morte", "medo da morte"], "en": ["death", "fear of death"]}}]}
  ```
  Os 20 temas, `book`, `anchor`, `pt` e `en` copiados **literalmente** de `tools/themes_scratch_import/themes.py`; `concept_keys.en` de `KEYS` em `concept_route.py`. **Nunca** `paths`/`breadcrumbs`: a âncora é resolvida em tempo de execução, então re-fragmentar não invalida o gabarito. `concept_keys.pt`, por id: morte-sono `["morte","medo da morte"]`, morte-pratica `["morte","filosofia"]`, saber-nao-saber `["ignorância","sabedoria"]`, raiva-outros `["raiva","paciência"]`, presente `["momento presente","presente"]`, retiro-interior `["tranquilidade","retiro"]`, opiniao-vizinho `["opinião alheia","os outros"]`, controle-estoico `["controle","poder"]`, habito `["hábito"]`, procrastinar `["procrastinação","vontade obstruída"]`, esforco-atencao `["atenção","esforço"]`, fe-abraao `["fé","abraão"]`, amor-escada `["amor","beleza"]`, metade-perdida `["amor","andrógino"]`, anel-giges `["justiça","anel de giges"]`, caverna `["alegoria da caverna","caverna"]`, individualidade `["individualidade"]`, liberdade-opiniao `["liberdade de opinião","liberdade de pensamento"]`, tempo-vivido `["duração","tempo"]`, livre-escolha `["livre-arbítrio","liberdade"]`.
- Produces (em `tools/evaluate_themes.py`):
  - `GOLD: Path`; `class ThemeError(ValueError)`; `load_themes(path: Path = GOLD) -> tuple[list[dict], list[str]]` — (temas, `excluded_sections`); levanta `ThemeError` para id repetido, campo faltando, `book` não inteiro, `concept_keys` sem `pt` ou sem `en`, ou um tema com `paths`.
  - `anchor_hits(fragments: list[dict], anchor: str, excluded: list[str]) -> tuple[set[str], set[str]]` — (`paths`, `breadcrumbs`) dos fragmentos cujo `normalise(text)` (`domain.annotation.anchor.normalise`) casa `\b<re.escape(normalise(anchor))>\b`, pulando aqueles cujo último segmento do `breadcrumb` (separado por `" › "`), em maiúsculas, está em `excluded` ou tem ≤ 1 caractere.
  - `rank(hits: list[tuple[int, str, str]], book: int, paths: set[str], depth: int = 8) -> int | None` e `chapter_rank(hits, book: int, breadcrumbs: set[str], depth: int = 8) -> int | None` — `hits` são `(book_id, path, breadcrumb)` na ordem devolvida; só conta o livro-alvo.
  - `summarise(rows: list[dict]) -> dict` — cada linha tem `rank`, `chapter`, `book_first: bool`, `seconds`; devolve `{"n", "at1", "at3", "at8", "mrr", "chapter8", "book1", "p50_s", "p95_s"}` (frações; MRR sobre o top-8; `seconds` é **relógio de parede do cliente**, do envio do pedido ao fim da leitura da resposta).
  - `concept_route_hit(book: int, keys: list[str], paths: set[str], get: Callable[[str, dict], dict]) -> dict` → `{"hit": bool, "concepts": [str]}`: por chave, `GET /concepts/search?q=<chave>&limit=3`; por conceito, `GET /concepts/{id}/positions?limit=500`; acerta quando alguma afirmação de um grupo com `book_id == book` tem `path` em `paths`.
  - `CONFIGS: dict[str, Callable[[dict], dict]]` — `"pt"`, `"en"`, `"pt+book"`, `"en+book"`; `RERANK_CONFIGS` — `"pt+rerank"`, `"en+rerank"`. Cada um devolve os parâmetros de `GET /search`, sempre com `top=8, excerpt=1`; `--claims` acrescenta `claims=true` a todos.
  - CLI: `python tools/evaluate_themes.py [--api URL] [--rerank] [--only a,b] [--claims] [--concepts-only] [--show-concepts] [--json] [--timeout 600] [--out ARQ] [--append]`. `--api` padrão `http://127.0.0.1:{settings().api_port}`. Sai com 2 se o `/health` servir outra versão que `settings().acervo_version` (a mesma recusa de `evaluate_annotations.py`), e com 1 nomeando o tema se alguma âncora resolver para zero fragmentos (corpus mudou). As âncoras se resolvem por `GET /fragments?book=<id>&limit=500` paginado. A rota por conceito roda com as chaves `pt` e com as `en`, em duas linhas. `--show-concepts` imprime, por chave, os 3 conceitos com `match` e `score`. `--out` grava o relatório em UTF-8 (`--append` acrescenta).

- [ ] **Step 1: Write the failing tests** (`tests/test_evaluate_themes.py`, offline)
  - `test_gold_file_loads_twenty_themes` — 20 temas, ids únicos, `concept_keys.pt` e `.en` não vazios em todos, `excluded_sections` com os 4 nomes.
  - `test_gold_stores_no_paths` — nenhum tema tem `paths` nem `breadcrumbs`; um arquivo temporário com `paths` levanta `ThemeError`.
  - `test_load_themes_rejects_duplicates`.
  - `test_anchor_hits_word_boundary_and_excluded_sections` — âncora `"den"` não casa `"golden"`, casa `"the den"`; fragmento sob `"Republic › INDEX"` é pulado; `"what his neighbour hath said"` casa um texto com aspas curvas normalizadas.
  - `test_rank_requires_the_target_book` — o mesmo `path` em outro livro não conta; acerto na posição 9 com `depth=8` → `None`.
  - `test_summarise_metrics` — ranks `[1, 3, None, 8]` → `at1 == 0.25`, `at3 == 0.5`, `at8 == 0.75`, `mrr == pytest.approx((1 + 1/3 + 1/8) / 4)`.
  - `test_concept_route_hit_uses_positions` — `get` falso: a chave devolve o conceito 7, as posições do 7 têm `(1656, "3.f22")` → `hit is True`; o mesmo path em `book_id` 1658 → `False`.
  - `test_claims_flag_reaches_every_config` — com `--claims`, os parâmetros de cada `CONFIGS[...]` têm `claims == "true"`.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest -q tests\test_evaluate_themes.py`
Expected: FAIL (`ModuleNotFoundError: evaluate_themes`)

- [ ] **Step 3: Implement** `themes.json` e `tools/evaluate_themes.py` (só `urllib`, como `evaluate_annotations.py`; importa `src` por `sys.path`).

- [ ] **Step 4: Run to verify they pass** — o mesmo comando → PASS; depois a suíte offline → `0 failed`.

- [ ] **Step 5: Apagar o rascunho.** `Remove-Item -Recurse tools\themes_scratch_import`. Expected: `git status --short` não lista mais `tools/themes_scratch_import/`.

- [ ] **Step 6: Linha de base (live, só leitura, 8001 de pé).**

Run: `.venv\Scripts\python.exe tools\evaluate_themes.py --out docs\medicoes\2026-11-26-temas-linha-de-base.txt` e, em segundo plano (20 × 2 × ~65 s ≈ 45 min), `.venv\Scripts\python.exe tools\evaluate_themes.py --rerank --only pt+rerank,en+rerank --out docs\medicoes\2026-11-26-temas-linha-de-base.txt --append`
Expected: cada número a ±1 tema do estudo de 2026-11-25 — `pt` 10%/45% (trecho@1/@8), `pt+book` 30%/85%, `en` 55%/85% e MRR 0,63, `en+book` 60%/90%, `en+rerank` 75%/90% e MRR 0,80, p50 do rerank ~60 s; rota por conceito com chaves `en` 12/20. A rota com chaves `pt` é número novo (esperado abaixo de 12: é o que a Task 2 conserta). Cabeçalho do arquivo em português dizendo data, versão, commit e a margem (±11 pp com n = 20).

- [ ] **Step 7: Commit** — `feat(tools): theme gold set and evaluate_themes, measured over HTTP`

---

### Task 2: `/concepts/search` — rótulo em inglês e português, alias, vizinhança densa

**Files:**
- Create: `src/domain/annotation/concept_search.py`, `src/application/annotation/search_concepts.py`, `tools/test_instance.py`, `tests/test_concept_search_domain.py`, `tests/test_search_concepts.py`, `tests/test_test_instance.py`, `tests/test_concepts_isolated_live.py` (live, instância de teste), `docs/medicoes/2026-11-26-busca-de-conceitos.txt`
- Modify: `src/domain/annotation/ports.py` (`ConceptLexicon`, `ConceptVectorIndex`), `src/infrastructure/persistence/postgres/schema.sql` (coluna `concept.label_pt_key` e índices), `src/infrastructure/persistence/postgres/repositories/annotation_repository.py` (grava `label_pt_key`; `backfill_label_pt_keys`), `src/infrastructure/provisioning/lifecycle.py` (`provision()` chama o backfill depois do schema), `src/infrastructure/persistence/postgres/repositories/concept_reader.py` (`lexical`, `canonical_many`, `concepts`; `search` sai), `src/infrastructure/persistence/qdrant/repositories/concept_vector_repository.py` (`nearest`), `src/infrastructure/config/settings.py`, `src/presentation/container.py` (campo `search_concepts`), `src/presentation/api/routers/concepts.py`, `src/presentation/api/schemas/concepts.py`, `tests/conftest.py` (fixture `isolated_instance`)
- Test: `tests/test_concepts_api.py`, `tests/test_concepts_live.py` (live, só leitura: o fixture `synthetic` e os dois testes dele **saem** daqui para o arquivo isolado), `tests/test_concept_vectors_live.py` (live; já usa coleção descartável)

**Interfaces:**
- Consumes: `concept_key` (`domain/annotation/anchor.py`), `EmbeddingModel.encode_query(text) -> tuple[DenseVector, SparseVector]` (`domain/embeddings/ports.py`), `evaluate_themes.py --concepts-only/--show-concepts` (Task 1).
- Produces (em `domain/annotation/concept_search.py`):
  - `MATCHES = ("label", "alias", "vector")`; `EXACT_LABEL, EXACT_ALIAS, PREFIX_LABEL, PREFIX_ALIAS = 1.0, 0.9, 0.5, 0.4`.
  - `class EmptyConceptQuery(ValueError)` — a pergunta não tem letra nem dígito.
  - `@dataclass(frozen=True) ConceptHit(concept_id: int, match: str, score: float)`.
  - `best_per_concept(hits: Iterable[ConceptHit]) -> dict[int, ConceptHit]` — maior score; empate: `label` > `alias` > `vector`.
  - `ordered(best: dict[int, ConceptHit], stats: dict[int, tuple[int, int]]) -> list[ConceptHit]` — `stats[id] = (books, claims)`; ordem `(-score, -books, -claims, id)`.
- Produces (em `ports.py`):
  - `ConceptLexicon(Protocol)`: `lexical(key: str, limit: int) -> list[ConceptHit]`; `canonical_many(ids: list[int]) -> dict[int, int]` (id vivo → ele mesmo; id em `concept_merge.from_id` → `into_id`; nem um nem outro, inclusive o fundido com `from_id IS NULL` → ausente); `concepts(ids: list[int]) -> dict[int, dict]` (os campos de `ConceptOut`).
  - `ConceptVectorIndex(Protocol)`: `nearest(vector: list[float], limit: int, min_score: float, offset: int = 0) -> list[tuple[int, float]]`.
- Produces: `SearchConcepts(lexicon: ConceptLexicon, vectors: ConceptVectorIndex, embedder: EmbeddingModel, min_score: float, vector_limit: int, max_pages: int = 5)` com `__call__(q: str, limit: int) -> tuple[list[dict], list[str]]` — (conceitos com `match` e `score`, avisos). `EmptyConceptQuery` quando `concept_key(q)` é vazio, **antes** de codificar.
- Settings: `concept_search_min_score` (`CONCEPT_SEARCH_MIN_SCORE`, ponto de partida 0.60, calibrado no Step 7), `concept_search_vector_limit` (`CONCEPT_SEARCH_VECTOR_LIMIT`, 20).
- Schema (aditivo): `ALTER TABLE concept ADD COLUMN IF NOT EXISTS label_pt_key TEXT;` (NULL = ainda não calculada); `CREATE INDEX IF NOT EXISTS concept_label_pt_key ON concept (label_pt_key text_pattern_ops)`; `concept_key_prefix ON concept (key text_pattern_ops)`; `concept_alias_key_prefix ON concept_alias (key text_pattern_ops)`; `concept_merge_key_prefix ON concept_merge (key text_pattern_ops)`; `fragment_concept_concept ON fragment_concept (concept_id, book_id)`; `claim_concept_concept ON claim_concept (concept_id)`. Os dois últimos servem também a `/positions`, `/debate` e `claims_for`.
- `label_pt_key = concept_key(label_pt)`, calculado **em Python**: `AnnotationRepository` o grava nos dois pontos que escrevem `label_pt` (o `UPDATE ... WHERE label_pt = ''` e o `INSERT ... ON CONFLICT DO UPDATE`); `AnnotationRepository.backfill_label_pt_keys() -> int` preenche as linhas com `label_pt_key IS NULL` em lotes e devolve quantas; `provision()` o chama depois de `apply_postgres_schema()`. O leitor usa `coalesce(label_pt_key, '')`.
- HTTP: o contrato da seção "Contrato com o forge". `ConceptMatchOut(ConceptOut)` com `match: str`, `score: float`; `ConceptSearchOut(concepts: list[ConceptMatchOut], warnings: list[str] = [])`. O router converte `EmptyConceptQuery` em **422** (`"q has no letter or digit to search for"`, a mensagem de hoje).
- Produces: `tools/test_instance.py up|down` (procedimento acima) e a fixture `isolated_instance` em `tests/conftest.py`: `TEST_VERSION = "0.0.98"`; chama `pytest.skip("needs ACERVO_VERSION=0.0.98 (tools/test_instance.py up)")` quando `settings().acervo_version != TEST_VERSION`.

`ConceptReader.lexical`: igualdade em `concept.key`, `concept.label_pt_key` e `concept_merge.key` (→ `into_id`) é `("label", EXACT_LABEL)`; igualdade em `concept_alias.key` é `("alias", EXACT_ALIAS)`; prefixo nos três primeiros é `("label", PREFIX_LABEL)`, em alias `("alias", PREFIX_ALIAS)`. Melhor linha por conceito numa CTE; as contagens (`books`, `claims`) por **um** `GROUP BY` sobre os ids candidatos (`concept_id = ANY(...)`), não por subconsulta correlacionada; ordem `score DESC, books DESC, claims DESC, id`, `LIMIT limit`.

`SearchConcepts`, nesta ordem: chave (vazia → `EmptyConceptQuery`) → `lexical(key, limit)` → `dense, _ = embedder.encode_query(q.strip())` → páginas de `nearest(dense, vector_limit, min_score, offset)`, cada uma passada por `canonical_many` (mapeia; descarta ausentes), até juntar `vector_limit` conceitos vivos distintos, ou uma página vir menor que `vector_limit`, ou `max_pages` páginas → `best_per_concept` da união → `concepts()` dos ids → `ordered` → corta em `limit`. Qualquer exceção em `encode_query`/`nearest` vira o aviso `"concepts: vector search unavailable: <primeira linha>"` e a busca segue só léxica. O `"sensação" → Free will` de hoje some porque prefixo de alias (0,4) fica abaixo de rótulo exato (1,0) e de vizinho denso (≥ `min_score`).

- [ ] **Step 1: Write the failing tests**
  - `tests/test_concept_search_domain.py::test_best_per_concept_keeps_the_highest_score` e `::test_ordered_breaks_ties_by_books_then_claims_then_id`.
  - `tests/test_search_concepts.py` (léxico e índice falsos; o embedder falso devolve a tupla `([0.1] * 1024, {})`, como o `BgeM3`):
    - `test_exact_label_pt_beats_alias_and_prefix` — "vontade": Will (`label`, 1,0, 3 livros), Volition (`label`, 1,0, 1 livro), Desire (`alias`, 0,9) → `[Will, Volition, Desire]`.
    - `test_vector_hits_fill_in_when_nothing_matches_literally` — léxico vazio, `nearest` → `[(5, 0.71)]` → um conceito com `match == "vector"`, `score == 0.71`; o índice recebeu a lista densa, não a tupla.
    - `test_vector_hits_of_merged_or_deleted_concepts` — `nearest` → `[(9, 0.8), (7, 0.7), (404, 0.9)]`, `canonical_many` → `{9: 7, 7: 7}` → um único conceito 7, `score == 0.8`; o 404 (inclusive o caso de fusão antiga com `from_id` nulo) some.
    - `test_stale_points_at_the_top_do_not_starve_the_shortlist` — `vector_limit=3`; a página `offset=0` só tem ids ausentes, a `offset=3` tem `[(11, .7), (12, .69), (13, .68)]` → os três voltam; uma página menor que 3 encerra; nunca mais de `max_pages` chamadas.
    - `test_vector_failure_degrades_to_lexical` — `nearest` levanta `ConnectionError` → as linhas léxicas voltam e `warnings[0].startswith("concepts: vector search unavailable")`.
    - `test_query_without_letters_is_refused_before_encoding` — `q="?!"` → `EmptyConceptQuery`, embedder nunca chamado.
    - `test_min_score_and_limit_reach_the_index` — a primeira chamada é `nearest(dense, 20, 0.6, 0)`; o resultado é cortado em `limit`.
  - `tests/test_concepts_api.py`: o container falso ganha `search_concepts`; `test_search_reports_match_and_score`, `test_search_passes_warnings_through`, `test_empty_query_is_422` (agora com `search_concepts` levantando `EmptyConceptQuery` para `q="?!"`); os testes de redirecionamento e de Neo4j fora continuam sem mudar de asserção.
  - `tests/test_test_instance.py::test_refuses_real_versions` — `up`/`down` com `1.0`, `1.0.1`, `1.1.0` saem com 2 sem abrir conexão.
  - `tests/test_concept_search_domain.py::test_label_pt_key_edge_cases` — `concept_key` de `"Straße"`, `"Kinæsthetic"`, `"Delbœuf"`, `"ﬁnal"`, `"  Ação  livre "`, `"Déjà vu"` — fixa o que o Python grava (o Postgres não é consultado).
  - live, instância de teste, `tests/test_concepts_isolated_live.py` (todos com `isolated_instance`; o fixture `synthetic` e `test_search_matches_alias_and_merged_label`/`test_merged_id_resolves_to_the_survivor` vêm de `test_concepts_live.py`, este passando a chamar `lexical`):
    - `test_label_pt_key_is_written_on_annotation` — `save_fragment` com `label_pt="ZZ Teste Duração 990021"` grava `label_pt_key == concept_key(...)`; o segundo caminho (rótulo já existente com `label_pt` vazio) também.
    - `test_backfill_fills_only_missing_keys` — `UPDATE concept SET label_pt_key = NULL` num conceito sintético → `backfill_label_pt_keys()` devolve ≥ 1 e a chave volta.
    - `test_label_pt_matches_exactly` — `lexical(concept_key("zz teste duracao 990021"), 5)[0]` é o sintético, `match == "label"`, `score == 1.0`.
    - `test_exact_label_beats_alias_of_another` — A tem alias igual ao `label_pt` de B → B primeiro.
  - live, só leitura, `tests/test_concepts_live.py::test_label_pt_keys_match_python_everywhere` — depois do backfill na 1.1.0, **toda** linha de `concept` tem `label_pt_key == concept_key(label_pt)` (comparação em Python sobre `SELECT id, label_pt, label_pt_key FROM concept`).
  - live `tests/test_concept_vectors_live.py::test_nearest_finds_a_label_from_a_query` — na coleção descartável do arquivo, depois de `sync` de "Duration — duração" e "Habit — hábito": `nearest(encode_query("duração vivida")[0], 3, 0.5)` começa pelo id de Duration.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest -q tests\test_concept_search_domain.py tests\test_search_concepts.py tests\test_concepts_api.py tests\test_test_instance.py`
Expected: FAIL (`ModuleNotFoundError: domain.annotation.concept_search`)

- [ ] **Step 3: Implement** domínio, portas, `SearchConcepts`, a coluna e os índices, a escrita e o backfill de `label_pt_key`, os três métodos do `ConceptReader`, `nearest`, settings, container, router, `tools/test_instance.py` e a fixture.

- [ ] **Step 4: Run to verify they pass** — a linha do Step 2, mais `.venv\Scripts\python.exe -m pytest -q tests\test_dependency_rule.py tests\test_stores.py` → PASS; suíte offline → `0 failed`.

- [ ] **Step 5: Testes que escrevem, na instância de teste.** O procedimento "instância de teste" com `tests\test_concepts_isolated_live.py`.
Expected: PASS; `tools\test_instance.py down` termina sem erro; `curl.exe -s http://127.0.0.1:6333/collections` não lista nenhuma coleção `*_v0_0_98`.

- [ ] **Step 6: Aplicar na 1.1.0 e conferir só lendo.** Com `ACERVO_VERSION` não definida: `.venv\Scripts\python.exe -c "from infrastructure.provisioning.schema import apply_postgres_schema; apply_postgres_schema(); from infrastructure.persistence.postgres.repositories.annotation_repository import AnnotationRepository; print(AnnotationRepository().backfill_label_pt_keys())"`, depois `.venv\Scripts\python.exe -m pytest -q -m live tests\test_concepts_live.py tests\test_concept_vectors_live.py`.
Expected: o backfill imprime 9398 (todo conceito; numa segunda execução, 0); os testes passam, `test_label_pt_keys_match_python_everywhere` incluído.

- [ ] **Step 7: Calibrar `CONCEPT_SEARCH_MIN_SCORE` e aceitar (reinicia a 8001).** `.venv\Scripts\python.exe tools\evaluate_themes.py --concepts-only --show-concepts --out docs\medicoes\2026-11-26-busca-de-conceitos.txt --append`, com `$env:CONCEPT_SEARCH_MIN_SCORE` em 0,55, 0,60 e 0,65 no `Start-Process` (reiniciar entre uma e outra). Escolher o menor valor em que nenhuma chave devolve, em 1º, um conceito que a pessoa lendo a saída julgue fora do tema. Medir também o pior caso e os órfãos:
  - `foreach ($q in 'a','s','sensação','vontade') { curl.exe -s -o NUL -w "$q %{time_total}`n" "http://127.0.0.1:8001/concepts/search?q=$q&limit=200" }`
  - quantos pontos de `concepts_v1_1_0` não são conceito vivo nem `from_id` de uma fusão (um script de leitura que faz `scroll` dos ids e um `SELECT` dos dois conjuntos).
Expected (aceitação): rota com chaves `pt` ≥ rota com chaves `en`; rota `en` ≥ 11/20 (linha de base 12, −1 tema de ruído); "procrastinação" → Procrastination em 1º, "vontade" → Will ou Volition em 1º, "sensação" → Sensation em 1º; p50 de `/concepts/search` ≤ 0,3 s e **cada** um dos quatro pedidos de pior caso ≤ 0,5 s. Gravar tudo, com a contagem de órfãos, no arquivo de medição, e o valor escolhido como default em `settings.py`, com comentário citando o arquivo.

- [ ] **Step 8: Commit** — `feat(concepts): search by English and Portuguese label, alias and label vector`

---

### Task 3: As afirmações do fragmento em `/search` e na rota de citação (spec 6.4, R2)

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/concept_reader.py` (`claims_for`), `src/presentation/api/schemas/concepts.py` (`ClaimOut`, `ClaimConceptOut`), `src/presentation/api/schemas/search.py` (`PassageOut.claims`, e a descrição de `SearchOut.took_ms`), `src/presentation/api/schemas/books.py` (`FragmentOut.claims`), `src/presentation/api/routers/search.py` (parâmetro `claims`), `src/presentation/api/routers/books.py` (parâmetro `claims` em `get_fragment`)
- Test: `tests/test_api_search.py`, `tests/test_api_books.py`, `tests/test_concepts_isolated_live.py` (live, instância de teste)
- Create: `docs/medicoes/2026-11-26-afirmacoes-na-leitura.txt`

**Interfaces:**
- Produces: `ConceptReader.claims_for(keys: list[tuple[int, str]]) -> dict[tuple[int, str], list[dict]]` — uma consulta, `claim` junto com `unnest(%s::int[], %s::text[]) AS k(book_id, path)` (índice `claim_fragment`), `LEFT JOIN claim_concept`/`concept`, `json_agg(... ORDER BY c.id) FILTER (WHERE c.id IS NOT NULL)` com `'[]'` quando não há conceito, `GROUP BY cl.id`, ordem `book_id, path, cl.id`. Só fragmentos com afirmação aparecem como chave. Cada item: `{"id", "speaker", "speaker_name", "stance", "quote", "text_pt", "concepts": [{"id", "label_en", "label_pt"}]}` — `speaker_name` como gravado (a unificação da Task 7 vale para o agrupamento, não para o registro).
- Produces: `ClaimConceptOut(id: int, label_en: str, label_pt: str = "")`, `ClaimOut(id: int, speaker: str, speaker_name: str = "", stance: str, quote: str, text_pt: str, concepts: list[ClaimConceptOut] = [])`; `PassageOut.claims: list[ClaimOut] | None = None` e `FragmentOut.claims: list[ClaimOut] | None = None`, com a descrição do contrato.
- HTTP: `GET /search?...&claims=true`, `GET /books/{id}/fragments/{path}?claims=true` (contrato acima). Só as passagens, nunca os vizinhos.
- **`took_ms` não muda de sentido:** continua medindo só o `SearchAcervo` (estratégias, fusão, hidratação, rerank), não a leitura das afirmações. A descrição do campo passa a dizer isso; o custo de `claims=true` se mede no relógio do cliente.

No router de busca: com `claims=true` e passagens, **uma** chamada `get_container(request).concepts.claims_for([...todas as passagens...])`; passagem sem chave no resultado recebe `[]`. Uma exceção ali deixa `claims=None` em todas e acrescenta `"claims: <primeira linha>"` a `warnings`; o status continua o da busca.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_api_search.py` (o `FakeSearch` de hoje; container falso com `concepts.claims_for` que grava as chamadas):
    - `test_claims_are_absent_unless_asked` — sem o parâmetro, a chave `claims` existe em toda passagem e vale `None`, e `claims_for` nunca é chamado (falha hoje: a chave não existe).
    - `test_claims_true_fetches_all_passages_in_one_call` — duas passagens; uma chamada com as duas chaves; a primeira recebe a afirmação com `concepts == [{"id": 7, "label_en": "Duration", "label_pt": "duração"}]`, a segunda (não anotada) `[]`.
    - `test_claims_failure_degrades_to_a_warning` — `claims_for` levanta `psycopg.OperationalError` → 200, `claims is None`, um `warnings` começando por `"claims:"`.
    - `test_claims_do_not_touch_neo4j` — com `neo4j.GraphDatabase.driver` trocado por um que levanta `ServiceUnavailable` (como `test_concept_routes_do_not_touch_neo4j`), `/search?claims=true` dá 200 **e** `passages[0]["claims"]` é a lista do fake (falha hoje: o campo não existe).
  - `tests/test_api_books.py::test_fragment_claims_only_when_asked` — sem o parâmetro `claims is None`; com `claims=true` a lista do fake; com fragmento não anotado `[]`.
  - live, instância de teste, `tests/test_concepts_isolated_live.py::test_claims_for_groups_by_fragment_in_one_query` — livro sintético 990_021 com `1.p1` (uma afirmação com dois conceitos, outra sem conceito) e `1.p2` sem anotação: `claims_for([(990021, "1.p1"), (990021, "1.p2")])` tem só a chave `1.p1`, duas afirmações em ordem de id, a primeira com os dois conceitos em ordem de id, a segunda com `concepts == []`; contando os `execute` (via `monkeypatch` de `connect`), exatamente 1.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest -q tests\test_api_search.py tests\test_api_books.py`
Expected: FAIL (`KeyError: 'claims'` / `AttributeError: claims_for`)

- [ ] **Step 3: Implement** `claims_for`, os dois schemas, a descrição de `took_ms` e os dois parâmetros.

- [ ] **Step 4: Run to verify they pass** — a linha do Step 2 → PASS; o procedimento "instância de teste" com `tests\test_concepts_isolated_live.py` → PASS; suíte offline → `0 failed`.

- [ ] **Step 5: Aceitar pela HTTP (reinicia a 8001).**
  - `curl.exe -s "http://127.0.0.1:8001/search?q=We+are+free+when+our+acts+spring+from+our+whole+personality&book=56852&top=3&claims=true"` e `curl.exe -s "http://127.0.0.1:8001/books/56852/fragments/<path do 1º>?claims=true&radius=0"`.
  - Custo, no relógio do cliente: `.venv\Scripts\python.exe tools\evaluate_themes.py --only en,en+book --out docs\medicoes\2026-11-26-afirmacoes-na-leitura.txt` e o mesmo com `--claims --append`.
Expected: as passagens do 56852 com `claims` preenchido (o livro está anotado); o mesmo `claims` nas duas rotas para o mesmo path; sem `claims=true` o campo é `null`; `p50_s` com `--claims` no máximo 0,05 s acima do sem, nas duas linhas, e as métricas de acerto idênticas.

- [ ] **Step 6: Commit** — `feat(api): claims of each passage on /search and on the citation route`

---

### Task 4: Rerank em segundos (R7)

Seguir `superpowers:systematic-debugging`: medir antes de mexer, uma variável por vez.

**Files:**
- Create: `tools/measure_rerank.py`, `tests/test_bge_reranker.py`, `docs/medicoes/2026-11-26-rerank-latencia.txt`
- Modify: `src/infrastructure/embeddings/bge_reranker.py`, `src/infrastructure/config/settings.py`, `tools/evaluate.py` (`CachingReranker`)
- Test: `tests/test_evaluation_cache.py`

**Interfaces:**
- Consumes: `evaluate_themes.load_themes`, `anchor_hits`, `rank` (Task 1).
- Produces: `BgeReranker(progress=None, *, max_length: int | None = None, batch: int | None = None, precision: str | None = None, threads: int | None = None, sort_by_length: bool = True)` — `None` lê de `settings()`. `score(question, texts) -> list[float]` continua com a mesma assinatura e os scores na ordem de `texts`. `BgeReranker.fingerprint -> str` — `sha1` de `json.dumps([model, max_length, precision, batch, sort_by_length])`.
- Produces: `rerank_fingerprint(s: Settings) -> str` em `bge_reranker.py` — o mesmo `sha1`, com os valores de `settings()` e mais `s.rerank_candidates`. `CachingReranker._key(question, text)` passa a ser `sha1(f"{rerank_fingerprint(settings())}\x00{question}\x00{text}")`: mudar modelo, comprimento, precisão, lote ou candidatos nunca reaproveita um score antigo.
- Settings novas: `rerank_max_length` (`RERANK_MAX_LENGTH`, hoje 1024), `rerank_batch` (`RERANK_BATCH`, hoje 8), `rerank_precision` (`RERANK_PRECISION` ∈ `fp32 | bf16 | int8`, hoje `fp32`; outro valor levanta `ValueError` no `Settings()`), `rerank_threads` (`RERANK_THREADS`, `0` = o padrão do torch). Os defaults finais, e talvez `RERANK_CANDIDATES`, saem do Step 7.
- `int8` = `torch.ao.quantization.quantize_dynamic(model, {torch.nn.Linear}, dtype=torch.qint8)`; `bf16` = `model.to(torch.bfloat16)`; `threads > 0` = `torch.set_num_threads(threads)` no carregamento (é global ao processo: vale também para o BGE-M3, e o Step 8 mede a busca sem rerank depois).
- `python tools/measure_rerank.py [--api URL] [--variants V0,V1,...] [--themes N] [--http] [--out ARQ]`: por tema, as `en` do gabarito, `GET /search?q=<en>&top=<candidatos>&excerpt=0` dá a lista que o cross-encoder veria (a mesma ordem fundida, sem rerank); por variante, um `BgeReranker` com os overrides, uma chamada de aquecimento, e então `score()` cronometrado por tema; imprime por variante `p50_s`, `p95_s`, trecho@1, trecho@8, MRR (âncora no top-8 reordenado) e concordância de top-1 com V0. `--http` cronometra também `GET /search?rerank=true` por tema, para separar o custo do modelo do custo do caminho da API.

Variantes mínimas: `V0` fp32/1024/lote 8/40 candidatos/**sem** ordenar (hoje); `V1` = V0 com 16 candidatos; `V2` max_length 512; `V3` bf16; `V4` int8; `V5` lotes ordenados por tamanho; `V6` threads 16. Depois, combinações das que ganharem.

- [ ] **Step 1: Registrar o hardware.** `.venv\Scripts\python.exe -c "import torch,os; print(torch.__version__, torch.cuda.is_available(), torch.get_num_threads(), os.cpu_count())"` e `Get-CimInstance Win32_VideoController | Select-Object Name`.
Expected: `2.13.0+cpu False 8 16` (medido ao escrever este plano) e o nome da GPU. **Decisão:** o torch do projeto é build de CPU e trocar de torch (CUDA/DirectML) muda a dependência de todo o projeto: fora deste plano. A meta se persegue na CPU; os dois fatos vão para o cabeçalho de `docs\medicoes\2026-11-26-rerank-latencia.txt`.

- [ ] **Step 2: Linha de base de qualidade, antes de mudar código.** Em segundo plano: `.venv\Scripts\python.exe tools\evaluate.py --rerank | Out-File -Encoding utf8 docs\medicoes\2026-11-26-rerank-latencia.txt` (reaproveita `.cache_evaluation/rerank.json`, que foi escrito com a configuração de hoje). A dos temas já está no arquivo da Task 1.

- [ ] **Step 3: Write the failing tests**
  - `tests/test_bge_reranker.py` (offline, tokenizer e modelo falsos atribuídos a `_tokenizer`/`_model`/`_torch`, sem baixar nada; tensores do torch de CPU instalado):
    - `test_scores_come_back_in_input_order` — 5 textos de tamanhos 30, 5, 50, 1, 20; o modelo falso dá `logit = len(texto)`; `batch=2`, `sort_by_length=True` → scores crescem exatamente como os tamanhos na ordem de entrada.
    - `test_batches_are_sorted_by_length` — o tokenizer falso grava os lotes: com `batch=2`, os lotes são `[50, 30]`, `[20, 5]`, `[1]`.
    - `test_overrides_and_settings_reach_the_tokenizer` — `max_length=512` chega ao tokenizer; sem override, `Settings()` com `RERANK_MAX_LENGTH=384` no ambiente (como em `tests/test_settings_neo4j.py`) chega.
    - `test_unknown_precision_is_refused` — `RERANK_PRECISION=fp8` → `ValueError` em `Settings()`.
    - `test_fingerprint_changes_with_each_setting` — mudar `max_length`, `precision`, `batch` ou o modelo muda `fingerprint`; repetir os mesmos valores não muda.
  - `tests/test_evaluation_cache.py::test_rerank_cache_key_follows_the_reranker_config` — `CachingReranker` sobre um `rerank.json` escrito com `RERANK_MAX_LENGTH=1024` e um modelo falso no lugar do `BgeReranker`: com 1024, `computed == 0`; com `RERANK_MAX_LENGTH=512` (ou `RERANK_CANDIDATES` diferente), as mesmas perguntas e textos recalculam (`computed > 0`).

- [ ] **Step 4: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest -q tests\test_bge_reranker.py tests\test_evaluation_cache.py`
Expected: FAIL (`TypeError: unexpected keyword argument 'batch'`; o cache reaproveita o score)

- [ ] **Step 5: Implement** os overrides, a ordenação por tamanho (ordenar índices pelo tamanho do texto, decrescente; devolver na ordem original), as três precisões, threads, `fingerprint`/`rerank_fingerprint`, a chave nova do `CachingReranker` e as settings; depois `tools/measure_rerank.py`. Rodar: `.venv\Scripts\python.exe -m pytest -q tests\test_bge_reranker.py tests\test_evaluation_cache.py tests\test_rerank.py` → PASS.

- [ ] **Step 6: Medir.** `.venv\Scripts\python.exe tools\measure_rerank.py --http --variants V0,V1,V2,V3,V4,V5,V6 --out docs\medicoes\2026-11-26-rerank-latencia.txt`, depois as combinações (só leitura na 8001). Se V0 dentro do processo for muito mais rápido que o `--http`, o tempo está no caminho da API e não no modelo: investigar ali (contenção de threads com o BGE-M3, threadpool do uvicorn) antes de mexer em precisão.

- [ ] **Step 7: Escolher.** **Regra:** a variante mais rápida cuja trecho@1 e MRR nos temas ficam a ≤ 1 tema de V0 e cuja concordância de top-1 com V0 é ≥ 90%. Os valores dela viram os defaults em `settings.py`, com comentário citando o arquivo; o comentário de `rerank_candidates` e o "16" do CLAUDE.md são corrigidos se o número mudar.

- [ ] **Step 8: Aceitar pela HTTP (reinicia a 8001).** `.venv\Scripts\python.exe tools\evaluate_themes.py --rerank --only en+rerank,pt+rerank --out docs\medicoes\2026-11-26-rerank-latencia.txt --append` e, em segundo plano, `.venv\Scripts\python.exe tools\evaluate.py --rerank | Out-File -Encoding utf8 -Append docs\medicoes\2026-11-26-rerank-latencia.txt` (com a chave nova, recalcula todo par com a configuração escolhida; a linha "new cross-encoder pairs scored" tem de ser > 0).
Expected: `p50_s ≤ 5.0` nas duas linhas de temas; `en+rerank` trecho@1 ≥ 70% e MRR ≥ 0,75 (linha de base 75% / 0,80, n = 20); no `evaluate.py`, `default+rerank` top-1 a ≤ 2 perguntas da linha de base do Step 2 e a tabela de degradação sem perda nova; `/search` sem rerank continua com p50 ≤ 0,6 s. **Se nenhuma variante chega a 5 s sem perder qualidade:** parar, gravar a tabela e levar ao usuário as opções medidas (menos candidatos com a perda medida, outro `RERANKER_MODEL`, GPU) — não embarcar perda de qualidade.

- [ ] **Step 9: Commit** — `perf(rerank): length-sorted batches and measured precision, rerank in seconds`

---

### Task 5: Aquecimento no lifespan

**Files:**
- Modify: `src/presentation/api/main.py` (`_warm_up(state)`), `src/infrastructure/config/settings.py` (`warmup`), `src/infrastructure/embeddings/bge_m3.py` (propriedade `loaded`), `src/infrastructure/embeddings/bge_reranker.py` (propriedade `loaded`), `src/presentation/api/routers/health.py`
- Test: `tests/test_api_warmup.py` (novo), `tests/test_api_health.py`, `tests/test_worker_lock.py` (continua passando sem mudança: o container dele é `object()`)

**Interfaces:**
- Produces: `settings().warmup` (`WARMUP`, padrão ligado; `0`/`false` desliga). `BgeM3.loaded -> bool` e `BgeReranker.loaded -> bool` (o modelo está na memória).
- Produces: `main._warm_up(state) -> None`, chamado no lifespan **depois** de `composition.build()` e **antes** de `_start_worker`: `model = getattr(getattr(state, "container", None), "embedding_model", None)`; sem modelo, pula; senão `model.encode_query("warm-up")`; com `preload_reranker`, `state.reranker = BgeReranker()` e `state.reranker.score("warm-up", ["warm-up"])`. Qualquer exceção vira `logger.warning("warm-up failed: ...")` e a subida continua. **Bloqueia** a subida (~15–25 s de carga): a API só aceita conexão já quente, em vez de aceitar e deixar o primeiro pedido pagar.
- `/health`: `model = getattr(getattr(state, "container", None), "embedding_model", None)`; `models.embedder` é `"loaded"` só quando `model is not None and getattr(model, "loaded", True)`, senão `"not loaded"`; `models.reranker` é `"loaded"` só quando `state.reranker` existe e `getattr(state.reranker, "loaded", True)`, `"deferred"` no resto. A forma da resposta não muda.

- [ ] **Step 1: Write the failing tests** (`tests/test_api_warmup.py`, com `main.composition.build`, `JobRepository`, `close_pool`, `WorkerLock`, `JobWorker` e os checks do `/health` substituídos como em `tests/test_worker_lock.py::test_lifespan_reports_the_worker_and_releases_the_lock`, e `main.settings` trocado por um `SimpleNamespace(warmup=..., preload_reranker=..., acervo_version="1.1.0")`)
  - `test_lifespan_encodes_one_query_before_the_worker_starts` — eventos `["encode", "recover", "start"]` nessa ordem; `encode_query` chamado uma vez com `"warm-up"`.
  - `test_warmup_switch` (parametrizado) — `warmup=True` → exatamente 1 chamada; `warmup=False` → 0. O caso ligado falha hoje.
  - `test_warmup_failure_does_not_stop_startup` — `encode_query` levanta `RuntimeError` → `/health` responde 200 e o log tem `"warm-up failed"`.
  - `test_preload_reranker_scores_one_pair` — `preload_reranker=True`, `BgeReranker` trocado por um falso → uma chamada `score("warm-up", ["warm-up"])`.
  - `test_container_without_a_model_is_skipped` — `composition.build` devolve `object()` → a subida termina, nenhum erro logado por falta de `embedding_model`.
  - `tests/test_api_health.py::test_health_says_whether_the_model_really_loaded` — container com `embedding_model.loaded = False` → `"not loaded"`; `True` → `"loaded"`; container `object()` (sem o campo) → `"not loaded"`, sem exceção.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest -q tests\test_api_warmup.py tests\test_api_health.py`
Expected: FAIL (`encode_query` nunca chamado; `"loaded"` com o modelo descarregado)

- [ ] **Step 3: Implement** `_warm_up`, a setting, as duas propriedades e o `/health`.

- [ ] **Step 4: Run to verify they pass**, mais `tests\test_worker_lock.py` e a suíte offline → PASS; `0 failed`.

- [ ] **Step 5: Aceitar a subida quente (reinicia a 8001).** Logo que `/health` responder: `curl.exe -s -o NUL -w "%{time_total}" "http://127.0.0.1:8001/search?q=what+is+virtue&top=3"` e `curl.exe -s http://127.0.0.1:8001/health`.
Expected: a primeira busca depois da subida em < 2 s (medido frio em 2026-11-25: 11,4 s na dev, 31,9 s na prod); `/health` com `"embedder":"loaded"`. Anotar os dois tempos em `docs\medicoes\2026-11-26-rerank-latencia.txt`.

- [ ] **Step 6: O teste live do lifespan, com a 8001 parada.** Pela sequência "Teste que sobe um lifespan da 1.1.0" do procedimento de reinício: fila vazia → parar a 8001 → `.venv\Scripts\python.exe -m pytest -q -m live tests\test_api_live.py` → subir a 8001.
Expected: PASS, `"worker": "running"` e `"embedder": "loaded"` incluídos; a 8001 volta com `"worker":"running"`.

- [ ] **Step 7: Commit** — `feat(api): warm the embedder (and a preloaded reranker) before serving`

---

### Task 6: Lacunas pequenas da leitura (R3 e a stopword de `/divisions/search`)

**Files:**
- Modify: `src/infrastructure/persistence/postgres/repositories/fragment_repository.py` (`page(..., division=None)`, `has_division`), `src/presentation/api/routers/fragments.py`, `src/presentation/api/schemas/books.py` (`FragmentOut.indexable`, `DivisionSearchOut.warnings`), `src/infrastructure/persistence/postgres/repositories/division_repository.py` (`stopword_configs`), `src/presentation/api/routers/discovery.py`
- Test: `tests/test_api_reading_gaps.py` (novo, offline), `tests/test_reading_gaps_live.py` (novo, live, só leitura)

**Interfaces:**
- **Decisão:** com `division`, a listagem traz **todos** os fragmentos da divisão e das subdivisões, indexáveis ou não — ler um capítulo é ler tudo, e um título ou epígrafe fora do índice faz parte dele. Sem `division`, nada muda (só indexáveis). Para o cliente saber qual é qual, `FragmentOut` ganha `indexable: bool = True`.
- Produces: `FragmentRepository.page(filters, limit: int, offset: int, division: str | None = None) -> tuple[int, list[Fragment]]` — com `division`, o filtro `indexable` sai e entra `(division_path = %(d)s OR division_path LIKE %(d_prefix)s)`, `d_prefix` = `division` com `\`, `%` e `_` escapados + `".%"`, na ordem de leitura de sempre. `FragmentRepository.has_division(book_id: int, path: str) -> bool`. `Filters` não muda.
- HTTP: `GET /fragments?book=<id>&division=<path>` — `division` exige exatamente um `book` (senão 422 `"division needs exactly one book"`); divisão que não existe no livro → 404 `"no division '<path>' in book <id>"`.
- Produces: `DivisionRepository.stopword_configs(query: str, book_id: int | None = None) -> list[str]` — as `fts_config` dos livros no escopo (a mesma CTE `main_language` de `search_titles`) sob as quais `numnode(websearch_to_tsquery(cfg::regconfig, unaccent(query))) = 0`, em ordem alfabética.
- HTTP: `GET /divisions/search` ganha `warnings: list[str] = []`; com `stopword_configs` não vazio, `"q has only stopwords in <cfg, ...>: titles in those languages cannot match it"`. Status 200 de sempre.

- [ ] **Step 1: Write the failing tests**
  - `tests/test_api_reading_gaps.py` (repositórios falsos via `monkeypatch` de `_fragments`/`_divisions`):
    - `test_division_filter_needs_exactly_one_book` — `?division=2.2` → 422; `?book=1&book=2&division=2.2` → 422.
    - `test_division_filter_reaches_the_repository` — `?book=57628&division=2.2.24` → o fake recebe `division="2.2.24"` e `books=[57628]`; a resposta traz `indexable` em cada item.
    - `test_unknown_division_is_404`.
    - `test_stopword_only_query_warns` — linhas `[]`, `stopword_configs` → `["english"]` → 200, `divisions == []`, `warnings[0]` contém `english` e `stopwords`.
    - `test_ordinary_query_has_no_warning`.
  - live, só leitura, `tests/test_reading_gaps_live.py`:
    - `test_division_lists_its_whole_subtree_in_reading_order` — `page(Filters(books=[57628]), 500, 0, division="2.2.24")`: todo `path` começa com `"2.2.24."`, inclui `"2.2.24.f15"` (âncora "fly-wheel"), `global_order` crescente, e `total` igual a `SELECT count(*) FROM fragment WHERE book_id = 57628 AND (division_path = '2.2.24' OR division_path LIKE '2.2.24.%')`.
    - `test_division_includes_unindexable_fragments` — escolhe em tempo de execução um `(book_id, division_path)` com fragmento `NOT indexable` (há 32 na 1.1.0; `pytest.skip` se nenhum) → esse fragmento está na página, com `indexable is False`.
    - `test_like_wildcards_in_a_division_are_literal` — `division="2.2_24"` → `total == 0`.
    - `test_will_is_a_stopword_in_english` — `"english" in stopword_configs("will")` e `stopword_configs("free will") == []`.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest -q tests\test_api_reading_gaps.py`
Expected: FAIL (422 esperado, 200 recebido / `warnings` ausente)

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run to verify they pass**, mais `.venv\Scripts\python.exe -m pytest -q -m live tests\test_reading_gaps_live.py` e a suíte offline → PASS; `0 failed`.

- [ ] **Step 5: Aceitar (reinicia a 8001).** `curl.exe -s "http://127.0.0.1:8001/divisions/search?q=will"` e `curl.exe -s "http://127.0.0.1:8001/fragments?book=57634&division=<path de THE OBSTRUCTED WILL em /books/57634/divisions>&limit=500"`.
Expected: o primeiro com `warnings` nomeando `english`; o segundo com os fragmentos do capítulo em ordem de leitura, todo `path` começando pelo path da divisão seguido de `.`.

- [ ] **Step 6: Commit** — `feat(api): read a whole division; say when a title query is all stopwords`

---

### Task 7: Consolidação — segunda passada de conceitos e nomes de quem fala

Duas peças derivadas, cada uma com seu commit.

**Files:**
- Modify (A): `src/domain/annotation/resolution.py` (`same_label_pt_pairs`), `src/domain/annotation/ports.py` (`ConceptNeighbours.similarity`), `src/infrastructure/persistence/qdrant/repositories/concept_vector_repository.py` (`similarity`), `src/application/annotation/resolve_concepts.py`, `tools/measure_concepts.py`
- Create (B): `src/infrastructure/persistence/postgres/repositories/name_aliases.py`, `tests/test_mind_names.py`, `tests/test_name_aliases.py`
- Modify (B): `src/domain/thoughts/mind.py` (`unify_names`, `spoken_by(..., aliases=None)`), `src/application/thoughts/project_mind.py`, `src/infrastructure/persistence/postgres/repositories/concept_reader.py` (`positions`, `debate`)
- Test: `tests/test_concept_resolution_domain.py`, `tests/test_resolve_concepts.py`, `tests/test_measure_concepts.py`, `tests/test_concept_vectors_live.py` (live, coleção descartável), `tests/test_project_mind.py`, `tests/test_concepts_isolated_live.py` (live, instância de teste), `docs/medicoes/2026-11-26-consolidacao.txt`

**Interfaces (A):**
- `same_label_pt_pairs(labels: list[ConceptLabel]) -> list[tuple[int, int]]` — pares `(menor id, maior id)` de conceitos com o mesmo `concept_key(label_pt)` não vazio, ordenados.
- `ConceptNeighbours.similarity(pairs: list[tuple[int, int]]) -> dict[tuple[int, int], float]` — cosseno dos dois pontos (`retrieve` com `with_vectors`, num lote); par com um ponto ausente → `0.0`.
- `ResolveConcepts.__call__(dry_run: bool = False, on_merge=None, ask_judge: bool = True) -> dict` — `_pairs` passa a ser a união dos vizinhos de hoje com `same_label_pt_pairs` (score = `similarity`). Um par de `label_pt` igual **nunca** se funde só pelo rótulo: score ≥ `merge_score` funde por vetor como qualquer par; abaixo disso vai ao juiz **mesmo abaixo de `judge_min`**. Com `ask_judge=False`, nenhum par vai ao juiz e nenhum veredito é gravado: os que iriam são contados. Contadores novos: `label_pt_pairs`, `pending_judge`.
- `tools/measure_concepts.py --no-judge` passa `ask_judge=False` e **mantém** `judge_min` das settings (hoje ele iguala `judge_min` a `merge_score` para fugir do juiz, e por isso não diria quantos pares iriam a ele).

Sem restrição a "livros diferentes": são 50 grupos, e um par repetido dentro do mesmo livro parte as posições tanto quanto um entre livros. O juiz decide; o custo é ~3 lotes de 20 pares.

**Interfaces (B):**
- `unify_names(counts: dict[str, int], preferred: Iterable[str] = ()) -> dict[str, str]` — chave: nome em forma de leitura (`author_name`), valor: quantas afirmações. Os nomes de `preferred` (autores de catálogo) entram no universo com contagem 0 mesmo que nenhuma afirmação os use. Devolve nome → nome canônico para **todo** nome do universo. Algoritmo, nesta ordem:
  1. Nome de duas pessoas (a chave tem a palavra `e`, `and` ou `und`, ou o nome tem `&` ou `;`) aponta para si mesmo e não entra em grupo.
  2. Mesma `concept_key` → mesmo grupo ("Sócrates", "Socrates").
  3. Nomes de ≥ 2 palavras com a mesma primeira e a mesma última palavra da chave, em que as palavras de um estão contidas nas do outro → mesmo grupo (nomes do meio).
  4. Nome cujas palavras antes da última têm uma letra só (iniciais) entra no **único** grupo com a mesma última palavra e algum membro cuja primeira palavra começa pela primeira inicial.
  5. Nome de uma palavra entra no **único** grupo cuja última palavra é ela.
  6. Canônico do grupo: o nome de `preferred` (o mais frequente, se houver vários); senão, entre os de ≥ 2 palavras, o de menos palavras, empate pela contagem e depois alfabética; senão, o mais frequente.
- `spoken_by(claims, wrote, authors, aliases: dict[str, str] | None = None)` — o `speaker_name` (já em forma de leitura) passa por `aliases` antes de virar `Author.key`.
- `ProjectMind` calcula `aliases = unify_names(contagem dos speaker_name de editor/translator/quoted, preferred={a["name"] for a in snapshot["authors"]})` **uma vez por projeção**, sobre o snapshot que já leu (nenhuma consulta a mais), e passa para `spoken_by`.
- `NameAliases(fingerprint: Callable[[], tuple[int, int]], load: Callable[[], tuple[dict[str, int], set[str]]])` em `name_aliases.py`, com `__call__() -> dict[str, str]`: guarda o último resultado de `unify_names` e só o recalcula quando `fingerprint()` muda; protegido por `threading.Lock`. No `ConceptReader`, `fingerprint` é `SELECT count(*), coalesce(max(id), 0) FROM claim WHERE speaker IN ('editor','translator','quoted') AND speaker_name <> ''` e `load` é a contagem por `speaker_name` mais os autores de catálogo; uma instância por `ConceptReader`, que vive no container (uma por processo). `positions`/`debate` passam o `holder` de cada afirmação por ela. O `speaker_name` das afirmações devolvidas fica como gravado.

Função pura e não tabela de aliases: derivável a qualquer momento do que o Postgres já guarda, testável sem banco, e um nome novo que a anotação traga é unificado na próxima leitura sem job nenhum (a impressão digital muda). Fica de fora a tradução de nome ("Plato" × "Platão"), que nenhuma regra de forma resolve.

- [ ] **Step 1 (A): Write the failing tests**
  - `tests/test_concept_resolution_domain.py::test_same_label_pt_pairs_ignore_blank_and_accents` — `"Vontade"`, `"vontade "`, `"Vontáde"` formam três pares; `""` nunca pareia.
  - `tests/test_resolve_concepts.py`:
    - `test_same_label_pt_pairs_go_to_the_judge_below_the_band` — Will e Volition, ambos "Vontade", `similarity` 0,70 com `judge_min` 0,84 → o juiz recebe o par.
    - `test_same_label_pt_pair_above_merge_score_merges_by_vector`.
    - `test_no_judge_counts_pending_pairs_and_records_nothing` — `ask_judge=False`: juiz e `record_verdict` nunca chamados; `pending_judge` = pares da faixa + pares de `label_pt`.
  - `tests/test_measure_concepts.py::test_no_judge_keeps_the_judge_band` — com `--no-judge`, o `ResolveConcepts` é construído com o `judge_min` das settings e chamado com `ask_judge=False`.
  - live `tests/test_concept_vectors_live.py::test_similarity_of_two_labels` — Duration × Real duration > Duration × Habit; par com id inexistente → 0,0.

- [ ] **Step 2 (A): Run to verify they fail** — `.venv\Scripts\python.exe -m pytest -q tests\test_concept_resolution_domain.py tests\test_resolve_concepts.py tests\test_measure_concepts.py` → Expected: FAIL (`ImportError: same_label_pt_pairs`).

- [ ] **Step 3 (A): Implement**, rodar os mesmos testes mais `.venv\Scripts\python.exe -m pytest -q -m live tests\test_concept_vectors_live.py` → PASS.

- [ ] **Step 4 (A): Prévia sem cota.** `.venv\Scripts\python.exe tools\measure_concepts.py --dry-run --no-judge | Out-File -Encoding utf8 docs\medicoes\2026-11-26-consolidacao.txt`
Expected: `label_pt_pairs` ≈ 50 (medido em 2026-11-25: 50 grupos, 100 conceitos), `pending_judge` impresso, e a amostra das fusões por vetor que a execução real faria.

- [ ] **Step 5 (A): Commit** — `feat(annotation): second resolution pass over identical Portuguese labels`

- [ ] **Step 6 (A): QUOTA — perguntar ao usuário antes de rodar.** Mostrar o `pending_judge` do Step 4 e o custo estimado (lotes de 20 pares). Com o sim: `curl.exe -s -X POST http://127.0.0.1:8001/admin/concepts/resolve`, esperar o job, e então `curl.exe -s -X POST http://127.0.0.1:8001/admin/mind/project` (sem cota).
Expected: o job termina `completed`; o veredito de Will × Volition é um dos de `CONCEPT_VERDICTS` — `same` (um conceito), `broader`/`narrower`/`related` (um `concept_link`) ou `distinct` (ficam separados, registrado em `concept_judgement`), todos resultados válidos; `multi_book_before`/`multi_book_after`, o veredito de Will × Volition e o de Immortality × Immortality of the Soul (de `concept_judgement`, se o par foi julgado) anotados no arquivo de medição.

- [ ] **Step 7 (B): Write the failing tests**
  - `tests/test_mind_names.py`:
    - `test_middle_names_join_and_the_catalogue_wins` — `{"Friedrich Nietzsche": 607, "Friedrich Wilhelm Nietzsche": 168}` com `preferred={"Friedrich Wilhelm Nietzsche"}` → os dois apontam para `"Friedrich Wilhelm Nietzsche"`; sem `preferred` → os dois para `"Friedrich Nietzsche"`.
    - `test_fechner_forms_become_one` — `"Fechner"`, `"Gustav Theodor Fechner"`, `"Gustav Fechner"`, `"G. T. Fechner"` → `"Gustav Fechner"`.
    - `test_surname_joins_the_only_full_name` — `"Edwards"` → `"Jonathan Edwards"`; `"Wundt"` → `"Wilhelm Wundt"`; `"Helmholtz"` sozinho → ele mesmo.
    - `test_surname_joins_a_name_known_only_from_the_catalogue` — `unify_names({"Edwards": 20}, preferred={"Jonathan Edwards"})` → `"Edwards"` → `"Jonathan Edwards"`.
    - `test_accents_and_case_are_one_name` — `{"Sócrates": 2023, "Socrates": 3}` → `"Sócrates"`.
    - `test_compound_and_ambiguous_names_stay_apart` — `"Volkmann e Fechner"` → ele mesmo, mesmo com `"Gustav Fechner"` presente; `"Mill"` com `"John Stuart Mill"` e `"James Mill"` → ele mesmo; `"J. Mill"` idem.
  - `tests/test_name_aliases.py` (offline, `fingerprint` e `load` falsos que contam chamadas):
    - `test_aliases_are_computed_once_per_fingerprint` — duas chamadas com a mesma impressão → `load` chamado 1 vez; impressão nova → 2.
  - `tests/test_project_mind.py`:
    - `test_spoken_by_unifies_name_variants` — afirmações `quoted` "Friedrich Nietzsche" e "Friedrich Wilhelm Nietzsche", e o livro 4363 com o autor "Nietzsche, Friedrich Wilhelm" → os dois `SPOKEN_BY` vão para a chave `"friedrich wilhelm nietzsche"` e não existe `Author` `"friedrich nietzsche"`.
    - `test_ambiguous_and_compound_speakers_stay_separate_nodes` — `quoted` "Mill", "John Stuart Mill", "James Mill", "Volkmann e Fechner", "Gustav Fechner" → as chaves de `Author` incluem `"mill"`, `"john stuart mill"`, `"james mill"`, `"volkmann e fechner"`, `"gustav fechner"`, cinco nós distintos.
  - live, instância de teste, `tests/test_concepts_isolated_live.py`:
    - `test_positions_unify_speaker_variants` — no livro sintético, três afirmações `quoted` sobre o mesmo conceito com "Gustav Fechner", "G. T. Fechner" e "Fechner" → um grupo só, `author == "Gustav Fechner"`, 3 afirmações, e cada `speaker_name` devolvido como foi gravado.
    - `test_debate_sides_use_unified_names` — duas afirmações sobre o mesmo conceito em dois livros sintéticos, `quoted` "G. T. Fechner" e `author` de um livro cujo autor é "Gustav Fechner", ligadas por uma linha `INSERT INTO claim_relation (claim_a, claim_b, relation, quote_a, quote_b, echo_score)` → os dois lados de `debate()` têm `author == "Gustav Fechner"`.
    - `test_positions_cost_one_cheap_query_after_the_first` — duas chamadas seguidas de `positions()` contando os `execute` (via `monkeypatch` de `connect`): a segunda faz só as consultas de hoje mais a da impressão digital.

- [ ] **Step 8 (B): Run to verify they fail** — `.venv\Scripts\python.exe -m pytest -q tests\test_mind_names.py tests\test_name_aliases.py tests\test_project_mind.py` → Expected: FAIL (`ImportError: unify_names`).

- [ ] **Step 9 (B): Implement**, rodar os mesmos testes, o procedimento "instância de teste" com `tests\test_concepts_isolated_live.py` e a suíte offline → PASS; `0 failed`. (`tests/test_mind_derivable_live.py` não roda: reescreve o grafo da 1.1.0; o Step 10 confere a mesma propriedade pela API.)

- [ ] **Step 10 (B): Aceitar (reinicia a 8001).** `curl.exe -s -X POST http://127.0.0.1:8001/admin/mind/project` duas vezes seguidas (sem cota; o grafo é derivado), comparando os `result` dos dois jobs em `GET /jobs/{id}`; depois `foreach ($i in 1..10) { curl.exe -s -o NUL -w "%{time_total}`n" "http://127.0.0.1:8001/concepts/17/positions?limit=2000" }` e o mesmo para `/concepts/17/debate?limit=500` (17 é livre-arbítrio).
Expected: os dois `result` de projeção idênticos e com menos nós `Author` que os 576 de 2026-11-25; nenhum par de grupos do mesmo livro cujos `author` sejam variantes de um mesmo nome; p95 das dez chamadas ≤ 0,3 s em cada rota (a primeira, que calcula os aliases, fora da conta e anotada à parte). Anotar tudo no arquivo de medição.

- [ ] **Step 11 (B): Commit** — `feat(mind): one name per speaker in positions, debate and the graph`

---

### Task 8: Documentação e o contrato OpenAPI

**Files:**
- Modify: `CLAUDE.md`, `docs/COMANDOS.md`, `openapi.json` (regenerado)
- Create: `tests/test_openapi_contract.py`

**Interfaces:**
- Consumes: tudo das Tasks 1–7; os números de `docs/medicoes/2026-11-26-*.txt`.
- Produces: `openapi.json` = `json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"`, regenerado por `.venv\Scripts\python.exe -c "import json; from presentation.api.main import app; open('openapi.json','w',encoding='utf-8',newline='\n').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"`.

- [ ] **Step 1: Write the failing tests** (`tests/test_openapi_contract.py`, offline)
  - `test_contract_fields_exist` — em `app.openapi()`: `PassageOut.properties.claims`, `FragmentOut.properties.claims` e `.indexable`, `ClaimOut` com `id, speaker, speaker_name, stance, quote, text_pt, concepts`, `ClaimConceptOut` com `id, label_en, label_pt`, `ConceptMatchOut` com `match` e `score`, `ConceptSearchOut.properties.warnings`, `DivisionSearchOut.properties.warnings`; os parâmetros `claims` em `/search` e em `/books/{book_id}/fragments/{path}`, `division` em `/fragments`.
  - `test_tracked_openapi_matches_the_app` — `json.loads(Path("openapi.json").read_text("utf-8")) == app.openapi()` (falha hoje: o arquivo nem tem `/concepts/search`).

- [ ] **Step 2: Run to verify they fail** — `.venv\Scripts\python.exe -m pytest -q tests\test_openapi_contract.py` → Expected: FAIL em `test_tracked_openapi_matches_the_app`.

- [ ] **Step 3: Regenerar `openapi.json`** (o comando acima) e rodar de novo → PASS.

- [ ] **Step 4: `CLAUDE.md`** (prosa em português):
  - em "Comandos", o harness de temas (`tools/evaluate_themes.py`, o que mede, `--rerank`, `--claims`, `--concepts-only`, onde está o gabarito e que ele não guarda `paths`), a instância de teste (`tools/test_instance.py`, `isolated_instance`, quais testes live escrevem) e que `openapi.json` se regenera e é conferido por teste;
  - em "As relações (Fase 3)" → "Leitura para o forge": as três camadas de `/concepts/search` com os scores fixos, `match`, `warnings`, `label_pt_key` (por que em Python e não em SQL), as páginas de vizinhos e os pontos órfãos de `concepts_<versão>`, que os vetores de rótulo só se sincronizam na resolução; as afirmações em `/search` e na rota de citação (`claims`, `null` × `[]`, `took_ms` sem elas); a segunda passada (`label_pt`) e `ask_judge`; `unify_names`, `NameAliases` e onde valem;
  - em "`GET /search`" → "Rerank": o que foi medido, os defaults novos, o arquivo, e a chave de cache com a impressão do reranker; corrigir o "16" de `rerank_candidates`;
  - uma linha sobre o aquecimento, o `/health` honesto e o teste live do lifespan com a 8001 parada; `GET /fragments?division=` (todos os fragmentos, `indexable`) e o aviso de stopword; os índices novos.
- [ ] **Step 5: `docs/COMANDOS.md`**: os parâmetros `claims` (duas rotas), `division`, `indexable`, o `warnings` de `/divisions/search` e de `/concepts/search`, `match`/`score`, o sentido de `took_ms`, `tools/evaluate_themes.py`, `tools/measure_rerank.py`, `tools/test_instance.py`, e as variáveis novas. A contagem de endpoints não muda (nenhuma rota nova).
- [ ] **Step 6: Conferir que nada ficou de fora** **(Git Bash)**:

Run: `for v in CONCEPT_SEARCH_MIN_SCORE CONCEPT_SEARCH_VECTOR_LIMIT RERANK_MAX_LENGTH RERANK_BATCH RERANK_PRECISION RERANK_THREADS WARMUP evaluate_themes measure_rerank test_instance claims=true division= label_pt_key; do grep -q "$v" CLAUDE.md && grep -q "$v" docs/COMANDOS.md || echo "MISSING $v"; done`
Expected: nenhuma saída. Depois a suíte offline → `0 failed`.
- [ ] **Step 7: Commit** — `docs: Fase 4a — concept search, claims on reads, rerank, warm-up; openapi.json regenerated`

---

## Fora deste plano

- **A 1.0.1 (8000).** Antes de alguém reiniciá-la com este código, o schema novo (coluna `label_pt_key`, índices) e o backfill precisam rodar no database dela (`ACERVO_VERSION=1.0.1` + `apply_postgres_schema()` + `backfill_label_pt_keys()`); sem isso a camada léxica de `/concepts/search` ali não casa `label_pt`. E a subida passa a carregar o modelo antes de servir. A decisão e o momento são do usuário.
- **Mover os testes live antigos que escrevem na 1.1.0** (os de `test_annotation_repository_live.py`, `test_relation_repository_live.py` etc.) para a instância de teste: este plano só garante que os testes **novos** e os que ele toca não escrevem lá.
- **Rota de tema (R1, `GET /themes?q=`)**, afirmações como índice de busca, a tradução e o ano no catálogo (R5), debate dentro do mesmo diálogo e entre conceitos ligados (R6), os livros que só a prod tem (R8), o `24401`, e expor a confiança do denso fora do `explain`.
- **GPU para o rerank** (CUDA/DirectML/ONNX): troca de dependência de todo o projeto; só se a Task 4 não chegar a 5 s na CPU, e com decisão do usuário.
- **Sincronizar os vetores de rótulo fora da resolução** (depois de uma anotação nova): hoje um conceito novo só tem vetor depois do próximo `resolve_concepts`; a camada léxica cobre esse intervalo.
- **"Plato" × "Platão"** e outros nomes traduzidos: nenhuma regra de forma os une.
