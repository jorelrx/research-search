## Começando

Pré-requisitos: Docker Desktop rodando, Python 3.11+.

```bash
pip install -r requirements.txt
pip install -e .                # console scripts `acervo` e `acervo-api`
copy .env.example .env          # Linux/macOS: cp .env.example .env

acervo infra start               # 1. sobe os bancos (Postgres/Qdrant)
acervo-api &                     # 2. sobe a API em 127.0.0.1:8000, sem auth

curl -s "localhost:8000/discover?q=plato"                                                      # 3. procura livros
curl -s -X POST localhost:8000/books/55201/ingest -H 'content-type: application/json' -d '{}'  # 4. ingere (202 + job)
curl -N localhost:8000/jobs/<job_id>/events                                                    # 5. acompanha o job
curl -s "localhost:8000/search?q=what+is+justice%3F&book=55201"                                # 6. pergunta
```

Todos os comandos rodam a partir da raiz do repositório. A CLI (`acervo`) só
cuida do ciclo de vida dos três bancos; tudo que toca o acervo em si é a API.

`GET /books` mostra o estado do acervo por livro:

```bash
curl -s localhost:8000/books
```

```json
{"total":1,"books":[
  {"id":55201,"title":"The Republic of Plato","authors":[],"languages":["en"],
   "subjects":["Justice -- Early works to 1800","..."],"stage":"completed","dense":"ok"}
]}
```

> `authors` vem vazio aqui de propósito: a listagem não paga o custo de
> resolver autor por livro — só `GET /books/{id}` faz isso (ver
> `docs/COMANDOS.md`).

> `dense` amostra pontos do Qdrant e não confia nas contagens: um vetor de
> 1024 zeros mantém o ponto e a contagem, só o score cai — ver
> `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md` e
> `CLAUDE.md` §"Vetor denso zerado".

Detalhes: [docs/COMO_USAR.md](docs/COMO_USAR.md) · [docs/COMANDOS.md](docs/COMANDOS.md)

---

## O que é isto

É o **acervo semântico**: baixa livros de domínio público do Project Gutenberg,
entende a estrutura de cada um (capítulos, poemas, notas de rodapé, tabelas — cada
livro do acervo foi digitado por um voluntário diferente, num HTML diferente),
fragmenta, indexa em dois bancos (texto + vetores) e responde perguntas em
linguagem natural com passagens reais do acervo. Nenhuma LLM no caminho de
leitura (a busca nunca chama modelo), e nada que uma LLM produziu é gravado sem
uma citação literal conferida por código — a anotação (etapa 7 da ingestão e
os jobs `annotate`) é o único lugar onde um modelo escreve. O agente opcional em `tools/agent/` usa um modelo
local via LM Studio.

```
Project Gutenberg (HTML de mil formatos diferentes)
        │  parse (src/domain/parsing + src/infrastructure/parsing)
        ▼
BookStructure — árvore única, mesmo contrato não importa a origem do HTML
        │  fragment (src/application/chunking)
        ▼
Fragment[] ──────┬───────────────┐
                 │               │
             Postgres         Qdrant
          (texto, fonte   (denso+esparso,
           de verdade)      por window)
                 │               │
                 └───────┬───────┘
                         │
    GET /search (RRF sobre as estratégias configuradas)
```

Arquitetura completa (camadas, regra de dependência, glossário): [`CLAUDE.md`](CLAUDE.md).
Design e plano de implementação do refactor para Clean Architecture:
[`docs/superpowers/plans/2026-07-29-clean-architecture.md`](docs/superpowers/plans/2026-07-29-clean-architecture.md).

## Camadas (`src/`)

| Camada | Responsabilidade |
|---|---|
| `domain/` | Contratos (dataclasses), funções puras, portas (`Protocol`). Só stdlib. |
| `application/` | Casos de uso — orquestram `domain` + portas. Nunca importam infraestrutura concreta. |
| `infrastructure/` | Adaptadores concretos: parsing HTML, Postgres/Qdrant, embedding, config. |
| `presentation/` | API HTTP `acervo-api` + CLI `acervo` (`infra` apenas) — `presentation/container.py` é o único composition root. |
| `shared/` | Exceções, tipos, utilitários de texto — importável por todas as camadas. |

`tests/test_dependency_rule.py` garante a regra de dependência (`domain` não importa
nada além de stdlib; `application` importa só `domain`+`shared`) a cada execução.

## Parsing: uma estrutura para todos os livros

