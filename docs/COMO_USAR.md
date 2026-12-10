# Como usar o acervo semântico

Guia passo a passo, do zero até a primeira resposta. Para a referência completa
de endpoints e flags, veja [`COMANDOS.md`](COMANDOS.md). A CLI (`acervo`) só
cuida do ciclo de vida dos três bancos; tudo que toca o acervo em si é a API
HTTP (`acervo-api`), servida em `127.0.0.1:8000` **sem autenticação**.

## 1. Pré-requisitos

- **Docker Desktop** rodando (sobe Postgres, Qdrant e Neo4j em containers).
- **Python 3.11+**.
- **~5 GB de espaço livre em disco**: o modelo de embedding `BAAI/bge-m3` sozinho tem
  ~4,3 GB (baixado uma vez, na primeira ingestão ou busca, e cacheado em
  `dados/modelos/`) — o resto é o crescimento dos bind mounts em
  `dados/{postgres,qdrant}/` conforme livros são ingeridos.

## 2. Instalação

```bash
pip install -r requirements.txt
pip install -e .                # console scripts `acervo` e `acervo-api`
copy .env.example .env          # Linux/macOS: cp .env.example .env
```

`requirements.txt` traz `requests`/`beautifulsoup4`/`lxml` (parsing),
`psycopg[binary]` (Postgres), `qdrant-client` (Qdrant), `FlagEmbedding` + `torch`
(o modelo de embedding BGE-M3), `fastapi`/`uvicorn`/`sse-starlette` (a API) e
`rich` (o painel de progresso da CLI). Nenhuma LLM no caminho de leitura:
nenhuma rota de busca ou consulta chama modelo, e nada que uma LLM produziu é
gravado sem uma citação literal conferida por código. O único lugar onde um
modelo escreve é a anotação (etapa 7 da ingestão e os jobs `annotate`), pelo
provider de `RESEARCH_LLM_PROVIDER`.

O `.env` copiado já traz valores padrão que funcionam com o `docker-compose.yml` do
repositório — não é preciso editar nada para rodar localmente.

## 3. Subir a infraestrutura

```bash
acervo infra start
```

Saída esperada (a primeira vez baixa as duas imagens Docker, então demora mais):

```
 Container acervo-postgres  Started
 Container acervo-qdrant  Started
starting the containers…
  postgres: ready
  qdrant: ready
applying the Postgres schema…
search config: version 1 active (env)
creating the Qdrant collections…
  created: fragments, books
infrastructure ready.
```

O que cada linha significa:

- `Container … Started` — o Docker Compose subiu os containers
  (`acervo-postgres`, `acervo-qdrant` e `acervo-neo4j`, este último o grafo
  derivado — descartável, reconstruível a partir dos outros dois).
- `<serviço>: ready` — o healthcheck de cada banco respondeu (a subida espera por
  isso antes de continuar).
- `applying the Postgres schema…` — roda
  `src/infrastructure/persistence/postgres/schema.sql` (`CREATE TABLE IF NOT EXISTS
  …`), então é seguro rodar de novo.
- `search config: version 1 active (env)` — a configuração da busca
  (estratégias, pesos, `rrf_k`, piso do esparso) que estava no ambiente,
  gravada como versão 1 de `search_config` na primeira subida; depois a linha
  só diz qual versão está ativa (ver seção 15).
- `creating the Qdrant collections…` / `created: …` — cria as coleções
  `fragments` (janelas de texto) e `books` (um vetor de catálogo por livro) se
  ainda não existirem. Numa segunda execução aparece `created: none (already
  existed)`.
- `applying the Neo4j constraints…` — constraints e o índice do grafo derivado
  (`src/infrastructure/persistence/neo4j/constraints.cypher`). Se o Neo4j não
  responder, a subida **não falha**: aparece um `WARNING neo4j …` e a etapa é
  pulada — Postgres e Qdrant são provisionados mesmo assim; rode `acervo infra
  start` de novo quando o Neo4j subir.
