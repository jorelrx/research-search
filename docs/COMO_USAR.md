# Como usar o acervo semântico

Guia passo a passo, do zero até a primeira busca. Para a lista completa de comandos e
flags, veja [`COMANDOS.md`](COMANDOS.md). Todos os comandos abaixo rodam a partir da
raiz do repositório (`c:\dev\research`), com `acervo` como console script
(`pip install -e .`) ou `PYTHONPATH=src python -m presentation.cli.main`.

## 1. Pré-requisitos

- **Docker Desktop** rodando (sobe Postgres e Qdrant em containers).
- **Python 3.11+**.
- **~5 GB de espaço livre em disco**: o modelo de embedding `BAAI/bge-m3` sozinho tem
  ~4,3 GB (baixado uma vez, na primeira ingestão ou busca, e cacheado em
  `dados/modelos/`) — o resto é o crescimento dos bind mounts em
  `dados/{postgres,qdrant}/` conforme livros são ingeridos.

## 2. Instalação

```bash
pip install -r requirements.txt
pip install -e .                # console script `acervo`
copy .env.example .env          # Linux/macOS: cp .env.example .env
```

`requirements.txt` traz `requests`/`beautifulsoup4`/`lxml` (parsing),
`psycopg[binary]` (Postgres), `qdrant-client` (Qdrant), `FlagEmbedding` + `torch`
(o modelo de embedding BGE-M3), `rich` (o painel de progresso da CLI) e
`python-dotenv` (leitura do `.env`). Não há dependência de LLM: nenhum comando do
acervo chama um modelo de linguagem.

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
creating the Qdrant collections…
  created: fragments, divisions
infrastructure ready.
```

O que cada linha significa:

- `Container … Started` — o Docker Compose subiu os dois containers
  (`acervo-postgres`, `acervo-qdrant`).
- `<serviço>: ready` — o healthcheck de cada banco respondeu (a subida espera por
  isso antes de continuar).
- `applying the Postgres schema…` — roda
  `src/infrastructure/persistence/postgres/schema.sql` (`CREATE TABLE IF NOT EXISTS
  …`), então é seguro rodar de novo.
- `creating the Qdrant collections…` / `created: …` — cria as coleções `fragments` e
  `divisions` se ainda não existirem. Numa segunda execução aparece
  `created: none (already existed)`.
- `infrastructure ready.` — os dois bancos estão no ar e provisionados.

`acervo infra start` é **idempotente**: rodar de novo com os containers já no ar
não apaga nada, só confirma que está tudo pronto.

## 4. Conferir

```bash
acervo infra status
```

Saída esperada com tudo no ar e o acervo ainda vazio:

```
  ok    postgres   PostgreSQL 16.14 (Debian 16.14-1.pgdg13+1) on x86_64-pc-linux-gnu
  ok    qdrant     2 collections

  acervo: 0 books · 0 fragments (0 indexable)
```

Cada linha `ok`/`DOWN` reporta a saúde de um banco. A última linha só aparece quando
os dois estão `ok`, e cresce conforme livros são ingeridos (ex.: `acervo: 1 books ·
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
resultado encontrado (combine com `--reingest` se algum tiver cobertura baixa).

## 6. Ingerir

```bash
acervo ingest <id> [<id> ...]
```

Exemplo — `acervo ingest 1497` (*The Republic*), com a saída redirecionada; num
terminal as mesmas quatro etapas viram um painel ao vivo, com barra de progresso:

```
loading models
  24.8s
  · 1/4 fetch and parse
  · 2/4 fragment
  · 3/4 text to Postgres
  · 4/4 vectors to Qdrant
  book 1497
1/4 fetch and parse
  coverage 100.0% · 9.7s
  The Republic · strategy headings · confidence 0.98
2/4 fragment
  503 fragments (502 indexable) · 0.4s
3/4 text to Postgres
  503 fragments · 2.2s
4/4 vectors to Qdrant
  2136 vectors · 341.6s
  done: 503 fragments · 2136 vectors
balance: 1 ingested · 0 skipped · 0 failed
```

As quatro etapas:

1. **fetch and parse** — baixa o livro do Gutendex/Project Gutenberg e parseia
   com o parser em `infrastructure/parsing` (contrato V5, `divisions[]` recursivo).
   Imprime a **cobertura de texto** (fração do texto visível que o parser capturou),
   o título, a estratégia de segmentação escolhida e a confiança do parser.
2. **fragment** — agrupa parágrafos em fragmentos (`FRAGMENT_TARGET`/`_CEILING`
   palavras) prontos para indexação.
3. **text to Postgres** — grava livro, autores, divisões, fragmentos e
   notas nas tabelas relacionais (o texto é a fonte de verdade).
