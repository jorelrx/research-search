# Conversão para FastAPI: o acervo como fonte consultável por HTTP

Data: 2026-08-25

## Problema

O acervo só é alcançável por um humano num terminal. `acervo search` carrega o
BGE-M3 (~2.5GB, dezenas de segundos), responde uma pergunta e morre — a próxima
pergunta paga a carga de novo. Não há como um agente, um script ou um
front-end consultarem o material.

O uso pretendido mudou: o acervo passa a ser fonte de referência para escrever
textos, roteiros e scripts, consultada tanto por uma pessoa quanto por um
agente LLM. Isso exige três coisas que a CLI não dá:

1. **modelo residente** — uma carga, muitas perguntas;
2. **superfície consultável em vários níveis** — hoje só existe busca de
   passagem; falta descobrir *livros* sobre um tema e navegar a estrutura;
3. **escolha de estratégia por consulta** — `STRATEGIES` é variável de ambiente
   do processo, então trocar `dense,lexical` por `lexical` exige reiniciar.

## Escopo

Dentro:

- `presentation/api/`, uma segunda frente de apresentação ao lado da CLI;
- endpoints de busca, catálogo, navegação, descoberta e mutação;
- recurso `job` com fila em Postgres e progresso por SSE, para ingest e reindex;
- coleção Qdrant `books` com um vetor de metadados por livro, e a etapa de
  ingestão que a escreve;
- pool de conexões Postgres;
- remoção dos 7 comandos de CLI que viram endpoint;
- correção das mensagens e da documentação que citam comandos deletados.

Fora (decidido, não omitido):

- **autenticação, rate limit, CORS** — o serviço faz bind em `127.0.0.1` e
  atende um operador e o agente dele. Nada disso se justifica hoje, e cada um
  deles é escopo real;
- **qualquer LLM.** `division.summary` existe no schema e é sempre NULL. Não há
  endpoint de resumo, e esta spec não introduz um gerador — a regra vale para a
  API como valia para a CLI;
- **agregação de fragmentos para relevância de livro.** Decidido em favor do
  vetor de metadados; ver "Consequência aceita" abaixo;
- **worker em processo separado.** O desenho o permite sem mudar código; ver
  "Caminho de migração";
- **migração de dados.** Tudo que entra no schema entra aditivo.

## Repartição entre CLI e API

A CLI fica com o que é diagnóstico de máquina; a API fica com o acervo.

| frente | comandos / rotas |
|---|---|
| CLI `acervo` | `infra start\|stop\|status\|reset` |
| API | busca, catálogo, navegação, descoberta, ingest, reindex, remove, parse |

Deletados de `presentation/cli/commands/`: `discover.py`, `ingest.py`,
`list_books.py`, `parse.py`, `reindex.py`, `remove.py`, `search.py`. `main.py`
encolhe para registrar só `infra`.

`formatters/console.py` morre se nada em `infra` o usar.
`formatters/json_output.py` vira base dos schemas pydantic.
`progress/rich_reporter.py` fica — `acervo infra start` continua desenhando
painel.

## Arquitetura: um processo

```
presentation/
  container.py        <- sobe de cli/, composition root dos dois
  strategies.py       <- sobe de cli/, a API precisa para o param `strategy`
  cli/
    main.py           só `infra`
    commands/infra.py
  api/
    main.py           app, lifespan, serve()
    deps.py           container em app.state
    routers/          search, books, fragments, divisions, jobs, discover, admin, health
    schemas/          pydantic
    progress.py       JobProgress: ProgressReporter -> registry + tabela job
    registry.py       JobRegistry em memória
    worker.py         thread daemon, drena a fila
  formatters/
  progress/
```

Um `uvicorn`. O worker é uma thread dentro do mesmo processo.

**Por que um processo:** o worker precisa do BGE-M3 para vetorizar, então
separá-lo custa uma segunda cópia residente (~5GB no total). Com um operador e
ingestão rara — 20 livros ao longo de meses — pagar 2.5GB permanentes para
evitar lentidão ocasional é troca ruim.

**Custo aceito:** ingest e busca dividem o modelo, serializados por um lock.
`StoreVectors` chama `encode_documents` uma vez **por fragmento** (~6 janelas),
então uma busca durante ingestão espera um fragmento, não o livro — centenas de
milissegundos, não minutos.

### Caminho de migração

