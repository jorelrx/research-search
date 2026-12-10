# Referência de comandos

Duas frentes. A CLI (`acervo`) só cuida do ciclo de vida dos três bancos —
subir, derrubar, inspecionar, apagar. Tudo que toca o acervo em si (buscar,
catalogar, ingerir, remover, reindexar) é a API HTTP (`acervo-api`), servida em
`127.0.0.1:8000` **sem autenticação** — não exponha essa porta fora de uma
máquina de confiança.

```bash
pip install -r requirements.txt
pip install -e .                # console scripts `acervo` e `acervo-api`
copy .env.example .env          # Linux/macOS: cp .env.example .env

acervo infra start              # sobe Postgres/Qdrant/Neo4j
acervo-api                      # sobe a API em 127.0.0.1:8000
```

Para o passo a passo com `curl` e explicação de cada resposta, veja
[`COMO_USAR.md`](COMO_USAR.md). Com a API no ar, `http://127.0.0.1:8000/docs`
serve a mesma referência interativa (Swagger UI), gerada do código — o que
segue aqui é a mesma verdade, em prosa.

## `acervo infra` — sobe/derruba/inspeciona os bancos

| Comando/flag | O que faz |
|---|---|
| `acervo infra start` | Sobe Postgres/Qdrant/Neo4j (Docker Compose), espera o healthcheck de cada um, aplica o esquema SQL e cria as coleções do Qdrant. Idempotente. |
| `acervo infra stop` | Derruba os containers e a rede Docker. Os dados ficam nos bind mounts em `dados/` — não são apagados. |
| `acervo infra status` | Reporta a saúde dos três bancos (`ok`/`DOWN`) e, se todos `ok`, a contagem de livros/fragmentos no acervo e a integridade do índice denso (256 pontos amostrados). Sai com código `1` se algum serviço estiver `DOWN`. |
| `acervo infra reset` | **Apaga todos os dados dos três bancos (Postgres, Qdrant e Neo4j), sem volta.** Pede confirmação digitando literalmente `APAGAR`; qualquer outra entrada cancela. Depois de zerar, sobe a infraestrutura de novo (vazia). |

Exemplo de saída — `acervo infra start` (primeira subida):

```
 postgres Pulling / Pulled
 qdrant Pulling / Pulled
 Network research_default  Created
 Container acervo-postgres  Started
 Container acervo-qdrant  Started
starting the containers…
  qdrant: ready
  postgres: ready
applying the Postgres schema…
search config: version 1 active (env)
creating the Qdrant collections…
  created: fragments, books
infrastructure ready.
```

Exemplo de saída — `acervo infra status` (acervo com livros ingeridos, execução
real):

```
  ok    postgres   PostgreSQL 18.6 (Debian 18.6-1.pgdg13+2) on x86_64-pc-linux-gnu
  ok    qdrant     3 collections

  acervo: 20 books · 4103 fragments (4075 indexable)
  dense: ok in 256 sampled points
```

Quando a amostra encontra vetor zerado, a linha vira um alarme — a metade
semântica da busca está morta e nenhuma outra contagem enxerga isso. As duas
ações sugeridas já apontam para a API, não para um comando de CLI que não
existe mais:

```
  ! 256 of 256 sampled points carry a dense vector of zero norm - the semantic half of the search is dead
    run:  GET /books   (per book), then  POST /books/{id}/reindex
```

E quando as duas contagens dos bancos não fecham:

```
  ! divergence between stores: postgres=503 (indexable=502) qdrant=480
    run:  GET /books   (shows per book)
```

Exemplo de saída — `acervo infra status` com os containers derrubados:

```
  DOWN  postgres   connection timeout expired
  DOWN  qdrant     [WinError 10061] no connection could be made because the target machine actively refused it

  2 service(s) down. run:  acervo infra start
```

## Os 51 endpoints, gerados a partir de `app.routes`

Tabela gerada rodando o próprio processo, não escrita à mão. Nesta versão do
FastAPI (0.141) `app.routes` guarda cada `include_router` como um
`_IncludedRouter` não expandido — é preciso descer em `.original_router.routes`
para chegar nas rotas de verdade; num FastAPI mais antigo o `sorted(app.routes,
...)` direto já bastaria.

```bash
python - <<'PY'
from presentation.api.main import app

def flatten(routes):
    for route in routes:
        if type(route).__name__ == "_IncludedRouter":
            yield from flatten(route.original_router.routes)
        else:
            yield route

_BUILTIN = {"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"}

for route in sorted(flatten(app.routes), key=lambda r: getattr(r, "path", "")):
    methods = getattr(route, "methods", None)
    if methods and route.path not in _BUILTIN:  # Swagger/ReDoc, not the acervo
        print(f"{','.join(sorted(methods - {'HEAD', 'OPTIONS'})):8} {route.path}")
PY
```

Saída real:

```
POST     /admin/annotations/backfill
POST     /admin/book-vectors/backfill
POST     /admin/concepts/resolve
POST     /admin/graph/rebuild
POST     /admin/inherit
POST     /admin/mind/project
POST     /admin/relations/backfill
GET      /books
GET      /books/search
GET      /books/{book_id}
DELETE   /books/{book_id}
POST     /books/{book_id}/annotate
GET      /books/{book_id}/annotations
GET      /books/{book_id}/divisions
GET      /books/{book_id}/echoes
GET      /books/{book_id}/fragments/{path}
POST     /books/{book_id}/ingest
POST     /books/{book_id}/link
GET      /books/{book_id}/parse
GET      /books/{book_id}/process
POST     /books/{book_id}/reindex
POST     /books/{book_id}/relate
GET      /books/{book_id}/relations
GET      /concepts/search
GET      /concepts/{concept_id}/debate
GET      /concepts/{concept_id}/positions
GET      /discover
GET      /divisions/search
GET      /fragments
GET      /growth/gaps
GET      /growth/analysis
POST     /growth/analysis/run
GET      /growth/gaps/{gap_id}
GET      /growth/gaps/{gap_id}/analysis
POST     /growth/gaps/{gap_id}/reopen
POST     /growth/requests
POST     /growth/run
GET      /growth/runs
GET      /growth/runs/{job_id}
GET      /growth/settings
PATCH    /growth/settings
GET      /health
GET      /improvements
GET      /improvements/{improvement_id}
PATCH    /improvements/{improvement_id}
GET      /jobs
GET      /jobs/{job_id}
DELETE   /jobs/{job_id}
POST     /jobs/{job_id}/resume
GET      /jobs/{job_id}/events
GET      /search
GET      /search/config
POST     /search/config
POST     /search/config/tune
POST     /search/config/{version}/activate
POST     /search/{search_id}/feedback
```

(`GET /docs`, `GET /redoc` e `GET /openapi.json` também existem — são o
Swagger/ReDoc do FastAPI, não endpoints do acervo, e não entram na tabela
acima.)

## `GET /health` — o acervo está respondível agora?

Sem parâmetros. `503` quando Postgres ou Qdrant não respondem; `200` caso
contrário, mesmo que a amostra densa acuse corrupção — a corrupção é um
sintoma a mais no corpo da resposta, não um motivo para o próprio healthcheck
falhar.

```bash
curl -s localhost:8000/health
```

```json
{"postgres":{"ok":true,"detail":"PostgreSQL 18.6 (Debian 18.6-1.pgdg13+2) on x86_64-pc-linux-gnu"},
 "qdrant":{"ok":true,"detail":"3 collections"},
 "models":{"embedder":"loaded","reranker":"deferred"},
 "worker":"running",
 "dense":{"fragments":"ok","books":"ok"}}
```

`models.embedder` é `"loaded"` só quando o BGE-M3 está **de fato** na memória
(antes dizia `loaded` sempre que havia um container). O lifespan aquece o
modelo antes de aceitar conexão — uma `encode_query("warm-up")`, ~15–25 s de
subida a mais —, então a primeira busca não paga a carga (medido em
2026-11-26: primeira busca depois da subida em 0,49 s, contra 11,4 s frio na
dev em 2026-11-25). `WARMUP=0` (ou `false`) desliga; uma falha no aquecimento
vira aviso no log e a subida continua fria. `models.reranker` fica
`"deferred"` até o cross-encoder carregar: na primeira busca com
`rerank=true`, ou no boot com `PRELOAD_RERANKER=true`, que agora também pontua
um par de aquecimento (antes só construía o objeto e o modelo carregava no
primeiro pedido). `dense` amostra 256
pontos por coleção (`fragments` e `books` separadas) e usa os mesmos
veredictos de `acervo infra status`: `ok`, `DEAD`, `N/256` ou `empty`.

`worker` é `"running"` no processo que segura o advisory lock de worker da
versão e `"standby (another process holds the worker lock)"` num segundo
`acervo-api` da mesma `ACERVO_VERSION`: esse serve leitura e enfileira jobs,
mas quem os executa é o dono do lock. Três limites:

- um `acervo-api` com código de antes do lock não tenta pegá-lo e rouba os jobs
  do dono — numa atualização, pare o processo velho antes de subir o novo;
- se a conexão do lock cair (restart do Postgres), o lock some em silêncio e o
  processo segue rodando o worker; reinicie a API depois de reiniciar o
  Postgres;
- no standby, `GET /jobs/{id}/events` não mostra progresso (só heartbeats e o
  `state` final), porque o progresso vivo fica na memória do dono do lock;
  `GET /jobs/{id}` continua funcionando.

## Descoberta (`discover`, `parse`) — nada é escrito

### `GET /discover?q=<termo>` — procura no Gutendex

