# Acervo semântico — design

Data: 2026-07-25
Status: aprovado
Escopo: MVP (sem testes automatizados — fase seguinte)

---

## 1. Objetivo

Transformar livros do Project Gutenberg em uma base de conhecimento consultável, em duas
camadas independentes e com responsabilidades opostas:

- **`research`** — pesquisa livros, extrai texto e estrutura, e **escreve** no acervo.
- **`search`** — **lê** o acervo e devolve as passagens que respondem à pergunta do usuário.

A camada `search` é o cliente; a camada `research` é o fornecedor. **O contrato de dados
é derivado do que `search` precisa**, não do que o parser produz naturalmente.

O parser V5 já existente (`gutendex_pro/`) permanece inalterado e é a fonte da estrutura.

---

## 2. Decisões fundamentais

| # | Decisão | Motivo |
|---|---|---|
| D1 | Fonte única: Gutendex/Project Gutenberg | MVP. `research/fonte.py` isola a fonte para que Standard Ebooks/Wikisource entrem depois sem reescrita. |
| D2 | Embeddings locais com `BAAI/bge-m3` | Multilíngue real (pt/en/la no mesmo espaço), denso **e** esparso no mesmo forward pass, custo zero por consulta, corpus não sai da máquina. |
| D3 | Rerank com `BAAI/bge-reranker-v2-m3` (cross-encoder) | ColBERT do BGE-M3 exigiria ~1,1 MB/fragmento em fp16 (11 GB para 10k fragmentos). O cross-encoder é mais preciso e **não armazena nada**. |
| D4 | Três bancos: PostgreSQL, Qdrant, Neo4j | Cada um serve uma classe de estratégia de busca; não são redundantes. |
| D5 | Fan-out determinístico (sem planejador LLM) | Latência previsível, custo zero antes do resultado, cada etapa inspecionável. Filtros vêm de flags do CLI, não da interpretação da pergunta. |
| D6 | `search` **não usa LLM** | Resposta = passagens recuperadas, agregadas e apresentadas. Alucinação impossível por construção. Geração de resposta é fase 2, consumindo `--json`. |
| D7 | LLM só no enriquecimento; padrão local `qwen/qwen3.5-9b` via LM Studio | Sem saldo em API paga. Provedor escolhido por variável de ambiente; `local` e `openai` compartilham o mesmo cliente e o mesmo caminho de código. |
| D8 | Enriquecimento é **append-only** com nível de confiança por modelo | O enriquecimento é raciocínio acumulado da base, não cache. Nada é sobrescrito nem apagado. |
| D9 | `caminho` é a chave universal | `1497:2.1.p3` identifica a mesma unidade nos três bancos. Sem tabela de-para, sem dessincronização silenciosa. |
| D10 | Sem testes automatizados neste MVP | Decisão explícita do usuário; é a próxima task. O desenho colabora: `fragmentar` é função pura, cada estratégia tem assinatura única. |

**Consequência de D2/D3 sobre o `CLAUDE.md`:** o projeto deixa de ser *dependency-light*.
`torch`, `FlagEmbedding`, `psycopg`, `qdrant-client`, `neo4j` e `openai` entram. O
`CLAUDE.md` deve ser atualizado para registrar a mudança e o motivo.

---

## 3. Arquitetura

### Regra de dependência

```
research/  → ESCREVE no acervo.  Nunca lê para responder.
search/    → LÊ do acervo.       Nunca escreve (exceto perguntas sem resposta).
infra/     → provisiona.         Não conhece regra de negócio.
comum/     → drivers e contratos. Zero regra de negócio.
```

Um `INSERT` em `search/` ou uma montagem de resposta em `research/` significa que o
desenho foi violado. É verificável por leitura.

### Fluxo

```
FASE 1 — INGESTÃO (research, uma vez por livro)

Gutendex ──► parsear_html_v5 ──► LivroV5 ──► fragmentar ──► Fragmento[]
                                                │                │
                        ┌───────────────────────┼────────────────┤
                        ▼                       ▼                ▼
                   PostgreSQL              BGE-M3 → Qdrant    Neo4j
              (verdade canônica)          (denso + esparso)  (estrutural)
                        │
                        └──► enriquecer: LLM → assercao[] → consolidar → Neo4j (conhecimento)

FASE 2 — CONSULTA (search, toda pergunta, sem LLM)

pergunta ─┬─► E1 densa      (Qdrant)   ─┐
          ├─► E2 esparsa    (Qdrant)   ─┤
          ├─► E4 lexical    (Postgres) ─┼─► RRF ─► rerank ─► E7 vizinhança ─► apresentar
          ├─► E5 grafo      (Neo4j)    ─┤
          └─► E6 estrutural (Qdrant)   ─┘
```

---

## 4. Estrutura de arquivos