`worker.py` já tira trabalho da fila com `FOR UPDATE SKIP LOCKED`. Promovê-lo a
processo separado é mudar o entry point, não o código: a fila em Postgres já é
o desacoplamento entre quem enfileira e quem executa.

## Inventário de endpoints

### Busca

| método | rota | descrição |
|---|---|---|
| `GET` | `/search` | pergunta + filtros, ranqueado. O endpoint principal. |
| `GET` | `/books/search` | `q` contra o vetor de metadados de livro. |
| `GET` | `/divisions/search` | capítulos por título, via `division.title_tsv`. |
| `GET` | `/fragments` | só filtro, sem `q`. Ordem de leitura, paginado. |

`/search` aceita `q` (obrigatório), `strategy` (default de `settings`), `book`,
`author`, `language`, `role`, `voice` (repetíveis), `top`, `rerank`, `excerpt`
(palavras por passagem, 0 = texto inteiro), `explain`, `neighbours`.

`strategy=lexical` consulta só Postgres; `strategy=dense,sparse` só Qdrant;
qualquer combinação é válida. É a seleção por consulta que a variável de
ambiente não permitia.

`/divisions/search` usa o índice GIN `division_tsv`, que já existe no schema e
que nenhuma estratégia consultava.

`/fragments` aceita `book`, `author`, `language`, `role`, `voice`, `type`,
`limit`, `offset`, e devolve `{"total": n, "items": [...]}` ordenado por
`(book_id, global_order)` — a ordem de leitura, que o índice `fragment_order` já
serve. Não carrega modelo nenhum: sem `q` não há vetor a produzir.

`/books/{id}/parse` é síncrono e **busca o HTML na rede** antes de parsear, então
responde em segundos, não em milissegundos. Fica síncrono mesmo assim: não grava
nada, e transformá-lo em job custaria mais do que a espera.

### Catálogo e navegação

| método | rota | descrição |
|---|---|---|
| `GET` | `/books` | livros ingeridos: status, coverage, contagens, integridade densa. O antigo `acervo list`. |
| `GET` | `/books/{id}` | ficha: metadados, subjects, autores, estatísticas, warnings do parser. |
| `GET` | `/books/{id}/divisions` | a árvore de capítulos. |
| `GET` | `/books/{id}/fragments/{path}` | uma passagem pelo caminho canônico, com vizinhos e notas citadas. |
| `GET` | `/discover` | Gutendex, fora do acervo. |
| `GET` | `/books/{id}/parse` | parse sem gravar. O antigo `acervo parse --tree`. |

### Mutação

| método | rota | descrição |
|---|---|---|
| `POST` | `/books/{id}/ingest` | 202 + job. Corpo `{"reingest": bool}` |
| `POST` | `/books/{id}/reindex` | 202 + job |
| `DELETE` | `/books/{id}` | síncrono — dois deletes |
| `POST` | `/admin/book-vectors/backfill` | 202 + job. `?all=true` refaz todos. |

### Jobs e saúde

| método | rota | descrição |
|---|---|---|
| `GET` | `/jobs`, `/jobs/{id}` | fila e estado |
| `GET` | `/jobs/{id}/events` | SSE do `ProgressReporter` |
| `DELETE` | `/jobs/{id}` | cancela |
| `GET` | `/health` | Postgres e Qdrant alcançáveis, modelo carregado, amostra de integridade nas duas coleções |

### Forma da resposta de `/search`

```json
{ "question": "o que é ética?", "took_ms": 412, "candidates": 218,
  "warnings": [],
  "passages": [
    { "path": "2.1.p3", "book_id": 2680, "book_title": "Meditations",
      "authors": ["Marcus Aurelius"], "breadcrumb": "Book II > 1",
      "text": "...", "url": "https://...#anchor",
      "score": 0.031, "strategies": {"dense": 0.71, "lexical": 1.0} } ] }
```

`strategies` só sai com `explain=true`; `neighbours` só com `neighbours=true`.
Ambos dobram o payload, e o consumidor é frequentemente um agente com contexto
limitado — a resposta magra é o default.

## Recurso `job`

### Tabela

```sql
CREATE TABLE IF NOT EXISTS job (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,              -- 'ingest' | 'reindex' | 'backfill'
  book_id       INTEGER,                    -- sem FK e nulável, de propósito
  params        JSONB NOT NULL DEFAULT '{}',
  state         TEXT NOT NULL,              -- queued|running|completed|failed|cancelled
  stages        JSONB,                      -- o que plan() anunciou
  stage         TEXT,
  stage_index   INTEGER,
  done          INTEGER NOT NULL DEFAULT 0,
  total         INTEGER,
  detail        TEXT,
  notes         JSONB NOT NULL DEFAULT '[]',
  result        JSONB,
  error         TEXT,
  cancel_requested BOOLEAN NOT NULL DEFAULT false,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  started_at    TIMESTAMPTZ,
  finished_at   TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS job_queue ON job (state, created_at);
```

