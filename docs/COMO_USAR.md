# Como usar o acervo semântico

Guia passo a passo, do zero até a primeira busca. Para a lista completa de comandos e
flags, veja [`COMANDOS.md`](COMANDOS.md). Todos os comandos abaixo rodam a partir da
raiz do repositório (`c:\dev\research`), com `acervo` como console script
(`pip install -e .`) ou `PYTHONPATH=src python -m presentation.cli.main`.

## 1. Pré-requisitos

- **Docker Desktop** rodando (sobe Postgres, Qdrant e Neo4j em containers).
- **Python 3.11+**.
- **~5 GB de espaço livre em disco**: o modelo de embedding `BAAI/bge-m3` sozinho tem
  ~4,3 GB (baixado uma vez, na primeira ingestão ou busca, e cacheado em
  `dados/modelos/`), e os modelos GLiNER/GLiREL (extração de conhecimento) mais ~3 GB
  — o resto é o crescimento dos bind mounts em `dados/{postgres,qdrant,neo4j}/`
  conforme livros são ingeridos.

## 2. Instalação

```bash
pip install -r requirements.txt
pip install -e .                # console script `acervo`
python -m spacy download pt_core_news_sm en_core_web_sm
copy .env.example .env          # Linux/macOS: cp .env.example .env
```

`requirements.txt` traz `requests`/`beautifulsoup4`/`lxml` (parsing),
`psycopg[binary]` (Postgres), `qdrant-client` (Qdrant), `neo4j` (driver do grafo),
`FlagEmbedding` + `torch` (o modelo de embedding BGE-M3), `spacy` (segmentação em
sentenças), `gliner` (reconhecimento de entidades) e `glirel` (extração de relações) —
os três da extração de conhecimento —, `openai` (cliente genérico, usado pelo
enriquecimento opcional por LLM) e `python-dotenv` (leitura do `.env`).

Os dois modelos de idioma do spaCy são **obrigatórios**, não opcionais: a última etapa
de `acervo ingest` extrai entidades e relações para povoar o grafo, e sem eles ela
falha em todos os fragmentos e a ingestão do livro é abortada com erro. Baixe-os antes
da primeira ingestão.

O `.env` copiado já traz valores padrão que funcionam com o `docker-compose.yml` do
repositório — não é preciso editar nada para rodar localmente.

## 3. Subir a infraestrutura

```bash
acervo infra start
```

Saída esperada (a primeira vez baixa as três imagens Docker, então demora mais):

```
 Container acervo-postgres  Started
 Container acervo-qdrant  Started
 Container acervo-neo4j  Started
starting the containers…
  postgres: ready
  qdrant: ready
  neo4j: ready
applying the Postgres schema…
creating the Qdrant collections…
  created: fragments, divisions, entities
applying the Neo4j constraints…
infrastructure ready.
```

O que cada linha significa:

- `Container … Started` — o Docker Compose subiu os três containers
  (`acervo-postgres`, `acervo-qdrant`, `acervo-neo4j`).
- `<serviço>: ready` — o healthcheck de cada banco respondeu (a subida espera por
  isso antes de continuar).
- `applying the Postgres schema…` — roda
  `src/infrastructure/persistence/postgres/schema.sql` (`CREATE TABLE IF NOT EXISTS
  …`), então é seguro rodar de novo.
- `creating the Qdrant collections…` / `created: …` — cria as coleções `fragments`,
  `divisions` e `entities` se ainda não existirem. Numa segunda execução aparece
  `created: none (already existed)`.
- `applying the Neo4j constraints…` — aplica
  `src/infrastructure/persistence/neo4j/constraints.cypher` (`IF NOT EXISTS`). O grafo
  começa vazio e é povoado por `acervo ingest`, nas etapas 5 e 6: a **Camada 1**
  (estrutural — `Book`, `Division`, `Fragment`) e a **Camada 2** (conhecimento —
  `Entity`, `MENTIONS`, `RELATES`, extraída de graça com spaCy+GLiNER+GLiREL). As
  duas são obrigatórias no ingest; o enriquecimento por LLM (`acervo enrich`) é um
  passe opcional **por cima** disso, não um pré-requisito.
