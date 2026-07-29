## Começando (5 comandos)

Pré-requisitos: Docker Desktop rodando, Python 3.11+.

```bash
pip install -r requirements.txt
pip install -e .                                          # console script `acervo`
python -m spacy download pt_core_news_sm en_core_web_sm    # modelos de idioma
copy .env.example .env          # Linux/macOS: cp .env.example .env

acervo infra start                       # 1. sobe os bancos (Postgres/Qdrant/Neo4j)
acervo discover "plato"                  # 2. procura livros
acervo ingest 1497                       # 3. ingere um deles
acervo search "what is justice?"         # 4. pergunta
acervo list                              # 5. confere o estado do acervo
```

Todos os comandos rodam a partir da raiz do repositório.

Os dois modelos do spaCy são **obrigatórios**: a última etapa de `acervo ingest`
extrai entidades e relações (spaCy + GLiNER + GLiREL) para povoar o grafo, e sem eles
essa etapa falha para todos os fragmentos e a ingestão do livro é abortada com erro.

`acervo list` mostra o estado do acervo por livro (`pg`/`idx`/`qd`/`neo`):

```
      id  title                                       cov     pg    idx     qd    neo  stage
    1497  The Republic                             100.0%    503    502   2136    503  completed
```

> A coluna `qd` (pontos no Qdrant) é maior que `idx` (fragmentos indexáveis) por
> construção: o índice guarda um ponto por **window** de ~150 palavras, e um
> fragmento tem vários. Ver
> `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`.

Detalhes: [docs/COMO_USAR.md](docs/COMO_USAR.md) · [docs/COMANDOS.md](docs/COMANDOS.md)

---

## O que é isto

É o **acervo semântico**: baixa livros de domínio público do Project Gutenberg,
entende a estrutura de cada um (capítulos, poemas, notas de rodapé, tabelas — cada
livro do acervo foi digitado por um voluntário diferente, num HTML diferente),
fragmenta, indexa em três bancos (texto + vetores + grafo) e responde perguntas em
linguagem natural com passagens reais do acervo, sem usar LLM na busca.

```
Project Gutenberg (HTML de mil formatos diferentes)
        │  parse (src/domain/parsing + src/infrastructure/parsing)
        ▼
BookStructure — árvore única, mesmo contrato não importa a origem do HTML
        │  fragment (src/application/chunking)
        ▼
Fragment[] ──────┬──────────────┬───────────────┐
                  │              │               │
             Postgres        Qdrant           Neo4j
           (texto, fonte   (denso+esparso,   (grafo estrutural +
            de verdade)     por window)       grafo de conhecimento,
                                               spaCy+GLiNER+GLiREL)
                  │              │               │
                  └──────┬───────┴───────┬───────┘
                         acervo search (RRF sobre as 3 estratégias)
```

Arquitetura completa (camadas, regra de dependência, glossário): [`CLAUDE.md`](CLAUDE.md).
Design e plano de implementação do refactor para Clean Architecture:
[`docs/superpowers/plans/2026-07-29-clean-architecture.md`](docs/superpowers/plans/2026-07-29-clean-architecture.md).

## Camadas (`src/`)

| Camada | Responsabilidade |
|---|---|
| `domain/` | Contratos (dataclasses), funções puras, portas (`Protocol`). Só stdlib. |
| `application/` | Casos de uso — orquestram `domain` + portas. Nunca importam infraestrutura concreta. |
| `infrastructure/` | Adaptadores concretos: parsing HTML, Postgres/Qdrant/Neo4j, embedding, LLM, config. |
| `presentation/` | CLI `acervo` — `presentation/cli/container.py` é o único composition root. |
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
- 🔍 **Zero perda** — verso, tabela, lista, notas, sidenotes e números de página preservados.
- 📐 **Auto-diagnóstico** — `text_coverage` + trilha de avisos (`diagnostics.warnings`) de toda inferência.
- 🔗 **Notas reinseríveis** — cada nota liga de volta ao ponto exato onde é chamada.
- 🧪 **Regressão por snapshot** — rede de segurança 100% offline sobre 8 livros reais (`tools/snapshot.py`).

Rodar o parser isoladamente, sem ingerir no acervo:

```bash
acervo parse 11 --tree                    # Alice's Adventures in Wonderland
acervo parse 55201 --tree --samples 2     # The Republic, 2 parágrafos de amostra por nó
acervo parse "dom casmurro" --language pt --json saida.json
```

Anatomia da árvore impressa (`acervo parse 55201 --tree`):

```text
The Republic of Plato
  [strategy: headings | confidence: 0.81 | coverage: 94%]
  1 • Preamble  (11p)                  [division, title_page, synthetic]     conf=0.60
  2 • PREFACE  (4p)                    [division, preface, ✓toc]             conf=0.90
  3 • INTRODUCTION AND ANALYSIS  (375p) [division, introduction, ✓toc]       conf=0.90
  4 • THE REPUBLIC                      [division]                          conf=0.85
    4.1 • BOOK I  (497p)                [book, ✓toc]                        conf=0.80
    4.2 • BOOK II  (364p)               [book, ✓toc]                        conf=0.80
    ...
```

`type` é inferido do rótulo (`BOOK`→`book`) quando confiável; a profundidade da árvore
nunca depende disso — vem só da posição real no HTML. `role` (`content`/`preface`/
`introduction`/`title_page`/…) mais a posição decidem o que é pré-textual, corpo e
pós-textual. `confidence` é por nó.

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
python tools/snapshot.py                  # compara com tests/snapshots/v5/ — sai !=0 se algo mudou
python tools/snapshot.py --update         # (re)grava as baselines após uma mudança intencional
python tools/snapshot.py --ids 11 55201   # só um subconjunto
```

Para a lógica de fragmentação, embeddings, RRF e a regra de dependência das camadas há
suíte normal (`python -m pytest tests/ -v`).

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
[`docs/modelo_estruturado_v5.md`](docs/modelo_estruturado_v5.md).
