# Remoção do grafo e do Neo4j

**Data:** 2026-07-30
**Estado:** aprovado, pronto para plano de implementação

## Objetivo

Remover do projeto, por completo, o terceiro banco (Neo4j) e tudo que existia
para alimentá-lo: o grafo estrutural (Camada 1), o grafo de conhecimento
(Camada 2 — spaCy + GLiNER + GLiREL), o enriquecimento por LLM e a estratégia
de busca por entidades.

O acervo passa a ter **dois** bancos: Postgres (verdade textual) e Qdrant
(vetores denso + esparso). `acervo search` funde apenas Dense + Sparse por RRF.

## Motivação

O grafo custa três eixos de complexidade — um container a mais, três modelos de
NLP a mais no `requirements.txt` e duas camadas de código (`domain/graph`,
`domain/knowledge`, seus casos de uso e adaptadores) — e nenhum desses eixos
sobrevive à decisão de simplificar o acervo para recuperação puramente
vetorial. Manter metade do sistema (assertions no Postgres sem consolidação, ou
consolidação sem destino) deixaria dado morto: a remoção é total ou não vale.

## Escopo

### Fora (removido)

- Neo4j: serviço, driver, repositórios, constraints, health check, dependência.
- `domain/graph` (Node, Edge, ports), `application/graph` (StoreGraph, RemoveGraph).
- `domain/knowledge` (Assertion, Entity, Consolidation, ports) e
  `application/knowledge` (ExtractEntities, Consolidate, Enrich, ResolveEntity).
- `domain/llm` + `infrastructure/llm`: só o `enrich` os consumia.
- `infrastructure/nlp` (spaCy + GLiNER + GLiREL).
- Índice de entidades no Qdrant e a `GraphStrategy` da busca.
- Comandos `acervo enrich` e `acervo consolidate`.

### Dentro (preservado, intocado)

- Todo o parsing (`domain/parsing`, `infrastructure/parsing`) — nenhuma
  heurística muda; a suíte de snapshots é o guarda-corpo.
- Fragmentação, janelas de recuperação, embeddings BGE-M3, Qdrant.
- Postgres: `book`, `author`, `book_author`, `division`, `fragment`, `note`,
  `ingestion`.
- `DenseStrategy`, `SparseStrategy`, fusão RRF, hidratação e `Neighborhood`.
- Histórico em `docs/superpowers/plans/` e `docs/superpowers/specs/` — registro
  do que o projeto já foi; não é reescrito.

## Inventário da mudança

### Apagar por inteiro

```
src/domain/graph/
src/domain/knowledge/
src/domain/llm/
src/application/graph/
src/application/knowledge/
src/infrastructure/persistence/neo4j/          (inclui constraints.cypher)
src/infrastructure/nlp/
src/infrastructure/llm/
src/infrastructure/persistence/qdrant/repositories/entity_index_repository.py
src/presentation/cli/commands/enrich.py
src/presentation/cli/commands/consolidate.py
tools/experimentos/teste_grafo.py
```

### Editar

