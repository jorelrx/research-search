# Como usar o acervo semântico

Guia passo a passo, do zero até a primeira busca. Para a lista completa de comandos e
flags, veja [`COMANDOS.md`](COMANDOS.md). Todos os comandos abaixo rodam a partir da
raiz do repositório (`c:\dev\research`).

## 1. Pré-requisitos

- **Docker Desktop** rodando (sobe Postgres, Qdrant e Neo4j em containers).
- **Python 3.11+**.
- **~5 GB de espaço livre em disco**: o modelo de embedding `BAAI/bge-m3` sozinho tem
  ~2,3 GB (baixado uma vez, na primeira ingestão ou busca, e cacheado em
  `dados/modelos/`) — o resto é o crescimento dos volumes Docker (Postgres/Qdrant/Neo4j)
  conforme livros são ingeridos.

## 2. Instalação

```bash
pip install -r requirements.txt
python -m spacy download pt_core_news_sm en_core_web_sm
copy .env.example .env          # Linux/macOS: cp .env.example .env
```

`requirements.txt` traz, além das três dependências leves do `gutendex_pro/`
(`requests`, `beautifulsoup4`, `lxml`), as dependências do acervo semântico:
`psycopg[binary]` (Postgres), `qdrant-client` (Qdrant), `neo4j` (driver do grafo),
`FlagEmbedding` + `torch` (o modelo de embedding BGE-M3), `spacy` (segmentação em
sentenças), `gliner` (reconhecimento de entidades) e `glirel` (extração de relações) —
os três da extração de conhecimento —, `loguru` (log dessa etapa), `openai` (cliente
genérico, usado pelo enriquecimento opcional por LLM) e `python-dotenv` (leitura do
`.env`).

Os dois modelos de idioma do spaCy são **obrigatórios**, não opcionais: a última etapa
de `research ingerir` extrai entidades e relações para povoar o grafo, e sem eles ela
falha em todos os fragmentos e a ingestão do livro é abortada com erro. Baixe-os antes
da primeira ingestão.

O `.env` copiado já traz valores padrão que funcionam com o `docker-compose.yml` do
repositório — não é preciso editar nada para rodar localmente.

## 3. Subir a infraestrutura

```bash
python -m infra start
```

Saída esperada (a primeira vez baixa as três imagens Docker, então demora mais):

```
 Container acervo-postgres  Started
 Container acervo-qdrant  Started
 Container acervo-neo4j  Started
subindo os containers…
  postgres: pronto
  qdrant: pronto
  neo4j: pronto
aplicando o esquema do Postgres…
criando as coleções do Qdrant…
  criadas: fragmentos, divisoes, entidades
aplicando as constraints do Neo4j…
infraestrutura pronta.
```

O que cada linha significa:

- `Container … Started` — o Docker Compose subiu os três containers
  (`acervo-postgres`, `acervo-qdrant`, `acervo-neo4j`).
- `<serviço>: pronto` — o healthcheck de cada banco respondeu (a subida espera por
  isso antes de continuar).
- `aplicando o esquema do Postgres…` — roda `infra/esquema.sql` (`CREATE TABLE IF NOT
  EXISTS …`), então é seguro rodar de novo.
- `criando as coleções do Qdrant…` / `criadas: …` — cria as coleções `fragmentos`,
  `divisoes` e `entidades` se ainda não existirem. Numa segunda execução aparece
  `criadas: nenhuma (já existiam)`.
- `aplicando as constraints do Neo4j…` — aplica `infra/constraints.cypher`
  (`IF NOT EXISTS`). O grafo começa vazio e é povoado por `research ingerir`, nas
  etapas 5 e 6: a **Camada 1** (estrutural — `Livro`, `Divisao`, `Fragmento`) e a
  **Camada 2** (conhecimento — `Entidade`, `MENCIONA`, `RELACIONA`, extraída de graça
  com spaCy+GLiNER+GLiREL). As duas são obrigatórias no ingest; o enriquecimento por
  LLM (`research enriquecer`) é um passe opcional **por cima** disso, não um
  pré-requisito.
- `infraestrutura pronta.` — os três bancos estão no ar e provisionados.

`python -m infra start` é **idempotente**: rodar de novo com os containers já no ar
não apaga nada, só confirma que está tudo pronto.

## 4. Conferir

```bash
python -m infra status
```

Saída esperada com tudo no ar e o acervo ainda vazio:

```
  ok    postgres   PostgreSQL 16.14 (Debian 16.14-1.pgdg13+1) on x86_64-pc-linux-gnu
  ok    qdrant     3 coleções
  ok    neo4j      conectado

  acervo: 0 livros · 0 fragmentos
```

Cada linha `ok`/`FORA` reporta a saúde de um banco. A última linha só aparece quando
os três estão `ok`, e cresce conforme livros são ingeridos (ex.: `acervo: 3 livros ·
310 fragmentos`).

## 5. Encontrar livros

```bash
python -m research descobrir "<termo>"
```