- `infrastructure ready.` — os três bancos estão no ar e provisionados (ou só
  Postgres e Qdrant, se o aviso do Neo4j apareceu acima).

`acervo infra start` é **idempotente**: rodar de novo com os containers já no ar
não apaga nada, só confirma que está tudo pronto.

**Versão do acervo.** Cada versão da ingestão grava num banco próprio: a 1.0
(o acervo antigo) fica no database `acervo` e nas coleções `fragments`/`books`;
a 1.0.1 em `acervo_v1_0_1` e `fragments_v1_0_1`/`books_v1_0_1`, e assim por
diante. `ACERVO_VERSION` escolhe qual delas o comando e a API usam; sem ela,
vale a versão atual do código. `acervo infra start` cria o banco da versão se
ele ainda não existir. Para ingerir numa versão nova sem tirar a antiga do ar,
suba uma segunda API:

```powershell
$env:ACERVO_VERSION = "1.0.1"; $env:API_PORT = "8001"; acervo infra start; acervo-api
```

e continue servindo a antiga na 8000 com `ACERVO_VERSION=1.0`. `GET /health`
mostra em `acervo.version` qual versão cada processo serve.

## 4. Subir a API

```bash
acervo-api
```

Sobe `uvicorn` em `127.0.0.1:8000`, carrega o BGE-M3 e recupera qualquer job
que estivesse `running` quando o processo anterior morreu. Para os passos
seguintes, deixe rodando num terminal e use outro para os `curl` (ou
`acervo-api &` num shell Unix).

```
INFO:     Started server process [...]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://127.0.0.1:8000
```

## 5. Conferir

```bash
curl -s localhost:8000/health
```

Saída esperada com tudo no ar e o acervo ainda vazio:

```json
{"postgres":{"ok":true,"detail":"PostgreSQL 18.6 (Debian 18.6-1.pgdg13+2) on x86_64-pc-linux-gnu"},
 "qdrant":{"ok":true,"detail":"2 collections"},
 "models":{"embedder":"loaded","reranker":"deferred"},
 "worker":"running","dense":{"fragments":"empty","books":"empty"}}
```

`postgres.ok`/`qdrant.ok` reportam a saúde de cada banco (`503` no código HTTP
se algum estiver fora). `dense` só vira `{}` quando um dos dois bancos está
fora do ar — com os dois `ok`, mesmo com as coleções vazias, ele sempre traz
`fragments`/`books` (`empty` até o primeiro livro ser ingerido, depois a
amostra de 256 pontos por coleção). `acervo infra status`, no outro terminal,
mostra a mesma saúde de um jeito mais resumido, sem precisar da API no ar.

## 6. Encontrar livros

```bash
curl -s "localhost:8000/discover?q=plato"
```

```json
{"query":"plato","candidates":[
  {"id":55201,"title":"The Republic of Plato","authors":["Plato"],"languages":["en"],
   "subjects":["Justice -- Early works to 1800","Political science -- Early works to 1800"],
   "download_count":34962,"ingested":true},
  {"id":1636,"title":"Phaedrus","authors":["Plato"],"languages":["en"],
   "subjects":["..."],"download_count":30436,"ingested":false}
],
 "fronts":{"search":{"count":312,"next":"https://gutendex.com/books/?page=2&search=plato"},
           "topic":{"count":41,"next":"https://gutendex.com/books/?page=2&topic=plato"}}}
```

`/discover` consulta o Gutendex em **duas frentes** e funde os resultados por id:
casamento de **título/autor** e de **assunto/estante**. Por isso um termo
temático como `"filosofia estoica"` pode trazer livros que não têm essas
palavras no título — eles aparecem só pela busca por assunto. O resultado é
ordenado por `download_count` (popularidade); `ingested` é decidido contra o
catálogo do próprio acervo, nunca contra o Gutendex.

Não há como limitar quantos resultados vêm: o Gutendex não tem parâmetro de
tamanho de página (é fixa em 32), então um teto só jogaria fora resultados já
baixados. `fronts` conta quanto cada frente tem no total (`count`) e onde está
a página seguinte (`next`), para você decidir se vale refinar o termo.