| Parâmetro | Obrigatório | O que faz |
|---|---|---|
| `q` | sim | Termo de busca — casa **título/autor** e **assunto/estante**, funde por id, ordena por `download_count`. |
| `refresh` | não (padrão `false`) | `true` re-consulta o Gutendex e reescreve o cache em disco, em vez de responder do que já está lá. |

Não há `limit`: o Gutendex não tem parâmetro de tamanho de página (fixa em 32),
então qualquer teto seria uma truncagem de uma página já baixada. Vem tudo o
que as duas frentes responderam, e `fronts` diz quanto cada uma tem no total e
onde está a página seguinte.

```bash
curl -s "localhost:8000/discover?q=plato"
```

```json
{"query":"plato","candidates":[
  {"id":55201,"title":"The Republic of Plato","authors":["Plato"],"languages":["en"],
   "subjects":["Justice -- Early works to 1800","..."],"download_count":34962,"ingested":true},
  {"id":1636,"title":"Phaedrus","authors":["Plato"],"languages":["en"],"subjects":["..."],
   "download_count":30436,"ingested":false}
],
 "fronts":{"search":{"count":312,"next":"https://gutendex.com/books/?page=2&search=plato"},
           "topic":{"count":41,"next":"https://gutendex.com/books/?page=2&topic=plato"}}}
```

`ingested` é decidido contra o catálogo do próprio acervo (`GET /books`), nunca
contra o Gutendex — que não faz ideia do que foi ingerido aqui.

A resposta do Gutendex fica em cache em disco (`.cache_gutendex/queries/`), e o
mesmo `q` na segunda vez não toca a rede: o endpoint de lista do Gutendex leva
segundos para responder, e cada `/discover` faz **duas** chamadas (uma por
`search`, uma por `topic`). O cache não expira — `refresh=true` é o que
reescreve, para quando o catálogo lá tiver crescido. Ver
[`GUTENDEX.md`](GUTENDEX.md).

### `GET /books/{book_id}/parse?tree=<bool>` — parseia sem gravar

| Parâmetro | O que faz |
|---|---|
| `book_id` (path) | Id do Gutendex a buscar e parsear. Não precisa já estar no acervo. |
| `tree` (padrão `true`) | `false` omite a árvore de divisões, só devolve título/estratégia/cobertura/avisos. |

Existe exatamente para ver uma cobertura baixa **antes** de se comprometer com
ela — o portão de 90% vive em `ingest`, não aqui.

```bash
curl -s "localhost:8000/books/1656/parse?tree=false"
```

```json
{"book_id":1656,"title":"Apology","strategy":"headings","confidence":0.88,
 "coverage":1.0,
 "warnings":["single h1 treated as the book title, not as a division",
             "2 divisions confirmed by the book's table of contents"],
 "divisions":[]}
```

Book id não encontrado no Gutendex/Project Gutenberg → `404`.

## Catálogo (`books`, `fragments`) — leitura

### `GET /books` — todo livro no acervo

Sem parâmetros — sempre a lista inteira.

```bash
curl -s localhost:8000/books
```

```json
{"total":20,"books":[
  {"id":1656,"title":"Apology","authors":[],"languages":["en"],
   "subjects":["Classical literature","Philosophy, Ancient","..."],
   "fragments":null,"stage":"completed","dense":"ok"}
]}
```

`dense` amostra 64 pontos **daquele** livro (`ok` / `3/64` / `DEAD` /
`empty`); um `DEAD` ou `N/64` marca `stage` como `corrupt` mesmo que a
ingestão tenha terminado sem erro — é exatamente o vetor de 1024 zeros que não
levanta exceção em lugar nenhum (ver `CLAUDE.md` §"Vetor denso zerado").

### `GET /books/{book_id}` — um livro

```bash
curl -s localhost:8000/books/2680
```

```json
{"id":2680,"title":"Meditations","authors":["Marcus Aurelius, Emperor of Rome"],
 "languages":["en"],"subjects":["Ethics","Life","Stoics"],"stage":"completed",
 "dense":"ok","subtitle":"","publication_year":null,"coverage":0.998,
 "parse_strategy":"headings","confidence":0.85,
 "warnings":["single h1 treated as the book title, not as a division"],
 "url":"https://www.gutenberg.org/ebooks/2680"}
```

Livro não ingerido → `404`. A listagem e o detalhe trazem também `mind_phase`
(`pending`, `annotated`, `related`, `projected`; `null` sem linha em
`book_mind`).

### `GET /books/{book_id}/process` — o que o pipeline fez com o livro

```bash
curl -s localhost:8001/books/2680/process
```

`ingestion` (o job `ingest` mais recente do livro: `job_id`, `state`,
`stages`, `stage`, `error`, `finished_at`; `null` sem job), `mind` (`phase`,
`updated_at`; `null` sem linha), `annotation` (`eligible`, `ok`, `error`,
`pending`: os fragmentos que o `AnnotateBook` anotaria, contados pelo status
da anotação na versão atual do prompt), `relations` (`pairs`, `ok`, `failed`:
pares julgados com o livro em qualquer dos lados) e `analyses` (`gap_id`,
`analysis_id`, `stage`, `created_at` das análises de lacuna cujos livros
incluem este). Livro não ingerido → `404`.

### `GET /books/{book_id}/divisions` — a árvore de capítulos

```bash
curl -s localhost:8000/books/2680/divisions
```

Devolve `{"book_id": 2680, "divisions": [...]}` — a mesma forma de nó que
`/books/{id}/parse`, recursiva em `children`. Livro não ingerido → `404`.

### `GET /books/{book_id}/fragments/{path}` — uma passagem por citação

| Parâmetro | O que faz |
|---|---|
| `path` (path) | O endereço canônico do fragmento (ex. `9.f3` — divisão 9, fragmento 3). |
| `radius` (padrão 1, 0–5) | Quantos fragmentos vizinhos (antes e depois) trazer junto. `0` omite `neighbours`. |
| `claims` (padrão `false`) | `claims=true` inclui `claims`: as afirmações anotadas no fragmento, a mesma forma de `GET /search?claims=true`. `[]` quando o fragmento não foi anotado; `null` sem o parâmetro. |

O endpoint de citação: um agente que guardou um `path` de uma resposta de
busca usa isto para reler o trecho exato depois.

```bash
curl -s "localhost:8000/books/2680/fragments/9.f3?radius=1"
```

```json
{"book_id":2680,"path":"9.f3","breadcrumb":"Meditations › THE FIFTH BOOK",
 "text":"VI. Such there be, who when they have done a good turn to any, are ready to set them on the score for it, ...",
 "role":"content","voice":"author","language":"en","word_count":118,"anchor":"",
 "neighbours":["...", "..."]}
```

`path` inexistente no livro → `404`.

### `GET /fragments` — listagem filtrada, sem pergunta

Nunca chama o embedder — sem `q` não há vetor a produzir, então uma listagem
não paga por um.

| Parâmetro | O que faz |
|---|---|
| `book` (repetível) | Filtra por id de livro. |
| `author` (repetível) | Filtra por nome de autor. |
| `language` | Filtra por idioma. |
| `role` | Filtra pelo `role` semântico (`content`, `preface`, `introduction`, …). |
| `voice` | Filtra por quem "fala" (`author`, `translator`, `editor`…). |
| `division` | O path de uma divisão do **único** `book` pedido: todos os fragmentos dela e das subdivisões, **indexáveis ou não** (um título ou epígrafe fora do índice faz parte do capítulo), em ordem de leitura. Sem exatamente um `book` → `422` (`division needs exactly one book`); divisão que não existe no livro → `404`. Sem `division`, só os indexáveis, como sempre. |
| `limit` (padrão 50, máx 500) | Tamanho da página. |
| `offset` (padrão 0) | Deslocamento da página. |

Cada item traz `indexable` (`false` só aparece com `division=`).

```bash
curl -s "localhost:8000/fragments?book=2680&limit=2"
curl -s "localhost:8001/fragments?book=57628&division=2.2.24&limit=500"   # um capítulo inteiro
```

```json
{"total":184,"limit":2,"offset":0,"items":[
  {"book_id":2680,"path":"2.f1","breadcrumb":"Meditations › BOOKS",
   "text":"INTRODUCTION\n\nHIS FIRST BOOK\n\n...","role":"content","voice":"author",
   "language":"en","word_count":40,"anchor":"","neighbours":null}
]}
```

## Busca — só lê, exceto o registro de lacunas

### `GET /books/search` — encontrar *onde* olhar, pela catalogação

Casa a **catalogação** (título, autores, assuntos), não o texto — um livro que
discute estoicismo à exaustão mas está catalogado só como "Ética" não aparece
aqui. O fluxo pensado é duas chamadas: esta para achar o livro, `GET /search`
para ler o conteúdo.

| Parâmetro | O que faz |
|---|---|
| `q` | Obrigatório. |
| `language` | Filtra por idioma. |
| `author` (repetível) | Filtra por autor. |
| `limit` (padrão 20, máx 100) | Quantos livros trazer. |

```bash
curl -s "localhost:8000/books/search?q=estoicismo"
```

```json
{"query":"estoicismo","books":[
  {"book_id":2680,"title":"Meditations","authors":["Marcus Aurelius, Emperor of Rome"],
   "languages":["en"],"subjects":["Ethics","Life","Stoics"],"score":0.3878,
   "url":"https://www.gutenberg.org/ebooks/2680"}
]}
```

### `GET /divisions/search` — achar um capítulo pelo título

Lê `division_tsv`, um índice GIN do Postgres que existe desde o refactor Clean
Architecture e que nada consultava até este endpoint.