4. **vectors to Qdrant** — codifica cada fragmento **indexável** com
   BGE-M3 (denso + esparso, mesmo forward pass) e grava na coleção `fragments`. Na
   primeira execução do processo baixa o modelo (~4,3 GB) — as barras de progresso
   `Fetching … files` e `Inference Embeddings` são esse download + a codificação.

A etapa `loading models` que aparece antes das quatro é o carregamento do BGE-M3,
feito uma vez por execução do comando.

**Porta de cobertura de 90%:** se `text_coverage < MIN_COVERAGE` (padrão 0.90,
configurável em `.env`), a ingestão **para na etapa 1** e nada é gravado —
`InsufficientCoverage` é levantada, os 5 primeiros avisos do parser são impressos, e
a mensagem sugere `--reingest` para ingerir mesmo assim (útil para livros cuja estrutura
HTML é difícil, mas cujo texto ainda vale a pena ter no acervo). Vários ids na mesma
chamada são processados um a um; a linha final `balance: N ingested · M skipped · K failed`
resume o resultado — um livro `completed` com as mesmas versões conta como `skipped`,
nunca como `ingested` — e `K > 0` faz o comando sair com código de erro.

## 7. Primeira busca

```bash
acervo search "<pergunta>"
```

Exemplo — `acervo search "what is justice?"` (acervo com só *The Republic*):

```
"what is justice?"          8 passages · 178 candidates · 11740 ms

┌ 1 ─ score 0.039 ─ dense+sparse ────────────────────────────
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
  encontraram: `dense` (vetor semântico) e `sparse` (vetor lexical), as duas do
  acervo. Enquanto a busca roda, o painel mostra
  `searching (dense + sparse + lexical)` — e `+ rerank` quando `--rerank` é usado.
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

  2 service(s) down. run:  acervo infra start
```

Rode `acervo infra start` (idempotente — seguro rodar mesmo com parte dos serviços
já no ar). Se persistir, confira se o Docker Desktop está rodando e se as portas
5432 (Postgres) e 6333 (Qdrant) não estão em uso por outro processo.

> Em alguns ambientes (VMs, sandboxes) `localhost` resolve primeiro para `::1`
> (IPv6) e o Qdrant não responde nesse endereço, mesmo saudável no Docker. Se
> `acervo infra status`/`start` travar só no `qdrant`, tente
> `QDRANT_URL=http://127.0.0.1:6333` em vez de `http://localhost:6333` no `.env`.

**Modelo baixando** — na primeira ingestão ou busca do processo, `ingest`/`search`
imprimem `loading BAAI/bge-m3 on cpu…` seguido de barras de progresso
(`Fetching … files`, `Loading weights`, `Inference Embeddings`); isso baixa ~4,3 GB do
Hugging Face Hub e fica cacheado em `dados/modelos/` (`MODELS_DIR` no `.env`) —
execuções seguintes não baixam de novo, só carregam do disco (15–25 s em CPU). É o
único modelo que o acervo baixa.

**Busca respondendo o livro errado, com confiança** — o sintoma de índice denso
morto. Confirme em `acervo list`, coluna `dense`:

```
      id  title                                       cov     pg    idx     qd   dense  stage
      11  Alice's Adventures in Wonderland          99.6%     92     91    269    DEAD  corrupt
```

`ok` é o esperado; `DEAD` é o livro inteiro zerado; `3/64` é corrupção parcial. Um
vetor de 1024 zeros não levanta erro em lugar nenhum — cosseno contra zero é só um
score baixo —, então contagem, payload e stage continuam parecendo certos enquanto a
metade semântica da busca está morta. Já aconteceu duas vezes (2026-08-03 e
2026-08-24), nas duas por `qdrant-client` vários minors à frente do servidor.

Conserto de um livro:

```bash
acervo reindex 11
```

Conserto da coleção inteira (quando `acervo infra status` acusa a amostra toda
zerada): confira antes que o `qdrant-client` instalado bate com a imagem do
`docker-compose.yml`, depois dropar a coleção, recriar e reconstruir:

```bash
python -c "import sys; sys.path.insert(0,'src'); from infrastructure.persistence.qdrant.client import client; client().delete_collection('fragments')"
acervo infra start      # recria as coleções
acervo reindex          # todos os livros completed
```

Nada disso toca a rede nem o Postgres: o texto é a fonte da verdade e só os vetores
são refeitos. **Não** use `acervo infra reset` — ele apaga o Postgres junto, e aí o
acervo inteiro precisa ser rebaixado e reparseado.

**Disco cheio** — os candidatos mais prováveis são o cache do modelo
(`dados/modelos/`, ~4,3 GB) e os bind mounts dos dois bancos em
`dados/{postgres,qdrant}/` (crescem com cada ingestão). Para liberar espaço sem
perder o acervo, remova apenas o cache do modelo (é baixado de novo sob demanda);
**não** rode `acervo infra reset` — ele apaga os dois bancos sem volta (pede
confirmação explícita `"APAGAR"` justamente por isso).
