# Remoção do grafo e do Neo4j — plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remover do acervo o terceiro banco (Neo4j) e tudo que existia para alimentá-lo — grafo estrutural, grafo de conhecimento, enriquecimento por LLM e a estratégia de busca por entidades.

**Architecture:** A remoção é descascada de fora para dentro: primeiro a `presentation` (comandos), depois a `application` (casos de uso), depois o código morto de `domain`/`infrastructure`, e por último a infraestrutura (container Docker, schema, dependências). Cada tarefa deixa a árvore importável e a suíte verde — nunca existe um commit intermediário em que `acervo --help` quebra.

**Tech Stack:** Python 3.11+, argparse, psycopg 3, qdrant-client, FlagEmbedding (BGE-M3), rich, pytest, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-07-30-remover-grafo-neo4j-design.md`

## Global Constraints

- Identificadores, docstrings, comentários e texto de ajuda da CLI em **inglês**. Prosa de documentação (`README.md`, `docs/*.md`) em **português**, com identificadores e comandos em inglês citados dentro dela.
- Regra de dependência preservada: `domain` só stdlib; `application` importa só `domain` + `shared`; `shared` não importa as outras camadas. `tests/test_dependency_rule.py` verifica isso a cada tarefa.
- `tests/test_dependency_rule.py` varre as camadas por glob (`(SRC / layer).rglob("*.py")`) — **não** tem lista de sub-pacotes para editar. A lista `THIRD_PARTY_BANNED_IN_DOMAIN` continua contendo `neo4j`, `spacy`, `gliner`, `glirel`, `openai` de propósito: impede reintrodução em `domain/`.
- `python tools/snapshot.py` tem que sair com código 0 e zero diff em **toda** tarefa. Nenhum arquivo de parsing é tocado por este plano; um diff significa dano colateral.
- `presentation/cli/container.py` continua sendo a única raiz de composição.
- Mensagens de commit em inglês, terminando com `Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>`.
- Sem migração de dados: bancos antigos ficam com tabelas órfãs até `acervo infra reset`.

## Estrutura de arquivos

**Apagados ao longo do plano** (tarefa entre parênteses):

```
src/presentation/cli/commands/enrich.py                                   (1)
src/presentation/cli/commands/consolidate.py                              (1)
src/application/knowledge/                                                (4)
src/application/graph/                                                    (4)
src/domain/knowledge/                                                     (4)
src/domain/graph/                                                         (4)
src/domain/llm/                                                           (4)
src/infrastructure/nlp/                                                   (4)
src/infrastructure/llm/                                                   (4)
src/infrastructure/persistence/qdrant/repositories/entity_index_repository.py  (4)
src/infrastructure/persistence/neo4j/                                     (6)
tools/experimentos/teste_grafo.py                                         (6)
```

**Modificados:**

```
src/presentation/cli/main.py                        (1)
src/presentation/cli/container.py                   (1, 2, 3)
src/presentation/cli/commands/search.py             (2)
src/presentation/cli/commands/remove.py             (3)
src/presentation/cli/commands/list_books.py         (5)
src/presentation/cli/commands/infra.py              (5)
src/application/ingestion/ingest_book.py            (3)
src/application/ingestion/remove_book.py            (3)
src/domain/ingestion/ingestion_stage.py             (3)
src/infrastructure/config/settings.py               (2, 4, 6)
src/infrastructure/provisioning/lifecycle.py        (6)
src/infrastructure/provisioning/schema.py           (6)
src/infrastructure/persistence/postgres/schema.sql  (6)
src/infrastructure/persistence/qdrant/collections.py (6)
docker-compose.yml                                  (6)
requirements.txt                                    (4, 6)
pyproject.toml                                      (6)
tests/test_progress.py                              (3, 4)
tests/test_progress_commands.py                     (1, 6)
tools/avaliar_busca.py                              (7)
tools/experimentos/varredura_hibrida.py             (7)
README.md, CLAUDE.md, docs/COMANDOS.md, docs/COMO_USAR.md (7)
```

---

### Task 1: A CLI perde `enrich` e `consolidate`

Os dois comandos são a única porta de entrada do enriquecimento por LLM e da consolidação. Saem primeiro: enquanto existirem, tudo abaixo deles continua alcançável.

**Files:**
- Delete: `src/presentation/cli/commands/enrich.py`, `src/presentation/cli/commands/consolidate.py`
- Modify: `src/presentation/cli/main.py`, `src/presentation/cli/container.py`
- Test: `tests/test_progress_commands.py`

**Interfaces:**
- Consumes: nada (primeira tarefa).
- Produces: `Container` sem os campos `enrich` e `consolidate`. Tarefas 2 e 3 continuam mexendo no mesmo `build()`.

- [ ] **Step 1: Escrever o teste que falha — a CLI não expõe mais os dois comandos**

Adicionar em `tests/test_progress_commands.py` (no fim do arquivo):

```python
def test_cli_has_no_enrich_or_consolidate_command() -> None:
    """The LLM enrichment path is gone — the parser must not offer it."""
    from presentation.cli.main import build_parser

    actions = [a for a in build_parser()._actions if a.dest == "command"]
    commands = set(actions[0].choices)

    assert commands == {"infra", "parse", "discover", "ingest", "list", "remove", "search"}
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_progress_commands.py::test_cli_has_no_enrich_or_consolidate_command -v`
Expected: FAIL — o conjunto ainda contém `enrich` e `consolidate`.

- [ ] **Step 3: Apagar os dois comandos e desligá-los do parser**

```bash
git rm src/presentation/cli/commands/enrich.py src/presentation/cli/commands/consolidate.py
```

Em `src/presentation/cli/main.py`, remover as duas linhas de import:

```python
from presentation.cli.commands import consolidate as consolidate_command
from presentation.cli.commands import enrich as enrich_command
```

e as duas linhas de registro dentro de `build_parser()`:

```python
    enrich_command.add_parser(subparsers)
    consolidate_command.add_parser(subparsers)
```

- [ ] **Step 4: Tirar `enrich` e `consolidate` do container**

Em `src/presentation/cli/container.py`:

Remover os imports `from application.knowledge.consolidate import Consolidate`, `from application.knowledge.enrich import Enrich`, `from infrastructure.llm.openai_client import get_completion_model, model_tier`.

Remover os dois campos da dataclass `Container`:

```python
    enrich: Enrich
    consolidate: Consolidate
```

Remover o bloco inteiro que monta `enrich` (as linhas de `llm_tier, llm_label = model_tier()` até o fecho do construtor `Enrich(...)`).

No `return Container(...)`, remover os argumentos `enrich=enrich,` e `consolidate=Consolidate(...)` junto com o comentário de duas linhas acima dele ("The only Consolidate with a reporter: ...").

Atualizar a docstring de `build()`, que ainda cita as duas:

```python
def build(progress: ProgressReporter | None = None) -> Container:
    """`progress` reaches the use cases that loop over something worth
    watching: ingestion. The rest ignore it."""
```

`ExtractEntities` continua sendo montado com um `Consolidate` interno nesta tarefa — some inteiro na Tarefa 3. Manter o import `from application.knowledge.consolidate import Consolidate` **é necessário** para isso; remova só o uso ligado a `enrich` e ao campo do `Container`.

- [ ] **Step 5: Apagar os testes do `Enrich`**

Em `tests/test_progress_commands.py`, remover a linha `from application.knowledge.enrich import Enrich` e as funções `test_enrich_advances_once_per_llm_window` e `test_enrich_never_opens_a_stage_itself`. Os testes de `Consolidate` ficam por enquanto (somem na Tarefa 4).

- [ ] **Step 6: Rodar a suíte inteira**

Run: `pytest tests/ -v`
Expected: PASS, incluindo `test_cli_has_no_enrich_or_consolidate_command` e `test_dependency_rule.py`.

- [ ] **Step 7: Verificar que a CLI ainda sobe**

Run: `python -m presentation.cli.main --help`
Expected: sete subcomandos listados, sem `enrich` nem `consolidate`.

- [ ] **Step 8: Snapshot**

Run: `python tools/snapshot.py`
Expected: exit 0, sem diff.

- [ ] **Step 9: Commit**

```bash
git add -A
git commit -m "refactor: drop the enrich and consolidate commands

The LLM enrichment pass and the consolidation command are the entry points
of the knowledge graph. They go first so nothing below them stays reachable.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 2: `acervo search` funde só dense + sparse

**Files:**
- Modify: `src/presentation/cli/commands/search.py`, `src/presentation/cli/container.py`, `src/infrastructure/config/settings.py:97-99`
- Test: `tests/test_fusion.py` (leitura; não deve precisar de mudança)

**Interfaces:**
- Consumes: `Container` da Tarefa 1.
- Produces: `SearchAcervo` construído com `strategies=[DenseStrategy(), SparseStrategy()]` nos dois lugares que o constroem (`container.build` e `search._build_search_acervo`). O dicionário `settings().weights` perde a chave `"graph"`.

- [ ] **Step 1: Escrever o teste que falha**

Adicionar em `tests/test_fusion.py` (no fim do arquivo):

```python
def test_weights_have_no_graph_key() -> None:
    """The graph strategy is gone; a weight for it would be dead config."""
    from infrastructure.config.settings import Settings

    assert "graph" not in Settings().weights
    assert Settings().weights["dense"] == 1.0
    assert Settings().weights["sparse"] == 1.0
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_fusion.py::test_weights_have_no_graph_key -v`
Expected: FAIL — `"graph"` ainda está em `weights`.

- [ ] **Step 3: Tirar o peso do grafo das settings**

Em `src/infrastructure/config/settings.py`, trocar:

```python
    weights: dict = field(default_factory=lambda: {
        "dense": 1.0, "sparse": 1.0, "lexical": 0.8, "graph": 0.7, "structural": 0.5,
    })
```

por:

```python
    weights: dict = field(default_factory=lambda: {
        "dense": 1.0, "sparse": 1.0, "lexical": 0.8, "structural": 0.5,
    })
```

- [ ] **Step 4: Tirar a `GraphStrategy` do comando `search`**

Em `src/presentation/cli/commands/search.py`, remover os imports:

```python
from application.knowledge.resolve_entity import ResolveEntity
from infrastructure.persistence.neo4j.repositories.graph_strategy import GraphStrategy
```

(`ResolveEntity` já estava importado sem uso neste arquivo — confirme com `grep -n "ResolveEntity" src/presentation/cli/commands/search.py` antes de remover.)

Em `_build_search_acervo`, trocar a lista de estratégias:

```python
        strategies=[DenseStrategy(), SparseStrategy()],
```

Em `_ask`, trocar o rótulo e o comentário acima dele:

```python
    # A spinner, not a bar: the two strategies fan out in parallel, so there
    # is nothing to count.
    start = time.perf_counter()
    progress.begin_stage("searching (dense + sparse)")
```

- [ ] **Step 5: Tirar a `GraphStrategy` do container**

Em `src/presentation/cli/container.py`, remover o import `from infrastructure.persistence.neo4j.repositories.graph_strategy import GraphStrategy` e trocar, dentro de `search_acervo = SearchAcervo(...)`:

```python
        strategies=[DenseStrategy(), SparseStrategy()],
```

- [ ] **Step 6: Rodar a suíte**

Run: `pytest tests/ -v`
Expected: PASS.

- [ ] **Step 7: Verificar que o comando ainda monta**

Run: `python -c "from presentation.cli.commands.search import _build_search_acervo; print([type(s).__name__ for s in _build_search_acervo().strategies])"`
Expected: `['DenseStrategy', 'SparseStrategy']`.

- [ ] **Step 8: Snapshot**

Run: `python tools/snapshot.py`
Expected: exit 0, sem diff.

- [ ] **Step 9: Commit**

```bash
git add -A
git commit -m "refactor: search fuses dense and sparse only

Drops the Neo4j entity strategy from both places that build SearchAcervo and
removes its now-dead RRF weight. Dense and sparse keep weight 1.0; no
re-tuning is part of this change.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 3: `acervo ingest` cai de seis estágios para quatro

**Files:**
- Modify: `src/application/ingestion/ingest_book.py`, `src/application/ingestion/remove_book.py`, `src/domain/ingestion/ingestion_stage.py`, `src/presentation/cli/container.py`, `src/presentation/cli/commands/remove.py`
- Test: `tests/test_progress.py`

**Interfaces:**
- Consumes: `Container` da Tarefa 2.
- Produces: `IngestBook` sem os campos `store_graph` e `extract_entities`; `RemoveBook` sem o campo `graph` (assinatura passa a ser `RemoveBook(vectors, fragments, books)`); `domain.ingestion.ingestion_stage` exporta só `TEXT`, `VECTORS`, `COMPLETED`, `OK`, `ERROR`.

- [ ] **Step 1: Escrever os testes que falham**

Em `tests/test_progress.py`, trocar o helper `_ingest_book` (remover os parâmetros e campos de grafo/conhecimento):

```python
def _ingest_book(progress, fragments, store_vectors=None):
    return IngestBook(
        fetch_book=lambda book_id: (SimpleNamespace(id=book_id), _structure()),
        chunk_book=lambda structure: fragments,
        books=SimpleNamespace(save=lambda book: None),
        structure_writer=SimpleNamespace(save_structure=lambda s, f: None),
        fragments=SimpleNamespace(save_many=lambda f: len(f)),
        store_vectors=store_vectors or (lambda f: len(f)),
        state=SimpleNamespace(mark_stage=lambda *a, **k: None),
        min_coverage=0.9,
        progress=progress,
    )
```

Trocar `test_ingest_opens_and_closes_all_six_stages` por:

```python
def test_ingest_opens_and_closes_all_four_stages() -> None:
    progress = SpyProgress()
    _ingest_book(progress, [_fragment(1), _fragment(2)])(book_id=1342)

    labels = [call[1] for call in progress.calls if call[0] == "begin_stage"]
    assert len(labels) == 4
    assert labels[0].startswith("1/4") and labels[3].startswith("4/4")
    assert progress.names().count("end_stage") == 4
```

Em `test_ingest_reports_no_progress_by_default`, remover as duas linhas `store_graph=...` e `extract_entities=...` da construção literal do `IngestBook`.

Nos testes de renderização (`test_rich_progress_*`), trocar os rótulos literais `"1/6 fetch and parse"` → `"1/4 fetch and parse"`, `"2/6 fragment"` → `"2/4 fragment"`, `"3/6 text to Postgres"` → `"3/4 text to Postgres"`, `"4/6 vectors to Qdrant"` → `"4/4 vectors to Qdrant"`, `"1/6 fetch"` → `"1/4 fetch"`. No teste que planeja dois rótulos e checa que o pendente aparece (hoje `["4/6 vectors to Qdrant", "5/6 graph to Neo4j"]`), usar dois estágios que ainda existem:

```python
        progress.plan(["3/4 text to Postgres", "4/4 vectors to Qdrant"])
        progress.begin_stage("3/4 text to Postgres", total=2)
```

e ajustar a asserção correspondente para `assert "4/4 vectors to Qdrant" in panel`.

No teste que checa `assert len(planned[0][1]) == 6`, trocar para `== 4`.

Remover a função `test_extract_entities_sets_the_total_it_alone_knows` inteira e o import `from application.knowledge.extract_entities import ExtractEntities` no topo do arquivo. Ajustar a docstring do módulo, que cita Neo4j:

```python
"""Progress reporting is a port: the use cases drive it, `presentation` renders it.

These tests use fakes for every collaborator — the point is the *sequence* of
progress calls, not what Postgres/Qdrant do with the data.
"""
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_progress.py -v`
Expected: FAIL — `IngestBook.__init__` ainda exige `store_graph` e `extract_entities`.

- [ ] **Step 3: Encolher `IngestBook` para quatro estágios**

Em `src/application/ingestion/ingest_book.py`:

Remover os imports `from application.graph.store_graph import StoreGraph` e `from application.knowledge.extract_entities import ExtractEntities`.

Trocar o bloco de rótulos e seu comentário:

```python
# Kept short on purpose: a long label squeezes the bar's own columns, and the
# panel shows all four at once.
_STAGE_LABELS = (
    "1/4 fetch and parse",
    "2/4 fragment",
    "3/4 text to Postgres",
    "4/4 vectors to Qdrant",
)
```

Remover os campos `store_graph: StoreGraph` e `extract_entities: ExtractEntities` da dataclass e corrigir o comentário sobre o reporter:

```python
    # Owns the stage lifecycle. `store_vectors` shares this reporter but only
    # advances inside the stage opened for it here — the `n/4` numbering lives
    # in one place.
    progress: ProgressReporter = field(default_factory=NullProgress)
```

Apagar os dois últimos blocos de estágio (`_STAGE_LABELS[4]` com `store_graph` e `_STAGE_LABELS[5]` com `extract_entities`), do `self.progress.begin_stage(_STAGE_LABELS[4])` até o `self.progress.end_stage(f"{knowledge['ok']} ...")`. O trecho final do método passa a ser, imediatamente depois do estágio de vetores:

```python
        self.progress.end_stage(f"{sent} vectors")

        self.state.mark_stage(book_id, stage.COMPLETED, stage.OK)
        self.progress.note(f"done: {saved} fragments · {sent} vectors")
        return {"book_id": book_id, "title": structure.title,
                "fragments": saved, "vectors": sent}
```

- [ ] **Step 4: Encolher os estágios do domínio**

`src/domain/ingestion/ingestion_stage.py` inteiro:

```python
"""Ingestion pipeline stages."""
from __future__ import annotations

TEXT = "text"
VECTORS = "vectors"
COMPLETED = "completed"

OK = "ok"
ERROR = "error"
```

- [ ] **Step 5: Tirar o grafo do `RemoveBook`**

`src/application/ingestion/remove_book.py` inteiro:

```python
"""Use case: remove a book from every store.

Reverse order of the write path, so nothing is ever left orphaned:
Qdrant -> Postgres.
"""
from __future__ import annotations

from dataclasses import dataclass

from domain.documents.ports import BookWriter, FragmentWriter
from domain.vector_store.ports import VectorWriter


@dataclass
class RemoveBook:
    vectors: VectorWriter
    fragments: FragmentWriter
    books: BookWriter

    def __call__(self, book_id: int) -> None:
        self.vectors.delete_for_book(book_id)
        self.fragments.delete_for_book(book_id)
        self.books.delete(book_id)
```

- [ ] **Step 6: Religar o container**

Em `src/presentation/cli/container.py`:

Remover os imports `from application.graph.remove_graph import RemoveGraph`, `from application.graph.store_graph import StoreGraph`, `from application.knowledge.consolidate import Consolidate`, `from application.knowledge.extract_entities import ExtractEntities`, `from application.knowledge.resolve_entity import ResolveEntity`, `import infrastructure.nlp.spacy_gliner_glirel as nlp`, os dois imports de repositório Neo4j (`KnowledgeGraphRepository`, `StructureGraphRepository`), `AssertionRepository` e `EntityIndexRepository`.

Remover a linha `assertions = AssertionRepository()` e o bloco inteiro que monta `resolve_entity` e `extract_entities`.

Em `ingest_book = IngestBook(...)`, remover os argumentos `store_graph=StoreGraph(StructureGraphRepository(progress=progress)),` e `extract_entities=extract_entities,`.

Trocar a construção do `remove_book`:

```python
    remove_book = RemoveBook(
        vectors=FragmentVectorRepository(), fragments=fragments, books=books,
    )
```

- [ ] **Step 7: Corrigir a mensagem do comando `remove`**

Em `src/presentation/cli/commands/remove.py`, trocar o rótulo e o comentário acima:

```python
        # One stage per book rather than a bar: `RemoveBook` is three store
        # deletions, not a loop worth counting.
        for book_id in args.ids:
            progress.begin_stage(f"removing {book_id} from Qdrant, Postgres")
```

- [ ] **Step 8: Rodar a suíte**

Run: `pytest tests/ -v`
Expected: PASS.

- [ ] **Step 9: Verificar que o container monta sem tocar nos bancos**

Run: `python -c "import presentation.cli.container as c; print(sorted(f.name for f in __import__('dataclasses').fields(c.Container)))"`
Expected: `['discover_books', 'ingest_book', 'log_unanswered', 'parse_document', 'remove_book', 'search_acervo', 'source']`.

- [ ] **Step 10: Snapshot**

Run: `python tools/snapshot.py`
Expected: exit 0, sem diff.

- [ ] **Step 11: Commit**

```bash
git add -A
git commit -m "refactor: ingest drops the graph and knowledge stages

The pipeline goes from six stages to four: fetch+parse, fragment, text to
Postgres, vectors to Qdrant. RemoveBook loses its graph writer, and the
ingestion stage vocabulary loses GRAPH and KNOWLEDGE.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 4: Apagar o código de grafo, conhecimento, NLP e LLM

Depois da Tarefa 3, nada mais importa esses módulos. Esta tarefa só remove código já órfão.

**Files:**
- Delete: `src/domain/graph/`, `src/domain/knowledge/`, `src/domain/llm/`, `src/application/graph/`, `src/application/knowledge/`, `src/infrastructure/nlp/`, `src/infrastructure/llm/`, `src/infrastructure/persistence/qdrant/repositories/entity_index_repository.py`
- Modify: `src/infrastructure/config/settings.py`, `requirements.txt`
- Test: `tests/test_progress_commands.py`

**Interfaces:**
- Consumes: a árvore da Tarefa 3, onde nada referencia esses pacotes.
- Produces: `Settings` sem `llm_*`, `max_output_tokens`, `model_tier`, `default_tier`, `gliner_*`, `glirel_*`, `spacy_model_*`, `extraction_batch`.

- [ ] **Step 1: Provar que estão órfãos antes de apagar**

Run: `grep -rn "application.knowledge\|application.graph\|domain.knowledge\|domain.graph\|domain.llm\|infrastructure.nlp\|infrastructure.llm\|entity_index_repository" src tools tests --include="*.py" | grep -v __pycache__`
Expected: só linhas em `tests/test_progress_commands.py` (os testes de `Consolidate`) e dentro dos próprios pacotes que vão ser apagados. Se aparecer qualquer outra coisa, pare: a Tarefa 3 ficou incompleta.

- [ ] **Step 2: Apagar os testes de `Consolidate`**

Em `tests/test_progress_commands.py`, remover a linha `from application.knowledge.consolidate import Consolidate`, a função `_assertion_row` e as funções `test_consolidate_advances_over_entities_and_relations` e `test_consolidate_reports_nothing_by_default`. Ficam os dois testes de `lifecycle` e o teste de comandos da CLI da Tarefa 1.

- [ ] **Step 3: Apagar os pacotes**

```bash
git rm -r src/domain/graph src/domain/knowledge src/domain/llm \
          src/application/graph src/application/knowledge \
          src/infrastructure/nlp src/infrastructure/llm
git rm src/infrastructure/persistence/qdrant/repositories/entity_index_repository.py
```

- [ ] **Step 4: Limpar as settings de LLM e extração**

Em `src/infrastructure/config/settings.py`, remover, dentro da dataclass `Settings`, tudo do comentário `# LLM (enrichment)` até o fim da classe — ou seja, `llm_provider`, `llm_model`, `llm_base_url`, `llm_api_key`, `llm_timeout`, `extraction_batch`, `max_output_tokens`, `llm_reasoning_effort`, `model_tier`, `default_tier`, e o bloco `# free extraction (Layer 2 ...)` com `gliner_model`, `glirel_model`, `spacy_model_pt`, `spacy_model_en`, `gliner_word_limit`, `gliner_threshold`, `glirel_threshold`, `glirel_top_k`.

A classe passa a terminar em:

```python
    # Qdrant collections
    fragments_collection: str = "fragments"
    divisions_collection: str = "divisions"
    entities_collection: str = "entities"


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()
```

(`entities_collection` sai na Tarefa 6, junto com a coleção em si.)

- [ ] **Step 5: Tirar as dependências de NLP e LLM**

Em `requirements.txt`, remover as linhas `openai>=1.50`, `spacy>=3.7`, `gliner>=0.2`, `glirel>=0.1`. Mantenha `torch>=2.4` — o BGE-M3 depende dele.

- [ ] **Step 6: Rodar a suíte**

Run: `pytest tests/ -v`
Expected: PASS. `test_dependency_rule.py` continua verde: os bans em `THIRD_PARTY_BANNED_IN_DOMAIN` seguem lá, agora sem nada que os viole.

- [ ] **Step 7: Verificar que nada ficou pendurado**

Run: `grep -rn "gliner\|glirel\|spacy\|openai" src tests --include="*.py" | grep -v __pycache__ | grep -v test_dependency_rule`
Expected: nenhuma linha.

- [ ] **Step 8: Snapshot**

Run: `python tools/snapshot.py`
Expected: exit 0, sem diff.

- [ ] **Step 9: Commit**

```bash
git add -A
git commit -m "refactor: delete the graph, knowledge, NLP and LLM modules

Nothing referenced these after the pipeline shrank: domain/{graph,knowledge,
llm}, application/{graph,knowledge}, infrastructure/{nlp,llm} and the Qdrant
entity index. Settings lose the LLM and extraction knobs; requirements lose
spaCy, GLiNER, GLiREL and openai.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 5: `acervo list` e `acervo infra status` param de consultar o Neo4j

Estes dois comandos são os últimos consumidores do driver Neo4j fora da camada de provisionamento.

**Files:**
- Modify: `src/presentation/cli/commands/list_books.py`, `src/presentation/cli/commands/infra.py`

**Interfaces:**
- Consumes: a árvore da Tarefa 4.
- Produces: nenhum módulo de `presentation` importa `infrastructure.persistence.neo4j`.

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_stores.py`. O teste olha **imports**, não texto solto: `lifecycle.wipe()` mantém a string `"neo4j"` de propósito, para apagar o diretório legado de acervos antigos.

```python
"""The acervo has two stores. Nothing may import a driver for a third."""
from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module)
    return names


def test_no_module_imports_neo4j() -> None:
    offenders = [
        f"{path.relative_to(SRC)} imports {name}"
        for path in sorted(SRC.rglob("*.py"))
        for name in _imports(path)
        if name == "neo4j" or name.startswith(("neo4j.", "infrastructure.persistence.neo4j"))
    ]
    assert not offenders, "Neo4j is gone; still imported by:\n" + "\n".join(offenders)
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_stores.py -v`
Expected: FAIL, listando `presentation/cli/commands/list_books.py`, `presentation/cli/commands/infra.py`, `infrastructure/provisioning/lifecycle.py`, `infrastructure/provisioning/schema.py` e `infrastructure/persistence/neo4j/driver.py` (os três últimos saem na Tarefa 6).

- [ ] **Step 3: Tirar a coluna `neo` do `acervo list`**

Em `src/presentation/cli/commands/list_books.py`, remover o import `from infrastructure.persistence.neo4j.driver import driver`.

Trocar o comentário longo acima de `lines = []` por:

```python
    # `pg` counts every fragment, `idx` counts only the indexable ones — the
    # only ones StoreVectors sends to Qdrant. Comparing `pg` against Qdrant
    # would flag "partial" forever on any book with at least one
    # non-indexable fragment, with no defect. Since window-level indexing
    # (N points per fragment), `qd` is always LARGER than `idx` by
    # construction — each indexable fragment becomes several points. Only
    # `qd < idx` signals a real problem. Counts are gathered first, table
    # printed after: each book costs one Qdrant count, and printing rows into
    # a live region interleaves badly.
```

Trocar o rótulo do estágio, o bloco do loop e a impressão do cabeçalho:

```python
        progress.begin_stage("counting fragments per book in Qdrant", total=len(rows))
        try:
            for book_id, title, coverage, fragments_pg, indexable_pg, stage in rows:
                fragments_qd = client().count(
                    collection_name=settings().fragments_collection,
                    count_filter=models.Filter(must=[
                        models.FieldCondition(
                            key="book_id", match=models.MatchValue(value=book_id))
                    ]),
                ).count

                displayed_stage = stage
                if stage == "completed" and fragments_qd < indexable_pg:
                    displayed_stage = "partial"
                lines.append(f" {book_id:>7}  {title[:40]:40s} {coverage or 0:>6.1%} "
                              f"{fragments_pg:>6} {indexable_pg:>6} {fragments_qd:>6}"
                              f"  {displayed_stage}")
                progress.advance()
        finally:
            progress.end_stage()

    print(f"\n {'id':>7}  {'title':40s} {'cov':>6s} {'pg':>6s} {'idx':>6s} "
          f"{'qd':>6s}  stage")
```

- [ ] **Step 4: Tirar o Neo4j do `acervo infra status`**

Em `src/presentation/cli/commands/infra.py`, remover o import `from infrastructure.persistence.neo4j.driver import driver`.

Trocar a docstring do módulo:

```python
"""`acervo infra {start|stop|status|reset}` — the two databases' lifecycle."""
```

Dentro de `_status()`, trocar o comentário longo, remover a consulta ao Neo4j e ajustar a checagem de divergência:

```python
            # Two totals because the destinations differ: Postgres keeps every
            # fragment, Qdrant only the indexable ones (see StoreVectors).
            # Comparing the raw total against Qdrant would flag a permanent
            # divergence in any acervo with a non-indexable fragment.
            # Since window-level indexing (N points per fragment), Qdrant
            # always has MORE points than indexable fragments, by
            # construction — each fragment becomes several windows. Only
            # `qd < indexable` is a real problem (points missing);
            # `qd > indexable` is the expected state.
            fragments_pg, indexable_pg = connection.execute(
                f"SELECT count(*), count(*) FILTER (WHERE indexable) "
                f"FROM fragment"
            ).fetchone()
        fragments_qd = client().count(collection_name=settings().fragments_collection).count

        print(f"\n  acervo: {books} books · {fragments_pg} fragments "
              f"({indexable_pg} indexable)")
        if fragments_qd < indexable_pg:
            print(f"  ! divergence between stores: postgres={fragments_pg} "
                  f"(indexable={indexable_pg}) qdrant={fragments_qd}")
            print("    run:  acervo list   (shows per book)")
```

Em `_reset()`, trocar a linha do aviso:

```python
    print("This WIPES all data in the two databases, no way back.")
```

- [ ] **Step 5: Rodar a suíte**

Run: `pytest tests/ -v`
Expected: `test_no_module_imports_neo4j` ainda FALHA (restam `provisioning/*` e `persistence/neo4j/*`, alvo da Tarefa 6); todo o resto PASSA. Confirme que os dois arquivos de comando **não** aparecem mais na lista de offenders.

- [ ] **Step 6: Verificar que os comandos importam**

Run: `python -c "import presentation.cli.commands.list_books, presentation.cli.commands.infra; print('ok')"`
Expected: `ok`.

- [ ] **Step 7: Snapshot**

Run: `python tools/snapshot.py`
Expected: exit 0, sem diff.

- [ ] **Step 8: Commit**

```bash
git add -A
git commit -m "refactor: list and infra status stop querying Neo4j

Both commands compared Postgres fragment counts against Neo4j. With two
stores left, the only real divergence is Qdrant holding fewer points than
there are indexable fragments.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 6: Arrancar o Neo4j da infraestrutura

**Files:**
- Delete: `src/infrastructure/persistence/neo4j/`, `tools/experimentos/teste_grafo.py`
- Modify: `src/infrastructure/provisioning/lifecycle.py`, `src/infrastructure/provisioning/schema.py`, `src/infrastructure/persistence/postgres/schema.sql`, `src/infrastructure/persistence/qdrant/collections.py`, `src/infrastructure/config/settings.py`, `docker-compose.yml`, `requirements.txt`, `pyproject.toml`
- Test: `tests/test_stores.py`, `tests/test_progress_commands.py`

**Interfaces:**
- Consumes: a árvore da Tarefa 5.
- Produces: `lifecycle.status()` devolve duas tuplas; `lifecycle._wait_ready` espera dois serviços; `schema` expõe só `apply_postgres_schema()`.

- [ ] **Step 1: Escrever os testes que falham**

Em `tests/test_progress_commands.py`, trocar `test_lifecycle_waits_service_by_service`:

```python
def test_lifecycle_waits_service_by_service(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two services come up one at a time — that is the bar's total.

    Unlike the use cases, `_wait_ready` owns its stage *and* knows the total
    upfront, so it passes it to `begin_stage` instead of `set_total`.
    """
    progress = SpyProgress()
    monkeypatch.setattr(lifecycle, "postgres_available", lambda: (True, "16.1"))
    monkeypatch.setattr(lifecycle, "qdrant_available", lambda: (True, "v1.12.4"))

    lifecycle._wait_ready(progress=progress)

    assert ("begin_stage", "waiting for the services", 2) in progress.calls
    assert progress.names().count("advance") == 2
    assert progress.names().count("end_stage") == 1
```

E acrescentar:

```python
def test_status_reports_two_services(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lifecycle, "postgres_available", lambda: (True, "16.1"))
    monkeypatch.setattr(lifecycle, "qdrant_available", lambda: (True, "v1.12.4"))

    assert [name for name, _, _ in lifecycle.status()] == ["postgres", "qdrant"]
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `pytest tests/test_progress_commands.py tests/test_stores.py -v`
Expected: FAIL — `_wait_ready` ainda espera três serviços e `test_no_module_imports_neo4j` ainda lista `provisioning/` e `persistence/neo4j/`.

- [ ] **Step 3: Limpar o provisionamento**

Em `src/infrastructure/provisioning/lifecycle.py`:

Trocar a docstring do módulo (cita "three services"):

```python
"""Infrastructure lifecycle: docker compose, readiness wait, and provisioning.

Every step reports through `ProgressReporter` rather than printing: `docker
compose up` can sit for minutes pulling images, and the readiness wait polls
both services for up to MAX_WAIT seconds. The default reporter is silent, so
importing this module from a script still prints nothing.
"""
```

Remover o import `from infrastructure.persistence.neo4j.driver import available as neo4j_available`.

Em `wipe()`, manter `neo4j` na lista de diretórios, com a razão explícita:

```python
    progress = progress or NullProgress()
    progress.begin_stage("WIPING containers and volumes")
    try:
        _compose("down", "-v")
        # `neo4j` is a legacy directory: the service is gone, but an acervo
        # provisioned before its removal still has data on disk here.
        for name in ("postgres", "qdrant", "neo4j"):
            shutil.rmtree(settings().root / "dados" / name, ignore_errors=True)
    finally:
        progress.end_stage()
```

Ajustar também a docstring de `wipe()`, que cita os três: trocar `dados/{postgres,qdrant,neo4j}` por `dados/{postgres,qdrant}`.

Em `_wait_ready`, trocar a docstring e o dicionário:

```python
    """Waits for both services to answer, up to MAX_WAIT seconds."""
    progress = progress or NullProgress()
    deadline = time.time() + MAX_WAIT
    pending = {"postgres": postgres_available, "qdrant": qdrant_available}
```

Em `provision()`, remover o bloco inteiro `progress.begin_stage("applying the Neo4j constraints")` / `schema.apply_neo4j_constraints()` / `finally: progress.end_stage()`.

Em `status()`, remover a linha `("neo4j", *neo4j_available()),`.

Em `src/infrastructure/provisioning/schema.py`, trocar a docstring do módulo por `"""Applies the Postgres schema. Idempotent."""`, remover o import `from infrastructure.persistence.neo4j.driver import driver` e a função `apply_neo4j_constraints` inteira.

- [ ] **Step 4: Apagar o pacote Neo4j e o experimento**

```bash
git rm -r src/infrastructure/persistence/neo4j
git rm tools/experimentos/teste_grafo.py
```

- [ ] **Step 5: Tirar o serviço do Docker Compose**

Em `docker-compose.yml`, remover o bloco `neo4j:` inteiro (da linha `  neo4j:` até o fim do arquivo). Ficam `postgres` e `qdrant`.

- [ ] **Step 6: Tirar a dependência**

Em `requirements.txt`, remover `neo4j>=5.26`. Em `pyproject.toml`, remover `"neo4j",` da lista `dependencies`.

- [ ] **Step 7: Tirar as settings do Neo4j e a coleção de entidades**

Em `src/infrastructure/config/settings.py`, remover `neo4j_uri`, `neo4j_user` e `neo4j_password` do bloco `# databases`, e a linha `entities_collection: str = "entities"`.

Em `src/infrastructure/persistence/qdrant/collections.py`, trocar o laço final e apagar o índice de entidades:

```python
    for name in (settings().divisions_collection,):
        if name not in existing:
            qd.create_collection(collection_name=name, vectors_config={"dense": _DENSE})
            qd.create_payload_index(
                name, "book_id", field_schema=models.PayloadSchemaType.INTEGER
            )
            created.append(name)

    return created
```

- [ ] **Step 8: Encolher o schema do Postgres**

Em `src/infrastructure/persistence/postgres/schema.sql`, remover tudo do comentário `-- ---------- enrichment: created now, used from Plano 3 ----------` até a linha `CREATE INDEX IF NOT EXISTS assertion_pass   ON assertion (enrichment_id);` inclusive — isto é, as tabelas `enrichment`, `enrichment_batch`, `assertion` e seus índices.

Trocar a versão gravada no fim do arquivo:

```sql
INSERT INTO schema_version (version) VALUES ('3.0') ON CONFLICT DO NOTHING;
```

- [ ] **Step 9: Rodar a suíte inteira**

Run: `pytest tests/ -v`
Expected: PASS, incluindo `test_no_module_imports_neo4j` — agora sem nenhum offender.

- [ ] **Step 10: Verificar a superfície resultante**

Run: `python -m presentation.cli.main --help`
Expected: exatamente sete subcomandos: `infra`, `parse`, `discover`, `ingest`, `list`, `remove`, `search`.

Run: `docker compose config --services`
Expected: `postgres` e `qdrant`, nada mais.

- [ ] **Step 11: Snapshot**

Run: `python tools/snapshot.py`
Expected: exit 0, sem diff.

- [ ] **Step 12: Commit**

```bash
git add -A
git commit -m "refactor: remove Neo4j from the infrastructure

Drops the container, the driver package, the constraints, the readiness
check and the dependency. The Postgres schema loses the assertion and
enrichment tables and moves to version 3.0; Qdrant loses the entity
collection. `wipe()` still deletes dados/neo4j so acervos provisioned before
this change get cleaned up.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

### Task 7: Documentação e varredura final

**Files:**
- Modify: `README.md`, `CLAUDE.md`, `docs/COMANDOS.md`, `docs/COMO_USAR.md`, `tools/avaliar_busca.py`, `tools/experimentos/varredura_hibrida.py`

**Interfaces:**
- Consumes: a árvore da Tarefa 6.
- Produces: nada de código; é a tarefa que fecha o registro.

- [ ] **Step 1: Levantar tudo que a prosa ainda afirma**

Run: `grep -rn "Neo4j\|neo4j\|grafo\|GLiNER\|GLiREL\|spaCy\|spacy\|enrich\|consolidate\|LLM" README.md CLAUDE.md docs/COMANDOS.md docs/COMO_USAR.md tools/avaliar_busca.py tools/experimentos/varredura_hibrida.py`
Expected: uma lista de linhas para corrigir. Trate-a como a lista de trabalho desta tarefa.

- [ ] **Step 2: Corrigir as docstrings das ferramentas**

Em `tools/avaliar_busca.py` e `tools/experimentos/varredura_hibrida.py`, as menções a Neo4j estão só em docstring — nenhum dos dois importa `GraphStrategy`. Reescreva as frases para descrever dois bancos. Exemplo, em `tools/avaliar_busca.py`: `"não escreve no Postgres nem no Neo4j, não gera asserção"` vira `"não escreve no Postgres, não gera asserção"`. Em `varredura_hibrida.py`, a frase `"Sem Neo4j: a estrategia grafo fica fora por decisao explicita ..."` vira uma nota de que o acervo tem duas estratégias.

- [ ] **Step 3: Atualizar `README.md` e `docs/COMANDOS.md`**

Descreva **dois** bancos (Postgres para texto, Qdrant para vetores denso+esparso). Remova as seções e linhas de `acervo enrich` e `acervo consolidate`, a instalação dos modelos spaCy (`python -m spacy download pt_core_news_sm en_core_web_sm`), e as variáveis de ambiente `NEO4J_*`, `LLM_*`, `GLINER_*`, `GLIREL_*`, `SPACY_MODEL_*`, `EXTRACTION_BATCH`, `MAX_OUTPUT_TOKENS`. As portas `7474`/`7687` saem de qualquer tabela de serviços.

- [ ] **Step 4: Atualizar `docs/COMO_USAR.md`**

O passo a passo mostra saída de exemplo com seis estágios e a coluna `neo` do `acervo list`. Atualize para quatro estágios (`1/4 fetch and parse` … `4/4 vectors to Qdrant`) e para a tabela sem a coluna `neo` (`id · title · cov · pg · idx · qd · stage`). Remova o trecho do fluxo opcional de enriquecimento.

- [ ] **Step 5: Atualizar `CLAUDE.md`**

Reescreva o Overview (dois bancos, sem grafo, sem GLiNER/GLiREL), a lista de comandos, a seção do pipeline (seis estágios viram quatro), a seção `acervo search` (duas estratégias), e remova as seções sobre `ENTITY_TYPES`/`RELATION_VERBS` em português e sobre os blobs JSONB de `assertion` — esses dados deixaram de existir. Na lista de sub-pacotes de domínio, deixe `parsing`, `chunking`, `documents`, `embeddings`, `vector_store`, `retrieval`, `ingestion`. Em Convenções, a lista de imports banidos em `domain/` continua citando `neo4j`, `spacy`, `gliner`, `glirel` e `openai` — explique em uma frase que o ban permanece para impedir reintrodução. Atualize a nota sobre versões fixas dos serviços para `postgres:16` e `qdrant/qdrant:v1.12.4`, mantendo a explicação dos bind mounts.

**Não** edite nada em `docs/superpowers/plans/` ou `docs/superpowers/specs/` além deste plano: são registro histórico.

- [ ] **Step 6: Varredura final de resíduos**

Run: `grep -ri "neo4j\|gliner\|glirel\|spacy" src tests tools requirements.txt pyproject.toml docker-compose.yml README.md CLAUDE.md docs/COMANDOS.md docs/COMO_USAR.md`
Expected: só o comentário do diretório legado em `lifecycle.py`, a lista `THIRD_PARTY_BANNED_IN_DOMAIN` em `tests/test_dependency_rule.py` e a frase de Convenções em `CLAUDE.md` que a explica.

- [ ] **Step 7: Suíte e snapshot**

Run: `pytest tests/ -v`
Expected: PASS.

Run: `python tools/snapshot.py`
Expected: exit 0, sem diff.

- [ ] **Step 8: Instalação limpa**

Run:
```bash
python -m venv /tmp/acervo-check && /tmp/acervo-check/Scripts/pip install -e .
```
(No Windows o caminho do pip é `Scripts/pip`; em POSIX, `bin/pip`.)
Expected: instalação sem erro e sem baixar `neo4j`, `spacy`, `gliner`, `glirel` ou `openai`.

- [ ] **Step 9: Commit**

```bash
git add -A
git commit -m "docs: describe the two-store acervo

README, COMO_USAR, COMANDOS and CLAUDE.md still described three databases,
six ingestion stages, three search strategies and an LLM enrichment pass.
Historical plans and specs are left as they were.

Co-Authored-By: Claude Opus 5 <noreply@anthropic.com>"
```

---

## Verificação final (depois da Tarefa 7)

1. `python tools/snapshot.py` — exit 0, zero diff.
2. `pytest tests/` — tudo verde, incluindo `test_dependency_rule.py` e `test_stores.py`.
3. `acervo --help` — sete comandos.
4. `acervo infra start && acervo infra status` — dois serviços `ok`.
5. `acervo ingest 1342` — quatro estágios, termina em `completed`.
6. `acervo search "<pergunta>"` — devolve passagens; o rótulo é `searching (dense + sparse)`.