```
c:\dev\research\
│
├── README.md                        # 4 comandos e pronto
├── docker-compose.yml               # postgres · qdrant · neo4j
├── .env.example
├── requirements.txt
│
├── gutendex_pro/                    # INALTERADO — acha o livro, devolve LivroV5
│
├── comum/                           # não executável
│   ├── config.py                    # .env → endereços, modelo, limites, pesos, níveis
│   ├── modelos.py                   # Fragmento, Filtros, Resultado, Assercao, Passagem
│   ├── postgres.py                  # conexão
│   ├── qdrant.py                    # conexão
│   ├── neo4j.py                     # conexão
│   ├── bge.py                       # BGE-M3 + reranker; carrega uma vez, reaproveita
│   └── llm.py                       # Provedor.estruturar — local (LM Studio) e openai
│
├── infra/                           # python -m infra
│   ├── __main__.py
│   ├── cli.py                       # start | stop | status | reset
│   ├── ciclo.py                     # docker compose + healthcheck + provisionamento
│   ├── esquema.sql                  # DDL do Postgres
│   ├── colecoes.py                  # cria fragmentos / divisoes / entidades no Qdrant
│   └── constraints.cypher           # unicidade e índices do Neo4j
│
├── research/                        # python -m research   (ESCRITA)
│   ├── __main__.py
│   ├── cli.py                       # descobrir|ingerir|enriquecer|consolidar|listar|
│   │                                #   procedencia|lacunas|remover|reindexar
│   ├── fonte.py                     # ponte para gutendex_pro (costura para outras fontes)
│   ├── fragmentar.py                # LivroV5 → Fragmento[]   (função pura, sem I/O)
│   ├── gravar_texto.py              # → Postgres
│   ├── gravar_vetores.py            # → BGE-M3 → Qdrant
│   ├── gravar_grafo.py              # → Neo4j (camada estrutural)
│   ├── enriquecer.py                # janelas → LLM → assercao[]  (append-only)
│   ├── consolidar.py                # assercao[] → grafo consolidado no Neo4j
│   └── ingerir.py                   # orquestra o pipeline completo
│
├── search/                          # python -m search   (LEITURA)
│   ├── __main__.py
│   ├── cli.py                       # flags, modo interativo, impressão
│   ├── preparar.py                  # pergunta → vetores, tsquery, n-gramas
│   ├── estrategias/
│   │   ├── densa.py                 # E1
│   │   ├── esparsa.py               # E2
│   │   ├── lexical.py               # E4
│   │   ├── grafo.py                 # E5
│   │   └── estrutural.py            # E6
│   ├── fusao.py                     # RRF + dedup + colapso por obra
│   ├── rerank.py                    # E3 cross-encoder
│   ├── vizinhanca.py                # E7 expansão de contexto
│   ├── buscar.py                    # fan-out paralelo → Passagem[]
│   ├── apresentar.py                # terminal legível
│   ├── serializar.py                # --json (contrato para API/front-end futuros)
│   └── lacuna.py                    # registra pergunta sem resposta
│
├── docs/
│   ├── COMO_USAR.md                 # do zero à primeira busca, passo a passo
│   ├── ARQUITETURA.md               # mapa vivo do sistema
│   ├── COMANDOS.md                  # referência de cada comando e flag
│   ├── modelo_estruturado_v5.md     # existente
│   └── superpowers/{specs,plans}/
│
└── dados/                           # gitignored
    ├── postgres/ qdrant/ neo4j/     # volumes docker
    ├── modelos/                     # pesos BGE-M3 e reranker
    └── perguntas_sem_resposta.txt
```

Uma responsabilidade por arquivo, nome em português. Nenhuma estratégia conhece as irmãs.

---

## 5. Contratos

### `Fragmento` — o que `research` produz e `search` consome

```python
@dataclass
class Fragmento:
    # identidade
    livro_id: int
    caminho: str              # "2.1.p3" — chave universal nos três bancos
    obra_chave: str           # "a-republica|platao" — colapso entre edições
    ordem_global: int         # 0..N na ordem de leitura do livro inteiro

    # conteúdo
    texto: str                # puro, grafia original — é o que se exibe e se cita
    texto_indexado: str       # trilha + texto — é o que vira vetor
    estrutura: dict           # linhas[]/itens[]/celulas[] conforme o tipo
    marcas: list[dict]        # [{offset_palavra, tipo: nota|pagina|sidenote, valor}]

    # localização
    trilha: str               # "A República › Livro II › Da Justiça"
    caminho_divisao: str
    titulo_divisao: str
    ancora: str               # link de volta ao HTML original

    # filtro e atribuição
    tipo: str                 # paragrafo|verso|citacao|lista|tabela|pre
    papel: str                # conteudo|prefacio|introducao|apendice|notas|glossario|...
    voz: str                  # autor|tradutor|editor|desconhecido
    idioma: str
    config_fts: str           # 'portuguese'|'english'|'simple'
    autores: list[str]        # slugs
    ano: int | None

    # qualidade
    n_palavras: int
    pagina: str | None        # citação canônica (Stephanus, fólio)
    confianca: float
    divisao_sintetica: bool   # título inventado pelo parser — não atribuir ao autor
    indexavel: bool
```

**Justificativa campo a campo (derivada de `search`):**

| Campo | Existe porque |
|---|---|
| `texto_indexado` | E1/E2 precisam de trecho que se explique fora do livro; o vetor recebe a trilha, a citação não. |
| `voz` | Na República do Jowett, Analysis e Introduction são do tradutor. Atribuir a Platão seria erro grave. Filtro (`--voz autor`) e rótulo na apresentação. |
| `obra_chave` | O acervo já tem a República duas vezes. Sem isto a busca devolve a mesma passagem duplicada. |
| `config_fts` | E4 precisa montar a `tsquery` com o **mesmo** dicionário do índice; senão falha em silêncio. |
| `pagina` | Citação acadêmica canônica ("República 331e"). |
| `divisao_sintetica` | Não exibir título inventado pelo parser como se fosse do autor. |
| `indexavel` | Fragmento de 4 palavras polui o topo do ranking. Fica no Postgres para contexto, fora do Qdrant. |
| `ordem_global` | E7 expande vizinhança em O(1), sem `ORDER BY` caro nem ambiguidade. |
| `marcas` | Notas, sidenotes (conteúdo editorial real) e páginas canônicas voltam na apresentação. |

**Regras de fragmentação:**

- Alvo **250–450 palavras**, teto duro **700**, corte sempre em fronteira de parágrafo.
- **Sem sobreposição** — a sobreposição é o E7 em tempo de consulta, que não duplica índice.
- Fragmento **nunca cruza fronteira de divisão**.
- Bloco de verso nunca é partido no meio de estrofe.
- `n_palavras < 25` e `tipo == paragrafo` → funde no fragmento seguinte da mesma divisão;
  se não houver, `indexavel = false`.