`book_id` é **sem foreign key** porque um job de ingest para um livro nunca
visto nasce antes de existir linha em `book`, e é **nulável** porque um job
`backfill` não é sobre um livro só. `schema_version` vai a `'4.0'`.

`provision()` já aplica `schema.sql` inteiro e tudo nele é `IF NOT EXISTS`, então
a tabela entra aditiva. Nenhum reset, nenhum dos 20 livros perdido.

### Dois níveis de verdade

`advance()` dispara uma vez por fragmento. Um `UPDATE` por chamada seriam
milhares por livro.

- **`JobRegistry` em memória** — verdade viva, resolução total, alimenta o SSE.
  Só é possível porque worker e API compartilham processo.
- **Tabela `job`** — durabilidade, histórico, fila. Escrita em: enfileiramento,
  início, troca de etapa, fim ou falha, e um throttle de 1s durante `advance`.

### `JobProgress`

Implementa `ProgressReporter`. A porta já existe e já é injetada em
`IngestBook` e `StoreVectors`, então **nenhum use case muda uma linha**.

`plan()` grava `stages` · `begin_stage`/`end_stage` movem `stage_index` ·
`set_total`/`advance` movem a barra · `detail` sobrescreve · `note` acumula ·
`paused()` é no-op, não há terminal.

### Cancelamento pela mesma porta

`JobProgress.advance()` lê `cancel_requested` e levanta `JobCancelled`. Todo
estágio de `IngestBook` fecha sob `except BaseException` e repropaga
(`ingest_book.py`), então a exceção sobe limpa — **nenhum cancel token novo
atravessando use cases**.

Granularidade: um fragmento. Estado parcial fica gravado, e isso é aceitável
porque ingest é resumível: a etapa de vetores pergunta ao Qdrant quais janelas
existem e reencoda só o que falta.

Job ainda `queued`: o `DELETE` marca cancelado direto; o worker nunca o vê.

### Worker

Thread daemon única, iniciada no `lifespan`:

```sql
UPDATE job SET state='running', started_at=now()
 WHERE id = (SELECT id FROM job WHERE state='queued'
              ORDER BY created_at LIMIT 1
              FOR UPDATE SKIP LOCKED)
RETURNING *;
```

Fila vazia: dorme 1s. `LISTEN/NOTIFY` cortaria essa latência mas exige conexão
dedicada — não se paga por 1s com um operador.

### Restart

No `lifespan`, todo job `running` volta a `queued` com a nota
`"servidor reiniciou"`. O worker o repega. Seguro e barato: `_decide` pula
livro já `completed` sem tocar na rede, e a etapa de vetores retoma por
fragmento.

### SSE

`GET /jobs/{id}/events` emite **snapshot de estado, não log** — um cliente lento
perde quadros intermediários e só o último importa. Heartbeat a cada 15s. Job já
terminado: um snapshot final vindo do Postgres, e fecha. Nunca pendura conexão.

## Vetor de metadados por livro

### Coleção `books`, e a morte de `divisions`

`divisions` é criada por `create_collections()` e nunca escrita nem lida.
Reaproveitá-la para livros seria mentir no nome, então nasce `books` e as linhas
que criam `divisions` saem.

Instalação que já existe fica com uma coleção órfã parada — mesma política já
declarada para as tabelas `assertion`/`enrichment`: nada migra, nada quebra,
`acervo infra reset` limpa.

`books` espelha `fragments`: **dense + sparse**, payload index em `language` e
`authors`. Sparse porque metade do caso de uso é nome próprio ("plato") e a
outra metade é tema ("estoicismo").

Ressalva registrada: `Modifier.IDF` sobre 20 documentos é IDF quase sem sinal. A
metade sparse só passa a contribuir com o acervo maior; a densa carrega o peso
agora.

### O texto embeddado

Montado só do Postgres — `book` + `book_author` + `author`:

```
Meditations
Marcus Aurelius
Ethics; Stoics; Conduct of life
```

Título, subtítulo, autores, subjects. É por isso que `q=plato` acha *The
Republic*: o nome do autor está dentro do texto embeddado.