| Arquivo | Mudança |
|---|---|
| `docker-compose.yml` | remove o serviço `neo4j`; ficam `postgres` e `qdrant` |
| `requirements.txt`, `pyproject.toml` | remove `neo4j`, `spacy`, `gliner`, `glirel`, `openai`; `torch` fica (BGE-M3) |
| `infrastructure/config/settings.py` | remove `neo4j_*`, o bloco `llm_*`, `entities_collection` e o peso `"graph"` do RRF |
| `infrastructure/provisioning/lifecycle.py` | remove o health check e a linha de status do Neo4j; `wipe()` continua apagando `dados/neo4j`, marcado como diretório legado |
| `infrastructure/provisioning/schema.py` | remove `apply_neo4j_constraints` e sua chamada |
| `infrastructure/persistence/postgres/schema.sql` | remove `assertion`, `enrichment`, `enrichment_batch` e seus índices; `schema_version` vai a `'3.0'` |
| `infrastructure/persistence/qdrant/collections.py` | remove a coleção de entidades |
| `domain/ingestion/ingestion_stage.py` | remove `GRAPH` e `KNOWLEDGE` |
| `application/ingestion/ingest_book.py` | pipeline de 6 estágios vira 4; labels `1/4`…`4/4` |
| `application/ingestion/remove_book.py` | remove a limpeza do grafo |
| `presentation/cli/container.py` | desfaz o wiring de StoreGraph, ExtractEntities, Consolidate, Enrich e dos adaptadores Neo4j/NLP/LLM |
| `presentation/cli/main.py` | remove os subcomandos `enrich` e `consolidate` |
| `presentation/cli/commands/search.py` | remove `GraphStrategy` e `ResolveEntity`; rótulo de progresso vira `searching (dense + sparse)` |
| `presentation/cli/commands/{list_books,infra}.py` | remove a coluna/estado do Neo4j; `remove.py` só corrige o rótulo de progresso |
| `tools/avaliar_busca.py`, `tools/experimentos/varredura_hibrida.py` | só menções a Neo4j em docstring; nenhum dos dois importa `GraphStrategy` |
| `tests/test_dependency_rule.py` | nenhuma mudança: varre as camadas por glob, sem lista de sub-pacotes. Os bans de import (`neo4j`, `spacy`, `gliner`, `glirel`, `openai`) **ficam**, para impedir reintrodução em `domain/` |
| `tests/test_stores.py` | novo: falha se qualquer módulo em `src/` importar um driver Neo4j |
| `tests/test_progress.py`, `tests/test_progress_commands.py` | ajusta as expectativas para 4 estágios |
| `README.md`, `CLAUDE.md`, `docs/COMANDOS.md`, `docs/COMO_USAR.md` | descrevem dois bancos, sete comandos, sem `python -m spacy download` |

## Arquitetura resultante

```
acervo ingest  ->  1/4 fetch + parse   (gate de text_coverage)
                   2/4 fragment
                   3/4 write text      (Postgres)
                   4/4 vectorise        (BGE-M3 -> Qdrant)

acervo search  ->  DenseStrategy + SparseStrategy  (em paralelo)
                   -> RRF -> hidratação (Postgres) -> Neighborhood
```

Comandos sobreviventes: `infra`, `discover`, `ingest`, `list`, `remove`,
`search`, `parse`.

A regra de dependência não muda de forma: `domain` → `application` →
`infrastructure` → `presentation`, com `shared` transversal. Só encolhe o
conjunto de sub-pacotes de domínio: `parsing`, `chunking`, `documents`,
`embeddings`, `vector_store`, `retrieval`, `ingestion`.

## Dados já gravados

Sem migração automática. `schema.sql` usa `CREATE TABLE IF NOT EXISTS`, então um
banco antigo mantém `assertion`, `enrichment` e `enrichment_batch` órfãs até que
alguém rode `acervo infra reset`. `lifecycle.wipe()` remove
`dados/{postgres,qdrant,neo4j}` — o diretório do Neo4j continua na lista
justamente para limpar a sobra de instalações anteriores.

Quem tem acervo antigo: `acervo infra reset` e reingerir. `schema_version = '3.0'`
documenta a quebra.

## Riscos

- **Parsing.** Não é tocado por esta mudança, e `python tools/snapshot.py` tem
  que passar sem nenhum diff. Qualquer diff significa que a remoção vazou para
  onde não devia.
- **Recall da busca.** Com duas estratégias em vez de três, `dense=1.0` e
  `sparse=1.0` permanecem como estão. Nenhum re-tuning de pesos faz parte deste
  trabalho; a variação de recall é esperada e não é medida aqui.
- **Instalação.** Remover `spacy`/`gliner`/`glirel`/`openai` muda a árvore de
  dependências; um `pip install -e .` em venv limpa é parte da verificação.

## Verificação

1. `python tools/snapshot.py` — zero diff.
2. `pytest tests/` — inclui `tests/test_dependency_rule.py`.
3. `grep -ri "neo4j\|gliner\|glirel\|spacy" src tests tools requirements.txt pyproject.toml docker-compose.yml`
   — só o comentário do diretório legado em `lifecycle.py`.
4. `acervo --help` lista sete comandos; `acervo infra status` mostra dois serviços.
5. `pip install -e .` limpo em venv nova.