- Grafia **não é modernizada** — "elle", "sciencia" preservados (E2 depende disso).
- `ordem_global` percorre pré-textual → corpo → pós-textual, em profundidade.

### Estratégia de busca

Todas as cinco têm a mesma assinatura e nenhuma conhece as irmãs:

```python
def executar(consulta: Consulta, filtros: Filtros, limite: int) -> list[Resultado]: ...
```

Acrescentar uma sexta estratégia = um arquivo novo + uma linha no fan-out.

### Provedor de LLM

```python
class Provedor(Protocol):
    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict: ...
```

Um método só. Não existe `responder` — `search` não usa LLM.

---

## 6. Modelo de dados

### 6.1 PostgreSQL — verdade canônica e busca lexical

```sql
CREATE EXTENSION IF NOT EXISTS unaccent;

CREATE TABLE livro (
  id             INTEGER PRIMARY KEY,          -- id do Project Gutenberg
  obra_chave     TEXT NOT NULL,
  titulo         TEXT NOT NULL,
  subtitulo      TEXT NOT NULL DEFAULT '',
  idiomas        TEXT[] NOT NULL,
  ano_publicacao INTEGER,                      -- frequentemente NULL no Gutenberg
  editora        TEXT,
  assuntos       TEXT[],
  url_gutenberg  TEXT,
  url_html       TEXT,
  estrategia     TEXT,                         -- diagnostico.estrategia
  confianca      REAL,
  cobertura      REAL,                         -- diagnostico.cobertura_texto
  avisos         JSONB,
  ingerido_em    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ON livro (obra_chave);

CREATE TABLE autor (
  slug           TEXT PRIMARY KEY,             -- sem_acento(nome), minúsculo, hifenizado
  nome           TEXT NOT NULL,
  ano_nascimento INTEGER,
  ano_morte      INTEGER
);

CREATE TABLE livro_autor (
  livro_id INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  slug     TEXT    NOT NULL REFERENCES autor(slug),
  papel    TEXT    NOT NULL DEFAULT 'autor',   -- autor | tradutor
  PRIMARY KEY (livro_id, slug, papel)
);

CREATE TABLE divisao (
  livro_id         INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  caminho          TEXT NOT NULL,              -- "2.1"
  caminho_pai      TEXT,                       -- NULL na raiz
  ordem            INTEGER NOT NULL,
  profundidade     INTEGER NOT NULL,
  tipo             TEXT NOT NULL,              -- capitulo|parte|livro|poema|carta|...
  papel            TEXT NOT NULL,
  voz              TEXT NOT NULL,
  titulo           TEXT NOT NULL DEFAULT '',
  rotulo           TEXT NOT NULL DEFAULT '',
  numero_detectado INTEGER,
  ancora           TEXT NOT NULL DEFAULT '',
  origem           TEXT,                       -- heading|indice|container|pseudo|sintetico
  sintetico        BOOLEAN NOT NULL DEFAULT false,
  confianca        REAL,
  resumo           TEXT,                       -- melhor resumo consolidado (alimenta E6)
  resumo_nivel     REAL,                       -- nível do modelo que o gerou
  ordem_global_inicio INTEGER,
  ordem_global_fim    INTEGER,
  n_fragmentos     INTEGER NOT NULL DEFAULT 0,
  n_palavras       INTEGER NOT NULL DEFAULT 0,
  tsv_titulo       TSVECTOR,
  PRIMARY KEY (livro_id, caminho)
);
CREATE INDEX ON divisao USING GIN (tsv_titulo);
CREATE INDEX ON divisao (livro_id, caminho_pai);

CREATE TABLE fragmento (
  livro_id        INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  caminho         TEXT NOT NULL,               -- chave universal
  caminho_divisao TEXT NOT NULL,
  obra_chave      TEXT NOT NULL,
  ordem_global    INTEGER NOT NULL,
  trilha          TEXT NOT NULL,
  titulo_divisao  TEXT NOT NULL DEFAULT '',
  texto           TEXT NOT NULL,
  texto_indexado  TEXT NOT NULL,
  tipo            TEXT NOT NULL,
  papel           TEXT NOT NULL,
  voz             TEXT NOT NULL,
  idioma          TEXT NOT NULL,
  config_fts      TEXT NOT NULL,
  autores         TEXT[] NOT NULL DEFAULT '{}',
  ano             INTEGER,
  n_palavras      INTEGER NOT NULL,
  pagina          TEXT,
  ancora          TEXT NOT NULL DEFAULT '',
  confianca       REAL,
  divisao_sintetica BOOLEAN NOT NULL DEFAULT false,
  indexavel       BOOLEAN NOT NULL DEFAULT true,
  estrutura       JSONB,
  marcas          JSONB,
  tsv             TSVECTOR NOT NULL,
  PRIMARY KEY (livro_id, caminho)
);
CREATE INDEX ON fragmento USING GIN (tsv);
CREATE INDEX ON fragmento (livro_id, ordem_global);
CREATE INDEX ON fragmento (papel);
CREATE INDEX ON fragmento (idioma);
CREATE INDEX ON fragmento (voz);
CREATE INDEX ON fragmento (obra_chave);

CREATE TABLE nota (
  livro_id    INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  id_nota     TEXT NOT NULL,                   -- "Footnote_A_2"
  rotulo      TEXT NOT NULL DEFAULT '',
  texto       TEXT NOT NULL,
  referencias TEXT[] NOT NULL DEFAULT '{}',    -- caminhos dos fragmentos que a citam
  PRIMARY KEY (livro_id, id_nota)
);

CREATE TABLE ingestao (
  livro_id            INTEGER PRIMARY KEY REFERENCES livro(id) ON DELETE CASCADE,
  etapa               TEXT NOT NULL,           -- texto|vetores|grafo|conhecimento|concluido
  estado              TEXT NOT NULL,           -- ok|erro|parcial
  erro                TEXT,
  versao_fragmentador TEXT NOT NULL,
  versao_modelo       TEXT NOT NULL,           -- "BAAI/bge-m3"
  atualizado_em       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- enriquecimento: livro-razão append-only ----------

CREATE TABLE enriquecimento (                  -- um passe = livro × modelo × execução
  id            SERIAL PRIMARY KEY,
  livro_id      INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  provedor      TEXT NOT NULL,                 -- local | openai
  modelo        TEXT NOT NULL,                 -- qwen/qwen3.5-9b
  nivel         REAL NOT NULL,                 -- 0.40
  rotulo_nivel  TEXT NOT NULL,                 -- baixo | medio | alto
  iniciado_em   TIMESTAMPTZ NOT NULL DEFAULT now(),
  concluido_em  TIMESTAMPTZ,
  janelas_ok    INTEGER NOT NULL DEFAULT 0,
  janelas_erro  INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ON enriquecimento (livro_id, modelo);

CREATE TABLE enriquecimento_janela (
  enriquecimento_id INTEGER NOT NULL REFERENCES enriquecimento(id) ON DELETE CASCADE,
  janela            INTEGER NOT NULL,
  caminho_inicio    TEXT NOT NULL,
  caminho_fim       TEXT NOT NULL,
  estado            TEXT NOT NULL DEFAULT 'pendente',   -- pendente|ok|erro
  erro              TEXT,
  atualizado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (enriquecimento_id, janela)
);

CREATE TABLE assercao (                        -- APPEND-ONLY: nunca UPDATE, nunca DELETE
  id                BIGSERIAL PRIMARY KEY,
  enriquecimento_id INTEGER NOT NULL REFERENCES enriquecimento(id) ON DELETE CASCADE,
  livro_id          INTEGER NOT NULL,
  janela            INTEGER NOT NULL,
  tipo              TEXT NOT NULL,             -- entidade|mencao|relacao|resumo
  sujeito           TEXT NOT NULL,             -- chave da entidade, ou caminho da divisão
  verbo             TEXT,                      -- DEFINE|CRITICA|CITA|INFLUENCIA|OPOE|EXEMPLIFICA
  objeto            TEXT,                      -- chave da entidade (só em relacao)
  origem_caminho    TEXT NOT NULL,             -- fragmento que sustenta — obrigatório
  conteudo          JSONB NOT NULL,            -- payload cru do modelo
  confianca         REAL NOT NULL,             -- declarada pelo modelo
  peso              REAL NOT NULL,             -- nivel × confianca
  criado_em         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ON assercao (livro_id, tipo);
CREATE INDEX ON assercao (sujeito, verbo, objeto);
CREATE INDEX ON assercao (enriquecimento_id);
```

