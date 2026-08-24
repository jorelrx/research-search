# Referência de comandos

Uma linha por comando e por flag, do CLI único do acervo semântico. Forma geral:

```
acervo <comando> [args] [flags]
```

Todos os comandos rodam a partir da raiz do repositório (`PYTHONPATH=src`, ou
`pip install -e .` para o console script `acervo`). Para o passo a passo com
explicação de cada saída, veja [`COMO_USAR.md`](COMO_USAR.md).

## `infra` — sobe/derruba/inspeciona os dois bancos

| Comando/flag | O que faz |
|---|---|
| `acervo infra start` | Sobe Postgres/Qdrant (Docker Compose), espera o healthcheck de cada um, aplica o esquema SQL e cria as coleções do Qdrant. Idempotente. |
| `acervo infra stop` | Derruba os containers e a rede Docker. Os dados ficam nos bind mounts em `dados/` — não são apagados. |
| `acervo infra status` | Reporta a saúde dos dois bancos (`ok`/`DOWN`) e, se ambos `ok`, a contagem de livros/fragmentos no acervo e a integridade do índice denso (256 pontos amostrados). Sai com código `1` se algum serviço estiver `DOWN`. |
| `acervo infra reset` | **Apaga todos os dados dos dois bancos, sem volta.** Pede confirmação digitando literalmente `APAGAR`; qualquer outra entrada cancela. Depois de zerar, sobe a infraestrutura de novo (vazia). |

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
creating the Qdrant collections…
  created: fragments, divisions
infrastructure ready.
```

Exemplo de saída — `acervo infra status` (acervo com livros ingeridos):

```
  ok    postgres   PostgreSQL 18.6 (Debian 18.6-1.pgdg13+2) on x86_64-pc-linux-gnu
  ok    qdrant     2 collections

  acervo: 1 books · 503 fragments (502 indexable)
  dense: ok in 256 sampled points
```

Quando a amostra encontra vetor zerado, a linha vira um alarme — a metade semântica
da busca está morta e nenhuma outra contagem enxerga isso:

```
  ! 256 of 256 sampled points carry a dense vector of zero norm - the semantic half of the search is dead
    run:  acervo list   (per book), then  acervo reindex
```

Exemplo de saída — `acervo infra status` com os containers derrubados:

```
  DOWN  postgres   connection timeout expired
  DOWN  qdrant     [WinError 10061] no connection could be made because the target machine actively refused it

  2 service(s) down. run:  acervo infra start
```

## Comandos que escrevem no acervo (`discover`, `ingest`, `remove`)

| Comando | Args | Flags | O que faz |
|---|---|---|---|
| `discover` | `term` (obrigatório) | | Consulta o Gutendex por `term` em duas frentes — busca de título/autor **e** de assunto/estante — e funde os resultados por id, ordenados por popularidade (`download_count`). Imprime uma tabela e sugere o comando de ingestão dos 5 primeiros. |
| | | `--language XX` | Filtra os resultados por código de idioma (ex. `pt`, `en`). |
| | | `--limit N` | Quantos resultados trazer da API (padrão `10`). |
| | | `--ingest-all` | Depois de listar, ingere automaticamente todos os resultados encontrados. |
| | | `--reingest` | Combinado com `--ingest-all`, apaga e reingere cada livro do zero, ignorando a porta de cobertura mínima. |
| `ingest` | `ids` (um ou mais, obrigatório) | | Para cada id, roda os 4 passos: obtém e parseia o livro (contrato V5), fragmenta, grava texto no Postgres e vetoriza+grava no Qdrant. Para na etapa 1 se a cobertura de texto ficar abaixo de `MIN_COVERAGE` (padrão 90%). Imprime `balance: N ingested · M skipped · K failed` ao final; sai com código `1` se `K > 0`. Antes de tudo, lê a tabela `ingestion`: livro `completed` com o mesmo `chunker_version` e o mesmo `embedding_model` é pulado sem tocar na rede (conta como `skipped`, não como `ingested`); versões diferentes disparam reingestão automática. |
| | | `--reingest` | Apaga o livro dos dois bancos e reingere do zero, ignorando a porta de cobertura mínima. Sem ela, um livro já completo é pulado e um livro pela metade retoma de onde parou. |
| `list` | | | Lista os livros já no acervo: id, título, cobertura, contagem de fragmentos nos dois bancos e etapa da ingestão (`completed`, `text`, `vectors` ou `no ingestion`). Mostra `partial` quando as contagens não fecham. |
| `remove` | `ids` (um ou mais, obrigatório) | | Remove um ou mais livros do acervo — Qdrant primeiro, depois Postgres (ordem inversa da escrita, para nunca sobrar órfão). |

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

Exemplo de saída — `acervo ingest 1497` (com a saída redirecionada; num terminal as
mesmas quatro etapas viram um painel ao vivo, com barra de progresso):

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

Quando a cobertura fica abaixo de `MIN_COVERAGE` e `--reingest` não foi passado, a
etapa 1 imprime até 5 avisos do parser e levanta `InsufficientCoverage`; `acervo
ingest` captura isso como qualquer outra falha e imprime `FAILED: coverage NN.N%
below 90%. use --reingest to ignore.` antes do `balance:` final, contando esse id
entre os falhos.

Exemplo de saída — `acervo list` (execução real):

```
      id  title                                       cov     pg    idx     qd   dense  stage
    1497  The Republic                             100.0%    503    502   2136      ok  completed