| Parâmetro | O que faz |
|---|---|
| `q` | Obrigatório. |
| `book` | Restringe a um livro. |
| `limit` (padrão 20, máx 100) | Quantas divisões trazer. |

```bash
curl -s "localhost:8000/divisions/search?q=book&book=2680"
```

```json
{"query":"book","divisions":[
  {"book_id":2680,"book_title":"Meditations","path":"5","title":"THE FIRST BOOK","rank":0.0608}
],"warnings":[]}
```

`warnings` avisa quando `q` é **só stopwords** em alguma das configurações de
busca textual dos livros no escopo (o idioma principal de cada um):
`"q has only stopwords in english: titles in those languages cannot match it"`
— `will` em inglês, por exemplo, nunca casa um título, e sem o aviso a lista
vazia pareceria falta de capítulo. Status `200` de sempre.

### `GET /search` — a pergunta em si

| Parâmetro | O que faz |
|---|---|
| `q` | Obrigatório. |
| `strategy` | Subconjunto separado por vírgula de `dense,sparse,lexical`. `lexical` só lê Postgres; `dense`/`sparse` só leem Qdrant. Padrão: as estratégias da configuração ativa (`GET /search/config`; a versão 1 vem de `STRATEGIES`, `dense,lexical`). Troca só a lista: pesos, `rrf_k` e piso do esparso continuam os da ativa. Nome inválido → `422`. |
| `book` (repetível) | Filtra por id de livro. |
| `author` (repetível) | Filtra por autor. |
| `language` | Filtra por idioma. |
| `role` | Filtra pelo `role` semântico. |
| `voice` | Filtra por quem "fala". |
| `top` | Quantas passagens retornar (padrão `DEFAULT_TOP` do `.env`, `8`). |
| `excerpt` (padrão 120) | Palavras por passagem; `0` devolve o fragmento inteiro. |
| `rerank` (padrão `false`) | Reordena com o cross-encoder `bge-reranker-v2-m3`, sobre `RERANK_CANDIDATES` (12) passagens. ~11 s por busca nesta CPU (int8, 16 threads; eram ~70 s com fp32 e 40 candidatos); a primeira chamada do processo paga o carregamento do modelo (~20s) a menos que `PRELOAD_RERANKER=true`. |
| `explain` (padrão `false`) | Inclui `strategies`: o score bruto de cada estratégia que achou aquela passagem. |
| `neighbours` (padrão `false`) | Inclui os fragmentos vizinhos de cada passagem. |
| `notes` (padrão `false`) | Inclui notas de rodapé citadas nas três primeiras passagens, com `label` e `text`. |
| `claims` (padrão `false`) | `claims=true` inclui, em cada passagem (nunca nos vizinhos), `claims: [{id, speaker, speaker_name, stance, quote, text_pt, concepts: [{id, label_en, label_pt}]}]` — as afirmações que a anotação ancorou no fragmento. Uma consulta ao Postgres para todas as passagens, sem Neo4j e sem modelo. `[]` = passagem não anotada; `null` = não pedido, ou a leitura falhou (então vem um `warnings` `"claims: …"` e o status continua o da busca). `speaker_name` vem como gravado. |

```bash
curl -s "localhost:8000/search?q=what+is+justice%3F&book=55201&top=1"
```

```json
{"question":"what is justice?","took_ms":214,"candidates":159,"warnings":[],
 "passages":[{"path":"3.f15","book_id":55201,"book_title":"The Republic of Plato",
   "authors":["Plato"],"breadcrumb":"The Republic of Plato › INTRODUCTION AND ANALYSIS",
   "text":"The description of old age is finished, and Plato, as his manner is, has touched the key-note of the whole work in asking for the definition of justice...",
   "url":"https://www.gutenberg.org/ebooks/55201#intro","voice":"author",
   "role":"content","language":"en","score":0.0352,
   "rerank_score":null,"strategies":null,"neighbours":null}]}
```

`took_ms` mede só a busca (`SearchAcervo`: estratégias, fusão, hidratação,
rerank). A leitura das afirmações de `claims=true` não entra nele: meça-a no
relógio do cliente.

**O contrato 503.** `SearchAcervo` devolve a mesma lista vazia tanto para
"nada bate com a pergunta" quanto para "toda estratégia falhou" (Qdrant fora
do ar, Postgres travado) — de dentro da busca as duas são indistinguíveis. O
handler as separa: se **todas** as estratégias configuradas avisaram e nada
voltou, a resposta é `503` (`passages: []`, `warnings` preenchido) e a
pergunta **não** é gravada em `dados/unanswered_questions.txt` — um acervo
quebrado não é uma lacuna de cobertura. Se nada bate e não há avisos, é `200`
com `passages: []`, e essa é a única situação gravada como pergunta sem
resposta.

## Escrita no acervo (`ingest`, `reindex`, `remove`, `backfill`)

Ingestão e reindexação demoram minutos — os dois endpoints devolvem `202` e um
job na hora, acompanhado por `GET /jobs/{job_id}` ou por SSE em `GET
/jobs/{job_id}/events`. Remoção é rápida e responde direto.

### `POST /books/{book_id}/ingest` — os 6 passos

| Corpo (JSON, opcional) | O que faz |
|---|---|
| `{"reingest": true}` | Reprocessa mesmo se `completed`, substitui o texto em uma transação e força nova vetorização. Preserva o livro anterior se a preparação ou a transação textual falhar. Não ignora a cobertura mínima. |
| `{"allow_low_coverage": true}` | Aceita explicitamente cobertura inferior a `MIN_COVERAGE`. Pode ser combinado com `reingest`. Sem reprocessamento forçado, um livro já concluído com as mesmas versões continua sendo pulado. |

Sem checagem de existência prévia: ingerir um id que o acervo nunca viu é o
caso normal.

```bash
curl -s -X POST localhost:8000/books/2680/ingest -H 'content-type: application/json' -d '{}'
```

```json
{"job_id":"908745b82703","state":"queued","events":"/jobs/908745b82703/events"}
```

Acompanhando via SSE (um frame por mudança de estado, até um estado terminal):

```bash
curl -N localhost:8000/jobs/908745b82703/events
```

```
event: state
data: {"id":"908745b82703","kind":"ingest","state":"completed","book_id":2680,
       "notes":["book 2680 already ingested · skipped"],
       "result":{"skipped":true,"vectors":0,"fragments":0,"took_seconds":0.0}, ...}
```

Um ingest real (não pulado) emite `event: progress` a cada fragmento/etapa
antes do `event: state` final, com `stages` cheio de
`["1/7 fetch and parse", "2/7 fragment", "3/7 text to Postgres",
"4/7 vectors to Qdrant", "5/7 book vector", "6/7 graph", "7/7 annotate"]`. Cobertura abaixo de
`MIN_COVERAGE` (padrão 90%) sem `{"allow_low_coverage": true}` termina o job em `failed`
com o erro pedindo exatamente esse corpo.

### `POST /books/{book_id}/reindex` — reconstrói os vetores, sem rede

Livro sem texto no Postgres (nunca ingerido) → `404` antes de enfileirar
qualquer coisa.

```bash
curl -s -X POST localhost:8000/books/1656/reindex
```

```json
{"job_id":"6dd235ed20a5","state":"queued","events":"/jobs/6dd235ed20a5/events"}
```

Três etapas, não quatro nem cinco: `1/3 fragments from Postgres`, `2/3 vectors
to Qdrant`, `3/3 book vector` — o vetor de catálogo também é reescrito, sempre.
Não existe "reindexar tudo": cada chamada é um job de um `book_id` só;
reconstruir o acervo inteiro é um loop no cliente sobre os ids de `GET
/books`.

### `DELETE /books/{book_id}` — remove de tudo, na hora

Sem job: Qdrant primeiro, depois Postgres (ordem inversa da escrita, para
nunca sobrar órfão). Livro não ingerido → `404`.

```bash
curl -s -X DELETE localhost:8000/books/999999999
```

```json
{"detail":"book 999999999 not ingested"}
```

(`HTTP 404`; num livro existente a resposta é `200` com
`{"book_id": <id>, "removed": true}`.)

### `POST /admin/book-vectors/backfill?all=<bool>` — vetores de catálogo faltando

| Parâmetro | O que faz |
|---|---|
| `all` (padrão `false`) | `false` só codifica livros sem vetor em `books` ainda (`StoreBookVector.missing()`); `true` recodifica todos — use depois de mudar o que `book_embedding_text` produz, é o único evento que invalida esses vetores. |

Uma etapa só (`1/1 book vectors`), um embed por livro considerado.

```bash
curl -s -X POST "localhost:8000/admin/book-vectors/backfill?all=false"
```

```json
{"job_id":"f21f18ccd692","state":"queued","events":"/jobs/f21f18ccd692/events"}
```

```json
{"id":"f21f18ccd692","kind":"backfill","state":"completed","total":20,"done":20,
 "result":{"books":20,"considered":20,"took_seconds":80.2}, ...}
```

## O grafo derivado (`link`, `graph/rebuild`, `echoes`)

O Neo4j é derivado: só guarda o que Postgres e Qdrant permitem recomputar.
A etapa `6/7 graph` da ingestão já liga o livro; estas rotas existem para
religar à mão. Detalhes em `CLAUDE.md`, seção "O grafo derivado (Neo4j)".

### `POST /books/{book_id}/link` — religa um livro

Três etapas (`1/3 fragments from Postgres`, `2/3 echoes from Qdrant`,
`3/3 graph write`). `404` se o livro não tem texto no Postgres.