Flag: `refresh=true` re-consulta o Gutendex em vez de responder do cache em
disco.

Quer ver a estrutura de um livro antes de se comprometer com ele, sem gravar
nada?

```bash
curl -s "localhost:8000/books/1656/parse?tree=false"
```

## 7. Ingerir

Ingestão demora minutos, então o endpoint devolve `202` e um **job** na hora —
o corpo do trabalho acontece no worker, em segundo plano.

```bash
curl -s -X POST localhost:8000/books/2680/ingest -H 'content-type: application/json' -d '{}'
```

```json
{"job_id":"908745b82703","state":"queued","events":"/jobs/908745b82703/events"}
```

Acompanhe pelo id do job — por polling (`GET /jobs/{id}`) ou, melhor, por
streaming (SSE, `GET /jobs/{id}/events`), que empurra um evento a cada mudança
de estado até o job terminar:

```bash
curl -N localhost:8000/jobs/908745b82703/events
```

```
event: state
data: {"id":"908745b82703","kind":"ingest","state":"completed","book_id":2680,
       "stages":[],"stage":"","notes":["book 2680 already ingested · skipped"],
       "result":{"skipped":true,"vectors":0,"fragments":0,"took_seconds":0.0},
       "error":"","cancel_requested":false, ...}
```

(O livro do exemplo já estava no acervo, por isso o job termina em
milissegundos e `skipped: true`. Um livro novo emite vários `event: progress`
primeiro — um por fragmento/etapa — antes do `event: state` final.)

As sete etapas de um ingest que roda de verdade, na ordem de `stages`:

1. **fetch and parse** — baixa o livro do Gutendex/Project Gutenberg e parseia
   com o parser em `infrastructure/parsing` (contrato V5, árvore de divisões
   recursiva). Reporta a **cobertura de texto** (fração do texto visível que o
   parser capturou), o título, a estratégia de segmentação escolhida e a
   confiança do parser.
2. **fragment** — agrupa parágrafos em fragmentos (`FRAGMENT_TARGET`/`_CEILING`
   palavras) prontos para indexação.
3. **text to Postgres** — grava livro, autores, divisões, fragmentos e
   notas nas tabelas relacionais (o texto é a fonte de verdade).
4. **vectors to Qdrant** — codifica cada fragmento **indexável** com
   BGE-M3 (denso + esparso, mesmo forward pass) e grava na coleção `fragments`. Na
   primeira execução do processo baixa o modelo (~4,3 GB).
5. **book vector** — monta o texto de catálogo (título, autores, assuntos) a
   partir do que a etapa 3 acabou de gravar, codifica um vetor e escreve na
   coleção `books` — o que faz `GET /books/search` funcionar para este livro.
6. **graph** — liga os fragmentos do livro aos dos outros no grafo derivado
   (Neo4j). Não é fatal: se o Neo4j estiver fora, o livro fica `completed` e
   `POST /books/{id}/link` refaz depois.
7. **annotate** — a LLM extrai conceitos e afirmações dos fragmentos, e só
   fica o que traz uma citação literal conferida no texto. Também não é
   fatal: com o provider fora (login ou cota), o livro continua pesquisável e a
   anotação fica pendente — `POST /books/{id}/annotate` refaz, e
   `POST /admin/annotations/backfill` anota o acervo inteiro. Desligue a
   etapa com `ANNOTATE_ON_INGEST=false` no `.env`.

**Porta de cobertura de 90%:** se `text_coverage < MIN_COVERAGE` (padrão 0.90,
configurável em `.env`), o job **para na etapa 1** e nada é gravado — o job
termina `failed`, com o erro pedindo `{"allow_low_coverage": true}` no corpo para
ingerir mesmo assim (útil para livros cuja estrutura HTML é difícil, mas cujo
texto ainda vale a pena ter no acervo). Um livro `completed` com as mesmas
versões (`chunker_version`/`embedding_model`) é pulado sem tocar a rede
(`skipped: true` no resultado) — é o que aconteceu no exemplo acima.