```

As três contagens são o teste de consistência entre os dois bancos: `pg` é o total de
fragmentos no Postgres, `idx` são só os **indexáveis** e `qd` são os pontos no Qdrant.

> A coluna `qd` (pontos no Qdrant) é maior que `idx` (fragmentos indexáveis) por
> construção: o índice guarda um ponto por **window** de ~150 palavras, e um
> fragmento tem vários. Ver `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`.

O esperado é `qd >= idx` — o Qdrant só recebe fragmentos indexáveis (e vários pontos
por fragmento). Quando a etapa está `completed` mas `qd < idx`, a coluna vira
`partial`; reingerir o livro (`acervo ingest <id> --reingest`) costuma resolver.

A coluna `dense` é a única que enxerga um vetor **zerado**: 64 pontos do livro são
amostrados e lidos de verdade. `ok` é o esperado, `3/64` é corrupção parcial e `DEAD`
é o índice do livro morto — nos dois últimos casos o stage vira `corrupt`. Não é
cosmético: um vetor de 1024 zeros mantém contagem, payload e stage `completed`, e a
busca passa a responder a passagem errada com confiança. Conserto: `acervo reindex
<id>`. Se for a coleção inteira, dropar `fragments`, recriar (`acervo infra start`) e
`acervo reindex` sem argumento.

## `reindex` — reconstrói os vetores a partir do texto no Postgres

| Comando/argumento | Flags | O que faz |
|---|---|---|
| `acervo reindex` | | Reconstrói os vetores de **todos** os livros com `stage = completed`. |
| `acervo reindex <id> [<id> ...]` | | Só os livros pedidos. |

Para quando o Qdrant está errado e o Postgres não: índice corrompido, coleção
recriada do zero, mudança na política de janelas. Não toca na rede, no parser nem no
portão de coverage — o texto já é a fonte da verdade. Cada livro é apagado do Qdrant
e reescrito inteiro; não há retomada parcial, porque um rebuild desconfia exatamente
das janelas que uma retomada reusaria.

Custo: é o mesmo trabalho da etapa 4 de uma ingestão. Cerca de 100 s por 165 pontos
em CPU — o acervo de 20 livros (14853 pontos) leva algumas horas.

```
    1656     165 vectors

 1 book(s) · 165 vectors
```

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
| | *(via `.env`)* `STRATEGIES` | Quais estratégias entram no fan-out, separadas por vírgula. Padrão `dense,lexical`. `sparse` está fora do padrão por medição (ver `docs/busca_semantica.md` §6); use `STRATEGIES=dense,sparse,lexical` num acervo cujos livros compartilhem o idioma das perguntas. |
| | `--rerank` | Reordena os candidatos do topo com o cross-encoder `bge-reranker-v2-m3`, que lê pergunta e passagem juntas. **~3x mais lento** (carrega um segundo modelo). Opcional porque **empata em top-1** — quem lê só o primeiro resultado não ganha nada. Vale quando você lê a lista: sobre o padrão atual melhora top-3 (89%→92%), recall@8 (93%→95%) e MRR, e é a única configuração que alcança perguntas em grafia moderna contra livros de 1899. Ver `docs/medicoes/2026-07-31-ablacao-4-livros.txt`. |
| | `--explain` | Mostra, por passagem, o score bruto de cada estratégia que a encontrou (e o score do rerank, quando `--rerank` rodou). |
| | `--json` | Imprime o resultado no contrato JSON estável em vez do texto formatado (nada em `stdout` além do JSON — seguro para `| python -m json.tool` ou pipes). |

Exemplo de saída — `acervo search "what is justice?"` (acervo com só
*The Republic*):

```
"what is justice?"          8 passages · 178 candidates · 11740 ms

┌ 1 ─ score 0.039 ─ dense+sparse ────────────────────────────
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

## Avaliação da busca

Duas ferramentas, ambas contra o conjunto-ouro de 100 perguntas
(`tests/gold/books/`, um arquivo por livro) e ambas pelo `SearchAcervo` real —
o que medem é o caminho de produção, não uma cópia dele. Nenhuma escreve no
acervo.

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

> **`tools/avaliar_busca.py` está quebrado e superado.** Ele consulta `FROM
> fragmento WHERE indexavel` — o esquema em português de antes do refactor
> Clean Architecture. Não levanta erro: imprime uma tabela de zeros como se
> fosse resultado. Media auto-recuperação densa (uma frase do meio do fragmento
> traz o próprio fragmento), pergunta mais fraca que a do conjunto-ouro. Use as
> duas ferramentas acima.