```bash
curl -s -X POST localhost:8000/books/1656/link
```

```json
{"job_id":"3c1d0a9e47b2","state":"queued","events":"/jobs/3c1d0a9e47b2/events"}
```

Job concluído (exemplo ilustrativo): `{"kind":"link","state":"completed","result":{"book_id":1656,"echoes":37}, ...}`.

### `POST /admin/graph/rebuild` — religa o acervo inteiro

Um livro por vez, na etapa `1/2 relink books`, e depois a projeção da mente
(`2/2 project mind`). Use depois de perder o
Neo4j, de mudar `ECHO_K`/`ECHO_MIN_SCORE`/`ECHO_MIN_WORDS`, ou para que os
primeiros livros ganhem arestas para os que chegaram depois (o kNN do Qdrant é
assimétrico).

```bash
curl -s -X POST localhost:8000/admin/graph/rebuild
```

```json
{"job_id":"a91f6b0c22de","state":"queued","events":"/jobs/a91f6b0c22de/events"}
```

*(exemplo ilustrativo)*

```json
{"id":"a91f6b0c22de","kind":"graph_rebuild","state":"completed",
 "result":{"books":36,"echoes":412,"failed":{"55752":"..."}}, ...}
```

`failed` só aparece se algum livro falhou (id -> mensagem); os demais são ligados
normalmente. `DELETE /jobs/{id}` cancela o job em andamento.

## A anotação por LLM (`annotate`, `annotations/backfill`, `annotations`)

Conceitos e afirmações de cada fragmento, gravados só com citação literal
conferida. A etapa `7/7 annotate` da ingestão já anota o livro (desligável com
`ANNOTATE_ON_INGEST=false`; uma falha do provider não derruba a ingestão); estas
rotas existem para anotar à mão. Detalhes em `CLAUDE.md`, seção "A anotação
(Fase 2)". A busca nunca chama modelo.

### `POST /books/{book_id}/annotate` — anota (ou reanota) um livro

Uma etapa (`1/1 annotate`). Corpo opcional, todos os campos opcionais:

| Campo | O que faz |
|---|---|
| `force` | `true` reanota também o que já estava feito na versão atual do prompt |
| `paths` | lista de `path`: só esses fragmentos (elegíveis) são anotados, e nada é podado; path que não nomeia fragmento elegível é ignorado e volta em `unknown_paths` |

`404` se o livro não tem texto no Postgres.

```bash
curl -s -X POST localhost:8000/books/1656/annotate -H "content-type: application/json" -d '{"force": false}'
curl -s -X POST localhost:8000/books/56852/annotate -H "content-type: application/json" -d '{"paths": ["2.3.5.f2", "2.3.9.f14"]}'
```

Job concluído (exemplo ilustrativo): `{"kind":"annotate","state":"completed","result":{"book_id":1656,"eligible":120,"annotated":118,"skipped":0,"failed":2,"concepts":310,"claims":260,"quotes_rejected":9,"anchor_rate":0.97,"pruned":0}, ...}`.

### `POST /admin/annotations/backfill` — anota o acervo inteiro

Um livro por vez, numa etapa só (`1/1 annotate books`). Se o provider esgotar a
cota ou perder o login, o job termina `failed` com a mensagem e os livros já
feitos ficam; relançar continua de onde parou, sem repetir chamadas.

```bash
curl -s -X POST localhost:8000/admin/annotations/backfill
```

Resultado (exemplo ilustrativo): `{"books":36,"annotated":9200,"claims":7400,"concepts":8100}`,
com `failed: {"<id>": "<erro>"}` para livros que falharam por outro motivo.

### `GET /books/{book_id}/annotations?limit=<N>` — o que foi gravado

Somente leitura. Devolve as últimas execuções (`runs`), a contagem de
fragmentos (`fragments.ok`/`fragments.error`), os conceitos mais frequentes e as
afirmações com `stance`, `speaker` e a `quote` literal. `404` se o livro não
existe; livro sem anotação responde `200` com listas vazias e `runs: []`.

```bash
curl -s "localhost:8000/books/1656/annotations?limit=2"
```

### Medir a anotação contra o gabarito — `tools/evaluate_annotations.py`

Não é rota da API: lê o Postgres direto (somente leitura) e nunca chama modelo.

```bash
python tools/evaluate_annotations.py                 # todos os livros do gabarito
python tools/evaluate_annotations.py --book 56852    # só um livro (repetível)
python tools/evaluate_annotations.py --json          # relatório em JSON
python tools/evaluate_annotations.py --prompt-version a1   # outra versão do prompt
python tools/evaluate_annotations.py --annotate-gold        # enfileira só os fragmentos do gabarito
python tools/evaluate_annotations.py --annotate-gold --api http://127.0.0.1:8001   # se é o 8001 que roda o worker
```

`--annotate-gold` não mede: faz um `POST /books/{id}/annotate` com
`{"paths": [...]}` por livro do gabarito (respeita `--book`), imprime os ids
dos jobs e sai. Quem chama a LLM é o worker da API, e o job roda no processo
que segura o worker lock, não necessariamente no que recebeu o `POST`: por isso
`--api` tem de apontar para **o processo que roda o worker**. Antes de enviar,
confere no `/openapi.json` que a rota aceita `paths` e no `/health` que
`worker` é `"running"`; se uma das duas falhar (processo de código anterior,
que anotaria os livros inteiros, ou um standby, cujo job iria para outro
processo, talvez de código anterior), sai com código 2 sem enviar nada.
Espere os jobs (`GET /jobs/{id}`) e só então meça. A versão atual do prompt é
`a2`; a `a1` mediu `anchor_rate` 99,9%, `stance` 80% e `speaker` 75% em 20
pares, abaixo do corte (ver `CLAUDE.md`, "Versões do prompt").

Mede contra `tests/gold/annotations/<book_id>.json` (30 fragmentos, rascunho
do Claude pendente de revisão humana): `anchor_rate` dos `annotation_run` terminados que registraram fragmentos, `coverage` (afirmações do
gabarito com par previsto), precisão de `stance` e de `speaker` sobre os pares,
e lista desacordos e afirmações não encontradas. Livro ainda não anotado sai
como `no annotations for these books`. Sai com código 1, sem medir, se alguma
âncora do gabarito deixou de ser substring do fragmento. Corte da Fase 2:
`anchor_rate ≥ 0.95` e precisões ≥ 0.85. Convenções e detalhes em `CLAUDE.md`,
"Medir a anotação".

### `GET /books/{book_id}/echoes?limit=<N>` — ecos do livro

Leitura direta (sem job). `limit` de 1 a 500, padrão 50, do maior score para o
menor. `fragment` é sempre o lado *deste* livro.

```bash
curl -s "localhost:8000/books/1656/echoes?limit=2"
```

*(exemplo ilustrativo)*

```json
{"book_id":1656,"echoes":[
  {"fragment":"1656:1.4.2","other":"2680:3.1","other_book_id":2680,"score":0.81},
  {"fragment":"1656:2.1","other":"11:5.7","other_book_id":11,"score":0.74}]}
```

## Conceitos e relações (Fase 3)

Três jobs escrevem, três rotas leem. Os jobs chamam modelo e gastam cota;
as rotas de leitura só leem o Postgres — nem LLM, nem Neo4j, então continuam
respondendo com o grafo fora. Regras e números em `CLAUDE.md`, "As relações
(Fase 3)".

### `POST /admin/concepts/resolve` — funde conceitos entre livros

Corpo opcional `{"dry_run": bool}`. Funde pares de rótulos com vetor ≥
`CONCEPT_MERGE_SCORE` sem perguntar, manda ao juiz LLM (prompt `c1`) os pares
entre `CONCEPT_JUDGE_MIN` e esse corte. `dry_run` decide e conta sem gravar
no Postgres. Prévia sem cota, pela linha de comando:

```bash
python tools/measure_concepts.py --dry-run --no-judge
```

### `POST /books/{book_id}/relate` — relaciona as afirmações de um livro

Corpo opcional `{"force": bool}`. Job `relate`, etapa `1/1 relate`. Julga os
pares de fragmentos com eco ≥ `RELATE_MIN_ECHO` entre livros sem autor em
comum cujas afirmações dividem um conceito. Resultado: `candidates`,
`skipped`, `judged`, `failed`, `relations`, `relations_rejected`,
`anchor_rate`. 404 sem livro.

```bash
curl -s -X POST localhost:8001/books/37358/relate
```

### `POST /admin/relations/backfill` — relaciona o acervo inteiro

Job `relate_backfill`, etapa `1/1 relate books`. Para (job `failed`) quando a
cota acaba; relançar continua de onde parou, porque cada par julgado guarda a
impressão das suas afirmações.

### `GET /books/{book_id}/relations?limit=<N>` — o que foi gravado

As últimas execuções e as relações que tocam afirmações do livro, maior eco
primeiro.

### `POST /admin/mind/project` — projeta a mente no grafo

Job `project_mind`, etapa `1/1 project mind`. Troca os nós `Concept`, `Claim`
e `Author` da versão pelo que o Postgres tem agora; estrutura e `ECHOES`
ficam. Rode depois de anotar, resolver ou relacionar. O
`POST /admin/graph/rebuild` faz o mesmo na etapa `2/2 project mind`.

### `GET /concepts/search?q=<texto>&limit=<N>` — achar um conceito

Três camadas, sem LLM (a pergunta é codificada pelo BGE-M3, como em
`/search`). Sem acento, caixa nem pontuação:

| `match` | O que casou | `score` |
|---|---|---|
| `label` | o rótulo em inglês (`concept.key`), em português (`label_pt_key`) ou um rótulo fundido no conceito | 1,0 igual · 0,5 prefixo |
| `alias` | um alias | 0,9 igual · 0,4 prefixo |
| `vector` | o vetor do rótulo em `concepts_<versão>`, a partir de `CONCEPT_SEARCH_MIN_SCORE` | o cosseno |

Cada conceito aparece uma vez, com o melhor score; ordem por score, depois
mais livros, mais afirmações, id. A resposta é
`{"concepts": [ConceptOut + "match" + "score"], "warnings": [...]}`:
com o Qdrant fora (ou a coleção ausente), as camadas léxicas respondem `200`
e `warnings` traz `"concepts: vector search unavailable: …"`. `q` vazio, ou
só pontuação, é 422 (`q has no letter or digit to search for`).

```bash
curl -s "localhost:8001/concepts/search?q=livre-arbítrio&limit=3"
curl -s "localhost:8001/concepts/search?q=vontade&limit=3"     # Will / Volition pelo rótulo português
```

### `GET /concepts/{id}/positions?limit=<N>` — quem sustenta o quê

As afirmações sobre o conceito, agrupadas por quem sustenta a posição, por
livro: as do autor sob os autores do livro, as de `quoted`, `editor` e
`translator` sob o nome citado, as de personagem sob o autor do livro (com
`speaker: "character"`). O `author` de cada grupo (e de cada lado de
`/debate`) passa por `unify_names`: "G. T. Fechner", "Fechner" e "Gustav
Fechner" são um grupo só; nome de duas pessoas ou sobrenome ambíguo ficam
separados. O `speaker_name` de cada afirmação continua como gravado. Um id fundido responde **308** para o conceito
sobrevivente; id desconhecido, 404.

### `GET /concepts/{id}/debate?limit=<N>` — o debate

As relações (`agrees`, `opposes`, `refines`, `answers`) em que as duas
afirmações são sobre o conceito, com os dois lados, as duas citações e a
nota.

### Auditar as relações — `tools/audit_relations.py`

```bash
python tools/audit_relations.py --sample 40 --seed 20261122
python tools/audit_relations.py --score tests/gold/relations/audit-<data>.json
```

O primeiro sorteia 40 relações divididas por igual entre os tipos (um tipo
com poucas, como `answers`, deixa a sobra para os outros), com os dois trechos
inteiros, e grava a planilha com `"human": null`. Uma pessoa preenche `agree` ou
`disagree` em cada item; o segundo dá a concordância geral e por relação, e
sai com código 1 enquanto faltar julgamento. Corte da Fase 3: ≥ 80%.

## O crescimento (Fases 1 a 4)

Cada busca é registrada; um juiz LLM (só dentro do job) e o aviso de quem
buscou dizem se ela serviu; as ruins viram lacunas. O ciclo diário diagnostica
cada lacuna e, para as que o acervo não cobre, enfileira o ingest de um livro
escolhido no Gutendex por um bibliotecário LLM — no máximo `daily_limit` por
dia, com um orçamento de `max_llm_calls` por ciclo. Para as que livro nenhum
fechou (ou que o acervo cobre mas a busca enterra), a etapa 6 ajusta a
configuração da busca. A etapa 7 fecha o que um ajuste aceito consertou e
escreve uma proposta de melhoria (redigida por um redator LLM) para o que
nada consertou; cada ciclo deixa um diário. Ver `CLAUDE.md`, "O crescimento".

### `GET /search` — agora devolve `search_id`

```bash
curl -s "localhost:8001/search?q=o+que+e+coragem"
```

O corpo ganha `search_id` (inteiro; `null` se o registro falhou — a busca
responde igual). Estratégias, pesos, `rrf_k`, piso do esparso e
`rerank_candidates` vêm da configuração ativa (`GET /search/config`);
`?strategy=` troca só a lista daquela busca.

### `GET /search/config` — a configuração ativa e as versões

```bash
curl -s "localhost:8001/search/config?limit=20"
```

`{"active": {...}, "configs": [...]}`, as mais novas primeiro (`limit` 1–500,
padrão 50). Cada versão: `version`, `origin` (`env` — a versão 1, semeada das
settings pelo `acervo infra start` —, `growth` — um ajuste, aceito ou não —,
`user`), `active`, `created_at`, `activated_at`, `params` (`strategies`,
`weights`, `rrf_k`, `sparse_min_top_score`, `rerank_candidates`) e `measures`
(o que o ajuste mediu: `net_wins`, `accepted`, `reasons`, `degradation`, …).
Outro processo da mesma versão vê uma troca em até 30 s.

### `POST /search/config` — criar uma versão à mão

```bash
curl -s -X POST localhost:8001/search/config \
  -H "content-type: application/json" \
  -d '{"strategies": ["dense", "sparse", "lexical"], "weights": {"sparse": 0.5},
       "activate": false}'
```

201 com a versão nova, origem `user`. O que ficar de fora herda da ativa
(`weights` mescla sobre os dela); `activate` (falso por padrão) a ativa já.
Faixas: estratégias não vazias de `dense`/`sparse`/`lexical`, sem repetir;
peso 0–10; `rrf_k` 1–1000; `sparse_min_top_score` 0–1; `rerank_candidates`
1–200. Fora delas é 422 com todos os erros, nada gravado. É o único jeito de
pôr de volta uma estratégia que a ativa não tem: a grade do ajuste só
mexe nos subconjuntos da ativa.

### `POST /search/config/{version}/activate` — trocar a ativa

```bash
curl -s -X POST localhost:8001/search/config/3/activate
```

200 com a versão, agora `active: true` (a anterior deixa de ser). Versão que
não existe é 404. Voltar atrás é ativar a versão anterior.

### `POST /search/config/tune` — um ajuste agora

```bash
curl -s -X POST localhost:8001/search/config/tune
```

202 com `job_id` (job `tune_search`, etapa única `1/1 tune`). Mede a ativa e
as candidatas da grade em volta dela (28 em volta de `dense,lexical`) sobre o
gabarito, as perguntas das lacunas e as buscas servidas; julga, juntas, as
passagens ainda não julgadas da melhor e da ativa (até `tune_judge_calls`
chamadas, com orçamento próprio de `max_llm_calls`; nenhuma se o gabarito já
rejeita a melhor); aceita se ganha `tune_min_net_wins` perguntas, não piora a
degradação do gabarito, não perde mais top-1 do gabarito do que ganha, não
cai mais de 0,01 no MRR do gabarito e não perde pergunta de lacuna fechada.
Aceita ou não, grava uma linha nova em `search_config` (origem `growth`); a
aceita só vira a ativa se a versão com que foi comparada ainda é a ativa
(senão fica inativa, motivo `active changed during the tune`). Não exige
lacuna-alvo e não assenta lacuna nenhuma (isso é da etapa 6 do ciclo); conta
uma tentativa de ajuste nas lacunas-alvo que cobriu, no máximo uma por lacuna
por versão ativa e dia. O resultado: `{ran, captured, measured,
candidates, accepted, version, net_wins, judged, covered_gaps, tuned_gaps}`.

### `POST /search/{search_id}/feedback` — a busca serviu?

```bash
curl -s -X POST localhost:8001/search/42/feedback \
  -H "content-type: application/json" \
  -d '{"verdict": "useless", "reason": "nada sobre coragem",
       "passages": [{"book_id": 2680, "path": "2.1.p3"}]}'
```

`verdict`: `useless`, `partial` ou `useful`. `reason` (até 2000 caracteres) e
`passages` (até 50, cada uma `book_id` + `path`: o `path` sozinho se repete
entre livros) são opcionais. 404 se o `search_id` não existe. O aviso vence o
juiz para a mesma busca; aviso numa busca que respondeu 503 é gravado, mas
nunca vira lacuna.

### `GET /growth/settings` e `PATCH /growth/settings`

```bash
curl -s localhost:8001/growth/settings
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" \
  -d '{"enabled": true, "daily_at": "03:00", "judge_sample": 20}'
```

Campos: `enabled` (falso por padrão), `daily_at` (HH:MM local), `judge_sample`,
`gap_merge_score`, `max_llm_calls`, `judge_provider`, `judge_model` (vazio
herda `RESEARCH_LLM_PROVIDER`/`RESEARCH_LLM_MODEL`). O que ficar de fora
mantém o valor; valor inválido é 422 e nada muda.

Os campos da Fase 2:

```bash
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" \
  -d '{"daily_limit": 1, "max_book_attempts": 3, "invent_every": 3,
       "invent_count": 5, "diagnose_questions": 3,
       "librarian_provider": "", "librarian_model": "",
       "inventor_provider": "", "inventor_model": ""}'
```

| campo | padrão | faixa | o que controla |
|---|---|---|---|
| `daily_limit` | 1 | 0–20 | livros que o crescimento traz por dia (pedido do usuário não conta) |
| `max_book_attempts` | 3 | 1–20 | livros tentados antes de a lacuna virar `stuck` |
| `invent_every` | 3 | 1–365 | o inventor roda a cada N ciclos (ou quando as citações não rendem) |
| `invent_count` | 5 | 0–20 | perguntas inventadas por vez (0 desliga o inventor) |
| `diagnose_questions` | 3 | 1–10 | perguntas por lacuna no diagnóstico |
| `librarian_provider`/`librarian_model` | `""` | | o bibliotecário (vazio herda) |
| `inventor_provider`/`inventor_model` | `""` | | o inventor (vazio herda) |

Os campos da Fase 3:

```bash
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" \
  -d '{"tune_min_net_wins": 3, "tune_judge_calls": 15}'
```

| campo | padrão | faixa | o que controla |
|---|---|---|---|
| `tune_min_net_wins` | 3 | 1–100 | ganho líquido (perguntas que só a candidata acerta menos as que só a ativa acerta) para aceitar um ajuste |
| `tune_judge_calls` | 15 | 0–100 | chamadas do juiz que o ajuste pode gastar julgando a melhor candidata |

Os da mente e da análise das lacunas (2026-12-10):

| campo | padrão | faixa | o que controla |
|---|---|---|---|
| `mind_max_minutes` | 240 | 0–1440 | minutos que um `growth_mind` pode gastar, conferidos entre livros (um livro grande passa do tempo); 0 = sem limite |
| `analysis_llm_calls` | 40 | 0–1000 | chamadas do juiz de um `gap_analysis`; com 0 (ou esgotado) a execução para na primeira lacuna que pede juízo |

Os campos da Fase 4:

```bash
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" \
  -d '{"writer_provider": "", "writer_model": ""}'
```

| campo | padrão | faixa | o que controla |
|---|---|---|---|
| `writer_provider`/`writer_model` | `""` | provider de `PROVIDERS` ou vazio | o redator das propostas de melhoria (`p1`, papel `writer`; vazio herda `RESEARCH_LLM_PROVIDER`/`RESEARCH_LLM_MODEL`) |

O redator gasta do mesmo `max_llm_calls` do ciclo, por último (depois dos
reruns da etapa 7), no máximo 10 redações por ciclo.

### `POST /growth/run` — um ciclo agora

```bash
curl -s -X POST localhost:8001/growth/run
```

202 com `job_id`; acompanhe em `GET /jobs/{id}` ou, terminado, em `GET
/growth/runs/{job_id}`. Etapas: `1/7 import backlog`,
`2/7 judge sample`, `3/7 group gaps`, `4/7 diagnose`, `5/7 grow`, `6/7 tune`
(o ajuste da busca, só quando há lacuna `misranked` ou `missing` com livro
já tentado; reconfere e assenta as que esperavam por ele) e `7/7 close and
propose` (reconfere, sob a nova ativa, as lacunas que um ajuste **aceito
neste ciclo** cobriu e fecha as que passam; escreve uma proposta para cada
lacuna `stuck` e cada livro recusado pela cobertura, e redige as ainda não
redigidas). Não reserva
o dia do relógio. A fila herdada (`dados/unanswered_questions.txt`,
`dados/respostas_ruins.jsonl`) é importada uma vez só por versão; depois a
etapa 1 devolve `"already_imported": true`.

O ciclo não ingere dentro dele: a etapa 5 enfileira, para cada livro escolhido,
um `ingest` (`params.annotate=false`, ou `true` num pedido do usuário) e um
`growth_followup`, que roda depois na fila, confere se a lacuna fechou e, se o
ingest falhou por causa do livro (cobertura baixa, nenhum fragmento
indexável), tenta o próximo candidato; uma falha transitória (rede, banco,
cancelamento) não exclui o livro, e a lacuna tenta de novo no próximo ciclo. O
último ato é enfileirar um `gap_analysis` (a análise das lacunas) e depois um
`growth_mind` (resolver conceitos, relacionar e projetar os livros já
anotados, e anotar os pendentes — de todo livro do acervo, não só os do
crescimento), cada um só se não houver um igual na fila. O resultado do ciclo:

```json
{"cycle": 3,
 "backlog": {"imported": 0, "skipped": 0, "already_imported": true},
 "judge": {"judged": 20, "failed": 0, "served": 0, "partial": 0, "unserved": 20},
 "gaps": {"assigned": 4, "created": 2, "opened": [21, 22], "reopened": []},
 "diagnose": {"diagnosed": 2, "missing": 2, "misranked": 0, "failed": 0,
              "diagnoses": [[21, "missing"], [22, "missing"]]},
 "grow": {"swept": 0, "rechecked": 0, "closed": [], "deferred_out": [],
          "launched": [11, 1658], "no_candidate": [], "failed": 0,
          "citation": null, "invented": null, "awaiting_tune": [],
          "incomplete_books": []},
 "tune": {"ran": false, "reason": "no gap to tune"},
 "close": {"rechecked": 0, "closed": [], "deferred": [], "failed": 0,
           "improvements": {"written": [], "drafted": [], "failed": 0}},
 "budget": {"limit": 80, "used": 38},
 "analysis_job_id": "5d0b9f1e8a20",
 "mind_job_id": "6f1c0e2a9b11"}
```

(exemplo ilustrativo). `opened`/`reopened`, `diagnoses` e `grow.closed` (as
lacunas que a reconferência do passo 0 fechou) são os ids que o diário lê.
Uma etapa que não rodou não tem chave: com o orçamento
esgotado numa etapa, o ciclo grava `"note": "budget exhausted"` e pula as
seguintes, menos a `6/7 tune`, que roda com o juízo desligado, e a `7/7 close
and propose`, que roda sempre (escreve as propostas, sem LLM, e deixa a
redação para um ciclo seguinte). O
diagnóstico deixa as últimas 15 chamadas do orçamento para a etapa 5: parando
ali, devolve `"reserved": true` e o ciclo segue para `5/7 grow`. Quando a
etapa 6 roda, `tune` traz `{"ran": true, "tune": {…o resultado de `POST
/search/config/tune`…}, "concepts": {checked, reached, failed,
resolve_job_id}, "closed": [...], "stuck": [...], "failed": 0}`. `close`
lista em `improvements.written` as propostas escritas agora e em `drafted`
as redigidas agora, cada uma `{id, gap_id, book_id, kind, drafted}`; com
cota esgotada durante a redação traz `"unavailable": "<mensagem>"` e o job
termina `quota_exhausted` depois de gravar o diário e enfileirar os dois.
A cota que acaba em qualquer outra etapa também termina o ciclo
`quota_exhausted`, com o resultado até ali, `"note": "quota exhausted"`, o
`budget` e os dois enfileirados; `POST /jobs/{job_id}/resume` o retoma.
`analysis_job_id`/`mind_job_id` faltam quando já havia um igual na fila.

### `POST /growth/requests` — pedir um livro

```bash
curl -s -X POST localhost:8001/growth/requests \
  -H "content-type: application/json" \
  -d '{"description": "Alice e a toca do coelho", "run_now": true}'
```

201 `{"gap_id": 7, "job_id": "..."}`: uma lacuna de origem `user`, já
diagnosticada `missing`, à frente de todas na fila. `run_now` enfileira um
`growth_cycle` (senão `job_id` é `null`). O livro trazido para ela não conta
no `daily_limit` e é anotado no próprio ingest. `description` de 3 a 2000
caracteres; sem letra nem dígito é 422.

### `GET /growth/gaps` e `GET /growth/gaps/{id}`

```bash
curl -s "localhost:8001/growth/gaps?state=open&limit=50"
curl -s localhost:8001/growth/gaps/1
```

`state`: `open`, `diagnosed`, `closed` ou `stuck` (outro valor é 422). Cada
lacuna traz `origin` (`demand`, `invented`, `user`), `diagnosis` (`missing`,
`misranked` ou `null`), `book_attempts` e `tune_attempts` (quantos ajustes
que mediram a cobriram como alvo; com os livros esgotados, a lacuna só vira
`stuck` depois de um). O detalhe traz as perguntas (com a
`origin` da busca, o aviso e o veredito do juiz), a `evidence` do diagnóstico
e as tentativas de livro (`book_id`, `state`, `reason`, `outcome`,
`served`/`total`) e os `events` do diário daquela lacuna, de qualquer ciclo
(inclusive a reabertura pela rota, que não tem ciclo); id inexistente é 404.

### `POST /growth/gaps/{id}/reopen` — reabrir uma lacuna

```bash
curl -s -X POST localhost:8001/growth/gaps/7/reopen
```

Só uma lacuna `stuck` ou `closed` reabre (outro estado é 409; id inexistente,
404). Volta a `open` (a do usuário, a `diagnosed`/`missing`) com
`book_attempts` e `tune_attempts` zerados; os livros já tentados continuam fora. Devolve o
detalhe da lacuna. Grava no diário um `gap_reopened` com `data.by = "api"`.

### `GET /growth/gaps/{id}/analysis` — a análise de uma lacuna

```bash
curl -s "localhost:8001/growth/gaps/3/analysis?limit=20"
```

`{"gap_id", "latest", "history"}`: `latest` tem a análise mais nova de cada
fase (`baseline`, `after_ingest`, `after_mind`), `history` as `limit` mais
novas (1–200, padrão 20). Cada análise: `id`, `job_id`, `stage`, `created_at`,
`config_version`, `books`, `summary` e `questions`, uma por pergunta, com
`paths` (um por caminho de busca: `rank` — posição do primeiro relevante no
top-8, `null` sem nenhum —, `unknown` — sem relevante achado mas há passagem
ainda não julgada —, `unavailable`, `deep_rank`, `empty`, `took_ms`, `top`,
`causes`). Lacuna sem análise e sem registro é `404`; as análises sobrevivem à
lacuna, então só uma análise basta para responder `200`.

### `GET /growth/analysis` — o resumo das análises

`last_run` (`job_id`, `state` e `summary` do último job `gap_analysis`; `null`
sem nenhum), `summary` (o acumulado, sobre a análise mais nova das lacunas
que **não estão fechadas agora**) e `closed_gap_ids` (as lacunas fechadas com
análise, fora do acumulado). Não chama modelo.