**`tsv` não é coluna gerada.** Coluna gerada exige expressão imutável, e escolher o
dicionário por linha não é. `research` calcula no `INSERT`:

```sql
to_tsvector(config_fts::regconfig, unaccent(texto))
```

`search` monta a consulta com o mesmo par (`config_fts` + `unaccent`), senão a busca
lexical retorna zero em silêncio.

### 6.2 Qdrant — três coleções

| Coleção | Ponto | Vetores | Serve |
|---|---|---|---|
| `fragmentos` | fragmento indexável | `denso` (1024, Cosine) + `esparso` (modifier IDF) | E1, E2 |
| `divisoes` | divisão | `denso` de `titulo + resumo` | E6 |
| `entidades` | entidade consolidada | `denso` do `nome_canonico` | E5 (porta de entrada) |

Id do ponto: `uuid5(NAMESPACE_URL, chave)`, onde `chave` é `"{livro_id}:{caminho}"`,
`"{livro_id}:{caminho_divisao}"` ou a chave da entidade. Determinístico — reingerir
sobrescreve, nunca duplica.

Payload de `fragmentos`:

```jsonc
{ "livro_id": 55201, "caminho": "2.1.p3", "obra_chave": "a-republica|platao",
  "trilha": "...", "idioma": "en", "autores": ["platao"], "papel": "conteudo",
  "voz": "autor", "tipo": "paragrafo", "ordem_global": 412,
  "confianca": 0.95, "ano": null }
```

Índices de payload em `livro_id`, `autores`, `idioma`, `papel`, `voz`, `obra_chave` —
é o que faz `--autor platao` filtrar **antes** da busca vetorial, não depois.

`denso` e `esparso` são consultados por duas chamadas separadas (`densa.py`, `esparsa.py`),
não pela fusão nativa do Qdrant: mantém cada estratégia isolada e permite ao `--explicar`
mostrar as duas lado a lado. A fusão nativa fica como otimização futura.

### 6.3 Neo4j

**Camada 1 — estrutural** (determinística, sai do V5, sem LLM):

```cypher
(:Livro     {id, titulo, obra_chave, ano, idiomas})
(:Autor     {slug, nome, ano_nascimento, ano_morte})
(:Assunto   {nome})
(:Divisao   {chave, livro_id, caminho, titulo, tipo, papel, voz, profundidade})
(:Fragmento {chave, livro_id, caminho, ordem_global})     -- ponte para os outros bancos
(:Nota      {chave, rotulo})

(:Autor)-[:ESCREVEU|TRADUZIU]->(:Livro)
(:Livro)-[:TRATA_DE]->(:Assunto)
(:Livro)-[:TEM_DIVISAO]->(:Divisao)
(:Divisao)-[:TEM_FILHA]->(:Divisao)
(:Divisao)-[:CONTEM]->(:Fragmento)
(:Fragmento)-[:PROXIMO]->(:Fragmento)
(:Fragmento)-[:CITA]->(:Nota)
```

**Camada 2 — conhecimento consolidado** (derivada das asserções):

