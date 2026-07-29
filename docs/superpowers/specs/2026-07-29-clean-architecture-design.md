# Reestruturação para Clean Architecture — design

**Data:** 2026-07-29
**Branch:** `refactor/clean-architecture` (a partir de `feat/grafo-neo4j`, idêntico a `main`)
**Estado atual:** ~6.100 linhas de Python em 5 pacotes (`gutendex_pro`, `comum`, `infra`,
`research`, `search`), tudo em português, sem camada HTTP, sem auth/users.

---

## 1. Objetivo

Reorganizar o repositório em camadas de Clean Architecture, com a regra de dependência
apontando sempre para dentro, e traduzir o projeto inteiro para inglês — código **e**
dados persistidos.

Duas mudanças, um único refactor, porque separá-las custaria dois rounds de churn sobre
os mesmos 6k linhas.

### O que muda

- **Estrutura:** camadas no topo (`domain` / `application` / `infrastructure` /
  `presentation` / `shared`), módulos dentro de cada camada.
- **Idioma:** identificadores, docstrings, tabelas, colunas, labels de grafo, payloads
  de vetor, variáveis de ambiente e contrato JSON passam a inglês.
- **Entrypoint:** os quatro comandos atuais (`python -m infra|research|search|
  gutendex_pro`) viram um só, `acervo <verbo>`.

### O que não muda

- Comportamento. Nenhuma heurística de parsing, regra de fragmentação, fórmula de RRF ou
  consulta de recuperação é alterada neste trabalho. É rename + remanejo, não redesign.
- Prosa dos documentos. `README.md`, `docs/COMO_USAR.md`, `docs/COMANDOS.md` e
  `CLAUDE.md` continuam em português; só os identificadores, comandos e nomes de tabela
  citados dentro deles são atualizados.
- Specs antigas em `docs/superpowers/specs/` — registro histórico, intocadas.

### Fora de escopo

Módulos do template de referência sem código hoje: `auth`, `users`, `agents`,
`workflows`, `prompts`, `api`, `security`, `events`. Entram quando houver
implementação, não antes.

---

## 2. Decisões tomadas

| # | Decisão | Escolha |
|---|---|---|
| 1 | Escopo dos módulos | Só o que já existe. Sem pastas vazias de placeholder. |
| 2 | Idioma | Inglês em tudo. |
| 3 | Fronteira do inglês | Inclusive dados persistidos (SQL, Qdrant, Neo4j, JSON, env). |
| 4 | Acervo existente | `infra reset` + reingestão. Sem script de migração. |
| 5 | Verificação | Manual (rodar e conferir). Sem rede automatizada. |
| 6 | Entrypoint | CLI única. |
| 7 | Execução | Strangler, um bounded context por vez. |
| 8 | Organização de topo | Camadas no topo, módulos dentro. |
| 9 | Raiz do pacote | `src/` plano, sem pacote `acervo` envolvendo. |
| 10 | Docs | Prosa em português, identificadores atualizados. |