### `POST /growth/analysis/run` — a análise agora

```bash
curl -s -X POST localhost:8001/growth/analysis/run
```

`202` com `{job_id, state, events}`, como `POST /growth/run`: enfileira um job
`gap_analysis`. Havendo um na fila, devolve o id dele em vez de enfileirar
outro. O job gasta até `analysis_llm_calls` chamadas do juiz.

### `GET /growth/runs` — os ciclos, com o diário de cada um

```bash
curl -s "localhost:8001/growth/runs?limit=20"
```

`{"runs": [...]}`: os jobs `growth_cycle`, os mais novos primeiro (`limit`
1–200, padrão 20; lidos da tabela `job`, então um `POST /growth/run` manual
aparece). Cada um: `job_id`, `state`, `created_at`, `started_at`,
`finished_at`, `cycle`, `note`, `budget` (`{limit, used}`), `event_count`
(eventos do diário gravados sob aquele job) e `error`. Um job ainda sem
resultado (na fila, rodando, quebrado) vem com `cycle`/`note`/`budget` nulos.

### `GET /growth/runs/{job_id}` — um ciclo por dentro

```bash
curl -s localhost:8001/growth/runs/6f1c0e2a9b11
```

O resumo acima mais `result` (o resultado do job), `events` (cada um `{id,
ts, kind, gap_id, book_id, data}`, na ordem em que foram gravados — pelas
sete etapas, pelos `growth_followup` e pelo `growth_mind` que o ciclo
enfileirou), `llm_calls` (chamadas por papel: `{"judge": 41, "librarian": 2,
"writer": 1}`) e `books` (os livros que o ciclo lançou: `book_id`, `origin`,
`gap_id`, `attempt_id`, `attempt_state`, `mind_phase`). Responde também um
job `inherit_books` (então `books` são os livros herdados daquela versão).
Outro id é 404. Kinds de evento: `gap_opened`, `gap_reopened`,
`gap_diagnosed`, `book_chosen`, `ingest_launched`, `ingest_finished`,
`gap_closed`, `gap_stuck`, `tune_accepted`, `tune_rejected`,
`concept_route`, `improvement_written`, `improvement_drafted`,
`budget_exhausted`, `mind_phase`.

### `GET /improvements` e `GET /improvements/{id}` — as propostas de melhoria

```bash
curl -s "localhost:8001/improvements?status=open&limit=50"
curl -s localhost:8001/improvements/3
```

`{"improvements": [...]}`, as mais novas primeiro (`status`: `open`,
`accepted`, `dismissed` ou `done`, outro valor é 422; `limit` 1–500, padrão
50). Cada proposta: `id`, `gap_id` (a lacuna `stuck`, ou `null` para um livro
recusado), `book_id`, `kind` (`parsing`, `chunking`, `retrieval`,
`annotation`, `other`), `title`, `evidence` (montada por código: a lacuna, as
perguntas, as tentativas; ou o livro e a cobertura), `diagnosis` e
`suggestion` (a redação do `p1`, em português, vazias enquanto `drafted` é
falso), `status`, `note`, `drafted`, `prompt_version`, `provider`, `model`,
`created_at`, `updated_at`. Id inexistente é 404. Cada proposta tem uma cópia
em Markdown em `GROWTH_IMPROVEMENTS_DIR` (padrão `docs/melhorias`),
`<data>-v<versão>-<id>-<slug>.md`, sem commit.

### `PATCH /improvements/{id}` — decidir uma proposta

```bash
curl -s -X PATCH localhost:8001/improvements/3 \
  -H "content-type: application/json" \
  -d '{"status": "accepted", "note": "vale tentar no parser"}'
```

`status` e/ou `note` (ao menos um; `note` até 2000 caracteres). 200 com a
proposta e o arquivo espelho reescrito (uma falha ao escrever o arquivo vira
log, nunca erro); 422 com todos os erros; 404 para id inexistente. A
proposta nunca é apagada.

### `POST /admin/inherit` — herdar os livros de outra versão

```bash
curl -s -X POST localhost:8001/admin/inherit \
  -H "content-type: application/json" -d '{"from": "1.1.0"}'
```

202 com `job_id` (job `inherit_books`, etapa `1/1 inherit books`). Lê o
database da versão `from` por uma conexão só-leitura e enfileira um `ingest`
por livro `completed` dela que esta versão não tem nem tem na fila. Livro que
o crescimento trouxe lá mantém a origem (`growth_book` com `completed_day`
nulo — não conta no `daily_limit` —, `inherited_from` = a versão, ingest sem
a etapa 7, e um `growth_mind` no fim completa a mente); os outros são
ingeridos normalmente. Nada do estado do crescimento (lacunas, buscas,
configurações, propostas) vem junto. Antes de enfileirar: `from` igual à
versão deste processo ou malformado é 422, versão sem database 404, servidor
ilegível 503. O resultado: `{"from", "books", "growth", "plain", "skipped",
"enqueued", "mind_job_id"?}`; relançar enfileira só o que falta (`enqueued:
0` quando nada falta).

## Jobs (`GET`/`DELETE`/`POST /jobs...`)

### `GET /jobs?limit=<N>` — histórico, mais recentes primeiro

```bash
curl -s "localhost:8000/jobs?limit=3"
```

Devolve `{"jobs": [...]}`, cada item na mesma forma de `GET /jobs/{id}`.

Três filtros, combináveis, aplicados no `WHERE` e não sobre a página já
cortada — o único job `queued` atrás de cinquenta terminados volta assim
mesmo:

| parâmetro | valores | o que restringe |
|---|---|---|
| `state` | `queued`, `running`, `completed`, `failed`, `cancelled`, `quota_exhausted` | o estado |
| `kind` | `ingest`, `reindex`, `backfill`, `link`, `graph_rebuild`, `annotate`, `annotate_backfill`, `resolve_concepts`, `relate`, `relate_backfill`, `project_mind`, `growth_cycle`, `growth_followup`, `growth_mind`, `tune_search`, `inherit_books`, `gap_analysis` | o tipo de trabalho |
| `book_id` | um id de livro | os jobs daquele livro |

```bash
curl -s "localhost:8000/jobs?state=running"
curl -s "localhost:8000/jobs?kind=ingest&book_id=2680&limit=5"
```

Um `state` ou `kind` fora da lista é **422**, não uma lista vazia: quem digita
`runnning` lê `[]` como "nenhum job assim" e acredita.

### `GET /jobs/{job_id}` — o estado de um job

```bash
curl -s localhost:8000/jobs/908745b82703
```

```json
{"id":"908745b82703","kind":"ingest","state":"completed","book_id":2680,
 "stages":[],"stage":"","stage_index":null,"done":0,"total":null,"detail":"",
 "notes":["book 2680 already ingested · skipped"],
 "result":{"skipped":true,"vectors":0,"fragments":0,"took_seconds":0.0},
 "error":"","cancel_requested":false,
 "created_at":"2026-08-26T00:11:04Z","started_at":"2026-08-26T00:11:05Z",
 "finished_at":"2026-08-26T00:11:05Z"}
```

Job inexistente → `404`.

### `DELETE /jobs/{job_id}` — cancelar

Três respostas possíveis, pelo estado atual:

| Estado do job | Resposta |
|---|---|
| `queued` | `200`, `{"state": "cancelled"}` — encerrado na hora, nada chegou a rodar. |
| `running` | `202`, `{"state": "running", "cancel_requested": true}` — a flag sobe agora; o loop nota no próximo fragmento (`ProgressReporter.advance`). |
| `completed`/`failed`/`cancelled` | `409` — não há mais o que parar. |

```bash
curl -s -X DELETE localhost:8000/jobs/6dd235ed20a5
```

```json
{"job_id":"6dd235ed20a5","state":"running","cancel_requested":true}
```

Job inexistente → `404`.

### `POST /jobs/{job_id}/resume` — retomar um job parado

Um job `failed`, `cancelled` ou `quota_exhausted` (a cota do Codex acabou) volta à
fila **com o mesmo id**, o mesmo `kind`, o mesmo livro e os mesmos `params`, e
continua de onde parou: o trabalho de todo job é retomável (a anotação pula o
que já anotou, a relação pula os pares julgados, o `growth_mind` segue da fase
de cada livro, o ingest pula o livro `completed`). No `growth_cycle` e no
`tune_search` o id é a chave do orçamento de LLM: o retomado gasta só o que
sobrou, e o ciclo mantém o seu número. `reindex` e `graph_rebuild` apagam antes
de reconstruir — para eles, retomar é refazer. O mesmo vale para um job lançado
para refazer tudo: `annotate`/`relate` com `force` (retomar **paga de novo a
LLM** por tudo — para continuar, lance o pedido de novo sem `force`), `ingest`
com `reingest`, `backfill` com `all`. Um ciclo retomado roda as sete etapas de
novo (cada uma pula o que já fez), e o diário dele ganha os eventos da segunda
passada.

Um `ingest` de crescimento (com `attempt_id` nos `params`) só é retomado
enquanto a tentativa está `pending`: depois que o `growth_followup` dele a
encerrou, retomar traria o livro sem `growth_book` (sem mente, sem gabarito,
sem conferência da lacuna) — **409**, e o próximo ciclo relança a lacuna.

```bash
curl -s -X POST localhost:8000/jobs/f167907783a2/resume
```

```json
{"job_id":"f167907783a2","state":"queued","events":"/jobs/f167907783a2/events"}
```