### Onde é escrito

`IngestBook` ganha uma quinta etapa. `_STAGE_LABELS` vira `1/5`…`5/5`, com
`"5/5 book vector"` — a numeração continua morando num lugar só.

A etapa chama `StoreBookVector` (`application/vector_store/`), use case próprio
porque `ReindexBook` precisa do mesmo e `StoreVectors` recebe fragmentos, não
livros. Custo em tempo: um embed, sub-segundo numa ingestão de minutos.

`ReindexBook` tem `_STAGE_LABELS` próprio e vai de `1/2`…`2/2` para `1/3`…`3/3`,
com `"3/3 book vector"`. Cada use case é dono do nome e da numeração das
próprias etapas — é a regra de propriedade já registrada na CLAUDE.md, e ela
continua valendo.

**Defesa de vetor zerado.** `_reject_zero_vectors` já existe em
`store_vectors.py`, mesmo pacote; `StoreBookVector` a importa e usa. Um livro
com vetor de norma zero responderia score baixo e nunca erro — exatamente o
desastre documentado em 2026-08-03 e 2026-08-24. `/health` passa a amostrar as
duas coleções.

### Backfill

`POST /admin/book-vectors/backfill` encoda só os livros sem vetor. Não é
reindex: reindex re-encoda milhares de janelas, e aqui basta um embed por livro.
Vinte livros levam segundos.

### Consequência aceita

`/books/search` casa **catalogação, não conteúdo**. Um livro que discute
estoicismo a fundo mas está catalogado apenas como `"Ethics"` não aparece.

Foi a troca escolhida sobre a alternativa (agregar scores de fragmentos por
`book_id` via `query_points_groups`), que casaria conteúdo ao custo de rodar a
busca de passagens inteira e normalizar por tamanho de livro.

Se o buraco incomodar depois, a agregação entra como segunda lista fundida por
`domain/retrieval/rrf.py`, sem desfazer nada desta spec.

`/books/search` não devolve passagens de propósito. O fluxo pretendido é:

```
GET /books/search?q=estoicismo         -> descobre 2680
GET /search?q=o que é dever&book=2680  -> extrai o material
```

## Ciclo de vida e concorrência

### Pool de conexões

`connect()` abre conexão nova a cada chamada. Um único `/search` abre três ou
quatro — `LexicalStrategy`, hidratação, `Neighborhood` — cada uma com handshake
e autenticação. Sob um agente consultando em série, isso esgota
`max_connections`.

`connect()` mantém a assinatura exata — contextmanager, commit no sucesso,
rollback no erro — e por dentro passa a tirar de um `psycopg_pool.ConnectionPool`
criado preguiçosamente. `pool.connection()` já commita na saída limpa, então o
contrato é idêntico e **nenhum dos ~15 pontos de chamada muda**.

`available()` não usa o pool de propósito: é health check, e um pool saudável
mascararia um Postgres doente.

### Modelos

`lifespan` constrói o container uma vez e o guarda em `app.state`. BGE-M3
carrega ali, uma vez.

O reranker é **preguiçoso e cacheado**: a primeira requisição com `rerank=true`
paga a carga, as seguintes não, e um lock impede que duas concorrentes carreguem
duas vezes. `PRELOAD_RERANKER=1` para quem prefere pagar no boot.

### Serialização

Um `threading.Lock` em volta do encode. FlagEmbedding não se declara
thread-safe, e worker e busca dividem o mesmo modelo.

Endpoints são `def`, não `async def`: Starlette os joga no threadpool sozinho, e
torch bloqueia de qualquer forma. `async def` aqui travaria o event loop e mataria
o SSE junto.

## Contrato de erro

`_run_strategies` captura exceção por estratégia e devolve lista vazia com
warning. Se **todas** falharem, `SearchAcervo` devolve zero passagens sem
levantar nada, e a CLI imprime "found nothing in the acervo".

Ou seja: **"não achei" e "tudo quebrado" são hoje indistinguíveis**. Num terminal
isso passa; numa API consumida por agente é veneno — o agente conclui que o
acervo não cobre o assunto quando o Qdrant está fora do ar.

| situação | resposta |
|---|---|
| `q` ausente em `/search` | 422 |
| livro não existe | 404 |
| nada casou, estratégias saudáveis | 200, `passages: []`, registra em `unanswered_questions.txt` |
| **toda** estratégia falhou | 503 + `warnings[]`, **não** registra |
| estratégia parcial falhou | 200 + `warnings[]` |
| `InsufficientCoverage` no ingest | job `failed`, com o coverage e a dica de `reingest: true` |
| `ZeroDenseVector` | job `failed`, fragmento e janela nomeados |
| Postgres ou Qdrant fora | 503 |