- `infrastructure ready.` — os três bancos estão no ar e provisionados.

`acervo infra start` é **idempotente**: rodar de novo com os containers já no ar
não apaga nada, só confirma que está tudo pronto.

## 4. Conferir

```bash
acervo infra status
```

Saída esperada com tudo no ar e o acervo ainda vazio:

```
  ok    postgres   PostgreSQL 16.14 (Debian 16.14-1.pgdg13+1) on x86_64-pc-linux-gnu
  ok    qdrant     3 collections
  ok    neo4j      connected

  acervo: 0 books · 0 fragments (0 indexable)
```

Cada linha `ok`/`DOWN` reporta a saúde de um banco. A última linha só aparece quando
os três estão `ok`, e cresce conforme livros são ingeridos (ex.: `acervo: 1 books ·
503 fragments (502 indexable)`).

## 5. Encontrar livros

```bash
acervo discover "<termo>"
```

Exemplo: `acervo discover "plato"`

```
      id  title                                         author                       lang   downloads
    1656  Apology                                       Plato                        en       25,641
    1658  Phaedo                                        Plato                        en       22,798
   55201  The Republic of Plato                         Plato                        en       22,538
   ...

 ingest:  acervo ingest 1656 1658 55201 1600 1636
```

`discover` consulta o Gutendex em **duas frentes** e funde os resultados por id:
`search` (casa **título** e **autor**) e `topic` (casa **assunto/estante**). Por isso
um termo temático como `"filosofia estoica"` pode trazer livros que não têm essas
palavras no título — eles aparecem só pela busca por assunto. O resultado é ordenado
por `download_count` (popularidade), e a última linha já sugere o comando de ingestão
com os 5 primeiros ids.

Flags: `--language <xx>` filtra por idioma (ex. `pt`, `en`); `--limit N` muda quantos
resultados vêm da API (padrão 10); `--ingest-all` ingere automaticamente todo
resultado encontrado (combine com `--force` se algum tiver cobertura baixa).

## 6. Ingerir

```bash
acervo ingest <id> [<id> ...]
```

Exemplo real — `acervo ingest 1497` (*The Republic*):

```
=== book 1497 ===
1/6 fetching and parsing…
    The Republic · coverage 100.0% · confidence 0.98
2/6 fragmenting…
    503 fragments (502 indexable)
3/6 writing text to Postgres…
4/6 vectorising and writing to Qdrant…
5/6 writing structural graph to Neo4j…
6/6 extracting knowledge (spaCy+GLiNER+GLiREL, no LLM)…
    free knowledge 1497 · local:gliner_glirel · 502 fragments · 502 ok · 0 error
    done: 503 fragments · 2136 vectors

balance: 1 ingested · 0 failed
```

As seis etapas:

1. **fetching and parsing** — baixa o livro do Gutendex/Project Gutenberg e parseia
   com o parser em `infrastructure/parsing` (contrato V5, `divisions[]` recursivo).
   Imprime o título, a **cobertura de texto** (fração do texto visível que o parser
   capturou) e a confiança do parser.
2. **fragmenting** — agrupa parágrafos em fragmentos (`FRAGMENT_TARGET`/`_CEILING`
   palavras) prontos para indexação.
3. **writing text to Postgres** — grava livro, autores, divisões, fragmentos e
   notas nas tabelas relacionais (o texto é a fonte de verdade).
4. **vectorising and writing to Qdrant** — codifica cada fragmento **indexável** com
   BGE-M3 (denso + esparso, mesmo forward pass) e grava na coleção `fragments`. Na
   primeira execução do processo baixa o modelo (~4,3 GB) — as barras de progresso
   `Fetching … files` e `Inference Embeddings` são esse download + a codificação.