`error`, `result`, `started_at` e `finished_at` são limpos, `cancel_requested`
volta a `false`, e `notes` ganha `resumed after: <erro anterior>` (ou `resumed
after cancel`, ou `resumed after quota`). O job guarda o lugar da `created_at` original na fila, à frente
dos que entraram depois. Outro estado → `409` (também quando outra chamada o
retomou primeiro); job inexistente → `404`. O painel tem o botão **Retomar
job…** no detalhe do job.

`quota_exhausted` é o estado de um job que parou porque a cota do provedor de
LLM acabou: o trabalho feito fica gravado, a mensagem do provedor vai em `error` (e a
hora da volta, se ele a deu, em `result.quota_resets_at`), e `POST /jobs/{job_id}/resume` o retoma
como a um `failed`.

### `GET /jobs/{job_id}/events` — a mesma coisa, em streaming (SSE)

Sem parâmetros além do id. Um job já terminado emite um único `event: state` e
fecha. Um job em andamento emite `event: progress` a cada mudança e
`event: heartbeat` a cada 15s sem novidade (proxies e navegadores derrubam um
stream silencioso) — e sempre um `event: state` final, terminal.

```bash
curl -N localhost:8000/jobs/908745b82703/events
```

```
event: state
data: {"id":"908745b82703","kind":"ingest","state":"completed", ...}
```

Job inexistente → `404` (antes mesmo de abrir o stream).

## Avaliação da busca

Duas ferramentas, ambas contra o conjunto-ouro de 109 perguntas
(`tests/gold/books/`, um arquivo por livro) e ambas pelo `SearchAcervo` real —
o que medem é o caminho de produção, não uma cópia dele. Nenhuma passa pela
API: falam direto com Postgres/Qdrant, então continuam funcionando com ou sem
`acervo-api` no ar. Nenhuma escreve no acervo.

### Gerar perguntas literais para um livro recém-ingerido

```bash
python tools/generate_gold.py <id>              # anexa ao gabarito do livro
python tools/generate_gold.py <id> --dry-run    # só imprime
python tools/generate_gold.py <id> --phrase 6 --rare-term 2
```

Cobre `phrase`, `phrase_stopword` e `rare_term` — os kinds onde a pergunta é uma
string do próprio livro. Escreve direto em `tests/gold/books/<id>.json`, sempre
de forma aditiva: nunca edita nem remove pergunta existente, e rodar duas vezes
não duplica nada. A revisão acontece no `git diff` — a ferramenta garante que a
âncora existe e discrimina o livro, não que a frase seja interessante.

```bash
python tools/evaluate.py             # ablação: qual estratégia ajuda, qual atrapalha
python tools/evaluate.py --rerank    # inclui as configurações com cross-encoder
python tools/evaluate.py --refresh   # re-consulta os bancos em vez do cache
python tools/evaluate.py --book 11 --book 1656   # restringe as seções por livro a estes ids

python tools/experiment_windows.py   # tamanho/sobreposição da janela indexada
python tools/experiment_windows.py --only "w150/o1,w250/o1"   # só algumas
```

`evaluate.py` responde "algum método está estragando o resultado de outro?" — a
tabela final de **degradação** é o relatório que importa. O cache carrega a
impressão digital do corpus e se invalida sozinho quando um livro é ingerido,
removido ou re-fragmentado; ele **não** enxerga mudança no código de
recuperação, então use `--refresh` depois de mexer numa estratégia.

`experiment_windows.py` indexa o acervo numa coleção Qdrant descartável por
configuração, mede, e apaga (`--keep` preserva). A coleção de produção nunca é
tocada.

Resultados registrados em `docs/medicoes/`.

### Os temas do canal, pela HTTP — `tools/evaluate_themes.py`

Ao contrário das duas acima, mede **pela API** que está no ar (`--api`, padrão
`127.0.0.1:API_PORT`; recusa, saída 2, uma API de outra `ACERVO_VERSION`).
Gabarito: `tests/gold/themes/themes.json`, 20 temas, cada um com o livro, uma
âncora literal, a pergunta em português (`pt`), uma afirmação no idioma do
livro (`en`) e as chaves de conceito `pt`/`en`. Não guarda `paths`: a âncora
se resolve a cada execução por `GET /fragments` (saída 1 se alguma não achar
fragmento).

```bash
python tools/evaluate_themes.py                                  # pt, en, pt+book, en+book e a rota por conceito
python tools/evaluate_themes.py --rerank --only pt+rerank,en+rerank
python tools/evaluate_themes.py --concepts-only --show-concepts  # rota por conceito, com match/score de cada chave
python tools/evaluate_themes.py --claims --only en,en+book        # o custo de claims=true no relógio do cliente
python tools/evaluate_themes.py --out docs/medicoes/x.txt --append
```

Relata trecho@1/@3/@8, MRR (top-8), capítulo@8, livro@1 e p50/p95 em
segundos de relógio do cliente; a rota por conceito (`/concepts/search` →
`/positions`) com as chaves `pt` e com as `en`. `--json`, `--timeout`.

### O cross-encoder, variante por variante — `tools/measure_rerank.py`

```bash
python tools/measure_rerank.py --http --variants V0,V1,V2,V3,V4,V5,V6 --out docs/medicoes/2026-11-26-rerank-latencia.txt
python tools/measure_rerank.py --variants V0,C1 --custom "C1:max_length=512,precision=int8,candidates=24"
```

Por tema (a pergunta `en`), `GET /search?top=<candidatos>&excerpt=0` dá a
lista que o cross-encoder veria; cada variante é um `BgeReranker` com os
overrides, aquecido, cronometrado em `score()` dentro do processo. Relata
p50/p95, trecho@1, trecho@8, MRR e concordância de top-1 com `V0`. `--http`
cronometra também `GET /search?rerank=true` na API (a configuração do
processo). Só leitura na API.

### Testes que escrevem — `tools/test_instance.py`

```powershell
$env:ACERVO_VERSION = '0.0.98'
python tools/test_instance.py up      # database acervo_v0_0_98, schema, coleções *_v0_0_98
python -m pytest -q -m live tests/test_concepts_isolated_live.py
python tools/test_instance.py down    # DROP DATABASE ... WITH (FORCE), coleções, nós v='0.0.98'
Remove-Item Env:ACERVO_VERSION
```

Só aceita versões `0.0.*` (saída 2 sem abrir conexão para 1.0, 1.0.1, 1.1.0,
1.2.0). A fixture `isolated_instance` pula os testes que escrevem quando
`ACERVO_VERSION` não é `0.0.98`. O `down` apaga também o gabarito de
crescimento da versão (`dados/gold/<versão>`) e o espelho de propostas que um
ensaio escreveu para ela (`dados/melhorias/<versão>`); `docs/melhorias` nunca.

### Variáveis novas (Fase 4a)

| Variável | Padrão | O que faz |
|---|---|---|
| `CONCEPT_SEARCH_MIN_SCORE` | `0.60` | Cosseno mínimo para um vetor de rótulo contar em `/concepts/search` (`match: "vector"`). Calibrado em `docs/medicoes/2026-11-26-busca-de-conceitos.txt`. |
| `CONCEPT_SEARCH_VECTOR_LIMIT` | `20` | Quantos conceitos vivos a camada vetorial junta (paginando por cima dos pontos de conceitos fundidos). |
| `RERANK_MAX_LENGTH` | `1024` | Tokens por par (pergunta, passagem) no cross-encoder. |
| `RERANK_BATCH` | `8` | Pares por forward pass. Os lotes vão ordenados por tamanho; os scores voltam na ordem de entrada. |
| `RERANK_PRECISION` | `int8` | `fp32`, `bf16` ou `int8` (quantização dinâmica das camadas Linear). Outro valor recusa a subida. |
| `RERANK_THREADS` | `16` | Threads do torch (0 = padrão do torch). Vale para o processo inteiro, BGE-M3 incluído. |
| `RERANK_CANDIDATES` | `12` | Quantas passagens o cross-encoder pontua (era 40). Medido em `docs/medicoes/2026-11-26-rerank-latencia.txt`: ~11 s por busca na CPU com int8, sem perda nos temas. |
| `WARMUP` | ligado | `0`/`false` desliga o aquecimento do modelo no lifespan. |


> **`tools/avaliar_busca.py` está quebrado e superado.** Ele consulta `FROM
> fragmento WHERE indexavel` — o esquema em português de antes do refactor
> Clean Architecture. Não levanta erro: imprime uma tabela de zeros como se
> fosse resultado. Media auto-recuperação densa (uma frase do meio do fragmento
> traz o próprio fragmento), pergunta mais fraca que a do conjunto-ouro. Use as
> duas ferramentas acima.
>
> ## O agente autônomo (`tools/agent/`)
>
> Uma LLM local dirige a API sozinha: escreve o próprio currículo de perguntas,
> descobre livros no Gutenberg, ingere, re-busca para verificar que a lacuna
> fechou, e remove o que entrou ruim. Roda até você mandar parar.
>
> ```bash
> python -m tools.agent                    # roda até Ctrl+C ou dados/agent/STOP
> python -m tools.agent report             # o que ele fez até agora
> python -m tools.agent --api http://127.0.0.1:8001 --model qwen3.8-9b-distill
> ```
>
> Precisa do LM Studio servindo em `http://localhost:1234/v1` e do `acervo-api`
> no ar. Parar (`Ctrl+C` ou criar `dados/agent/STOP`) termina a tool call em
> andamento e fecha o episódio — **nunca** mata uma ingestão pela metade.
>
> O estado vive em `dados/agent/state.db` (SQLite). Toda chamada de tool vira uma
> linha na tabela `decision`: é por ali que se lê o que o agente decidiu, não
> pelo log.