Mudou de ideia no meio de um job? `DELETE /jobs/{job_id}` — `200` se ainda
estava `queued` (encerrado na hora), `202` se já estava `running` (a flag sobe
agora, o job para no próximo fragmento), `409` se já tinha terminado.

## 8. Primeira busca

```bash
curl -s "localhost:8000/search?q=what+is+justice%3F&book=55201&top=1"
```

```json
{"question":"what is justice?","took_ms":214,"candidates":159,"warnings":[],
 "passages":[{"path":"3.f15","book_id":55201,"book_title":"The Republic of Plato",
   "authors":["Plato"],"breadcrumb":"The Republic of Plato › INTRODUCTION AND ANALYSIS",
   "text":"The description of old age is finished, and Plato, as his manner is, has touched the key-note of the whole work in asking for the definition of justice...",
   "url":"https://www.gutenberg.org/ebooks/55201#intro","score":0.0352,
   "rerank_score":null,"strategies":null,"neighbours":null}]}
```

`took_ms` é o tempo total da busca (a maior parte é o carregamento/execução do
modelo BGE-M3 em CPU); `candidates` é quanto as estratégias recuperaram antes
da fusão e do corte; `passages` é o que de fato voltou (`top`, padrão 8).

Cada passagem: `path` é o endereço `{book_id}:{path}` do fragmento — guarde-o
para reler a passagem exata depois via `GET
/books/{book_id}/fragments/{path}`; `score` é o resultado da fusão RRF
(Reciprocal Rank Fusion) das estratégias que a encontraram; `url` aponta direto
para o ponto no livro no site do Project Gutenberg.

Flags úteis: `book`/`author` (repetíveis), `language`, `role`, `voice`
filtram por metadado; `strategy=dense,sparse,lexical` troca o conjunto de
estratégias só para esta chamada (pesos e `rrf_k` continuam os da
configuração ativa, seção 15); `top` muda quantas passagens vêm;
`explain=true` inclui o score bruto de cada estratégia por passagem;
`neighbours=true` inclui os fragmentos vizinhos; `notes=true` inclui as notas
citadas nas três primeiras passagens; `rerank=true` reordena com o
cross-encoder (mais lento, opcional).

Não sabe em qual livro procurar? Ache-o pela catalogação primeiro:

```bash
curl -s "localhost:8000/books/search?q=estoicismo"
```

## 9. Perguntas sem resposta

Quando uma busca não encontra nenhuma passagem **e nenhuma estratégia
falhou**, `GET /search` registra a pergunta em `dados/unanswered_questions.txt`
— **o único arquivo que `search` escreve**. Cada pergunta aparece uma única vez
(sem duplicatas), uma por linha. Esse arquivo é o ponto de partida para saber
quais buscas o acervo atual não cobre e o que ingerir a seguir
(`GET /discover?q=<termo>`).

Se, em vez disso, **toda** estratégia configurada falhar (Qdrant fora do ar,
por exemplo), a resposta é `503`, não `200` com lista vazia — e essa pergunta
**não** é gravada, porque o problema é o acervo estar quebrado, não uma lacuna
de cobertura.

## 10. Solução de problemas

**Banco fora do ar** — `acervo infra status` mostra `DOWN` em vez de `ok` (e
`GET /health`, se a API estiver de pé, responde `503`):

```
  DOWN  postgres   connection timeout expired
  DOWN  qdrant     [WinError 10061] no connection could be made because the target machine actively refused it

  2 service(s) down. run:  acervo infra start
```

Rode `acervo infra start` (idempotente — seguro rodar mesmo com parte dos serviços
já no ar). Se persistir, confira se o Docker Desktop está rodando e se as portas
5432 (Postgres) e 6333 (Qdrant) não estão em uso por outro processo.

