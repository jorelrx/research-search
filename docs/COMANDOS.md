# Referência de comandos

Uma linha por comando e por flag, do CLI único do acervo semântico. Forma geral:

```
acervo <comando> [args] [flags]
```

Todos os comandos rodam a partir da raiz do repositório (`PYTHONPATH=src`, ou
`pip install -e .` para o console script `acervo`). Para o passo a passo com
explicação de cada saída, veja [`COMO_USAR.md`](COMO_USAR.md).

## `infra` — sobe/derruba/inspeciona os três bancos

| Comando/flag | O que faz |
|---|---|
| `acervo infra start` | Sobe Postgres/Qdrant/Neo4j (Docker Compose), espera o healthcheck de cada um, aplica o esquema SQL, cria as coleções do Qdrant e as constraints do Neo4j. Idempotente. |
| `acervo infra stop` | Derruba os containers e a rede Docker. Os dados ficam nos bind mounts em `dados/` — não são apagados. |
| `acervo infra status` | Reporta a saúde dos três bancos (`ok`/`DOWN`) e, se todos `ok`, a contagem de livros/fragmentos no acervo. Sai com código `1` se algum serviço estiver `DOWN`. |
| `acervo infra reset` | **Apaga todos os dados dos três bancos, sem volta.** Pede confirmação digitando literalmente `APAGAR`; qualquer outra entrada cancela. Depois de zerar, sobe a infraestrutura de novo (vazia). |

Exemplo de saída — `acervo infra start` (primeira subida):

```
 postgres Pulling / Pulled
 neo4j Pulling / Pulled
 qdrant Pulling / Pulled
 Network research_default  Created
 Container acervo-postgres  Started
 Container acervo-qdrant  Started
 Container acervo-neo4j  Started
starting the containers…
  qdrant: ready
  postgres: ready
  neo4j: ready
applying the Postgres schema…
creating the Qdrant collections…
  created: fragments, divisions, entities
applying the Neo4j constraints…
infrastructure ready.
```

Exemplo de saída — `acervo infra status` (acervo com livros ingeridos):

```
  ok    postgres   PostgreSQL 16.14 (Debian 16.14-1.pgdg13+1) on x86_64-pc-linux-gnu
  ok    qdrant     3 collections
  ok    neo4j      connected

  acervo: 1 books · 503 fragments (502 indexable)
```

Exemplo de saída — `acervo infra status` com os containers derrubados:

```
  DOWN  postgres   connection timeout expired
  DOWN  qdrant     [WinError 10061] no connection could be made because the target machine actively refused it
  DOWN  neo4j      Couldn't connect to localhost:7687 (resolved to ('[::1]:7687', '127.0.0.1:7687')):

  3 service(s) down. run:  acervo infra start
```

## Comandos que escrevem no acervo (`discover`, `ingest`, `enrich`, `consolidate`, `remove`)

| Comando | Args | Flags | O que faz |
|---|---|---|---|
| `discover` | `term` (obrigatório) | | Consulta o Gutendex por `term` em duas frentes — busca de título/autor **e** de assunto/estante — e funde os resultados por id, ordenados por popularidade (`download_count`). Imprime uma tabela e sugere o comando de ingestão dos 5 primeiros. |
| | | `--language XX` | Filtra os resultados por código de idioma (ex. `pt`, `en`). |
| | | `--limit N` | Quantos resultados trazer da API (padrão `10`). |
| | | `--ingest-all` | Depois de listar, ingere automaticamente todos os resultados encontrados. |
| | | `--force` | Combinado com `--ingest-all`, ignora a porta de cobertura mínima em cada ingestão. |
| `ingest` | `ids` (um ou mais, obrigatório) | | Para cada id, roda os 6 passos: obtém e parseia o livro (contrato V5), fragmenta, grava texto no Postgres, vetoriza+grava no Qdrant, grava o grafo estrutural no Neo4j e extrai o grafo de conhecimento (spaCy+GLiNER+GLiREL, sem LLM). Para na etapa 1 se a cobertura de texto ficar abaixo de `MIN_COVERAGE` (padrão 90%). Imprime `balance: N ingested · M failed` ao final; sai com código `1` se `M > 0`. |
| | | `--force` | Ignora a porta de cobertura mínima (ingere mesmo com texto parcialmente perdido pelo parser). |
| `list` | | | Lista os livros já no acervo: id, título, cobertura, contagem de fragmentos nos três bancos e etapa da ingestão (`completed`, `text`, `vectors`, `graph`, `knowledge` ou `no ingestion`). Mostra `partial` quando as contagens não fecham. |
| `enrich` | `ids` (um ou mais, obrigatório) | | **Opcional.** Passe de LLM sobre um livro já ingerido: monta janelas de fragmentos (~`EXTRACTION_BATCH` tokens), pede ao modelo entidades e relações, grava tudo como asserções e consolida no grafo ao final. Custa tokens. Configurado por `LLM_PROVIDER`/`LLM_MODEL` no `.env`. |
| `consolidate` | `ids` (um ou mais, obrigatório) | | Recalcula `Entity`/`MENTIONS`/`RELATES` no Neo4j a partir das asserções já gravadas no Postgres. Não chama LLM e não custa nada — rode depois de mudar `model_tier` ou a fórmula de peso. Já roda sozinho no fim de `ingest` e de `enrich`. |
| `remove` | `ids` (um ou mais, obrigatório) | | Remove um ou mais livros do acervo — Neo4j primeiro, depois Qdrant, depois Postgres (ordem inversa da escrita, para nunca sobrar órfão). |