5. **writing structural graph to Neo4j** — a Camada 1 do grafo: um nó `Book`, um
   `Division` por divisão do contrato V5 e um `Fragment` por fragmento (todos, não só
   os indexáveis), ligados pela hierarquia e pela ordem de leitura.
6. **extracting knowledge** — a Camada 2, e de graça: spaCy divide cada fragmento em
   sentenças, GLiNER acha as entidades e GLiREL as relações entre elas. Cada achado
   vira uma linha na tabela `assertion` e, ao final, `consolidate` transforma essas
   asserções em nós `Entity` e arestas `MENTIONS`/`RELATES`. Nenhum LLM é chamado
   e nada é cobrado. **Requer os modelos do spaCy** (`python -m spacy download
   pt_core_news_sm en_core_web_sm`) e baixa os pesos do GLiNER (~1,1 GB) e do GLiREL
   (~1,8 GB) na primeira execução: se nenhum fragmento passar, a ingestão do livro
   falha com erro em vez de ser marcada como concluída.

**Porta de cobertura de 90%:** se `text_coverage < MIN_COVERAGE` (padrão 0.90,
configurável em `.env`), a ingestão **para na etapa 1** e nada é gravado —
`InsufficientCoverage` é levantada, os 5 primeiros avisos do parser são impressos, e
a mensagem sugere `--force` para ingerir mesmo assim (útil para livros cuja estrutura
HTML é difícil, mas cujo texto ainda vale a pena ter no acervo). Vários ids na mesma
chamada são processados um a um; a linha final `balance: N ingested · M failed` resume
o resultado, e `M > 0` faz o comando sair com código de erro.

## 7. Primeira busca

```bash
acervo search "<pergunta>"
```

Exemplo real — `acervo search "what is justice?"` (acervo com só *The Republic*):

```
"what is justice?"          8 passages · 178 candidates · 11740 ms

┌ 1 ─ score 0.039 ─ dense+graph+sparse ──────────────────────
│ The Republic › INTRODUCTION AND ANALYSIS
│ The Republic · Plato
│ path 2.f15 · voice translator · confidence 1.00
│
│ The description of old age is finished, and Plato, as his manner is,
│ has touched the key-note of the whole work in asking for the
│ definition of justice…
│ 2 neighbouring fragment(s) — see --json
└ https://www.gutenberg.org/ebooks/1497#link2H_INTR
```

O cabeçalho (`"<pergunta>" N passages · M candidates · T ms`): `N passages` é
quanto foi de fato mostrado (`--top`, padrão 8); `M candidates` é quanto as
estratégias de busca recuperaram antes da fusão e do corte; `T ms` é o tempo total da
busca (a maior parte é o carregamento/execução do modelo BGE-M3 em CPU).

Cada bloco `┌ … └` é uma passagem:

- **`┌ N ─ score … ─ estratégias`** — posição no ranking, score final (fusão RRF —
  Reciprocal Rank Fusion — das estratégias que a encontraram) e quais estratégias a
  encontraram: hoje `dense` (vetor semântico), `sparse` (vetor lexical) e `graph`
  (entidade da pergunta → fragmentos que a mencionam, via Neo4j).
- **`Obra › Divisão`** — a trilha até o fragmento (título do livro, título da divisão).
- **`Título · Autor(es)`** — bibliografia.
- **`path …`** — o endereço `{book_id}:{path}` do fragmento (ex. `3.f18` = divisão 3,
  fragmento 18); `page …` aparece quando o fragmento tem uma marca de página impressa
  (Stephanus/folio); `voice …` é quem "fala" ali (`author`, `translator`, `editor`…);
  `confidence …` é a confiança do parser para essa divisão; `synthetic title` aparece
  quando o parser inventou o título da divisão.
- **texto** — o trecho do fragmento, cortado em `--excerpt` palavras (padrão 120; `0`
  = fragmento inteiro).