> Em alguns ambientes (VMs, sandboxes) `localhost` resolve primeiro para `::1`
> (IPv6) e o Qdrant não responde nesse endereço, mesmo saudável no Docker. Se
> `acervo infra status`/`start` travar só no `qdrant`, tente
> `QDRANT_URL=http://127.0.0.1:6333` em vez de `http://localhost:6333` no `.env`.

**Modelo baixando** — na primeira ingestão ou busca do processo, os logs de
`acervo-api` imprimem `loading BAAI/bge-m3 on cpu…` seguido de barras de
progresso (`Fetching … files`, `Loading weights`, `Inference Embeddings`); isso
baixa ~4,3 GB do Hugging Face Hub e fica cacheado em `dados/modelos/`
(`MODELS_DIR` no `.env`) — execuções seguintes não baixam de novo, só carregam
do disco (15–25 s em CPU). É o único modelo que o acervo baixa por padrão (o
reranker, opt-in via `rerank=true`, é o segundo, carregado só na primeira
chamada que pede rerank).

**Busca respondendo o livro errado, com confiança** — o sintoma de índice denso
morto. Confirme em `GET /books`, campo `dense`:

```json
{"id":11,"title":"Alice's Adventures in Wonderland","dense":"DEAD","stage":"corrupt", "..."}
```

`ok` é o esperado; `DEAD` é o livro inteiro zerado; `3/64` é corrupção parcial. Um
vetor de 1024 zeros não levanta erro em lugar nenhum — cosseno contra zero é só um
score baixo —, então contagem, payload e `stage` continuam parecendo certos enquanto a
metade semântica da busca está morta. Já aconteceu duas vezes (2026-08-03 e
2026-08-24), nas duas por `qdrant-client` vários minors à frente do servidor.

Conserto de um livro:

```bash
curl -s -X POST localhost:8000/books/11/reindex
```

Conserto da coleção inteira (quando `acervo infra status` acusa a amostra toda
zerada): confira antes que o `qdrant-client` instalado bate com a imagem do
`docker-compose.yml`, depois dropar a coleção, recriar e reconstruir livro por
livro — não há um "reindex de tudo" na API:

```bash
python -c "import sys; sys.path.insert(0,'src'); from infrastructure.persistence.qdrant.client import client; client().delete_collection('fragments')"
acervo infra start      # recria as coleções
curl -s localhost:8000/books                      # pega os ids
curl -s -X POST localhost:8000/books/<id>/reindex  # um por um
```

Nada disso toca a rede nem o Postgres: o texto é a fonte da verdade e só os
vetores são refeitos. **Não** use `acervo infra reset` — ele apaga o Postgres
junto, e aí o acervo inteiro precisa ser rebaixado e reparseado.

**Disco cheio** — os candidatos mais prováveis são o cache do modelo
(`dados/modelos/`, ~4,3 GB) e os bind mounts dos três bancos em
`dados/{postgres,qdrant,neo4j}/` (crescem com cada ingestão). Para liberar espaço sem
perder o acervo, remova apenas o cache do modelo (é baixado de novo sob demanda);
**não** rode `acervo infra reset` — ele apaga os três bancos sem volta (pede
confirmação explícita `"APAGAR"` justamente por isso).

## 11. O painel no navegador

`tools/painel/` é um painel local sobre a API: saúde, jobs ao vivo (ingestão e
todos os outros tipos; um job parado por cota aparece como "parado por cota",
com a hora da volta quando o provedor a deu, e **Retomar job…**), catálogo
(com a coluna **Mente**, a fase de `book_mind`, e a aba **Processo** de cada
livro: as etapas da ingestão, a mente com as contagens da anotação e as
análises que tocam o livro), **Lacunas** (a lista com o resumo da análise
diária e **Rodar análise agora**; o detalhe com perguntas, tentativas, a
tabela pergunta × caminho de cada fase lado a lado e o diário), busca e os
jobs que alteram o acervo. Só biblioteca padrão do Python, nada a instalar:

```bash
.venv/Scripts/python.exe tools/painel/serve.py            # http://127.0.0.1:8090/
.venv/Scripts/python.exe tools/painel/serve.py --port 8091 --upstream http://127.0.0.1:8001
```

No Claude Code a mesma coisa está em `.claude/launch.json` com o nome
`painel`.

A API não manda cabeçalhos CORS, então o `serve.py` serve as páginas e
encaminha `/api/<caminho>` para a API escolhida no seletor do canto (8000,
8001 ou outro endereço). Só aceita `127.0.0.1`, `localhost` e `::1` como
destino. O fluxo de eventos de um job (`GET /jobs/{id}/events`) passa linha a
linha, sem buffer; sem ele, a página consulta `GET /jobs/{id}` a cada segundo.

**O acervo 1.0.1 é somente leitura no painel**: é o que o forge-videos lê.
Com ele selecionado, nenhum controle que altera o acervo aparece, e o próprio
`serve.py` recusa com `403` qualquer `POST`/`DELETE` para uma API cujo
`/health` diga `acervo.version` 1.0.1 (ou com `503` se não conseguir ler a
versão). `--read-only-version X` (repetível) substitui a lista de versões protegidas. Nas
outras versões toda ação pede confirmação, e remover um livro exige digitar o
número dele.

## 12. Conceitos, posições e debate

Depois que os livros foram anotados, relacionados e os conceitos resolvidos
(ver `docs/COMANDOS.md`, "Conceitos e relações"), três leituras respondem
"quem diz o quê sobre X". Nenhuma chama modelo nem depende do Neo4j.

```bash
curl -s "localhost:8001/concepts/search?q=livre-arbítrio&limit=3"
```

Devolve os conceitos que casam, com quantos livros e afirmações cada um tem.
Com o `id` do primeiro:

```bash
curl -s "localhost:8001/concepts/541/positions?limit=50"
curl -s "localhost:8001/concepts/541/debate?limit=20"
```

`positions` agrupa as afirmações por quem sustenta a posição — o autor do
livro, ou o pensador citado por nome —, livro a livro. `debate` lista as
relações entre afirmações de autores diferentes (`agrees`, `opposes`,
`refines`, `answers`), cada uma com a frase literal de cada lado. Um conceito
fundido em outro responde 308 para o sobrevivente; `curl -L` segue.

## 13. O crescimento: medir as buscas

Toda busca recebe um `search_id`. Diga se ela serviu, e deixe o ciclo diário
agrupar as ruins em lacunas do acervo:

```bash
curl -s "localhost:8001/search?q=o+que+e+coragem"
curl -s -X POST localhost:8001/search/42/feedback \
  -H "content-type: application/json" -d '{"verdict": "useless"}'
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" -d '{"enabled": true, "daily_at": "03:00"}'
curl -s -X POST localhost:8001/growth/run
curl -s "localhost:8001/growth/gaps?state=open"
curl -s localhost:8001/growth/gaps/1
```

O ciclo vem desligado (`enabled` falso); `POST /growth/run` roda um agora e
devolve um job para acompanhar em `GET /jobs/{id}`. O juiz usa a LLM
configurada e gasta cota: `judge_sample` limita quantas buscas por ciclo.

## 14. O crescimento: trazer livros

Com as lacunas medidas, o mesmo ciclo diagnostica cada uma (o acervo não tem a
resposta, ou tem e a busca a enterrou) e, para as que faltam, um bibliotecário
LLM escolhe um livro no Gutendex. O ciclo só enfileira: um `ingest` e, logo
atrás, um `growth_followup` que confere se a lacuna fechou; no fim, um
`growth_mind` anota e relaciona os livros novos. Acompanhe tudo em
`GET /jobs`:

```bash
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" \
  -d '{"daily_limit": 1, "max_book_attempts": 3, "max_llm_calls": 80,
       "diagnose_questions": 3, "invent_every": 3, "invent_count": 5}'
curl -s -X POST localhost:8001/growth/run
curl -s "localhost:8001/jobs?kind=growth_followup&limit=5"
curl -s "localhost:8001/growth/gaps?state=diagnosed"
curl -s "localhost:8001/growth/gaps?state=stuck"
```