Exemplo: `python -m research descobrir "plato"`

```
      id  título                                        autor                        idi   downloads
    1656  Apology                                       Plato                        en       25,641
    1658  Phaedo                                        Plato                        en       22,798
   55201  The Republic of Plato                         Plato                        en       22,538
   ...

 ingerir:  python -m research ingerir 1656 1658 55201 1600 1636
```

`descobrir` consulta o Gutendex em **duas frentes** e funde os resultados por id:
`search` (casa **título** e **autor**) e `topic` (casa **assunto/estante**). Por isso
um termo temático como `"filosofia estoica"` pode trazer livros que não têm essas
palavras no título — eles aparecem só pela busca por assunto. O resultado é ordenado
por `download_count` (popularidade), e a última linha já sugere o comando de ingestão
com os 5 primeiros ids.

Flags: `--idioma <xx>` filtra por idioma (ex. `pt`, `en`); `--limite N` muda quantos
resultados vêm da API (padrão 10); `--ingerir-todos` ingere automaticamente todo
resultado encontrado (combine com `--forcar` se algum tiver cobertura baixa).

## 6. Ingerir

```bash
python -m research ingerir <id> [<id> ...]
```

Exemplo: `python -m research ingerir 1656`

```
=== livro 1656 ===
1/6 obtendo e parseando…
    Apology · cobertura 100.0% · confiança 0.88
2/6 fragmentando…
    34 fragmentos (34 indexáveis)
3/6 gravando texto no Postgres…
4/6 vetorizando e gravando no Qdrant…
  vetores: 32/34
  vetores: 34/34
5/6 gravando grafo estrutural no Neo4j…
6/6 extraindo conhecimento (spaCy+GLiNER+GLiREL, sem LLM)…
    conhecimento (grátis) 1656 · local:gliner_glirel · 34 fragmentos · 34 ok · 0 erro
    concluído: 34 fragmentos · 34 vetores

balanço: 1 ingeridos · 0 falhos
```

As seis etapas:

1. **obtendo e parseando** — baixa o livro do Gutendex/Project Gutenberg e parseia
   com `gutendex_pro` (contrato V5, `divisoes[]` recursivo). Imprime o título, a
   **cobertura de texto** (fração do texto visível que o parser capturou) e a
   confiança do parser.
2. **fragmentando** — agrupa parágrafos em fragmentos (`FRAGMENTO_ALVO`/`_TETO`
   palavras) prontos para indexação.
3. **gravando texto no Postgres** — grava livro, autores, divisões, fragmentos e
   notas nas tabelas relacionais (o texto é a fonte de verdade).
4. **vetorizando e gravando no Qdrant** — codifica cada fragmento **indexável** com
   BGE-M3 (denso + esparso, mesmo forward pass) e grava na coleção `fragmentos`. Na
   primeira execução do processo baixa o modelo (~2,3 GB) — as barras de progresso
   `Fetching … files` e `Inference Embeddings` são esse download + a codificação.
5. **gravando grafo estrutural no Neo4j** — a Camada 1 do grafo: um nó `Livro`, um
   `Divisao` por divisão do contrato V5 e um `Fragmento` por fragmento (todos, não só
   os indexáveis), ligados pela hierarquia e pela ordem de leitura.
6. **extraindo conhecimento** — a Camada 2, e de graça: spaCy divide cada fragmento em
   sentenças, GLiNER acha as entidades e GLiREL as relações entre elas. Cada achado
   vira uma linha na tabela `assercao` e, ao final, `consolidar` transforma essas
   asserções em nós `Entidade` e arestas `MENCIONA`/`RELACIONA`. Nenhum LLM é chamado
   e nada é cobrado. **Requer os modelos do spaCy** (`python -m spacy download
   pt_core_news_sm en_core_web_sm`): se nenhum fragmento passar, a ingestão do livro
   falha com erro em vez de ser marcada como concluída.

**Porta de cobertura de 90%:** se `cobertura_texto < COBERTURA_MINIMA` (padrão 0.90,
configurável em `.env`), a ingestão **para na etapa 1** e nada é gravado —
`CoberturaInsuficiente` é levantada, os 5 primeiros avisos do parser são impressos, e a
mensagem sugere `--forcar` para ingerir mesmo assim (útil para livros cuja estrutura
HTML é difícil, mas cujo texto ainda vale a pena ter no acervo). Vários ids na mesma
chamada são processados um a um; a linha final `balanço: N ingeridos · M falhos` resume
o resultado, e `M > 0` faz o comando sair com código de erro.

## 7. Primeira busca

```bash
python -m search "<pergunta>"
```

Exemplo: `python -m search "what is justice?"`

```
"what is justice?"          8 passagens · 100 candidatos · 10873 ms

┌ 1 ─ score 0.032 ─ densa+esparsa ───────────────────────────
│ Apology › APOLOGY
│ Apology · Plato
│ caminho 3.f18 · voz autor · confiança 0.90
│
│ But, setting aside the question of public opinion, there seems to be
│ something wrong in asking a favour of a judge…
└ https://www.gutenberg.org/ebooks/1656#chap02
```