Exemplo de saída — `acervo discover "plato"`:

```
      id  title                                         author                       lang   downloads
    1656  Apology                                       Plato                        en       25,641
    1658  Phaedo                                        Plato                        en       22,798
   55201  The Republic of Plato                         Plato                        en       22,538
    1600  Symposium                                     Plato                        en       20,996
    1636  Phaedrus                                      Plato                        en       19,348
   ...

 ingest:  acervo ingest 1656 1658 55201 1600 1636
```

Exemplo de saída — `acervo ingest 1497` (execução real):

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

As etapas 5 e 6 povoam o Neo4j: a **5** escreve a Camada 1 (grafo estrutural — nós
`Book`/`Division`/`Fragment` e suas arestas) e a **6** escreve a Camada 2 (grafo de
conhecimento — `Entity`, `MENTIONS`, `RELATES`). As duas são **obrigatórias**: não
há flag para pular. A etapa 6 depende dos modelos de idioma do spaCy
(`python -m spacy download pt_core_news_sm en_core_web_sm`); sem eles ela falha em
todos os fragmentos e a ingestão do livro é abortada com erro.

Quando a cobertura fica abaixo de `MIN_COVERAGE` e `--force` não foi passado, a
etapa 1 imprime até 5 avisos do parser e levanta `InsufficientCoverage`; `acervo
ingest` captura isso como qualquer outra falha e imprime `FAILED: coverage NN.N%
below 90%. use force=True to ignore.` antes do `balance:` final, contando esse id
entre os falhos.

Exemplo de saída — `acervo list` (execução real):

```
      id  title                                       cov     pg    idx     qd    neo  stage
    1497  The Republic                             100.0%    503    502   2136    503  completed
```

As quatro contagens são o teste de consistência entre bancos: `pg` é o total de
fragmentos no Postgres, `idx` são só os **indexáveis**, `qd` são os pontos no Qdrant e
`neo` são os nós `Fragment` no Neo4j.

> A coluna `qd` (pontos no Qdrant) é maior que `idx` (fragmentos indexáveis) por
> construção: o índice guarda um ponto por **window** de ~150 palavras, e um
> fragmento tem vários. Ver `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`.

O esperado é `qd >= idx` e `pg == neo` — o Qdrant só recebe fragmentos indexáveis
(e vários pontos por fragmento), enquanto o Neo4j recebe todos os fragmentos (um nó
cada). Quando a etapa está `completed` mas `qd < idx` ou `pg != neo`, a coluna vira
`partial`; reingerir o livro (`acervo ingest <id>`) costuma resolver.

### Enriquecimento por LLM e consolidação

O grafo de conhecimento (`Entity`, `MENTIONS`, `RELATES`) é povoado de graça na
etapa 6 de `ingest`. `enrich` é um passe **opcional e adicional**, que paga tokens
para um LLM ler o mesmo livro e votar de novo:

```bash
acervo enrich 1656       # passe de LLM (custa tokens)
acervo consolidate 1656  # recalcula os pesos (de graça)
```

Os dois caminhos gravam na mesma tabela `assertion` — nenhum sobrescreve o outro, é
um livro-razão append-only. `consolidate` combina os votos por **noisy-OR**: agrega
primeiro dentro de cada `(provider, model)`, pegando o voto mais forte daquele
modelo, e só então combina modelos **distintos**. Por isso rodar o mesmo modelo
várias vezes não aumenta o peso de nada — só um segundo modelo concordando aumenta.
As propriedades `weight`, `agreement` (quantos modelos distintos) e `models` de cada
nó `Entity` registram esse cálculo.