Para pedir um livro você mesmo — ele passa na frente de todas as lacunas, não
conta no `daily_limit` e já é anotado no ingest:

```bash
curl -s -X POST localhost:8001/growth/requests \
  -H "content-type: application/json" \
  -d '{"description": "Alice e a toca do coelho", "run_now": true}'
```

Uma lacuna que esgotou `max_book_attempts` sem fechar espera um ajuste da
busca (seção 15) e só então, ainda aberta, vira `stuck`; uma
`stuck` ou `closed` volta à fila com:

```bash
curl -s -X POST localhost:8001/growth/gaps/7/reopen
```

O bibliotecário e o inventor de perguntas têm provider e modelo próprios
(`librarian_provider`/`librarian_model`, `inventor_provider`/`inventor_model`;
vazio herda `RESEARCH_LLM_PROVIDER`). Juiz, bibliotecário, inventor e o
redator de propostas (seção 16) gastam do
mesmo `max_llm_calls` por ciclo; esgotado, o ciclo pula as etapas seguintes —
menos o ajuste e as propostas, que rodam sem chamar modelo — e termina
`completed` com a nota `budget exhausted`.

Para ver o laço inteiro sem gastar cota nem tocar a rede, numa instância
descartável:

```powershell
$env:ACERVO_VERSION='0.0.98'; $env:API_PORT='8098'; $env:PYTHONPATH='src;tools'
python tools/test_instance.py up
python tools/growth_rehearsal.py --request "Alice e a toca do coelho" --daily-limit 1
```

## 15. O crescimento: ajustar a busca

Estratégias, pesos da fusão, `rrf_k`, piso do esparso e `rerank_candidates`
não vêm mais do `.env`: moram em `search_config`, versionados. O `acervo infra
start` grava as settings como versão 1 (`search config: version 1 active
(env)`); depois disso, mudar o `.env` não muda a busca. Veja a ativa e as
versões:

```bash
curl -s localhost:8001/search/config
```

A etapa `6/7 tune` do ciclo — ou um ajuste agora, à mão — mede a ativa contra
as configurações vizinhas (cada peso ±0,2, `rrf_k` 30/60/90, os subconjuntos
das estratégias) no gabarito, nas perguntas das lacunas e nas buscas que
serviram, julga só a melhor e a aceita se ganhar `tune_min_net_wins`
perguntas sem piorar o gabarito nem perder pergunta de lacuna fechada:

```bash
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" -d '{"tune_min_net_wins": 3, "tune_judge_calls": 15}'
curl -s -X POST localhost:8001/search/config/tune
```

Aceita ou não, a candidata fica gravada como uma versão nova (origem
`growth`), com o que foi medido em `measures`. Para criar uma versão à mão (por
exemplo, pôr o `sparse` de volta, que a grade nunca acrescenta) e para voltar
a uma anterior:

```bash
curl -s -X POST localhost:8001/search/config \
  -H "content-type: application/json" \
  -d '{"strategies": ["dense", "sparse", "lexical"], "activate": false}'
curl -s -X POST localhost:8001/search/config/1/activate
```

`?strategy=` numa busca continua trocando só a lista daquela busca. Para medir
uma versão gravada com o harness:

```bash
python tools/evaluate.py --config active
python tools/evaluate.py --config 3
```

Os livros trazidos pelo crescimento ganham gabarito literal gerado em
`dados/gold/<versão>/books/` (fora do git), que `tools/evaluate.py` lê junto
com `tests/gold/books/`. No ensaio, `--tune` acrescenta um ajuste manual
depois do ciclo:

```powershell
python tools/growth_rehearsal.py --request "Alice e a toca do coelho" --daily-limit 1 --tune
```

## 16. O crescimento: propostas e diário