- **`└ URL`** — link direto para o ponto no livro no site do Project Gutenberg.

Flags úteis: `--book <id>` (repetível), `--author <nome>` (repetível), `--language
<xx>`, `--role <papel>`, `--voice <voz>` filtram por metadado; `--top N` muda quantas
passagens vêm; `--explain` mostra o score bruto de cada estratégia por passagem;
`--json` imprime o contrato JSON estável em vez do texto formatado.

## 8. Modo interativo

```bash
acervo search --interactive
```

O modelo BGE-M3 leva **15–25 s para carregar em CPU** (mais o tempo de download na
primeira vez). Numa chamada isolada (`acervo search "<pergunta>"`) esse custo é
pago **a cada execução**. `--interactive` carrega o modelo **uma vez** e depois
aceita perguntas repetidas na mesma sessão:

```
interactive mode — Ctrl+C to exit

question> what is justice?
...
question> the nature of the soul
...
```

Use-o sempre que for fazer mais de uma pergunta seguida.

## 9. Perguntas sem resposta

Quando uma busca não encontra nenhuma passagem, `search` registra a pergunta em
`dados/unanswered_questions.txt` — **o único arquivo que `search` escreve** (a
camada de busca nunca escreve no acervo em si). Cada pergunta aparece uma única vez
(sem duplicatas), uma por linha. Esse arquivo é o ponto de partida para saber quais
buscas o acervo atual não cobre e o que ingerir a seguir (`acervo discover
"<termo>"`).

## 10. Solução de problemas

**Banco fora do ar** — `acervo infra status` mostra `DOWN` em vez de `ok`:

```
  DOWN  postgres   connection timeout expired
  DOWN  qdrant     [WinError 10061] no connection could be made because the target machine actively refused it
  DOWN  neo4j      Couldn't connect to localhost:7687 (resolved to ('[::1]:7687', '127.0.0.1:7687')):

  3 service(s) down. run:  acervo infra start
```

Rode `acervo infra start` (idempotente — seguro rodar mesmo com parte dos serviços
já no ar). Se persistir, confira se o Docker Desktop está rodando e se as portas
5432 (Postgres), 6333 (Qdrant) e 7687 (Neo4j) não estão em uso por outro processo.

> Em alguns ambientes (VMs, sandboxes) `localhost` resolve primeiro para `::1`
> (IPv6) e o Qdrant não responde nesse endereço, mesmo saudável no Docker. Se
> `acervo infra status`/`start` travar só no `qdrant`, tente
> `QDRANT_URL=http://127.0.0.1:6333` em vez de `http://localhost:6333` no `.env`.

**Modelo baixando** — na primeira ingestão ou busca do processo, `ingest`/`search`
imprimem `loading BAAI/bge-m3 on cpu…` seguido de barras de progresso
(`Fetching … files`, `Loading weights`, `Inference Embeddings`); isso baixa ~4,3 GB do
Hugging Face Hub e fica cacheado em `dados/modelos/` (`MODELS_DIR` no `.env`) —
execuções seguintes não baixam de novo, só carregam do disco (15–25 s em CPU). A
etapa 6 de `ingest` baixa GLiNER (~1,1 GB) e GLiREL (~1,8 GB) da mesma forma, no
cache padrão do Hugging Face (`~/.cache/huggingface/`).

**Disco cheio** — os candidatos mais prováveis são o cache dos modelos
(`dados/modelos/` + `~/.cache/huggingface/`, ~7 GB somados) e os bind mounts dos três
bancos em `dados/{postgres,qdrant,neo4j}/` (crescem com cada ingestão). Para liberar
espaço sem perder o acervo, remova apenas o cache dos modelos (são baixados de novo
sob demanda); **não** rode `acervo infra reset` — ele apaga os três bancos sem volta
(pede confirmação explícita `"APAGAR"` justamente por isso).