```cypher
(:Entidade {chave, nome_canonico, tipo, aliases, peso, concordancia, nivel_max, modelos})
   -- tipo ∈ pessoa|conceito|lugar|obra|escola

(:Fragmento)-[:MENCIONA  {peso, concordancia, nivel_max, modelos}]->(:Entidade)
(:Entidade)-[:RELACIONA {verbo, peso, concordancia, nivel_max, modelos, origens}]->(:Entidade)
```

Constraints: unicidade em `Livro.id`, `Autor.slug`, `Assunto.nome`, `Divisao.chave`,
`Fragmento.chave`, `Nota.chave`, `Entidade.chave`. Índice em `Entidade.nome_canonico`.

### 6.4 Consistência entre os três bancos

Não há transação distribuída, e fingir que há seria a lacuna. O que existe:

- **Ordem fixa de escrita:** Postgres → Qdrant → Neo4j estrutural → enriquecimento.
  Cada etapa grava seu progresso em `ingestao.etapa`.
- **Postgres é o árbitro.** `infra status` e `research listar` comparam contagens:
  `fragmento` no Postgres × pontos no Qdrant × nós `:Fragmento` no Neo4j.
  Divergência aparece como `parcial`, com o comando exato que corrige.
- **Retomada:** `ingerir` sobre livro `parcial` continua da etapa que faltou.
- **Remoção em ordem inversa** (Neo4j → Qdrant → Postgres), para nunca sobrar órfão.
- **Porta de qualidade:** `cobertura_texto < 0.90` aborta a ingestão com os avisos do
  parser. `--forcar` ignora conscientemente.

---

## 7. Pipeline de ingestão

```
0. verificar     ingestao.etapa → concluído? aborta (--forcar sobrescreve)
1. obter         gutendex_pro → LivroV5              [rede; usa .cache_gutendex]
2. porta         cobertura_texto ≥ 0.90 ?            [< 0.90 aborta e lista avisos]
3. fragmentar    LivroV5 → Fragmento[]               [função pura, sem I/O]
4. texto         → Postgres, uma transação           [etapa='texto']
5. vetores       BGE-M3 em lote → Qdrant             [etapa='vetores']
6. grafo         → Neo4j estrutural + :PROXIMO       [etapa='grafo']
7. enriquecer    LLM → assercao[] → consolidar       [etapa='conhecimento']  padrão ON
8. concluir                                          [etapa='concluido']
```

O passo 3 é função pura `LivroV5 → list[Fragmento]`: sem banco, sem rede. Atribui
`ordem_global`, monta `trilha`, deriva `voz` e `obra_chave`, funde fragmentos curtos,
corta acima de 700 palavras em fronteira de parágrafo, marca `indexavel`.

---

## 8. Enriquecimento — raciocínio acumulado

### Princípio

**Livro-razão, não cache.** Toda afirmação que qualquer modelo já fez fica gravada para
sempre, com a assinatura de quem a fez e o peso que merece. O grafo é uma *consolidação*
do livro-razão, reconstruível a qualquer momento sem chamar modelo nenhum.

Nada é sobrescrito. Nada é apagado. Reprocessar com outro modelo **acrescenta uma camada**.

### Nível de confiança por modelo

Em `comum/config.py`, sobrescrevível por `.env`:

```python
NIVEL_MODELO = {
    "local:qwen/qwen3.5-9b": (0.40, "baixo"),
    "openai:gpt-4o-mini":    (0.60, "medio"),
    "openai:gpt-4o":         (0.85, "alto"),
}
NIVEL_PADRAO = (0.50, "medio")     # modelo não catalogado
```

O **nível** é do modelo; a **confiança** é da afirmação (declarada pelo modelo no schema).

```
peso = nivel_do_modelo × confianca_declarada
```

### Execução

Janelas de fragmentos contíguos são **planejadas e gravadas antes** da primeira chamada,
o que torna "onde parou" uma consulta e não uma adivinhação:

```
JANELA_EXTRACAO  = 3000 tokens de entrada
TOKENS_SAIDA_MAX = 1500
LLM_TIMEOUT      = 120 s
```

Cada janela é uma chamada **isolada, sem histórico acumulado** — não existe processo
grande, existem oitenta processos pequenos independentes. É essa a contenção do gargalo
de tokens do modelo local; é configuração, não mecanismo, e vale igual nos dois provedores.

Saída sempre em `response_format={"type":"json_schema", strict:true}`.

**Erro = pular. Sem retry, sem backoff, sem recarga de modelo.**

```
janela → chamar → validar JSON contra o schema
                    ├─ ok   → grava asserções, estado='ok'
                    └─ erro → estado='erro', guarda o motivo, PRÓXIMA JANELA
```

Se o modelo local degenerar (`//////` infinito), o teto de 1500 tokens corta, o JSON sai
truncado, a validação falha e a janela é pulada. Se travar, o timeout corta. Balanço no fim:

```
enriquecimento 1497 · local:qwen/qwen3.5-9b · 78 janelas · 71 ok · 7 erro
  4 json_invalido · 2 timeout · 1 conexao_recusada
  para tentar de novo:  python -m research enriquecer 1497
```

**A retomada faz o papel do retry, e é manual.** `research enriquecer 1497` reprocessa
tudo que não está `ok` naquele passe. Retry automático e reciclagem do modelo local são
feature posterior, isolada em `comum/llm.py`.

### Travas contra grafo-lixo

1. **Aresta sem `origem_caminho` é descartada.** Se o modelo não aponta o fragmento que
   sustenta a afirmação, a asserção não entra. Mata alucinação por construção.