A última etapa do ciclo, `7/7 close and propose`, roda sempre. Se a etapa 6
aceitou uma configuração nova, ela reconfere sob a nova as lacunas que o
ajuste cobriu e fecha as que passam. Depois escreve uma **proposta de
melhoria** para cada lacuna que ficou `stuck` e para cada livro que o
crescimento tentou e a cobertura recusou — coisas que o laço não conserta
sozinho. Um redator LLM (`p1`) escreve o diagnóstico e a sugestão em
português, sempre citando um arquivo do código; sem orçamento, a proposta
fica `drafted: false` e é redigida num ciclo seguinte. Leia e decida:

```bash
curl -s "localhost:8001/improvements?status=open"
curl -s localhost:8001/improvements/3
curl -s -X PATCH localhost:8001/improvements/3 \
  -H "content-type: application/json" \
  -d '{"status": "accepted", "note": "vale tentar"}'
```

`status`: `open`, `accepted`, `dismissed` ou `done`; nada é apagado. Cada
proposta tem uma cópia em Markdown em `docs/melhorias/`
(`<data>-v<versão>-<id>-<slug>.md`, outra pasta com `GROWTH_IMPROVEMENTS_DIR`),
reescrita a cada mudança e **nunca commitada pelo sistema**: os arquivos
novos aparecem no `git status`. O redator tem provider e modelo próprios e
gasta do mesmo `max_llm_calls` do ciclo, por último:

```bash
curl -s -X PATCH localhost:8001/growth/settings \
  -H "content-type: application/json" -d '{"writer_provider": "", "writer_model": ""}'
```

Cada ciclo deixa um **diário**: lacunas abertas, diagnosticadas, fechadas e
presas, livros escolhidos (com o motivo do bibliotecário), ingests, ajustes
aceitos ou rejeitados, propostas escritas e redigidas, fases da mente:

```bash
curl -s "localhost:8001/growth/runs?limit=5"
curl -s localhost:8001/growth/runs/<job_id>
curl -s localhost:8001/growth/gaps/7          # os eventos daquela lacuna
```

`GET /growth/runs/{job_id}` traz também as chamadas de LLM por papel e a fase
da mente de cada livro que o ciclo lançou.

## 17. Uma versão nova herdando os livros de outra

Uma versão nova do acervo nasce vazia. Para enchê-la com os livros de outra
sem tocar nesta (a origem só é lida, por uma conexão só-leitura), peça a
herança à API da versão nova:

```bash
curl -s -X POST localhost:8001/admin/inherit \
  -H "content-type: application/json" -d '{"from": "1.1.0"}'
curl -s localhost:8001/growth/runs/<job_id>    # os livros herdados e o diário
```

O job `inherit_books` enfileira um `ingest` por livro que a origem tem e esta
não. Os livros que o crescimento trouxe lá continuam livros de crescimento
aqui (não contam no `daily_limit` de hoje; um `growth_mind` no fim completa a
mente deles); os outros são ingeridos como qualquer livro. Lacunas, buscas,
configurações da busca e propostas **não** vêm junto: a versão nova mede as
suas. Relançar só enfileira o que ainda falta.

Para ver as duas coisas sem gastar cota nem tocar a rede, em duas instâncias
descartáveis (o ensaio escreve as propostas em `dados/melhorias/<versão>`,
nunca em `docs/melhorias`, e o `down` as apaga):

```powershell
$env:API_PORT='8098'; $env:PYTHONPATH='src;tools'
$env:ACERVO_VERSION='0.0.97'; python tools/test_instance.py up
python tools/growth_rehearsal.py --daily-limit 1
$env:ACERVO_VERSION='0.0.98'; python tools/test_instance.py up
python tools/growth_rehearsal.py --inherit 0.0.97
python tools/growth_rehearsal.py --unanswerable "Tratado de astrolábios do século XVI" --max-book-attempts 1 --daily-limit 1
python tools/test_instance.py down
$env:ACERVO_VERSION='0.0.97'; python tools/test_instance.py down
```