> `enrich` **não é resumível**: cada chamada abre um passe novo e reprocessa o
> livro inteiro do zero, inclusive as janelas que já tinham dado certo antes. Depois
> de uma falha parcial, rodar de novo custa o livro inteiro em tokens.

## `search` — só lê do acervo, nunca escreve (exceto o registro de lacunas)

| Comando/argumento | Flags | O que faz |
|---|---|---|
| `acervo search "<pergunta>"` | | Roda a busca e imprime as passagens encontradas. Obrigatório, a menos que `--interactive` seja usado. |
| | `--interactive` | Carrega o modelo BGE-M3 uma vez (15–25 s em CPU) e aceita várias perguntas seguidas em loop (`Ctrl+C` para sair). Evita pagar o carregamento a cada pergunta. |
| | `--book N` (repetível) | Filtra por id de livro. |
| | `--author NOME` (repetível) | Filtra por nome de autor. |
| | `--language XX` | Filtra por idioma. |
| | `--role PAPEL` | Filtra pelo `role` semântico da divisão (`content`, `preface`, `introduction`, …). |
| | `--voice VOZ` | Filtra por quem "fala" no fragmento (`author`, `translator`, `editor`…). |
| | `--top N` | Quantas passagens retornar (padrão: `DEFAULT_TOP` do `.env`, `8`). |
| | `--excerpt N` | Palavras exibidas por passagem (padrão `120`; `0` = texto do fragmento inteiro). |
| | `--explain` | Mostra, por passagem, o score bruto de cada estratégia que a encontrou. |
| | `--json` | Imprime o resultado no contrato JSON estável em vez do texto formatado (nada em `stdout` além do JSON — seguro para `| python -m json.tool` ou pipes). |

Exemplo de saída — `acervo search "what is justice?"` (execução real, acervo com só
*The Republic*):

```
"what is justice?"          8 passages · 178 candidates · 11740 ms

┌ 1 ─ score 0.039 ─ dense+graph+sparse ──────────────────────
│ The Republic › INTRODUCTION AND ANALYSIS
│ The Republic · Plato
│ path 2.f15 · voice translator · confidence 1.00
│
│ The description of old age is finished, and Plato, as his manner is,
│ has touched the key-note of the whole work in asking for the
│ definition of justice...
│ 2 neighbouring fragment(s) — see --json
└ https://www.gutenberg.org/ebooks/1497#link2H_INTR
```

Exemplo de saída — `acervo search "what is justice?" --explain --top 3` (trecho de
um bloco):

```
┌ 1 ─ score 0.033 ─ dense+sparse ────────────────────────────
│ Meditations › THE ELEVENTH BOOK
│ Meditations · Marcus Aurelius, Emperor of Rome
│ path 15.f4 · voice author · confidence 0.85
│
│ IX. It is not possible that any nature should be inferior unto art...
│
│   dense       raw score 0.5007
│   sparse      raw score 0.2105
└ https://www.gutenberg.org/ebooks/2680#link2H_4_0370
```

Exemplo de saída — `acervo search "virtue and habit" --json | python -m json.tool`
(início do documento):

```json
{
    "question": "virtue and habit",
    "candidates": 101,
    "milliseconds": 10558,
    "warnings": [],
    "passages": [
        {
            "score": 0.03177805800756621,
            "strategies": ["dense", "sparse"],
            "scores_by_strategy": {"dense": 0.44354984, "sparse": 0.20469588},
            "book_title": "Apology",
            "authors": ["Plato"],
            "url": "https://www.gutenberg.org/ebooks/1656#chap02",
            "fragment": {
                "book_id": 1656,
                "path": "3.f18",
                "work_key": "apology|plato",
                "...": "..."
            }
        }
    ]
}
```

Exemplo de saída — acervo vazio ou sem ingestão concluída:

```
acervo empty — no book ingested.
run:  acervo discover "<term>"
```

## Avaliação da busca (`tools/avaliar_busca.py`)

Mede auto-recuperação densa: uma frase tirada do meio de um fragmento deve
trazer o próprio fragmento. É a régua para saber se uma mudança no índice
melhorou ou piorou o recall.

```bash
python tools/avaliar_busca.py --linha-base       # mede a coleção de produção
python tools/avaliar_busca.py --varrer           # compara recortes candidatos
python tools/avaliar_busca.py --varrer --amostra 0   # varredura no acervo inteiro (lento)
```

Nenhum dos modos escreve no acervo. A varredura usa uma coleção Qdrant
temporária (`avaliacao_temporaria`), apagada ao fim.

Os números da varredura só se comparam entre si — ela indexa uma amostra menor
que o acervo, então não batem com `--linha-base`.