`SearchAcervo` não muda: a distinção mora no router, que é onde código de status
HTTP tem lugar.

## Mensagens que passam a mentir

Deletar comandos deixa para trás strings que os citam. Duas são **voltadas ao
usuário** e vazam direto para dentro da resposta da API:

| arquivo | string | vira |
|---|---|---|
| `application/ingestion/ingest_book.py` | `"use --reingest to ignore."` | `'{"reingest": true}' no corpo` |
| `application/vector_store/reindex_book.py` | `"Ingest it first: acervo ingest {id}"` | `POST /books/{id}/ingest` |

Três são comentário ou docstring — não vazam, mas nomeiam comando que deixou de
existir: `fragment_repository.py` ("o caminho de leitura por trás de
`acervo reindex`"), `fragment_vector_repository.py` ("`acervo list` amostra") e
`shared/exceptions/__init__.py` ("`acervo list` reporta o livro como
completed").

Prosa a reescrever: `CLAUDE.md` (as seções de comandos, o pipeline de quatro
etapas que passa a cinco, e a repartição CLI/API), `docs/COMANDOS.md` e
`docs/COMO_USAR.md`. Esses três documentam a CLI inteira, e sete oitavos dela
deixam de existir.

## Regra de dependência

`tests/test_dependency_rule.py` cresce junto:

- `fastapi`, `starlette`, `pydantic`, `uvicorn`, `sse_starlette` entram em
  `RENDERING_BANNED_OUTSIDE_PRESENTATION` — mesmo argumento do `rich`. HTTP é
  detalhe de apresentação; nenhum use case pode saber que existe;
- `psycopg_pool` entra em `THIRD_PARTY_BANNED_IN_DOMAIN`.

## Dependências e entry points

Novas: `fastapi`, `uvicorn[standard]`, `pydantic>=2`, `sse-starlette`,
`psycopg[binary,pool]`.

**Nos dois arquivos** — `requirements.txt` e `pyproject.toml`. O pin do
`qdrant-client` morou só no `requirements.txt` e o índice denso zerou inteiro em
2026-08-24 porque `pip install -e .` resolve o `pyproject.toml`.

```toml
[project.scripts]
acervo     = "presentation.cli.main:main"     # só infra
acervo-api = "presentation.api.main:serve"
```

`serve()` faz bind em `127.0.0.1` por default. Sem autenticação, o serviço não
escuta na rede sem alguém pedir explicitamente.

## Testes

### Novos, sem stores

- `test_job_progress.py` — `JobProgress` cumpre `ProgressReporter` inteiro;
  `advance()` levanta `JobCancelled` com a flag ligada; o throttle escreve no
  máximo uma vez por segundo.
- `test_api_search.py` — `TestClient` sobre container falso. `strategy=dense,lexical`
  monta os adapters certos; os filtros chegam em `Filters`; o all-fail vira 503.
- `test_api_jobs.py` — 202 com id; transições de estado; cancel em `queued`; o
  SSE emite e **termina**.
- `test_worker.py` — drena a fila, marca running/completed/failed; `running`
  volta a `queued` no boot.
- `test_book_vector.py` — montagem do texto a partir de book+authors+subjects;
  recusa de vetor zerado.

### Existentes que crescem

- `test_dependency_rule.py` — os bans acima.
- `test_port_conformance.py` — as portas novas entram no mesmo confronto de
  assinatura. É o teste que existe porque uma `Protocol` que ninguém checa é
  comentário.
- `test_ingest_command.py` — reescrito contra o endpoint, não deletado.

### Live

- `test_api_live.py` — container real: `/health`, `/search` devolve algo,
  `/books/search?q=stoicism` acha o 2680.
- `test_dense_integrity_live.py` — varre **as duas** coleções. Amostrar foi o que
  deixou a corrupção passar duas vezes; a coleção nova não nasce com a mesma
  brecha.

### O que prova que a conversão não estragou a busca

`tools/evaluate.py` e `tools/experiment_windows.py` chamam use case direto e
`SearchAcervo` não muda de assinatura. As 109 perguntas do gabarito e a tabela
de degradação seguem valendo, e é nelas que a regressão apareceria.