A decisão 2 contradiz a convenção registrada em `CLAUDE.md` ("Portuguese identifiers,
docstrings, and CLI help throughout — do not translate to English"). Foi tomada
conscientemente; `CLAUDE.md` é reescrito na fase 10 para refletir a convenção nova.

---

## 3. Estrutura de diretórios

```
pyproject.toml
src/
  domain/                      # zero import externo. só stdlib.
    documents/     book.py author.py division.py note.py ports.py
    parsing/       book_structure.py paragraph.py mark.py diagnostics.py label_rules.py
    chunking/      fragment.py window.py chunking_policy.py ports.py
    embeddings/    vector.py ports.py
    vector_store/  point.py ports.py
    graph/         node.py edge.py ports.py
    knowledge/     entity.py assertion.py relation.py ports.py
    retrieval/     query.py result.py passage.py filters.py rrf.py strategy.py
    llm/           ports.py
    ingestion/     ingestion_stage.py ports.py
  application/                 # casos de uso. importa domain + shared, mais nada.
    documents/     fetch_book.py discover_books.py hydrate_passages.py
    parsing/       parse_document.py
    chunking/      chunk_book.py slice_windows.py
    embeddings/    embed_windows.py embed_query.py
    vector_store/  store_vectors.py remove_vectors.py
    graph/         store_graph.py remove_graph.py
    knowledge/     extract_entities.py resolve_entity.py consolidate.py enrich.py
    retrieval/     search_acervo.py prepare_query.py fuse_results.py neighborhood.py
    ingestion/     ingest_book.py remove_book.py
  infrastructure/              # todo detalhe técnico. implementa as ports.
    config/        env reader (único os.getenv do sistema)
    logging/
    gutendex/      http client + cache de disco
    parsing/       html_util estrategias indice normalizar (tudo que toca BeautifulSoup)
    persistence/
      postgres/    connection.py schema.sql repositories/
      qdrant/      client.py collections.py repositories/
      neo4j/       driver.py constraints.cypher repositories/
    embeddings/    bge_m3.py
    nlp/           spacy_gliner_glirel.py
    llm/           openai_client.py
    provisioning/  ciclo de vida docker, reset destrutivo
  presentation/
    cli/           main.py container.py commands/{infra,ingest,search,parse,discover}.py
  shared/          contracts/ exceptions/ types/ utils/
tests/
docs/  dados/  docker-compose.yml
```

### Consequências de `src/` plano

Sem pacote envolvente, as raízes de import são `domain.`, `application.`,
`infrastructure.`, `presentation.`, `shared.` — nomes genéricos que ocupam o topo do
site-packages quando instalados.

- `pyproject.toml` declara `package-dir = {"" = "src"}` e lista as cinco raízes.
- Instalar **somente em venv dedicada**, para não colidir com outro pacote.
- `python -m acervo` deixa de existir. O entrypoint é console script:
  `[project.scripts] acervo = "presentation.cli.main:main"`. `python -m presentation.cli`
  segue valendo como forma crua.

### Trade-off aceito

Camadas no topo dão coesão por camada, não por feature: mexer em `chunking` toca
`domain/chunking`, `application/chunking` e `infrastructure/persistence/...`. A
alternativa (módulos no topo, camadas dentro) foi apresentada e descartada.

---

## 4. Regra de dependência

```
presentation  ──▶ application ──▶ domain
infrastructure ─────────────────▶ domain     (implementa as ports)
    ▲                                │
    └──── composition root liga ─────┘
```

- `domain` não importa `application`, `infrastructure`, `presentation`, nem biblioteca
  de terceiro. Só stdlib.
- `application` importa `domain` e `shared`. Nunca `infrastructure`.
- `infrastructure` e `presentation` podem importar de qualquer camada acima.
- `shared` não importa nenhuma das outras.

Verificação: um teste de import em `tests/test_dependency_rule.py` varre os módulos de
`domain/` e `application/` e falha se encontrar import proibido. É o único teste
automatizado que este refactor adiciona — barato e guarda a propriedade central.

### Anatomia de um módulo

Exemplo `chunking` (hoje `research/fragmentar.py`, 281 linhas misturando regra e
config):

```
domain/chunking/
    fragment.py          class Fragment
    window.py            class Window
    chunking_policy.py   alvo/teto/mínimo, não cruzar divisão, não partir verso,
                         fundir abaixo do mínimo
    ports.py             FragmentRepository (Protocol)
application/chunking/
    chunk_book.py        ChunkBook: BookStructure -> list[Fragment]
    slice_windows.py     SliceWindows: Fragment -> list[Window]
infrastructure/persistence/postgres/repositories/
    fragment_repository.py    implementa FragmentRepository
```

Três problemas do código atual que isso resolve:

1. **Regra deixa de ler config.** Hoje `fragmentar.py` acessa `config.FRAGMENTO_ALVO` no
   meio da regra. Passa a receber `ChunkingPolicy(target=…, ceiling=…)` construída na
   borda.
2. **Parser some do meio da regra.** Hoje `fragmentar.py` importa `Divisao`/`Paragrafo`
   de `gutendex_pro`. Passa a consumir o contrato de `domain/parsing`.
3. **Escrita vira porta.** Hoje `gravar_texto.py` emite SQL direto. Vira Protocol no
   domínio + adapter em infra.

### `parsing` — a linha pragmática

As estratégias de segmentação operam direto sobre objetos `Tag` do BeautifulSoup. Não
cabem em `domain/` sem reescrita, o que está fora de escopo. Divisão:

- `domain/parsing` — contrato de saída (`BookStructure`, `Division`, `Paragraph`,
  `Mark`, `Footnote`, `Diagnostics`) e as regras de rótulo já puras (o atual
  `gutendex_pro/texto.py`, que só usa stdlib): `roman_to_int`, `strip_accents`,
  `parse_heading`, `classify_role`.
- `infrastructure/parsing` — `html_util`, `indice`, `estrategias`, `normalizar`,
  `parser`, `metadados`: tudo que toca bs4.
- `application/parsing/parse_document.py` — orquestra via a porta `DocumentParser`.

---

## 5. Fluxo de dados

### Escrita — `acervo ingest <id>`

`application/ingestion/ingest_book.py` é o único orquestrador. Sequência preservada de
`research/ingerir.py`, inclusive a ordem invertida na remoção:

```
IngestBook
  1. FetchBook        (documents)    -> Book + BookStructure
     gate: coverage < MIN_COVERAGE   -> raise InsufficientCoverage  (--force ignora)
  2. ChunkBook        (chunking)     -> Fragment[]
  3. StoreFragments   (documents)    -> FragmentWriter (Postgres)
  4. SliceWindows + EmbedWindows     -> Vector[]
     StoreVectors     (vector_store) -> VectorWriter (Qdrant)
  5. StoreGraph       (graph)        -> GraphWriter (Neo4j)
  6. ExtractKnowledge (knowledge)    -> Assertion[] -> Postgres
  cada passo: MarkStage(book_id, stage, status)   # resumibilidade atual mantida
```

`RemoveBook` inverte: Neo4j → Qdrant → Postgres, para nunca sobrar órfão.

`IngestBook` não conhece Postgres, Qdrant nem Neo4j — recebe portas.

### Leitura — `acervo search "<pergunta>"`

```
SearchAcervo
  -> PrepareQuery       (embeddings: dense+sparse no mesmo forward)
  -> fan-out paralelo sobre RetrievalStrategy (Protocol):
       DenseStrategy | SparseStrategy | GraphStrategy
     falha/timeout de uma -> lista vazia + aviso; só falha se todas falharem
  -> FuseRRF            (domain puro, sem I/O)
  -> HydratePassages    (documents, só-leitura) + Neighborhood
  -> Passage[]          -> presentation
```

Estratégia nova = mais uma implementação de `RetrievalStrategy` registrada no
composition root. Hoje é um dict hardcoded em `search/buscar.py:17`.

### Composition root

`presentation/cli/container.py` é o único lugar que instancia adapters concretos e lê
`infrastructure/config`. Nenhum outro módulo faz `import psycopg` ou `os.getenv`.

### A regra "research escreve, search lê"

Deixa de ser convenção e vira tipo. `domain/documents/ports.py` expõe `FragmentReader`
(só query) e `FragmentWriter` (insert/delete), separados. `SearchAcervo` só aceita
`FragmentReader` — não existe método de escrita no objeto que ele recebe. Idem em
`vector_store` e `graph`.

Exceção mantida: recuperação registra pergunta sem resposta em
`dados/unanswered_questions.txt`, via porta própria `UnansweredLog`.

---

## 6. Glossário canônico pt → en

### 6.1 Termos com decisão (não mecânicos)

| pt | en | razão |
|---|---|---|
| `fragmento` | `fragment` | unidade de armazenamento |
| `trecho` | `window` | unidade de recuperação (fatia com sobreposição) |
| `janela` (de enriquecimento) | `batch` | **colisão evitada:** `trecho` e `janela` cairiam ambos em "window"; a janela de enriquecimento é lote de fragmentos |
| `obra_chave` | `work_key` | obra ≠ livro: mesma obra, várias edições |
| `trilha` | `breadcrumb` | "Livro I > Cap 2" é migalha de pão, não caminho |
| `sujeito/verbo/objeto` | `subject/predicate/object` | `predicate` é o termo de tripla |
| `pre_textual` / `pos_textual` | `front_matter` / `back_matter` | termos editoriais reais |
| `config_fts` | `fts_config` | ordem natural em inglês |
| `versao_fragmentador` | `chunker_version` | casa com o módulo `chunking` |
| `papel` (de nó/fragmento) | `role` | prefacio/conteudo/apendice… |
| `papel` (em `livro_autor`) | `contribution` | ali significa autor/tradutor/editor — homônimo desfeito |

### 6.2 Termos mecânicos

`livro→book` `divisao→division` `nota→note` `autor→author` `assunto→subject`
`titulo→title` `subtitulo→subtitle` `rotulo→label` `ancora→anchor` `caminho→path`
`caminho_pai→parent_path` `caminho_divisao→division_path` `titulo_divisao→division_title`
`ordem→order` `ordem_global→global_order` `profundidade→depth` `tipo→type` `voz→voice`
`idioma→language` `idiomas→languages` `ano→year` `ano_publicacao→publication_year`
`ano_nascimento→birth_year` `ano_morte→death_year` `editora→publisher`
`numero_detectado→detected_number` `origem→origin` `sintetico→synthetic`
`divisao_sintetica→synthetic_division` `confianca→confidence` `cobertura→coverage`
`avisos→warnings` `estrategia→strategy` `resumo→summary` `resumo_nivel→summary_level`
`texto→text` `texto_indexado→indexed_text` `estrutura→structure` `marcas→marks`
`n_palavras→word_count` `n_fragmentos→fragment_count` `pagina→page`
`indexavel→indexable` `referencias→references` `id_nota→note_id`
`ingestao→ingestion` `etapa→stage` `estado→status` `erro→error`
`versao_modelo→model_version` `ingerido_em→ingested_at` `atualizado_em→updated_at`
`criado_em→created_at` `iniciado_em→started_at` `concluido_em→finished_at`
`aplicado_em→applied_at` `enriquecimento→enrichment` `nivel→tier`
`rotulo_nivel→tier_label` `janelas_ok→batches_ok` `janelas_erro→batches_failed`
`assercao→assertion` `origem_caminho→source_path` `conteudo→content` `peso→weight`
`entidade→entity` `nome→name` `nome_canonico→canonical_name` `chave→key`
`versao_esquema→schema_version` `denso→dense` `esparso→sparse`
`indice_original→original_toc` `capitulos→chapters` `notas_rodape→footnotes`
`diagnostico→diagnostics` `estatisticas→statistics` `linhas→lines` `itens→items`
`celulas→cells` `filtros→filters` `resultado→result` `passagem→passage`
`vizinhanca→neighborhood` `fusao→fusion` `lacuna→gap` `consulta→query`

### 6.3 Postgres — tabelas

| pt | en |
|---|---|
| `livro` | `book` |
| `autor` | `author` |
| `livro_autor` | `book_author` |
| `divisao` | `division` |
| `fragmento` | `fragment` |
| `nota` | `note` |
| `ingestao` | `ingestion` |
| `enriquecimento` | `enrichment` |
| `enriquecimento_janela` | `enrichment_batch` |
| `assercao` | `assertion` |
| `versao_esquema` | `schema_version` |

Índices seguem os nomes das tabelas (`fragment_tsv`, `division_parent`,
`assertion_triple`, …). `versao_esquema` reinicia em `2.0`. A extensão `unaccent`
permanece.

### 6.4 Qdrant

- Coleções: `fragmentos|divisoes|entidades` → `fragments|divisions|entities`.
- Vetores nomeados: `denso|esparso` → `dense|sparse`.
- Índices de payload: `livro_id→book_id`, `obra_chave→work_key`, `autores→authors`,
  `idioma→language`, `papel→role`, `voz→voice`, `tipo→type`.

### 6.5 Neo4j

- Labels: `Livro|Autor|Assunto|Divisao|Fragmento|Nota|Entidade` →
  `Book|Author|Subject|Division|Fragment|Note|Entity`.
- Propriedades e constraints traduzidos junto (`n.chave→n.key`,
  `n.nome_canonico→n.canonical_name`, `n.livro_id→n.book_id`).
- Nomes de constraint/índice acompanham (`book_id`, `entity_key`, `fragment_book`, …).

### 6.6 Variáveis de ambiente

`NEO4J_USUARIO→NEO4J_USER` `NEO4J_SENHA→NEO4J_PASSWORD`
`MODELO_EMBEDDING→EMBEDDING_MODEL` `MODELO_RERANKER→RERANKER_MODEL`
`DIRETORIO_MODELOS→MODELS_DIR` `DISPOSITIVO→DEVICE` `DIMENSAO_DENSA→DENSE_DIM`
`FRAGMENTO_ALVO→FRAGMENT_TARGET` `FRAGMENTO_TETO→FRAGMENT_CEILING`
`FRAGMENTO_MINIMO→FRAGMENT_MINIMUM` `COBERTURA_MINIMA→MIN_COVERAGE`
`TRECHO_ALVO→WINDOW_TARGET` `TRECHO_SOBREPOSICAO_FRASES→WINDOW_OVERLAP_SENTENCES`
`LIMITE_ESTRATEGIA→STRATEGY_LIMIT` `TIMEOUT_ESTRATEGIA→STRATEGY_TIMEOUT`
`COLECAO_*→*_COLLECTION`. `POSTGRES_DSN` e `QDRANT_URL` permanecem.

`.env.example` é reescrito no repositório. **`.env` local não está no git e precisa ser
reescrito à mão** — sem isso, todos os defaults entram em vigor silenciosamente.

### 6.7 Arquivos de dados

`dados/perguntas_sem_resposta.txt` → `dados/unanswered_questions.txt`.

---

## 7. CLI

Console script único, com o composition root em `presentation/cli/container.py`:

```
acervo infra {start|stop|status|reset}
acervo discover "<termo>" [--language pt] [--limit 10]
acervo ingest <id> [--force]
acervo list
acervo remove <id>
acervo parse <id|termo> [--tree] [--json out.json] [--v5] [--no-cache]
acervo search "<pergunta>" [--book] [--author] [--language] [--role] [--voice] [--json]
```

`acervo infra reset` continua destrutivo e continua exigindo digitar `APAGAR` para
confirmar.

---

## 8. Ordem de execução

Strangler, de baixo para cima na dependência. Cada fase termina com `ingest` e `search`
funcionando — é o ponto de conferência manual.

| # | Fase | Entra | Sai (deletado ao fim da fase) |
|---|---|---|---|
| 0 | Scaffold | `pyproject.toml`, `src/` esqueleto, `shared/`, `infrastructure/config` + `logging`, teste da regra de dependência | — |
| 1 | parsing | `domain/parsing` + `infrastructure/parsing` + `application/parsing`; baselines de snapshot regravadas | `gutendex_pro/` |
| 2 | documents | Book/Author/Division/Note, cliente Gutendex, repos Postgres | `research/fonte.py`, `research/gravar_texto.py` |
| 3 | chunking | Fragment/Window/ChunkingPolicy | `research/fragmentar.py` |
| 4 | embeddings | porta + adapter BGE-M3 | `comum/bge.py` |
| 5 | vector_store | portas reader/writer + Qdrant | `comum/qdrant.py`, `research/gravar_vetores.py` |
| 6 | graph | portas + Neo4j | `comum/neo4j.py`, `research/gravar_grafo.py` |
| 7 | knowledge | Entity/Assertion, spaCy/GLiNER/GLiREL, LLM | `research/extrair_entidades.py`, `resolver_entidade.py`, `consolidar.py`, `enriquecer.py`, `comum/nlp_local.py`, `comum/llm.py` |
| 8 | retrieval | estratégias, RRF, vizinhança, apresentação | `search/` |
| 9 | ingestion + CLI | `IngestBook`, `presentation/cli`, `provisioning` | `research/`, `infra/`, `comum/` restantes |
| 10 | corte de dados + docs | esquema/coleções/constraints em inglês, `infra reset`, reingestão, `CLAUDE.md`/`README`/`COMO_USAR`/`COMANDOS` atualizados | dicionários de mapeamento temporários |

O contrato JSON V4/V5 é definido pelos nomes de campo das dataclasses, então ele vira
inglês já na **fase 1** — não na 10. As baselines de `tests/snapshots/{v4,v5}/` são
regravadas ali. Antes de regravar, vale rodar `tools/snapshot.py` com o código antigo,
aplicar o mapa de chaves de §6.2 ao resultado e comparar com a saída nova: é a única
checagem de equivalência barata que este plano oferece, e cobre justamente a fase de
maior risco (§10.2).

### Por que o corte de dados fica por último

O rename do banco é atômico — não existe meio-termo com metade das tabelas em inglês.
Nas fases 1-9 os adapters novos escrevem em código inglês contra colunas ainda em
português, via um dicionário de mapeamento por repositório (~10 linhas cada). Na fase 10
esses dicionários viram identidade e são deletados.

É isso que mantém o sistema rodável no meio do caminho — requisito da verificação
manual.

### Shims

Durante cada fase, o pacote antigo correspondente vira reexportação fina do novo, para
que os pacotes ainda não migrados continuem importando. O shim morre junto com o pacote,
no fim da própria fase.

---

## 9. Verificação

Manual, por decisão. Roteiro rodado ao fim de cada fase:

```
acervo infra status
acervo parse 1497 --tree            # estrutura idêntica à anterior
acervo ingest 1497                  # 6 etapas ok
acervo search "o que e a justica"   # passagens plausíveis, 3 estratégias respondendo
```

Único automatizado adicionado: `tests/test_dependency_rule.py` (§4). Os testes atuais
(`tests/test_fusao.py`, `tests/test_trechos.py`) são movidos e renomeados junto com o
código que exercitam. `tools/snapshot.py` acompanha o rename e tem as baselines
regravadas na fase 1, quando o contrato JSON muda de idioma.

---

## 10. Riscos assumidos

1. **Sem teste de equivalência.** Um campo trocado num mapper — `role` ↔ `voice`, ambos
   TEXT, ambos com valores curtos — não quebra nada: só devolve resultado errado, calado.
   A fase 10 é a mais exposta, porque é onde os mapeamentos deixam de existir.
2. **`estrategias.py`** (306 linhas acopladas a `Tag` do bs4) é a maior chance de
   regressão sutil na segmentação, e ela acontece logo na fase 1, quando as baselines de
   snapshot ainda estão em português. Mitigação disponível: comparar a saída nova com as
   baselines antigas passadas pelo mapa de chaves (§8) antes de regravá-las.
3. **Nomes de topo genéricos** (`domain`, `shared`, …) no site-packages. Mitigação: venv
   dedicada, nunca instalação global.
4. **`.env` local fora do git** precisa ser reescrito à mão na fase 10; esquecer isso faz
   o sistema rodar em defaults sem avisar.
5. **Reingestão custa CPU/GPU** — todo o acervo é reembeddado com BGE-M3 na fase 10.

---

## 11. Referências

- `docs/superpowers/specs/2026-07-25-acervo-semantico-design.md` — design do acervo.
- `docs/superpowers/specs/2026-07-25-acervo-grafo-neo4j-design.md` — camada de grafo.
- `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md` — fragmento vs
  trecho (aqui, `fragment` vs `window`).
- `docs/modelo_estruturado_v5.md` — contrato V5 e as 5 famílias de HTML.