O **[Project Gutenberg](https://www.gutenberg.org)** tem mais de 70 mil livros de
domínio público, cada um montado por um voluntário diferente — por baixo, o HTML de
cada livro segue um padrão distinto. `infrastructure/parsing/gutenberg_parser.py`
resolve isso: baixa o livro, entende a bagunça do HTML (capítulos, poemas, notas de
rodapé, tabelas…) e devolve sempre a mesma estrutura — uma árvore `Division`
recursiva, sem perder nada do conteúdo original (verso, tabela, lista, notas,
sidenotes, números de página preservados).

- 🌲 **Uma estrutura para todos** — 5 famílias distintas de HTML observadas → o mesmo contrato de saída.
- 🔍 **Preservação estrutural** — verso, tabela, lista, notas, sidenotes e números de página representados no contrato; a cobertura textual é medida separadamente.
- 📐 **Auto-diagnóstico** — `text_coverage` + trilha de avisos (`diagnostics.warnings`) de toda inferência.
- 🔗 **Notas reinseríveis** — cada nota liga de volta ao ponto exato onde é chamada.
- 🧪 **Regressão por snapshot** — 17 referências históricas, verificadas sem rede (`tools/snapshot.py`).

Rodar o parser isoladamente, sem gravar nada no acervo:

```bash
curl -s "localhost:8000/books/11/parse"              # Alice's Adventures in Wonderland, com árvore
curl -s "localhost:8000/books/55201/parse?tree=false"  # The Republic, só título/estratégia/cobertura
```

Sem um id de Gutendex em mãos? Ache-o primeiro: `curl -s
"localhost:8000/discover?q=dom+casmurro"`.

Anatomia da árvore (`GET /books/55201/parse`, execução real, recortada):

```json
{"book_id": 55201, "title": "The Republic of Plato",
 "strategy": "headings", "confidence": 0.81, "coverage": 0.943,
 "divisions": [
   {"path": "1", "title": "Front matter", "type": "chapter",
    "role": "title_page", "synthetic": true, "confidence": 0.60, "children": []},
   {"path": "2", "title": "PREFACE", "type": "chapter",
    "role": "preface", "synthetic": false, "confidence": 0.90, "children": []},
   {"path": "3", "title": "INTRODUCTION AND ANALYSIS", "type": "chapter",
    "role": "introduction", "synthetic": false, "confidence": 0.90, "children": []},
   {"path": "4", "title": "THE REPUBLIC", "type": "chapter",
    "role": "content", "synthetic": false, "confidence": 0.85, "children": [
      {"path": "4.1", "title": "BOOK I", "type": "book",
       "role": "content", "confidence": 0.80, "word_count": 12372, "children": []},
      {"path": "4.2", "title": "BOOK II", "type": "book",
       "role": "content", "confidence": 0.80, "word_count": 11537, "children": []}
    ]}
 ]}
```

`type` é inferido do rótulo (`BOOK`→`book`) quando confiável; a profundidade da árvore
(`path`, pontilhado por nível) nunca depende disso — vem só da posição real no HTML.
`role` (`content`/`preface`/`introduction`/`title_page`/…) mais a posição decidem o
que é pré-textual, corpo e pós-textual. `confidence` é por nó; `synthetic` marca um
título que o parser inventou (aqui, "Front matter" — não havia título de fato na
fonte).

### Pipeline (resumo — detalhes em `CLAUDE.md`)

1. **Metadados** — `#pg-machine-header` (HTML novo) ou `<pre>` de cabeçalho (legado).
2. **Boilerplate** — remove os seletores do Gutenberg e os marcadores
   `*** START/END OF … PROJECT GUTENBERG ***`.
3. **Índice** — captura o sumário publicado do livro e o remove da árvore.
4. **Cascata de estratégias** — a primeira que funciona vence, e sempre devolve algo:
   `toc` → `headings` → `containers` → `pseudo` → `separators` → `document` (livro
   inteiro = 1 divisão). O índice guia a segmentação só quando os headings são pouco
   confiáveis; quando são coerentes, eles vencem e o índice só confirma títulos.
5. **Normalização** — colapsa a árvore interna em `Division`s com `role`/`type`/
   `origin`/`confidence` por nó.

Toda inferência do parser é registrada em `diagnostics.warnings` — leia-os para
entender por que um livro parseou daquele jeito.

## Testar: harness de snapshot

Não há suíte de testes unitários para o parsing; a rede de segurança é um **harness de
regressão por snapshot**, que roda 100% offline (parseia os HTMLs já em
`.cache_gutendex/`, sem tocar a API):

```bash
python tools/snapshot.py                  # compara os livros do manifesto — sai !=0 se algo mudou
python tools/snapshot.py --update         # (re)grava as baselines após uma mudança intencional
python tools/snapshot.py --ids 11 55201   # só um subconjunto
```

Para a lógica de fragmentação, embeddings, RRF e a regra de dependência das camadas há
suíte normal (`python -m pytest tests/ -v`).

Por padrão, os testes `live` ficam excluídos. `python -m pytest -m live`
seleciona explicitamente os testes com serviços reais e pode gravar nos bancos;
use uma instância de teste. A suíte isolada e os snapshots também rodam no CI.
As dependências ficam em `pyproject.toml`; `requirements.txt` inclui os extras
de teste e do agente, sem repetir a lista.

Ao reingerir, `reingest=true` substitui o texto por uma transação e força nova
vetorização; aceitar cobertura abaixo de 90% exige `allow_low_coverage=true`.
A busca aceita `notes=true` para devolver notas de rodapé citadas no top-3.
Detalhes e limites operacionais: [consolidação de confiabilidade](docs/confiabilidade.md).

## Famílias de HTML cobertas

O corpus em `.cache_gutendex/` cobre as 5 formas distintas de marcação observadas:

| id | Livro | Família |
|----|-------|---------|
| `11` | Alice in Wonderland | 🟢 semântico moderno (`div.chapter` + `p.poem`) |
| `1656` | Apology (Platão) | 🟢 semântico raso (diálogo sem capítulos reais) |
| `2680` | Meditations | 🟢 semântico + notas `div.footnote` |
| `15877` | Thoughts of M. Aurelius | 🟡 legado com âncoras `FNanchor↔Footnote` + TOC em tabela |
| `52190` | Ecce Homo | 🟠 aninhamento profundo `h2`→`h5` |
| `55752` | Dom Casmurro | 🔴 índice invertido (título em `h4`, capítulo em `h5`) |
| `55201` | República (Jowett) | 🔴 aparato crítico (sidenotes, marcadores Stephanus, versalete) |
| `43098` | Selected Works of Voltairine | 🟣 coletânea heterogênea (poesia em `span`) |

Análise detalhada das famílias e do modelo em
[`docs/modelo_estruturado.md`](docs/modelo_estruturado.md).