2. **Saída estruturada obrigatória** — JSON Schema estrito, sem prosa livre.
3. **Resolução de entidade em três passos:** (a) normalização (`sem_acento`, minúsculo,
   remoção de títulos: "o filósofo Sócrates" → `socrates`); (b) similaridade do vetor
   denso do nome > 0,92 **e** mesmo `tipo`; (c) as entidades já canonizadas do livro
   entram no prompt das janelas seguintes, para o modelo reutilizar nomes.

### Consolidação

```
peso_final   = 1 − Π(1 − pesoᵢ)        # noisy-OR: concordância acumula
concordancia = nº de passes distintos que afirmam o mesmo
nivel_max    = maior nível entre eles
modelos[]    = quem afirmou
origens[]    = caminhos dos fragmentos que sustentam
```

| Situação | Peso final |
|---|---|
| só qwen (0,40 × 0,9) | 0,36 |
| só gpt-4o (0,85 × 0,9) | 0,77 |
| qwen **+** gpt-4o concordando | 0,85 |
| qwen afirmando em três livros distintos | 0,74 |

Dois modelos fracos concordando ultrapassam um forte sozinho.

**Discordância não é arbitrada.** Se o qwen diz `CRITICA` e o gpt-4o diz `INFLUENCIA`,
as duas arestas existem, cada uma com seu peso. O sistema expõe as duas com procedência
em vez de escolher uma verdade.

Resumos de divisão seguem a mesma regra: todos ficam guardados; `divisao.resumo` recebe
o de maior nível e a coleção `divisoes` re-embeda quando um resumo melhor chega.

`research consolidar` roda automático ao fim de cada passe e existe como comando separado
porque as regras de peso são código: mudou a fórmula ou o `NIVEL_MODELO`, reconsolida o
acervo inteiro **sem gastar um token**.

---

## 9. Pipeline de busca

```
1. preparar     BGE-M3(pergunta) → denso + esparso        [um forward pass]
                websearch_to_tsquery(config_fts, unaccent(pergunta))
                n-gramas 1–3 sem stopwords → candidatos a entidade

2. fan-out      5 threads, timeout 5 s cada, limite 60 por estratégia
                E1 densa · E2 esparsa · E4 lexical · E5 grafo · E6 estrutural

3. fundir       RRF: score = Σ pesoₑ / (60 + rankₑ)
                dedup por caminho · colapso por obra_chave · corta em 40

4. reranquear   bge-reranker-v2-m3 sobre (pergunta, texto) → top N

5. expandir     E7: vizinhos ±1 por ordem_global, notas citadas, sidenotes,
                título da divisão-pai  (apenas do top-3)

6. apresentar   passagens ordenadas com procedência completa
```

### As sete estratégias

| # | Estratégia | Banco | Resolve |
|---|---|---|---|
| E1 | Densa (BGE-M3 denso) | Qdrant | Paráfrase — "agir sem se abalar" acha "apatheia" |
| E2 | Esparsa (pesos lexicais BGE-M3) | Qdrant | Termo raro, nome próprio, grafia de época |
| E3 | Rerank cross-encoder | local | Precisão fina sobre o top-40 |
| E4 | Lexical FTS | Postgres | Frase exata, citação literal, combinação com metadado |
| E5 | Grafo de entidades | Neo4j | Multi-hop — entidade → relação → fragmentos de origem |
| E6 | Estrutural | Qdrant `divisoes` | Pergunta sobre a estrutura ("o capítulo sobre a caverna") |
| E7 | Vizinhança | Postgres + Neo4j | Contexto ao redor do acerto; notas e sidenotes |

**Entrada determinística no grafo (E5), sem LLM:** n-gramas da pergunta são casados
contra `Entidade.nome_canonico` e `aliases` (exato/normalizado) e, falhando isso, por
similaridade do vetor denso do nome na coleção `entidades` (> 0,92). Daí segue o Cypher:
fragmentos que `MENCIONA` a entidade, mais um salto de `RELACIONA` para as vizinhas.

### Pesos iniciais da fusão

```python
PESOS = {"densa": 1.0, "esparsa": 1.0, "lexical": 0.8, "grafo": 0.7, "estrutural": 0.5}
RRF_K = 60
LIMIAR_RESPOSTA = 0.35
TOP_PADRAO = 8
```

São chute honesto, existem para serem afinados com `--explicar` na mão. Só a fase de
avaliação (junto com os testes) os torna empíricos.

### Degradação graciosa

Estratégia que estoura timeout ou cai (Neo4j fora, grafo nunca enriquecido) devolve lista
vazia e registra aviso. A busca segue com as outras e o resultado sai. Só falha de vez
se as cinco falharem.

### Apresentação

`search` **não usa LLM**. A saída são as passagens recuperadas, agregadas e formatadas:

```
"o que é justiça para Platão?"          8 passagens · 47 candidatos · 312 ms

┌ 1 ─ score 0.87 ─ densa+lexical+grafo ────────────────────────────────
│ A República › Livro I › Da Justiça          Platão (trad. Jowett)
│ caminho 2.1.p14 · página 331e · voz autor · confiança 0.95
│
│ "…então a justiça não é simplesmente dizer a verdade e devolver o que
│  se recebeu? — Não, Sócrates, respondeu ele…"
│
│ nota [A]: Cefalo retira-se do diálogo neste ponto…
└ https://www.gutenberg.org/ebooks/55201#chap01
```

Flags de apresentação: `--top`, `--trecho` (palavras por passagem, 0 = texto inteiro),
`--contexto` (mostra vizinhos), `--destacar`, `--explicar`, `--json`.

`--json` é o contrato pronto para API/front-end e para a geração de resposta por LLM na
fase 2 — que entra como **consumidor externo do JSON**, sem alterar nada em `search`.

### Pergunta sem resposta

Três gatilhos: acervo vazio · zero resultados · melhor score do reranker < `LIMIAR_RESPOSTA`.

Em qualquer um deles `search` grava **apenas a pergunta**, uma por linha, sem duplicatas:

```
dados/perguntas_sem_resposta.txt
```

`search` **jamais** consulta o Gutendex e **jamais** escreve no acervo. Esse arquivo é o
único que ele escreve. O ciclo fecha do outro lado:

```bash
python -m research lacunas               # lista as perguntas sem resposta
python -m research lacunas --descobrir   # consulta o Gutendex com esses termos
```

Como o arquivo guarda **apenas a pergunta**, `lacunas` extrai os termos de busca de forma
determinística e sem LLM: n-gramas de 1–3 palavras, removidas as stopwords do idioma
detectado, ordenados por frequência entre todas as perguntas sem resposta. É a mesma
rotina de `search/preparar.py` usada para entrar no grafo (E5), reaproveitada.

### Carregamento dos modelos

BGE-M3 (~2,3 GB) e o reranker levam 15–25 s para carregar em CPU. Duas formas de uso:

```bash
python -m search "..."          # tiro único: paga o carregamento (para scripts)
python -m search --interativo   # carrega uma vez, aceita perguntas em sequência
```

O modo interativo é o caminho normal. Em GPU, carregamento ~5 s e consulta < 1 s.

---

## 10. Comandos

```bash
# ---------- infraestrutura ----------
python -m infra start          # sobe os 3 bancos, espera healthcheck, provisiona
python -m infra stop           # derruba, preserva dados
python -m infra status         # saúde dos 3 bancos + endpoint do LLM + contagens
python -m infra reset          # APAGA tudo e reprovisiona (confirmação escrita)

# ---------- pesquisa (escrita) ----------
python -m research descobrir "filosofia estoica"
python -m research descobrir "platão" --idioma pt --limite 20
python -m research descobrir "estoicismo" --ingerir-todos --limite 5

python -m research ingerir 1497
python -m research ingerir 2680 15877 10661        # vários ids
python -m research ingerir 1497 --sem-enriquecer    # escape; não é o padrão
python -m research ingerir 1497 --forcar            # ignora a porta de cobertura

python -m research enriquecer 1497                          # continua o passe atual
python -m research enriquecer 1497 --modelo openai:gpt-4o   # NOVA camada
python -m research enriquecer --todos --modelo openai:gpt-4o
python -m research consolidar 1497                          # reconstrói o grafo

python -m research listar
python -m research procedencia "socrates" --relacao CRITICA
python -m research lacunas [--descobrir]
python -m research remover 1497
python -m research reindexar [1497]                # refaz fragmentos e vetores

# ---------- busca (leitura) ----------
python -m search "o que é justiça para Platão?"
python -m search "..." --autor platao --idioma pt --voz autor --top 12
python -m search "..." --nivel-minimo alto
python -m search "..." --trecho 120 --contexto 1 --destacar
python -m search "..." --explicar
python -m search "..." --json
python -m search --interativo
```

`reindexar` parte do **HTML já em cache** (`.cache_gutendex/`), sem rede: reparseia, refaz
fragmentos e vetores, recalcula divisões e grafo estrutural. É o comando para quando a
versão do fragmentador ou o modelo de embedding mudar. Sem argumento, aplica ao acervo inteiro.

**As asserções nunca são apagadas** (o livro-razão é append-only), mas a refragmentação
pode mudar os `caminho`s aos quais elas se ancoram. `consolidar` roda ao final e trata
isso explicitamente: asserção cujo `origem_caminho` não resolve mais é **mantida na
tabela e excluída do grafo consolidado**, contabilizada no relatório como `orfa`. O
comando informa quantas ficaram órfãs e sugere um novo passe de enriquecimento para
recuperá-las. Nada é perdido; o que perde ancoragem apenas deixa de pesar na busca.

`research listar` mostra as camadas de enriquecimento por livro:

```
55201  A República · Platão · 3.142 fragmentos
       enriquecimento: 2 camadas
         #1  local:qwen/qwen3.5-9b   baixo (0.40)   78/78 janelas   1.204 asserções
         #2  openai:gpt-4o           alto  (0.85)   78/78 janelas   1.311 asserções
       grafo consolidado: 412 entidades · 1.877 relações · concordância média 1,6
```

Todos os comandos rodam a partir da raiz do repositório — é o que põe os pacotes no
`sys.path`. O `README.md` abre com isso.

---

## 11. Configuração (`.env`)

```bash
# bancos
POSTGRES_DSN=postgresql://acervo:acervo@localhost:5432/acervo
QDRANT_URL=http://localhost:6333
NEO4J_URI=bolt://localhost:7687
NEO4J_USUARIO=neo4j
NEO4J_SENHA=acervo123

# LLM (só o enriquecimento usa)
LLM_PROVEDOR=local                        # local | openai
LLM_MODELO=qwen/qwen3.5-9b
LLM_BASE_URL=http://localhost:1234/v1     # LM Studio
LLM_API_KEY=lm-studio
LLM_TIMEOUT=120
# OPENAI_API_KEY=...

# embeddings
MODELO_EMBEDDING=BAAI/bge-m3
MODELO_RERANKER=BAAI/bge-reranker-v2-m3
DIRETORIO_MODELOS=./dados/modelos
DISPOSITIVO=auto                          # auto | cpu | cuda

# limites
JANELA_EXTRACAO=3000
TOKENS_SAIDA_MAX=1500
FRAGMENTO_ALVO=350
FRAGMENTO_TETO=700
FRAGMENTO_MINIMO=25
COBERTURA_MINIMA=0.90
LIMIAR_RESPOSTA=0.35
TOP_PADRAO=8
TIMEOUT_ESTRATEGIA=5
```

---

## 12. Docker

`docker-compose.yml` com healthcheck e volume nomeado em `dados/` para cada serviço:

| Serviço | Imagem | Porta | Healthcheck |
|---|---|---|---|
| postgres | `postgres:16` | 5432 | `pg_isready` |
| qdrant | `qdrant/qdrant` | 6333 | `GET /readyz` |
| neo4j | `neo4j:5` | 7687 / 7474 | `cypher-shell "RETURN 1"` |

`python -m infra start` = `docker compose up -d` → aguarda os três healthchecks →
aplica `esquema.sql`, cria as três coleções Qdrant e as constraints do Neo4j.

**Fora do Docker, por decisão:** o CLI Python e o LM Studio rodam no host. LM Studio é
aplicativo de desktop com GUI e não containeriza; o BGE-M3 no host acessa a GPU
diretamente, enquanto dentro de container no Windows cairia para CPU-only e multiplicaria
o tempo de indexação.

---

## 13. Erros e degradação

| Situação | Comportamento |
|---|---|
| Banco fora do ar | Diz qual dos três e instrui `python -m infra start` |
| Modelo de embedding ausente | Baixa na primeira execução com barra de progresso e aviso de 2,3 GB |
| LM Studio inacessível | `enriquecer` para; ingestão de texto/vetores/grafo estrutural continua |
| Livro sem HTML no Gutenberg | Erro do `gutendex_pro` listando as URLs tentadas |
| Cobertura < 0,90 | Recusa a ingestão, lista os avisos do parser, sugere `--forcar` |
| Acervo vazio | `search` avisa, grava a pergunta, sugere `research ingerir` |
| Estratégia de busca falha | Lista vazia + aviso; a busca segue com as demais |
| Contagens divergentes entre bancos | `infra status` mostra a divergência e o comando que corrige |
| Janela de enriquecimento falha | Marca `erro`, segue para a próxima, contabiliza no balanço final |

---

## 14. Documentação a produzir

| Arquivo | Conteúdo |
|---|---|
| `README.md` | Quatro comandos: `infra start`, `research descobrir`, `research ingerir`, `search`. Nada mais na primeira tela. |
| `docs/COMO_USAR.md` | Do repositório limpo à primeira busca: pré-requisitos, Docker, LM Studio, primeiro livro, primeira pergunta. |
| `docs/COMANDOS.md` | Cada comando, cada flag, com exemplo de saída. |
| `docs/ARQUITETURA.md` | Este design, mantido vivo: pacotes, contratos, os três bancos, as sete estratégias. |
| `CLAUDE.md` | Atualizar: fim do *dependency-light*, os dois novos pacotes executáveis, a regra research-escreve / search-lê. |

---

## 15. Fora de escopo (declarado, não esquecido)

- **Testes de qualquer natureza** — próxima task. O desenho colabora: `fragmentar` é
  função pura, cada estratégia tem assinatura única, o harness de snapshot do V5 continua válido.
- **Geração de resposta por LLM em `search`** — fase 2, como consumidor externo de `--json`.
- **Retry automático e reciclagem do modelo local** — sentinela de degeneração no stream,
  `lms unload/load`, escada de recuperação. Feature isolada em `comum/llm.py`.
- **Fontes além do Gutenberg** — a costura existe em `research/fonte.py`, a implementação não.
- **API HTTP, front-end, multiusuário, autenticação.**
- **Planejador LLM, HyDE, decomposição de pergunta, refinamento iterativo** — recusados
  conscientemente ao escolher o fan-out determinístico.
- **ColBERT armazenado** — substituído pelo cross-encoder.
- **Atualização incremental** de livro alterado no Gutenberg — a resposta é reingerir.
- **`spans` inline** (itálico, versalete) — pendência herdada do V5, não bloqueia nada aqui.
- **Avaliação quantitativa de recall/precisão** — anda junto com os testes.
- **Provedor Anthropic** — entra pelo mesmo `Provedor` quando houver saldo.

---

## 16. Riscos assumidos

1. **Anáfora na recuperação.** "Ele recusou" continua difícil de recuperar mesmo com a
   trilha no `texto_indexado`. Mitigado — não resolvido — pelo E7 na apresentação.
2. **Qualidade do grafo depende do modelo local.** As três travas reduzem muito o lixo,
   mas o grafo continua sendo a camada de menor garantia: peso 0,7 na fusão, e o sistema
   funciona inteiro sem ele. O livro-razão com níveis permite melhorar depois sem perder nada.
3. **Pesos de fusão sem base empírica.** Só a fase de avaliação resolve. Até lá,
   `--explicar` é o instrumento.
4. **`ano_publicacao` frequentemente ausente** nos metadados do Gutenberg — filtros
   temporais degradam para "sem filtro" em vez de excluir resultados silenciosamente.
5. **Enriquecimento local é lento.** Livro médio ≈ 80–100 janelas. Em GPU, 10–20 min;
   em CPU, horas. Por isso o estado é por janela e o comando é retomável.

---

## 17. Ordem de implementação sugerida

1. `comum/` (config, modelos, conexões) + `infra/` completo — sem isto nada roda.
2. `research/fragmentar.py` (função pura) + `gravar_texto.py` — Postgres povoado e
   inspecionável por SQL.
3. `comum/bge.py` + `research/gravar_vetores.py` — Qdrant povoado.
4. `search/` E1 + E2 + fusão + apresentação — **primeira busca ponta a ponta.**
5. `research/gravar_grafo.py` (estrutural) + `search/estrategias/grafo.py`.
6. E4 lexical, E6 estrutural, E7 vizinhança, rerank.
7. `comum/llm.py` + `research/enriquecer.py` + `consolidar.py` — a camada de conhecimento.
8. `research descobrir`, `lacunas`, `procedencia`, `listar`, `remover`, `reindexar`.
9. Documentação (`README`, `COMO_USAR`, `COMANDOS`, `ARQUITETURA`, `CLAUDE.md`).

O passo 4 é o marco: a partir dele o sistema é demonstrável e cada etapa seguinte é ganho
incremental sobre algo que já funciona.