O cabeçalho (`"<pergunta>" N passagens · M candidatos · T ms`): `N passagens` é
quanto foi de fato mostrado (`--top`, padrão 8); `M candidatos` é quanto as
estratégias de busca recuperaram antes da fusão e do corte; `T ms` é o tempo total da
busca (a maior parte é o carregamento/execução do modelo BGE-M3 em CPU).

Cada bloco `┌ … └` é uma passagem:

- **`┌ N ─ score … ─ estratégias`** — posição no ranking, score final (fusão RRF —
  Reciprocal Rank Fusion — das estratégias que a encontraram) e quais estratégias a
  encontraram: hoje `densa` (vetor semântico), `esparsa` (vetor lexical) e `grafo`
  (entidade da pergunta → fragmentos que a mencionam, via Neo4j).
- **`Obra › Divisão`** — a trilha até o fragmento (título do livro, título da divisão).
- **`Título · Autor(es)`** — bibliografia.
- **`caminho …`** — o endereço `{livro_id}:{caminho}` do fragmento (ex. `3.f18` =
  divisão 3, fragmento 18); `página …` aparece quando o fragmento tem uma marca de
  página impressa (Stephanus/folio); `voz …` é quem "fala" ali (`autor`, `tradutor`,
  `editor`…); `confiança …` é a confiança do parser para essa divisão; `título
  sintético` aparece quando o parser inventou o título da divisão.
- **texto** — o trecho do fragmento, cortado em `--trecho` palavras (padrão 120; `0` =
  fragmento inteiro).
- **`└ URL`** — link direto para o ponto no livro no site do Project Gutenberg.

Flags úteis: `--livro <id>` (repetível), `--autor <nome>` (repetível), `--idioma
<xx>`, `--papel <papel>`, `--voz <voz>` filtram por metadado; `--top N` muda quantas
passagens vêm; `--explicar` mostra o score bruto de cada estratégia por passagem;
`--json` imprime o contrato JSON estável em vez do texto formatado.

## 8. Modo interativo

```bash
python -m search --interativo
```

O modelo BGE-M3 leva **15–25 s para carregar em CPU** (mais o tempo de download na
primeira vez). Numa chamada isolada (`python -m search "<pergunta>"`) esse custo é
pago **a cada execução**. `--interativo` carrega o modelo **uma vez** e depois aceita
perguntas repetidas na mesma sessão:

```
modo interativo — Ctrl+C para sair

pergunta> what is justice?
...
pergunta> the nature of the soul
...
```

Use-o sempre que for fazer mais de uma pergunta seguida.

## 9. Perguntas sem resposta

Quando uma busca não encontra nenhuma passagem, `search` registra a pergunta em
`dados/perguntas_sem_resposta.txt` — **o único arquivo que `search` escreve** (a
camada de busca nunca escreve no acervo em si). Cada pergunta aparece uma única vez
(sem duplicatas), uma por linha. Esse arquivo é o ponto de partida para saber quais
buscas o acervo atual não cobre e o que ingerir a seguir (`python -m research
descobrir "<termo>"`).

## 10. Solução de problemas

**Banco fora do ar** — `python -m infra status` mostra `FORA` em vez de `ok`:

```
  FORA  postgres   connection timeout expired
  FORA  qdrant     [WinError 10061] Nenhuma conexão pôde ser feita porque a máquina de destino as recusou ativamente
  FORA  neo4j      Couldn't connect to localhost:7687 (resolved to ('[::1]:7687', '127.0.0.1:7687')):

  3 serviço(s) fora. rode:  python -m infra start
```

Rode `python -m infra start` (idempotente — seguro rodar mesmo com parte dos serviços
já no ar). Se persistir, confira se o Docker Desktop está rodando e se as portas
5432 (Postgres), 6333 (Qdrant) e 7687 (Neo4j) não estão em uso por outro processo.

**Modelo baixando** — na primeira ingestão ou busca do processo, `research`/`search`
imprimem `carregando BAAI/bge-m3 em cpu…` seguido de barras de progresso
(`Fetching … files`, `Loading weights`, `Inference Embeddings`); isso baixa ~2,3 GB do
Hugging Face Hub e fica cacheado em `dados/modelos/` (`DIRETORIO_MODELOS` no `.env`) —
execuções seguintes não baixam de novo, só carregam do disco (15–25 s em CPU).

**Disco cheio** — os candidatos mais prováveis são o cache do modelo
(`dados/modelos/`, ~2,3 GB) e os volumes Docker dos três bancos (crescem com cada
ingestão). Para liberar espaço sem perder o acervo, remova apenas o cache do modelo
(ele é baixado de novo sob demanda); **não** rode `python -m infra reset` — ele apaga
os três bancos sem volta (pede confirmação explícita `"APAGAR"` justamente por isso).
