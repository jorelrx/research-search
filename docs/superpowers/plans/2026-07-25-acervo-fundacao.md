# Acervo Semântico — Plano 1: Fundação

> **Para trabalhadores agênticos:** SUB-SKILL OBRIGATÓRIA: use `superpowers:subagent-driven-development` (recomendado) ou `superpowers:executing-plans` para implementar tarefa a tarefa. Os passos usam checkbox (`- [ ]`) para acompanhamento.

**Objetivo:** Levar o repositório de zero até a **primeira busca semântica ponta a ponta** — infraestrutura em Docker, ingestão de um livro do Gutenberg para Postgres e Qdrant, e consulta por vetor denso e esparso com apresentação no terminal.

**Arquitetura:** Três pacotes executáveis (`infra`, `research`, `search`) sobre um pacote de infraestrutura compartilhada (`comum`), consumindo o parser V5 existente (`gutendex_pro`, inalterado). `research` só escreve; `search` só lê. A chave `{livro_id}:{caminho}` identifica a mesma unidade no Postgres e no Qdrant.

**Tech Stack:** Python 3.11+, PostgreSQL 16, Qdrant, Neo4j 5, Docker Compose, FlagEmbedding (`BAAI/bge-m3`), psycopg 3, qdrant-client, neo4j-driver.

**Spec:** [`docs/superpowers/specs/2026-07-25-acervo-semantico-design.md`](../specs/2026-07-25-acervo-semantico-design.md)

## Restrições globais

- **Sem testes automatizados.** Decisão explícita do usuário (spec §2 D10, §15). Cada tarefa termina com um **comando de verificação real** cuja saída esperada está escrita no passo. Não criar `tests/`, `pytest`, `unittest` nem fixtures.
- **Português em todo identificador, docstring e texto de CLI.** Exceção única e deliberada: os nomes dos pacotes `research`, `search` e `infra`, que são os comandos pedidos pelo usuário. Tudo dentro deles é português.
- **Imports cruzados explícitos por nome.** Nunca `import *`, mesmo para `_privados`.
- **`gutendex_pro/` é imutável neste plano.** Nenhuma tarefa altera arquivo dentro dele.
- **Ordem de dependência acíclica:** `comum` não importa de `infra`, `research` ou `search`. `research` e `search` não importam um do outro.
- **Todos os comandos rodam a partir da raiz do repositório** (`c:\dev\research`).
- **`search` nunca escreve no acervo.** Única escrita permitida: `dados/perguntas_sem_resposta.txt`.
- Versões fixadas: `postgres:16`, `qdrant/qdrant:v1.12.4`, `neo4j:5.26`.
- Modelo de embedding: `BAAI/bge-m3`. Dimensão densa: **1024**. Distância: **Cosine**.
- Commits frequentes, um por tarefa no mínimo, mensagem em português com prefixo convencional (`feat:`, `chore:`, `docs:`).
- **Convenção de `caminho` do fragmento:** `{caminho_da_divisao}.f{n}`, ex. `2.1.f3`. A spec usa `2.1.p3` nos exemplos porque foi escrita antes de a fragmentação agrupar parágrafos; `f` (fragmento) é o correto, já que um fragmento reúne vários parágrafos. A chave universal continua sendo `{livro_id}:{caminho}`.

---

## Estrutura de arquivos deste plano

| Arquivo | Responsabilidade |
|---|---|
| `requirements.txt` | Dependências (modificado) |
| `.env.example` | Contrato de configuração |
| `.gitignore` | Excluir `dados/` (modificado) |
| `docker-compose.yml` | Os três bancos |
| `comum/config.py` | Ler `.env`, expor constantes tipadas |
| `comum/modelos.py` | `Fragmento`, `Filtros`, `Resultado`, `Passagem` |
| `comum/postgres.py` | Conexão Postgres |
| `comum/qdrant.py` | Conexão Qdrant |
| `comum/neo4j.py` | Conexão Neo4j |
| `comum/bge.py` | Carregar BGE-M3 uma vez; codificar documento e pergunta |
| `infra/esquema.sql` | DDL do Postgres |
| `infra/constraints.cypher` | Unicidade e índices do Neo4j |
| `infra/colecoes.py` | Criar as coleções Qdrant |
| `infra/ciclo.py` | `docker compose` + healthcheck + provisionamento |
| `infra/cli.py`, `infra/__main__.py` | `start`, `stop`, `status`, `reset` |
| `research/fonte.py` | Ponte para `gutendex_pro` |
| `research/fragmentar.py` | `LivroV5` → `Fragmento[]` (função pura) |
| `research/gravar_texto.py` | `Fragmento[]` → Postgres |
| `research/gravar_vetores.py` | `Fragmento[]` → BGE-M3 → Qdrant |
| `research/ingerir.py` | Orquestra o pipeline |
| `research/cli.py`, `research/__main__.py` | `descobrir`, `ingerir`, `listar`, `remover` |
| `search/preparar.py` | Pergunta → vetores denso e esparso |
| `search/estrategias/densa.py` | E1 |
| `search/estrategias/esparsa.py` | E2 |
| `search/fusao.py` | RRF + dedup + colapso por obra |
| `search/apresentar.py` | Terminal legível |
| `search/serializar.py` | `--json` |
| `search/lacuna.py` | Registrar pergunta sem resposta |
| `search/buscar.py` | Fan-out |
| `search/cli.py`, `search/__main__.py` | Comando `search` |

---

## Tarefa 1: Base do repositório e configuração

**Arquivos:**
- Modificar: `requirements.txt`
- Modificar: `.gitignore`
- Criar: `.env.example`
- Criar: `docker-compose.yml`
- Criar: `comum/__init__.py`
- Criar: `comum/config.py`

**Interfaces:**
- Consome: nada.
- Produz: `comum.config` com os atributos de módulo `POSTGRES_DSN: str`, `QDRANT_URL: str`, `NEO4J_URI: str`, `NEO4J_USUARIO: str`, `NEO4J_SENHA: str`, `MODELO_EMBEDDING: str`, `MODELO_RERANKER: str`, `DIRETORIO_MODELOS: Path`, `DISPOSITIVO: str`, `FRAGMENTO_ALVO: int`, `FRAGMENTO_TETO: int`, `FRAGMENTO_MINIMO: int`, `COBERTURA_MINIMA: float`, `LIMIAR_RESPOSTA: float`, `TOP_PADRAO: int`, `TIMEOUT_ESTRATEGIA: int`, `PESOS: dict[str, float]`, `RRF_K: int`, `DIMENSAO_DENSA: int`, `VERSAO_FRAGMENTADOR: str`, `ARQUIVO_LACUNAS: Path`; e a função `config_fts_de(idioma: str) -> str`.

- [ ] **Passo 1: Substituir `requirements.txt`**

```
requests
beautifulsoup4
lxml
psycopg[binary]>=3.2
qdrant-client>=1.12
neo4j>=5.26
FlagEmbedding>=1.3
torch>=2.4
openai>=1.50
python-dotenv>=1.0
```

- [ ] **Passo 2: Acrescentar ao `.gitignore`**

```
.cache_gutendex/
__pycache__/
dados/
.env
```

- [ ] **Passo 3: Criar `.env.example`**

```bash
# bancos
POSTGRES_DSN=postgresql://acervo:acervo@localhost:5432/acervo
QDRANT_URL=http://localhost:6333
NEO4J_URI=bolt://localhost:7687
NEO4J_USUARIO=neo4j
NEO4J_SENHA=acervo123

# LLM (só o enriquecimento usa — Plano 3)
LLM_PROVEDOR=local
LLM_MODELO=qwen/qwen3.5-9b
LLM_BASE_URL=http://localhost:1234/v1
LLM_API_KEY=lm-studio
LLM_TIMEOUT=120

# embeddings
MODELO_EMBEDDING=BAAI/bge-m3
MODELO_RERANKER=BAAI/bge-reranker-v2-m3
DIRETORIO_MODELOS=./dados/modelos
DISPOSITIVO=auto

# limites
FRAGMENTO_ALVO=350
FRAGMENTO_TETO=700
FRAGMENTO_MINIMO=25
COBERTURA_MINIMA=0.90
LIMIAR_RESPOSTA=0.35
TOP_PADRAO=8
TIMEOUT_ESTRATEGIA=5
```

- [ ] **Passo 4: Criar `docker-compose.yml`**

```yaml
services:
  postgres:
    image: postgres:16
    container_name: acervo-postgres
    environment:
      POSTGRES_USER: acervo
      POSTGRES_PASSWORD: acervo
      POSTGRES_DB: acervo
    ports: ["5432:5432"]
    volumes: ["./dados/postgres:/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U acervo -d acervo"]
      interval: 5s
      timeout: 5s
      retries: 20

  qdrant:
    image: qdrant/qdrant:v1.12.4
    container_name: acervo-qdrant
    ports: ["6333:6333"]
    volumes: ["./dados/qdrant:/qdrant/storage"]
    healthcheck:
      test: ["CMD-SHELL", "bash -c ':> /dev/tcp/127.0.0.1/6333'"]
      interval: 5s
      timeout: 5s
      retries: 20

  neo4j:
    image: neo4j:5.26
    container_name: acervo-neo4j
    environment:
      NEO4J_AUTH: neo4j/acervo123
      NEO4J_PLUGINS: '["apoc"]'
    ports: ["7474:7474", "7687:7687"]
    volumes: ["./dados/neo4j:/data"]
    healthcheck:
      test: ["CMD-SHELL", "cypher-shell -u neo4j -p acervo123 'RETURN 1' || exit 1"]
      interval: 10s
      timeout: 10s
      retries: 20
```

- [ ] **Passo 5: Criar `comum/__init__.py` vazio e `comum/config.py`**

```python
"""Configuração central: lê o .env e expõe constantes tipadas.

Único módulo autorizado a ler variáveis de ambiente. Todo o resto importa daqui,
para que trocar um valor seja uma alteração num lugar só.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

RAIZ = Path(__file__).resolve().parent.parent


def _texto(chave: str, padrao: str) -> str:
    return os.getenv(chave, padrao)


def _inteiro(chave: str, padrao: int) -> int:
    return int(os.getenv(chave, str(padrao)))


def _real(chave: str, padrao: float) -> float:
    return float(os.getenv(chave, str(padrao)))


# ---- bancos ---------------------------------------------------------------
POSTGRES_DSN = _texto("POSTGRES_DSN", "postgresql://acervo:acervo@localhost:5432/acervo")
QDRANT_URL = _texto("QDRANT_URL", "http://localhost:6333")
NEO4J_URI = _texto("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USUARIO = _texto("NEO4J_USUARIO", "neo4j")
NEO4J_SENHA = _texto("NEO4J_SENHA", "acervo123")

# ---- modelos --------------------------------------------------------------
MODELO_EMBEDDING = _texto("MODELO_EMBEDDING", "BAAI/bge-m3")
MODELO_RERANKER = _texto("MODELO_RERANKER", "BAAI/bge-reranker-v2-m3")
DIRETORIO_MODELOS = Path(_texto("DIRETORIO_MODELOS", "./dados/modelos")).resolve()
DISPOSITIVO = _texto("DISPOSITIVO", "auto")
DIMENSAO_DENSA = 1024

# ---- fragmentação ---------------------------------------------------------
FRAGMENTO_ALVO = _inteiro("FRAGMENTO_ALVO", 350)
FRAGMENTO_TETO = _inteiro("FRAGMENTO_TETO", 700)
FRAGMENTO_MINIMO = _inteiro("FRAGMENTO_MINIMO", 25)
COBERTURA_MINIMA = _real("COBERTURA_MINIMA", 0.90)
VERSAO_FRAGMENTADOR = "1.0"

# ---- busca ----------------------------------------------------------------
LIMIAR_RESPOSTA = _real("LIMIAR_RESPOSTA", 0.35)
TOP_PADRAO = _inteiro("TOP_PADRAO", 8)
TIMEOUT_ESTRATEGIA = _inteiro("TIMEOUT_ESTRATEGIA", 5)
RRF_K = 60
PESOS = {"densa": 1.0, "esparsa": 1.0, "lexical": 0.8, "grafo": 0.7, "estrutural": 0.5}

# ---- caminhos -------------------------------------------------------------
DIRETORIO_DADOS = RAIZ / "dados"
ARQUIVO_LACUNAS = DIRETORIO_DADOS / "perguntas_sem_resposta.txt"

# ---- coleções Qdrant ------------------------------------------------------
COLECAO_FRAGMENTOS = "fragmentos"
COLECAO_DIVISOES = "divisoes"
COLECAO_ENTIDADES = "entidades"

_DICIONARIOS = {
    "pt": "portuguese", "en": "english", "es": "spanish",
    "fr": "french", "de": "german", "it": "italian",
}


def config_fts_de(idioma: str) -> str:
    """Dicionário de full-text search do Postgres para um código de idioma.

    Idioma não mapeado cai em 'simple' — que não faz stemming, mas também não
    erra. Latim e grego caem aqui de propósito.
    """
    return _DICIONARIOS.get((idioma or "").lower()[:2], "simple")
```

- [ ] **Passo 6: Verificar que a configuração carrega**

Rodar: `python -c "from comum import config; print(config.POSTGRES_DSN, config.DIMENSAO_DENSA, config.config_fts_de('pt'), config.config_fts_de('la'))"`
Esperado: `postgresql://acervo:acervo@localhost:5432/acervo 1024 portuguese simple`

- [ ] **Passo 7: Commit**

```bash
git add requirements.txt .gitignore .env.example docker-compose.yml comum/
git commit -m "chore: base do repositorio, docker-compose e configuracao central"
```

---

## Tarefa 2: Conexões com os três bancos

**Arquivos:**
- Criar: `comum/postgres.py`
- Criar: `comum/qdrant.py`
- Criar: `comum/neo4j.py`

**Interfaces:**
- Consome: `comum.config`.
- Produz:
  - `comum.postgres.conectar() -> psycopg.Connection` (context manager, `autocommit=False`)
  - `comum.postgres.disponivel() -> tuple[bool, str]`
  - `comum.qdrant.cliente() -> QdrantClient`
  - `comum.qdrant.disponivel() -> tuple[bool, str]`
  - `comum.neo4j.driver() -> neo4j.Driver`
  - `comum.neo4j.disponivel() -> tuple[bool, str]`

- [ ] **Passo 1: Criar `comum/postgres.py`**

```python
"""Conexão com o PostgreSQL. Só conecta — nenhuma regra de negócio aqui."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg

from . import config


@contextmanager
def conectar() -> Iterator[psycopg.Connection]:
    """Abre uma conexão transacional. Commit no sucesso, rollback no erro."""
    conexao = psycopg.connect(config.POSTGRES_DSN)
    try:
        yield conexao
        conexao.commit()
    except Exception:
        conexao.rollback()
        raise
    finally:
        conexao.close()


def disponivel() -> tuple[bool, str]:
    """(ok, descrição) — usado por `infra status`."""
    try:
        with psycopg.connect(config.POSTGRES_DSN, connect_timeout=3) as conexao:
            versao = conexao.execute("SELECT version()").fetchone()[0]
        return True, versao.split(",")[0]
    except Exception as erro:                                      # noqa: BLE001
        return False, str(erro).strip().splitlines()[0]
```

- [ ] **Passo 2: Criar `comum/qdrant.py`**

```python
"""Conexão com o Qdrant. Só conecta."""
from __future__ import annotations

from qdrant_client import QdrantClient

from . import config

_cliente: QdrantClient | None = None


def cliente() -> QdrantClient:
    """Cliente único por processo — abrir vários custa handshake à toa."""
    global _cliente
    if _cliente is None:
        _cliente = QdrantClient(url=config.QDRANT_URL, timeout=30)
    return _cliente


def disponivel() -> tuple[bool, str]:
    try:
        colecoes = cliente().get_collections().collections
        return True, f"{len(colecoes)} coleções"
    except Exception as erro:                                      # noqa: BLE001
        return False, str(erro).strip().splitlines()[0]
```

- [ ] **Passo 3: Criar `comum/neo4j.py`**

```python
"""Conexão com o Neo4j. Só conecta."""
from __future__ import annotations

from neo4j import Driver, GraphDatabase

from . import config

_driver: Driver | None = None


def driver() -> Driver:
    global _driver
    if _driver is None:
        _driver = GraphDatabase.driver(
            config.NEO4J_URI, auth=(config.NEO4J_USUARIO, config.NEO4J_SENHA)
        )
    return _driver


def disponivel() -> tuple[bool, str]:
    try:
        with driver().session() as sessao:
            sessao.run("RETURN 1").consume()
        return True, "conectado"
    except Exception as erro:                                      # noqa: BLE001
        return False, str(erro).strip().splitlines()[0]
```

- [ ] **Passo 4: Verificar que os módulos importam sem bancos no ar**

Rodar: `python -c "from comum import postgres, qdrant, neo4j; print(postgres.disponivel()[0], qdrant.disponivel()[0], neo4j.disponivel()[0])"`
Esperado: `False False False` (os bancos ainda não subiram — o importante é não estourar exceção)

- [ ] **Passo 5: Commit**

```bash
git add comum/postgres.py comum/qdrant.py comum/neo4j.py
git commit -m "feat: conexoes com postgres, qdrant e neo4j"
```

---

## Tarefa 3: Pacote `infra` — subir e provisionar

**Arquivos:**
- Criar: `infra/__init__.py`, `infra/__main__.py`, `infra/cli.py`, `infra/ciclo.py`, `infra/colecoes.py`
- Criar: `infra/esquema.sql`
- Criar: `infra/constraints.cypher`

**Interfaces:**
- Consome: `comum.config`, `comum.postgres`, `comum.qdrant`, `comum.neo4j`.
- Produz: `infra.ciclo.subir()`, `infra.ciclo.derrubar()`, `infra.ciclo.provisionar()`, `infra.ciclo.situacao() -> list[tuple[str, bool, str]]`, `infra.colecoes.criar_colecoes()`.

- [ ] **Passo 1: Criar `infra/esquema.sql`**

Arquivo inteiro, idempotente (roda quantas vezes quiser). As tabelas de enriquecimento
são criadas agora e só são usadas no Plano 3 — criar depois exigiria migração.

```sql
CREATE EXTENSION IF NOT EXISTS unaccent;

CREATE TABLE IF NOT EXISTS livro (
  id             INTEGER PRIMARY KEY,
  obra_chave     TEXT NOT NULL,
  titulo         TEXT NOT NULL,
  subtitulo      TEXT NOT NULL DEFAULT '',
  idiomas        TEXT[] NOT NULL,
  ano_publicacao INTEGER,
  editora        TEXT,
  assuntos       TEXT[],
  url_gutenberg  TEXT,
  url_html       TEXT,
  estrategia     TEXT,
  confianca      REAL,
  cobertura      REAL,
  avisos         JSONB,
  ingerido_em    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS livro_obra ON livro (obra_chave);

CREATE TABLE IF NOT EXISTS autor (
  slug           TEXT PRIMARY KEY,
  nome           TEXT NOT NULL,
  ano_nascimento INTEGER,
  ano_morte      INTEGER
);

CREATE TABLE IF NOT EXISTS livro_autor (
  livro_id INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  slug     TEXT    NOT NULL REFERENCES autor(slug),
  papel    TEXT    NOT NULL DEFAULT 'autor',
  PRIMARY KEY (livro_id, slug, papel)
);

CREATE TABLE IF NOT EXISTS divisao (
  livro_id            INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  caminho             TEXT NOT NULL,
  caminho_pai         TEXT,
  ordem               INTEGER NOT NULL,
  profundidade        INTEGER NOT NULL,
  tipo                TEXT NOT NULL,
  papel               TEXT NOT NULL,
  voz                 TEXT NOT NULL,
  titulo              TEXT NOT NULL DEFAULT '',
  rotulo              TEXT NOT NULL DEFAULT '',
  numero_detectado    INTEGER,
  ancora              TEXT NOT NULL DEFAULT '',
  origem              TEXT,
  sintetico           BOOLEAN NOT NULL DEFAULT false,
  confianca           REAL,
  resumo              TEXT,
  resumo_nivel        REAL,
  ordem_global_inicio INTEGER,
  ordem_global_fim    INTEGER,
  n_fragmentos        INTEGER NOT NULL DEFAULT 0,
  n_palavras          INTEGER NOT NULL DEFAULT 0,
  tsv_titulo          TSVECTOR,
  PRIMARY KEY (livro_id, caminho)
);
CREATE INDEX IF NOT EXISTS divisao_tsv ON divisao USING GIN (tsv_titulo);
CREATE INDEX IF NOT EXISTS divisao_pai ON divisao (livro_id, caminho_pai);

CREATE TABLE IF NOT EXISTS fragmento (
  livro_id          INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  caminho           TEXT NOT NULL,
  caminho_divisao   TEXT NOT NULL,
  obra_chave        TEXT NOT NULL,
  ordem_global      INTEGER NOT NULL,
  trilha            TEXT NOT NULL,
  titulo_divisao    TEXT NOT NULL DEFAULT '',
  texto             TEXT NOT NULL,
  texto_indexado    TEXT NOT NULL,
  tipo              TEXT NOT NULL,
  papel             TEXT NOT NULL,
  voz               TEXT NOT NULL,
  idioma            TEXT NOT NULL,
  config_fts        TEXT NOT NULL,
  autores           TEXT[] NOT NULL DEFAULT '{}',
  ano               INTEGER,
  n_palavras        INTEGER NOT NULL,
  pagina            TEXT,
  ancora            TEXT NOT NULL DEFAULT '',
  confianca         REAL,
  divisao_sintetica BOOLEAN NOT NULL DEFAULT false,
  indexavel         BOOLEAN NOT NULL DEFAULT true,
  estrutura         JSONB,
  marcas            JSONB,
  tsv               TSVECTOR NOT NULL,
  PRIMARY KEY (livro_id, caminho)
);
CREATE INDEX IF NOT EXISTS fragmento_tsv    ON fragmento USING GIN (tsv);
CREATE INDEX IF NOT EXISTS fragmento_ordem  ON fragmento (livro_id, ordem_global);
CREATE INDEX IF NOT EXISTS fragmento_papel  ON fragmento (papel);
CREATE INDEX IF NOT EXISTS fragmento_idioma ON fragmento (idioma);
CREATE INDEX IF NOT EXISTS fragmento_voz    ON fragmento (voz);
CREATE INDEX IF NOT EXISTS fragmento_obra   ON fragmento (obra_chave);

CREATE TABLE IF NOT EXISTS nota (
  livro_id    INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  id_nota     TEXT NOT NULL,
  rotulo      TEXT NOT NULL DEFAULT '',
  texto       TEXT NOT NULL,
  referencias TEXT[] NOT NULL DEFAULT '{}',
  PRIMARY KEY (livro_id, id_nota)
);

CREATE TABLE IF NOT EXISTS ingestao (
  livro_id            INTEGER PRIMARY KEY REFERENCES livro(id) ON DELETE CASCADE,
  etapa               TEXT NOT NULL,
  estado              TEXT NOT NULL,
  erro                TEXT,
  versao_fragmentador TEXT NOT NULL,
  versao_modelo       TEXT NOT NULL,
  atualizado_em       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- enriquecimento: criado agora, usado no Plano 3 ----------

CREATE TABLE IF NOT EXISTS enriquecimento (
  id           SERIAL PRIMARY KEY,
  livro_id     INTEGER NOT NULL REFERENCES livro(id) ON DELETE CASCADE,
  provedor     TEXT NOT NULL,
  modelo       TEXT NOT NULL,
  nivel        REAL NOT NULL,
  rotulo_nivel TEXT NOT NULL,
  iniciado_em  TIMESTAMPTZ NOT NULL DEFAULT now(),
  concluido_em TIMESTAMPTZ,
  janelas_ok   INTEGER NOT NULL DEFAULT 0,
  janelas_erro INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS enriquecimento_livro ON enriquecimento (livro_id, modelo);

CREATE TABLE IF NOT EXISTS enriquecimento_janela (
  enriquecimento_id INTEGER NOT NULL REFERENCES enriquecimento(id) ON DELETE CASCADE,
  janela            INTEGER NOT NULL,
  caminho_inicio    TEXT NOT NULL,
  caminho_fim       TEXT NOT NULL,
  estado            TEXT NOT NULL DEFAULT 'pendente',
  erro              TEXT,
  atualizado_em     TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (enriquecimento_id, janela)
);

CREATE TABLE IF NOT EXISTS assercao (
  id                BIGSERIAL PRIMARY KEY,
  enriquecimento_id INTEGER NOT NULL REFERENCES enriquecimento(id) ON DELETE CASCADE,
  livro_id          INTEGER NOT NULL,
  janela            INTEGER NOT NULL,
  tipo              TEXT NOT NULL,
  sujeito           TEXT NOT NULL,
  verbo             TEXT,
  objeto            TEXT,
  origem_caminho    TEXT NOT NULL,
  conteudo          JSONB NOT NULL,
  confianca         REAL NOT NULL,
  peso              REAL NOT NULL,
  criado_em         TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS assercao_livro ON assercao (livro_id, tipo);
CREATE INDEX IF NOT EXISTS assercao_tripla ON assercao (sujeito, verbo, objeto);
CREATE INDEX IF NOT EXISTS assercao_passe ON assercao (enriquecimento_id);

CREATE TABLE IF NOT EXISTS versao_esquema (
  versao      TEXT PRIMARY KEY,
  aplicado_em TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO versao_esquema (versao) VALUES ('1.0') ON CONFLICT DO NOTHING;
```

- [ ] **Passo 2: Criar `infra/constraints.cypher`**

```cypher
CREATE CONSTRAINT livro_id IF NOT EXISTS FOR (n:Livro) REQUIRE n.id IS UNIQUE;
CREATE CONSTRAINT autor_slug IF NOT EXISTS FOR (n:Autor) REQUIRE n.slug IS UNIQUE;
CREATE CONSTRAINT assunto_nome IF NOT EXISTS FOR (n:Assunto) REQUIRE n.nome IS UNIQUE;
CREATE CONSTRAINT divisao_chave IF NOT EXISTS FOR (n:Divisao) REQUIRE n.chave IS UNIQUE;
CREATE CONSTRAINT fragmento_chave IF NOT EXISTS FOR (n:Fragmento) REQUIRE n.chave IS UNIQUE;
CREATE CONSTRAINT nota_chave IF NOT EXISTS FOR (n:Nota) REQUIRE n.chave IS UNIQUE;
CREATE CONSTRAINT entidade_chave IF NOT EXISTS FOR (n:Entidade) REQUIRE n.chave IS UNIQUE;
CREATE INDEX entidade_nome IF NOT EXISTS FOR (n:Entidade) ON (n.nome_canonico);
CREATE INDEX fragmento_livro IF NOT EXISTS FOR (n:Fragmento) ON (n.livro_id);
```

- [ ] **Passo 3: Criar `infra/colecoes.py`**

```python
"""Criação idempotente das três coleções do Qdrant."""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.qdrant import cliente

_DENSO = models.VectorParams(size=config.DIMENSAO_DENSA, distance=models.Distance.COSINE)


def criar_colecoes() -> list[str]:
    """Cria o que faltar. Devolve os nomes criados nesta execução."""
    qd = cliente()
    existentes = {c.name for c in qd.get_collections().collections}
    criadas: list[str] = []

    if config.COLECAO_FRAGMENTOS not in existentes:
        qd.create_collection(
            collection_name=config.COLECAO_FRAGMENTOS,
            vectors_config={"denso": _DENSO},
            sparse_vectors_config={
                "esparso": models.SparseVectorParams(
                    modifier=models.Modifier.IDF
                )
            },
        )
        for campo, tipo in [
            ("livro_id", models.PayloadSchemaType.INTEGER),
            ("obra_chave", models.PayloadSchemaType.KEYWORD),
            ("autores", models.PayloadSchemaType.KEYWORD),
            ("idioma", models.PayloadSchemaType.KEYWORD),
            ("papel", models.PayloadSchemaType.KEYWORD),
            ("voz", models.PayloadSchemaType.KEYWORD),
        ]:
            qd.create_payload_index(config.COLECAO_FRAGMENTOS, campo, field_schema=tipo)
        criadas.append(config.COLECAO_FRAGMENTOS)

    for nome in (config.COLECAO_DIVISOES, config.COLECAO_ENTIDADES):
        if nome not in existentes:
            qd.create_collection(collection_name=nome, vectors_config={"denso": _DENSO})
            qd.create_payload_index(
                nome, "livro_id", field_schema=models.PayloadSchemaType.INTEGER
            )
            criadas.append(nome)

    return criadas
```

- [ ] **Passo 4: Criar `infra/ciclo.py`**

```python
"""Ciclo de vida da infraestrutura: docker compose, espera e provisionamento."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from comum import config, neo4j, postgres, qdrant
from .colecoes import criar_colecoes

AQUI = Path(__file__).resolve().parent
ESPERA_MAXIMA = 180


def _compose(*argumentos: str) -> None:
    subprocess.run(
        ["docker", "compose", *argumentos], cwd=config.RAIZ, check=True
    )


def subir() -> None:
    print("subindo os containers…")
    _compose("up", "-d")
    _esperar()
    provisionar()


def derrubar() -> None:
    print("derrubando os containers (dados preservados)…")
    _compose("down")


def zerar() -> None:
    print("APAGANDO containers e volumes…")
    _compose("down", "-v")


def _esperar() -> None:
    """Espera os três responderem, até ESPERA_MAXIMA segundos."""
    limite = time.time() + ESPERA_MAXIMA
    pendentes = {"postgres": postgres, "qdrant": qdrant, "neo4j": neo4j}
    while pendentes and time.time() < limite:
        for nome, modulo in list(pendentes.items()):
            ok, _ = modulo.disponivel()
            if ok:
                print(f"  {nome}: pronto")
                del pendentes[nome]
        if pendentes:
            time.sleep(3)
    if pendentes:
        raise TimeoutError(f"não ficaram prontos em {ESPERA_MAXIMA}s: {', '.join(pendentes)}")


def provisionar() -> None:
    print("aplicando o esquema do Postgres…")
    sql = (AQUI / "esquema.sql").read_text(encoding="utf-8")
    with postgres.conectar() as conexao:
        conexao.execute(sql)

    print("criando as coleções do Qdrant…")
    criadas = criar_colecoes()
    print(f"  criadas: {', '.join(criadas) if criadas else 'nenhuma (já existiam)'}")

    print("aplicando as constraints do Neo4j…")
    cypher = (AQUI / "constraints.cypher").read_text(encoding="utf-8")
    with neo4j.driver().session() as sessao:
        for comando in [c.strip() for c in cypher.split(";") if c.strip()]:
            sessao.run(comando).consume()

    print("infraestrutura pronta.")


def situacao() -> list[tuple[str, bool, str]]:
    return [
        ("postgres", *postgres.disponivel()),
        ("qdrant", *qdrant.disponivel()),
        ("neo4j", *neo4j.disponivel()),
    ]
```

- [ ] **Passo 5: Criar `infra/cli.py` e `infra/__main__.py`**

`infra/cli.py`:

```python
"""Comandos de infraestrutura: python -m infra <comando>"""
from __future__ import annotations

import argparse
import sys

from comum import config, postgres
from . import ciclo


def _status() -> int:
    problemas = 0
    for nome, ok, detalhe in ciclo.situacao():
        marca = "ok  " if ok else "FORA"
        print(f"  {marca}  {nome:9s}  {detalhe}")
        problemas += 0 if ok else 1

    if problemas == 0:
        with postgres.conectar() as conexao:
            livros = conexao.execute("SELECT count(*) FROM livro").fetchone()[0]
            fragmentos = conexao.execute("SELECT count(*) FROM fragmento").fetchone()[0]
        print(f"\n  acervo: {livros} livros · {fragmentos} fragmentos")
    else:
        print(f"\n  {problemas} serviço(s) fora. rode:  python -m infra start")
    return 1 if problemas else 0


def _reset() -> int:
    print("Isto APAGA todos os dados dos três bancos, sem volta.")
    if input('digite "APAGAR" para confirmar: ').strip() != "APAGAR":
        print("cancelado.")
        return 1
    ciclo.zerar()
    ciclo.subir()
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m infra", description="Infraestrutura do acervo semântico."
    )
    analisador.add_argument(
        "comando", choices=["start", "stop", "status", "reset"],
        help="start: sobe e provisiona · stop: derruba · status: saúde · reset: apaga tudo",
    )
    lidos = analisador.parse_args(argumentos)

    if lidos.comando == "start":
        ciclo.subir()
        return 0
    if lidos.comando == "stop":
        ciclo.derrubar()
        return 0
    if lidos.comando == "status":
        return _status()
    return _reset()


if __name__ == "__main__":
    sys.exit(main())
```

`infra/__main__.py`:

```python
import sys

from .cli import main

sys.exit(main())
```

E `infra/__init__.py` vazio.

- [ ] **Passo 6: Verificar que a infraestrutura sobe e provisiona**

Rodar: `pip install -r requirements.txt && python -m infra start`
Esperado: as três linhas `pronto`, depois `criadas: fragmentos, divisoes, entidades` e `infraestrutura pronta.`

Rodar: `python -m infra status`
Esperado: três linhas `ok` e `acervo: 0 livros · 0 fragmentos`

Rodar de novo: `python -m infra start`
Esperado: mesma saída, sem erro (idempotência) e `criadas: nenhuma (já existiam)`

- [ ] **Passo 7: Commit**

```bash
git add infra/
git commit -m "feat: pacote infra com start, stop, status e reset"
```

---

## Tarefa 4: Contratos de dados

**Arquivos:**
- Criar: `comum/modelos.py`

**Interfaces:**
- Consome: nada.
- Produz: `Fragmento`, `Filtros`, `Resultado`, `Passagem` — todos `@dataclass`.

- [ ] **Passo 1: Criar `comum/modelos.py`**

```python
"""Contratos trafegados entre research e search. Sem lógica, só forma."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Fragmento:
    """Unidade de busca. Produzida por research, consumida por search."""
    livro_id: int
    caminho: str                       # "2.1.p3" — chave universal nos bancos
    obra_chave: str                    # "a-republica|platao"
    ordem_global: int

    texto: str                         # puro, grafia original — é o que se cita
    texto_indexado: str                # trilha + texto — é o que vira vetor
    estrutura: dict[str, Any] = field(default_factory=dict)
    marcas: list[dict[str, Any]] = field(default_factory=list)

    trilha: str = ""
    caminho_divisao: str = ""
    titulo_divisao: str = ""
    ancora: str = ""

    tipo: str = "paragrafo"
    papel: str = "conteudo"
    voz: str = "autor"
    idioma: str = "en"
    config_fts: str = "simple"
    autores: list[str] = field(default_factory=list)
    ano: int | None = None

    n_palavras: int = 0
    pagina: str | None = None
    confianca: float = 0.0
    divisao_sintetica: bool = False
    indexavel: bool = True

    @property
    def chave(self) -> str:
        return f"{self.livro_id}:{self.caminho}"


@dataclass
class Filtros:
    """Restrições vindas das flags do CLI. Nenhuma é inferida da pergunta."""
    livros: list[int] = field(default_factory=list)
    autores: list[str] = field(default_factory=list)
    idioma: str | None = None
    papel: str | None = None
    voz: str | None = None

    def vazio(self) -> bool:
        return not (self.livros or self.autores or self.idioma or self.papel or self.voz)


@dataclass
class Resultado:
    """O que uma estratégia devolve. Todas devolvem exatamente isto."""
    livro_id: int
    caminho: str
    score: float
    estrategia: str

    @property
    def chave(self) -> str:
        return f"{self.livro_id}:{self.caminho}"


@dataclass
class Passagem:
    """Resultado já hidratado com o texto e a procedência, pronto para exibir."""
    fragmento: Fragmento
    score: float
    estrategias: list[str] = field(default_factory=list)
    scores_por_estrategia: dict[str, float] = field(default_factory=dict)
    titulo_livro: str = ""
    autores_nomes: list[str] = field(default_factory=list)
    url: str = ""
    notas: list[dict[str, str]] = field(default_factory=list)
    vizinhos: list[Fragmento] = field(default_factory=list)
```

- [ ] **Passo 2: Verificar**

Rodar: `python -c "from comum.modelos import Fragmento; f=Fragmento(1,'2.1.p3','o|a',0,'t','t'); print(f.chave)"`
Esperado: `1:2.1.p3`

- [ ] **Passo 3: Commit**

```bash
git add comum/modelos.py
git commit -m "feat: contratos Fragmento, Filtros, Resultado e Passagem"
```

---

## Tarefa 5: Fragmentação — a função pura

**Arquivos:**
- Criar: `research/__init__.py`, `research/fonte.py`, `research/fragmentar.py`

**Interfaces:**
- Consome: `gutendex_pro.LivroV5`, `gutendex_pro.modelos_v5.Divisao`, `comum.modelos.Fragmento`, `comum.config`.
- Produz:
  - `research.fonte.obter_livro(referencia: int | str, idioma: str | None = None) -> LivroV5`
  - `research.fonte.descobrir(termo: str, idioma: str | None, limite: int) -> list[dict]`
  - `research.fragmentar.fragmentar(livro: LivroV5) -> list[Fragmento]`
  - `research.fragmentar.obra_chave_de(livro: LivroV5) -> str`
  - `research.fragmentar.voz_de(papel: str, tem_tradutor: bool) -> str`

- [ ] **Passo 1: Criar `research/fonte.py`**

```python
"""Ponte para o gutendex_pro. Único ponto que conhece a fonte dos livros.

Trocar/acrescentar fonte (Standard Ebooks, Wikisource) é mexer só aqui.
"""
from __future__ import annotations

from typing import Any

from gutendex_pro import GutendexClient
from gutendex_pro.modelos_v5 import LivroV5

_cliente: GutendexClient | None = None


def cliente() -> GutendexClient:
    global _cliente
    if _cliente is None:
        _cliente = GutendexClient()
    return _cliente


def obter_livro(referencia: int | str, idioma: str | None = None) -> LivroV5:
    """Id numérico ou termo de busca → LivroV5 já parseado."""
    return cliente().obter_v5(referencia, idioma=idioma)


def descobrir(termo: str, idioma: str | None = None, limite: int = 10) -> list[dict[str, Any]]:
    """Consulta o Gutendex em duas frentes (search e topic) e funde por id.

    `search` casa autor e título; `topic` casa assunto e estante. Um termo
    temático como "filosofia estoica" só aparece pela segunda.
    """
    api = cliente()
    encontrados: dict[int, dict[str, Any]] = {}
    for parametro in ("search", "topic"):
        brutos = api._buscar_brutos(                              # noqa: SLF001
            termo if parametro == "search" else "",
            idioma=idioma,
            topico=termo if parametro == "topic" else None,
            limite=limite,
        )
        for bruto in brutos:
            encontrados.setdefault(bruto["id"], bruto)

    ordenados = sorted(
        encontrados.values(), key=lambda d: d.get("download_count", 0), reverse=True
    )
    return ordenados[:limite]
```

- [ ] **Passo 2: Criar `research/fragmentar.py`**

```python
"""LivroV5 → Fragmento[]. Função pura: sem banco, sem rede, sem efeito colateral.

Regras (spec §5):
- alvo 250-450 palavras, teto duro 700, corte em fronteira de parágrafo;
- sem sobreposição — a vizinhança é resolvida na consulta (E7), não no índice;
- fragmento nunca cruza fronteira de divisão;
- bloco de verso nunca é partido;
- < 25 palavras funde no seguinte da mesma divisão; sem seguinte, indexavel=False;
- grafia NÃO é modernizada (a busca esparsa depende de "elle", "sciencia").
"""
from __future__ import annotations

from gutendex_pro.modelos import Paragrafo
from gutendex_pro.modelos_v5 import Divisao, LivroV5
from gutendex_pro.texto import sem_acento

from comum import config
from comum.modelos import Fragmento

# papéis cujo texto é do aparato editorial, não do autor da obra
_PAPEIS_APARATO = {
    "prefacio", "introducao", "analise", "notas", "apendice",
    "glossario", "indice_remissivo", "bibliografia",
}


def slug(texto: str) -> str:
    """'Machado de Assis' → 'machado-de-assis'."""
    limpo = sem_acento(texto or "").lower()
    return "-".join(p for p in "".join(
        c if c.isalnum() else " " for c in limpo
    ).split())


def obra_chave_de(livro: LivroV5) -> str:
    """Identidade da OBRA, não da edição — colapsa duplicatas na busca."""
    autor = slug(livro.autores[0].nome) if livro.autores else "anonimo"
    return f"{slug(livro.titulo)}|{autor}"


def voz_de(papel: str, tem_tradutor: bool) -> str:
    """Quem fala neste trecho.

    Na República do Jowett, Analysis e Introduction são do tradutor — atribuir
    a Platão seria erro grave. Regra determinística por papel.
    """
    if papel == "conteudo":
        return "autor"
    if papel == "rosto":
        return "editor"
    if papel in _PAPEIS_APARATO:
        return "tradutor" if tem_tradutor else "editor"
    return "desconhecido"


def _pagina_de(paragrafos: list[Paragrafo]) -> str | None:
    """Primeira marca de página canônica encontrada (Stephanus, fólio)."""
    for paragrafo in paragrafos:
        for marca in paragrafo.marcas:
            if marca.tipo == "pagina":
                return marca.valor
    return None


def _estrutura_de(paragrafos: list[Paragrafo]) -> dict:
    """Payload estruturado consolidado do grupo (versos, itens, células)."""
    estrutura: dict[str, list] = {}
    for paragrafo in paragrafos:
        if paragrafo.linhas:
            estrutura.setdefault("linhas", []).extend(paragrafo.linhas)
        if paragrafo.itens:
            estrutura.setdefault("itens", []).extend(paragrafo.itens)
        if paragrafo.celulas:
            estrutura.setdefault("celulas", []).extend(paragrafo.celulas)
    return estrutura


def _marcas_de(paragrafos: list[Paragrafo], deslocamento_inicial: int) -> list[dict]:
    """Marcas com offset recalculado para o texto concatenado do fragmento."""
    marcas: list[dict] = []
    deslocamento = deslocamento_inicial
    for paragrafo in paragrafos:
        for marca in paragrafo.marcas:
            marcas.append({
                "offset_palavra": deslocamento + marca.offset_palavra,
                "tipo": marca.tipo,
                "valor": marca.valor,
            })
        deslocamento += paragrafo.n_palavras
    return marcas


def _agrupar(paragrafos: list[Paragrafo]) -> list[list[Paragrafo]]:
    """Agrupa parágrafos em blocos de ~FRAGMENTO_ALVO palavras.

    Verso, pre e tabela nunca são partidos: viram grupo próprio mesmo que
    estourem o teto — a forma visual é o significado.
    """
    grupos: list[list[Paragrafo]] = []
    atual: list[Paragrafo] = []
    palavras = 0

    for paragrafo in paragrafos:
        if paragrafo.tipo in ("verso", "pre", "tabela"):
            if atual:
                grupos.append(atual)
                atual, palavras = [], 0
            grupos.append([paragrafo])
            continue

        if atual and palavras + paragrafo.n_palavras > config.FRAGMENTO_TETO:
            grupos.append(atual)
            atual, palavras = [], 0

        atual.append(paragrafo)
        palavras += paragrafo.n_palavras

        if palavras >= config.FRAGMENTO_ALVO:
            grupos.append(atual)
            atual, palavras = [], 0

    if atual:
        grupos.append(atual)
    return grupos


def _fundir_curtos(grupos: list[list[Paragrafo]]) -> list[list[Paragrafo]]:
    """Grupo com menos de FRAGMENTO_MINIMO palavras funde no seguinte."""
    if len(grupos) < 2:
        return grupos
    fundidos: list[list[Paragrafo]] = []
    pendente: list[Paragrafo] = []
    for grupo in grupos:
        candidato = pendente + grupo
        palavras = sum(p.n_palavras for p in candidato)
        if palavras < config.FRAGMENTO_MINIMO:
            pendente = candidato
            continue
        fundidos.append(candidato)
        pendente = []
    if pendente:
        if fundidos:
            fundidos[-1].extend(pendente)
        else:
            fundidos.append(pendente)
    return fundidos


def fragmentar(livro: LivroV5) -> list[Fragmento]:
    """Percorre a árvore em ordem de leitura e devolve os fragmentos numerados."""
    obra = obra_chave_de(livro)
    tem_tradutor = bool(livro.tradutores)
    autores = [slug(a.nome) for a in livro.autores]
    idioma = (livro.idiomas or ["en"])[0]
    fts = config.config_fts_de(idioma)

    fragmentos: list[Fragmento] = []
    ordem = 0

    def descer(divisao: Divisao, ancestrais: list[str]) -> None:
        nonlocal ordem
        titulo = divisao.titulo or divisao.rotulo or divisao.tipo
        trilha_partes = [livro.titulo, *ancestrais, titulo]
        trilha = " › ".join(p for p in trilha_partes if p)
        voz = voz_de(divisao.papel, tem_tradutor)

        grupos = _fundir_curtos(_agrupar(divisao.paragrafos))
        deslocamento = 0
        for indice, grupo in enumerate(grupos, start=1):
            texto = "\n\n".join(p.texto for p in grupo if p.texto).strip()
            n_palavras = sum(p.n_palavras for p in grupo)
            if not texto:
                deslocamento += n_palavras
                continue
            caminho = f"{divisao.caminho}.f{indice}"
            fragmentos.append(Fragmento(
                livro_id=livro.id,
                caminho=caminho,
                obra_chave=obra,
                ordem_global=ordem,
                texto=texto,
                texto_indexado=f"{trilha}\n\n{texto}",
                estrutura=_estrutura_de(grupo),
                marcas=_marcas_de(grupo, deslocamento),
                trilha=trilha,
                caminho_divisao=divisao.caminho,
                titulo_divisao=titulo,
                ancora=divisao.ancora,
                tipo=grupo[0].tipo,
                papel=divisao.papel,
                voz=voz,
                idioma=idioma,
                config_fts=fts,
                autores=autores,
                ano=livro.ano_publicacao,
                n_palavras=n_palavras,
                pagina=_pagina_de(grupo),
                confianca=divisao.confianca,
                divisao_sintetica=divisao.sintetico,
                indexavel=n_palavras >= config.FRAGMENTO_MINIMO,
            ))
            ordem += 1
            deslocamento += n_palavras

        for filha in divisao.filhos:
            descer(filha, [*ancestrais, titulo])

    for raiz in livro.divisoes:
        descer(raiz, [])
    return fragmentos
```

- [ ] **Passo 2b: Criar `research/__init__.py` vazio**

- [ ] **Passo 3: Verificar a fragmentação nos livros já em cache**

Rodar:

```bash
python -c "
from research.fonte import obter_livro
from research.fragmentar import fragmentar, obra_chave_de
for id_livro in (11, 1656, 55201):
    livro = obter_livro(id_livro)
    frs = fragmentar(livro)
    indexaveis = [f for f in frs if f.indexavel]
    print(f'{id_livro:6d} {obra_chave_de(livro):35s} {len(frs):5d} frag  {len(indexaveis):5d} indexaveis')
    print('       maior:', max(f.n_palavras for f in frs), 'palavras · vozes:', sorted({f.voz for f in frs}))
"
```

Esperado: três linhas sem exceção; contagem de fragmentos > 0 em cada; `maior` nunca muito acima de 700 exceto em blocos de verso; para o 55201 (República do Jowett) o conjunto de vozes deve conter `tradutor`, provando que a atribuição funciona.

- [ ] **Passo 4: Commit**

```bash
git add research/__init__.py research/fonte.py research/fragmentar.py
git commit -m "feat: fonte gutendex e fragmentacao pura de LivroV5"
```

---

## Tarefa 6: Gravar texto no Postgres

**Arquivos:**
- Criar: `research/gravar_texto.py`

**Interfaces:**
- Consome: `comum.postgres.conectar`, `comum.modelos.Fragmento`, `research.fragmentar.slug`, `research.fragmentar.obra_chave_de`, `research.fragmentar.voz_de`.
- Produz:
  - `research.gravar_texto.gravar(livro: LivroV5, fragmentos: list[Fragmento]) -> int` (devolve quantos fragmentos gravou)
  - `research.gravar_texto.remover(livro_id: int) -> None`
  - `research.gravar_texto.marcar_etapa(livro_id: int, etapa: str, estado: str, erro: str | None = None) -> None`

- [ ] **Passo 1: Criar `research/gravar_texto.py`**

```python
"""Fragmento[] + LivroV5 → PostgreSQL. Única porta de escrita do texto."""
from __future__ import annotations

import json

from gutendex_pro.modelos_v5 import Divisao, LivroV5

from comum import config
from comum.modelos import Fragmento
from comum.postgres import conectar
from .fragmentar import obra_chave_de, slug, voz_de


def _gravar_livro(cursor, livro: LivroV5) -> None:
    diagnostico = livro.diagnostico
    cursor.execute(
        """
        INSERT INTO livro (id, obra_chave, titulo, subtitulo, idiomas, ano_publicacao,
                           editora, assuntos, url_gutenberg, url_html, estrategia,
                           confianca, cobertura, avisos)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (id) DO UPDATE SET
            obra_chave=EXCLUDED.obra_chave, titulo=EXCLUDED.titulo,
            subtitulo=EXCLUDED.subtitulo, idiomas=EXCLUDED.idiomas,
            ano_publicacao=EXCLUDED.ano_publicacao, editora=EXCLUDED.editora,
            assuntos=EXCLUDED.assuntos, url_gutenberg=EXCLUDED.url_gutenberg,
            url_html=EXCLUDED.url_html, estrategia=EXCLUDED.estrategia,
            confianca=EXCLUDED.confianca, cobertura=EXCLUDED.cobertura,
            avisos=EXCLUDED.avisos, ingerido_em=now()
        """,
        (livro.id, obra_chave_de(livro), livro.titulo, livro.subtitulo,
         livro.idiomas, livro.ano_publicacao, livro.editora, livro.assuntos,
         livro.url_gutenberg, livro.url_html, diagnostico.estrategia,
         diagnostico.confianca, diagnostico.cobertura_texto,
         json.dumps(diagnostico.avisos, ensure_ascii=False)),
    )


def _gravar_autores(cursor, livro: LivroV5) -> None:
    cursor.execute("DELETE FROM livro_autor WHERE livro_id = %s", (livro.id,))
    for papel, pessoas in (("autor", livro.autores), ("tradutor", livro.tradutores)):
        for pessoa in pessoas:
            chave = slug(pessoa.nome)
            if not chave:
                continue
            cursor.execute(
                """INSERT INTO autor (slug, nome, ano_nascimento, ano_morte)
                   VALUES (%s,%s,%s,%s) ON CONFLICT (slug) DO NOTHING""",
                (chave, pessoa.nome, pessoa.ano_nascimento, pessoa.ano_morte),
            )
            cursor.execute(
                """INSERT INTO livro_autor (livro_id, slug, papel)
                   VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                (livro.id, chave, papel),
            )


def _gravar_divisoes(cursor, livro: LivroV5, fragmentos: list[Fragmento]) -> None:
    cursor.execute("DELETE FROM divisao WHERE livro_id = %s", (livro.id,))
    tem_tradutor = bool(livro.tradutores)
    faixas: dict[str, list[int]] = {}
    contagens: dict[str, list[int]] = {}
    for fragmento in fragmentos:
        faixa = faixas.setdefault(fragmento.caminho_divisao, [fragmento.ordem_global] * 2)
        faixa[0] = min(faixa[0], fragmento.ordem_global)
        faixa[1] = max(faixa[1], fragmento.ordem_global)
        contagem = contagens.setdefault(fragmento.caminho_divisao, [0, 0])
        contagem[0] += 1
        contagem[1] += fragmento.n_palavras

    def descer(divisao: Divisao, pai: str | None, ordem: int) -> None:
        titulo = divisao.titulo or divisao.rotulo or ""
        inicio, fim = faixas.get(divisao.caminho, (None, None))
        n_frag, n_pal = contagens.get(divisao.caminho, (0, 0))
        cursor.execute(
            """
            INSERT INTO divisao (livro_id, caminho, caminho_pai, ordem, profundidade,
                tipo, papel, voz, titulo, rotulo, numero_detectado, ancora, origem,
                sintetico, confianca, ordem_global_inicio, ordem_global_fim,
                n_fragmentos, n_palavras, tsv_titulo)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    to_tsvector(%s::regconfig, unaccent(%s)))
            """,
            (livro.id, divisao.caminho, pai, ordem, divisao.profundidade,
             divisao.tipo, divisao.papel, voz_de(divisao.papel, tem_tradutor),
             titulo, divisao.rotulo, divisao.numero_detectado, divisao.ancora,
             divisao.origem, divisao.sintetico, divisao.confianca,
             inicio, fim, n_frag, n_pal,
             config.config_fts_de((livro.idiomas or ["en"])[0]), titulo),
        )
        for indice, filha in enumerate(divisao.filhos, start=1):
            descer(filha, divisao.caminho, indice)

    for indice, raiz in enumerate(livro.divisoes, start=1):
        descer(raiz, None, indice)


def _gravar_fragmentos(cursor, fragmentos: list[Fragmento]) -> int:
    if not fragmentos:
        return 0
    cursor.execute("DELETE FROM fragmento WHERE livro_id = %s", (fragmentos[0].livro_id,))
    for fragmento in fragmentos:
        cursor.execute(
            """
            INSERT INTO fragmento (livro_id, caminho, caminho_divisao, obra_chave,
                ordem_global, trilha, titulo_divisao, texto, texto_indexado, tipo,
                papel, voz, idioma, config_fts, autores, ano, n_palavras, pagina,
                ancora, confianca, divisao_sintetica, indexavel, estrutura, marcas, tsv)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    %s,%s, to_tsvector(%s::regconfig, unaccent(%s)))
            """,
            (fragmento.livro_id, fragmento.caminho, fragmento.caminho_divisao,
             fragmento.obra_chave, fragmento.ordem_global, fragmento.trilha,
             fragmento.titulo_divisao, fragmento.texto, fragmento.texto_indexado,
             fragmento.tipo, fragmento.papel, fragmento.voz, fragmento.idioma,
             fragmento.config_fts, fragmento.autores, fragmento.ano,
             fragmento.n_palavras, fragmento.pagina, fragmento.ancora,
             fragmento.confianca, fragmento.divisao_sintetica, fragmento.indexavel,
             json.dumps(fragmento.estrutura, ensure_ascii=False),
             json.dumps(fragmento.marcas, ensure_ascii=False),
             fragmento.config_fts, fragmento.texto),
        )
    return len(fragmentos)


def _gravar_notas(cursor, livro: LivroV5) -> None:
    cursor.execute("DELETE FROM nota WHERE livro_id = %s", (livro.id,))
    for nota in livro.notas_rodape:
        cursor.execute(
            """INSERT INTO nota (livro_id, id_nota, rotulo, texto, referencias)
               VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (livro.id, nota.id or nota.ancora or nota.caminho, nota.rotulo,
             nota.texto, nota.referencias),
        )


def gravar(livro: LivroV5, fragmentos: list[Fragmento]) -> int:
    """Grava livro, autores, divisões, fragmentos e notas numa transação só."""
    with conectar() as conexao:
        with conexao.cursor() as cursor:
            _gravar_livro(cursor, livro)
            _gravar_autores(cursor, livro)
            _gravar_divisoes(cursor, livro, fragmentos)
            total = _gravar_fragmentos(cursor, fragmentos)
            _gravar_notas(cursor, livro)
    return total


def remover(livro_id: int) -> None:
    """ON DELETE CASCADE limpa divisão, fragmento, nota, ingestão e enriquecimento."""
    with conectar() as conexao:
        conexao.execute("DELETE FROM livro WHERE id = %s", (livro_id,))


def marcar_etapa(livro_id: int, etapa: str, estado: str, erro: str | None = None) -> None:
    with conectar() as conexao:
        conexao.execute(
            """
            INSERT INTO ingestao (livro_id, etapa, estado, erro,
                                  versao_fragmentador, versao_modelo)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (livro_id) DO UPDATE SET
                etapa=EXCLUDED.etapa, estado=EXCLUDED.estado, erro=EXCLUDED.erro,
                versao_fragmentador=EXCLUDED.versao_fragmentador,
                versao_modelo=EXCLUDED.versao_modelo, atualizado_em=now()
            """,
            (livro_id, etapa, estado, erro,
             config.VERSAO_FRAGMENTADOR, config.MODELO_EMBEDDING),
        )
```

- [ ] **Passo 2: Verificar a gravação com um livro real**

Rodar:

```bash
python -c "
from research.fonte import obter_livro
from research.fragmentar import fragmentar
from research.gravar_texto import gravar, marcar_etapa
livro = obter_livro(1656)
frs = fragmentar(livro)
print('gravados:', gravar(livro, frs))
marcar_etapa(1656, 'texto', 'ok')
"
```

Esperado: `gravados: <N>` com N > 0.

Rodar: `docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT count(*) AS fragmentos, count(DISTINCT caminho_divisao) AS divisoes, count(*) FILTER (WHERE indexavel) AS indexaveis FROM fragmento WHERE livro_id=1656;"`
Esperado: as três contagens > 0.

Rodar: `docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT caminho, voz, n_palavras, left(texto,60) FROM fragmento WHERE livro_id=1656 ORDER BY ordem_global LIMIT 3;"`
Esperado: três linhas com texto legível e `voz` preenchida.

- [ ] **Passo 3: Commit**

```bash
git add research/gravar_texto.py
git commit -m "feat: gravacao de livro, divisoes, fragmentos e notas no postgres"
```

---

## Tarefa 7: Embeddings e gravação no Qdrant

**Arquivos:**
- Criar: `comum/bge.py`
- Criar: `research/gravar_vetores.py`

**Interfaces:**
- Consome: `comum.config`, `comum.qdrant.cliente`, `comum.modelos.Fragmento`.
- Produz:
  - `comum.bge.codificar_documentos(textos: list[str]) -> tuple[list[list[float]], list[dict[int, float]]]`
  - `comum.bge.codificar_pergunta(texto: str) -> tuple[list[float], dict[int, float]]`
  - `comum.bge.ponto_id(chave: str) -> str`
  - `research.gravar_vetores.gravar(fragmentos: list[Fragmento]) -> int`
  - `research.gravar_vetores.remover(livro_id: int) -> None`

- [ ] **Passo 1: Criar `comum/bge.py`**

```python
"""BGE-M3: denso e esparso no mesmo forward pass.

O modelo é carregado uma vez por processo (leva 15-25 s em CPU). Por isso
`search --interativo` existe: paga o carregamento uma vez só.
"""
from __future__ import annotations

import uuid

from . import config

_modelo = None
NAMESPACE = uuid.NAMESPACE_URL


def _dispositivo() -> str:
    if config.DISPOSITIVO != "auto":
        return config.DISPOSITIVO
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:                                              # noqa: BLE001
        return "cpu"


def modelo():
    """Carrega o BGE-M3 sob demanda e reaproveita."""
    global _modelo
    if _modelo is None:
        from FlagEmbedding import BGEM3FlagModel

        config.DIRETORIO_MODELOS.mkdir(parents=True, exist_ok=True)
        print(f"carregando {config.MODELO_EMBEDDING} em {_dispositivo()}…")
        _modelo = BGEM3FlagModel(
            config.MODELO_EMBEDDING,
            use_fp16=_dispositivo() == "cuda",
            cache_dir=str(config.DIRETORIO_MODELOS),
            devices=_dispositivo(),
        )
    return _modelo


def _converter_esparso(pesos: dict) -> dict[int, float]:
    """FlagEmbedding devolve {token_id_str: peso}; o Qdrant quer {int: float}."""
    return {int(token): float(peso) for token, peso in pesos.items() if float(peso) > 0}


def codificar_documentos(textos: list[str]) -> tuple[list[list[float]], list[dict[int, float]]]:
    """Codifica em lote. Devolve (densos, esparsos) na mesma ordem da entrada."""
    if not textos:
        return [], []
    saida = modelo().encode(
        textos, batch_size=8, max_length=1024,
        return_dense=True, return_sparse=True, return_colbert_vecs=False,
    )
    densos = [vetor.tolist() for vetor in saida["dense_vecs"]]
    esparsos = [_converter_esparso(pesos) for pesos in saida["lexical_weights"]]
    return densos, esparsos


def codificar_pergunta(texto: str) -> tuple[list[float], dict[int, float]]:
    densos, esparsos = codificar_documentos([texto])
    return densos[0], esparsos[0]


def ponto_id(chave: str) -> str:
    """'1656:2.1.f3' → UUID determinístico. Reingerir sobrescreve, nunca duplica."""
    return str(uuid.uuid5(NAMESPACE, chave))
```

- [ ] **Passo 2: Criar `research/gravar_vetores.py`**

```python
"""Fragmento[] → BGE-M3 → coleção `fragmentos` do Qdrant."""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.bge import codificar_documentos, ponto_id
from comum.modelos import Fragmento
from comum.qdrant import cliente

LOTE = 32


def _payload(fragmento: Fragmento) -> dict:
    return {
        "livro_id": fragmento.livro_id,
        "caminho": fragmento.caminho,
        "obra_chave": fragmento.obra_chave,
        "trilha": fragmento.trilha,
        "idioma": fragmento.idioma,
        "autores": fragmento.autores,
        "papel": fragmento.papel,
        "voz": fragmento.voz,
        "tipo": fragmento.tipo,
        "ordem_global": fragmento.ordem_global,
        "confianca": fragmento.confianca,
        "ano": fragmento.ano,
    }


def gravar(fragmentos: list[Fragmento]) -> int:
    """Codifica e envia só os indexáveis. Devolve quantos foram enviados."""
    indexaveis = [f for f in fragmentos if f.indexavel]
    if not indexaveis:
        return 0

    qd = cliente()
    enviados = 0
    for inicio in range(0, len(indexaveis), LOTE):
        lote = indexaveis[inicio:inicio + LOTE]
        densos, esparsos = codificar_documentos([f.texto_indexado for f in lote])
        pontos = [
            models.PointStruct(
                id=ponto_id(fragmento.chave),
                vector={
                    "denso": denso,
                    "esparso": models.SparseVector(
                        indices=list(esparso.keys()), values=list(esparso.values())
                    ),
                },
                payload=_payload(fragmento),
            )
            for fragmento, denso, esparso in zip(lote, densos, esparsos)
        ]
        qd.upsert(collection_name=config.COLECAO_FRAGMENTOS, points=pontos, wait=True)
        enviados += len(pontos)
        print(f"  vetores: {enviados}/{len(indexaveis)}")
    return enviados


def remover(livro_id: int) -> None:
    cliente().delete(
        collection_name=config.COLECAO_FRAGMENTOS,
        points_selector=models.FilterSelector(
            filter=models.Filter(must=[
                models.FieldCondition(key="livro_id", match=models.MatchValue(value=livro_id))
            ])
        ),
        wait=True,
    )
```

- [ ] **Passo 3: Verificar a vetorização**

Rodar:

```bash
python -c "
from research.fonte import obter_livro
from research.fragmentar import fragmentar
from research.gravar_vetores import gravar
livro = obter_livro(1656)
print('enviados:', gravar(fragmentar(livro)))
"
```

Esperado: baixa o modelo na primeira vez (~2,3 GB), imprime o progresso e termina com `enviados: <N>`, N > 0.

Rodar: `curl -s http://localhost:6333/collections/fragmentos | python -c "import sys,json; d=json.load(sys.stdin)['result']; print('pontos:', d['points_count'], '· vetores:', list(d['config']['params']['vectors']), '· esparsos:', list(d['config']['params'].get('sparse_vectors') or {}))"`
Esperado: `pontos: <N> · vetores: ['denso'] · esparsos: ['esparso']`

- [ ] **Passo 4: Commit**

```bash
git add comum/bge.py research/gravar_vetores.py
git commit -m "feat: embeddings BGE-M3 denso e esparso gravados no qdrant"
```

---

## Tarefa 8: Comando `research` completo

**Arquivos:**
- Criar: `research/ingerir.py`, `research/cli.py`, `research/__main__.py`

**Interfaces:**
- Consome: `research.fonte`, `research.fragmentar`, `research.gravar_texto`, `research.gravar_vetores`, `comum.config`, `comum.postgres`.
- Produz: `research.ingerir.ingerir(livro_id: int, forcar: bool = False) -> dict`, `research.ingerir.remover(livro_id: int) -> None`.

- [ ] **Passo 1: Criar `research/ingerir.py`**

```python
"""Orquestra o pipeline de ingestão. Cada etapa grava seu progresso antes da seguinte."""
from __future__ import annotations

from comum import config
from . import gravar_texto, gravar_vetores
from .fonte import obter_livro
from .fragmentar import fragmentar


class CoberturaInsuficiente(RuntimeError):
    """O parser perdeu conteúdo demais — livro não entra no acervo."""


def ingerir(livro_id: int, forcar: bool = False) -> dict:
    print(f"\n=== livro {livro_id} ===")
    print("1/4 obtendo e parseando…")
    livro = obter_livro(livro_id)

    cobertura = livro.diagnostico.cobertura_texto
    print(f"    {livro.titulo} · cobertura {cobertura:.1%} · "
          f"confiança {livro.diagnostico.confianca:.2f}")
    if cobertura < config.COBERTURA_MINIMA and not forcar:
        for aviso in livro.diagnostico.avisos[:5]:
            print(f"    aviso: {aviso}")
        raise CoberturaInsuficiente(
            f"cobertura {cobertura:.1%} abaixo de {config.COBERTURA_MINIMA:.0%}. "
            f"use --forcar para ignorar."
        )

    print("2/4 fragmentando…")
    fragmentos = fragmentar(livro)
    indexaveis = sum(1 for f in fragmentos if f.indexavel)
    print(f"    {len(fragmentos)} fragmentos ({indexaveis} indexáveis)")

    print("3/4 gravando texto no Postgres…")
    gravados = gravar_texto.gravar(livro, fragmentos)
    gravar_texto.marcar_etapa(livro_id, "texto", "ok")

    print("4/4 vetorizando e gravando no Qdrant…")
    try:
        enviados = gravar_vetores.gravar(fragmentos)
        gravar_texto.marcar_etapa(livro_id, "vetores", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "vetores", "erro", str(erro))
        raise

    gravar_texto.marcar_etapa(livro_id, "concluido", "ok")
    print(f"    concluído: {gravados} fragmentos · {enviados} vetores\n")
    return {"livro_id": livro_id, "titulo": livro.titulo,
            "fragmentos": gravados, "vetores": enviados}


def remover(livro_id: int) -> None:
    """Ordem inversa da escrita, para nunca sobrar vetor órfão."""
    gravar_vetores.remover(livro_id)
    gravar_texto.remover(livro_id)
```

- [ ] **Passo 2: Criar `research/cli.py`**

```python
"""Comandos de pesquisa: python -m research <comando>

Esta camada só ESCREVE no acervo. Nunca lê para responder pergunta.
"""
from __future__ import annotations

import argparse
import sys

from comum.postgres import conectar
from . import ingerir as modulo_ingerir
from .fonte import descobrir


def _descobrir(lidos) -> int:
    achados = descobrir(lidos.termo, idioma=lidos.idioma, limite=lidos.limite)
    if not achados:
        print("nada encontrado.")
        return 1
    print(f"\n {'id':>7}  {'título':45s} {'autor':28s} {'idi':4s} {'downloads':>10s}")
    for bruto in achados:
        autores = ", ".join(a["name"] for a in bruto.get("authors", [])) or "—"
        idiomas = ",".join(bruto.get("languages", []))
        print(f" {bruto['id']:>7}  {bruto['title'][:45]:45s} {autores[:28]:28s} "
              f"{idiomas[:4]:4s} {bruto.get('download_count', 0):>10,}")
    ids = " ".join(str(b["id"]) for b in achados[:5])
    print(f"\n ingerir:  python -m research ingerir {ids}\n")

    if lidos.ingerir_todos:
        for bruto in achados:
            modulo_ingerir.ingerir(bruto["id"], forcar=lidos.forcar)
    return 0


def _ingerir(lidos) -> int:
    ok, falhos = 0, []
    for livro_id in lidos.ids:
        try:
            modulo_ingerir.ingerir(livro_id, forcar=lidos.forcar)
            ok += 1
        except Exception as erro:                                  # noqa: BLE001
            print(f"    FALHOU: {erro}\n")
            falhos.append(livro_id)
    print(f"balanço: {ok} ingeridos · {len(falhos)} falhos"
          + (f" ({', '.join(map(str, falhos))})" if falhos else ""))
    return 1 if falhos else 0


def _listar() -> int:
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT l.id, l.titulo, l.cobertura, count(f.caminho) AS fragmentos,
                   coalesce(i.etapa, 'sem ingestão') AS etapa
              FROM livro l
              LEFT JOIN fragmento f ON f.livro_id = l.id
              LEFT JOIN ingestao  i ON i.livro_id = l.id
             GROUP BY l.id, l.titulo, l.cobertura, i.etapa
             ORDER BY l.id
            """
        ).fetchall()
    if not linhas:
        print("acervo vazio. rode:  python -m research descobrir \"<termo>\"")
        return 0
    print(f"\n {'id':>7}  {'título':45s} {'cob':>6s} {'frag':>7s}  etapa")
    for livro_id, titulo, cobertura, fragmentos, etapa in linhas:
        print(f" {livro_id:>7}  {titulo[:45]:45s} {cobertura or 0:>6.1%} "
              f"{fragmentos:>7}  {etapa}")
    print()
    return 0


def _remover(lidos) -> int:
    for livro_id in lidos.ids:
        modulo_ingerir.remover(livro_id)
        print(f"removido: {livro_id}")
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m research",
        description="Pesquisa livros e escreve no acervo.",
    )
    sub = analisador.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("descobrir", help="procura candidatos no Gutendex")
    p.add_argument("termo")
    p.add_argument("--idioma", default=None)
    p.add_argument("--limite", type=int, default=10)
    p.add_argument("--ingerir-todos", action="store_true", dest="ingerir_todos")
    p.add_argument("--forcar", action="store_true")

    p = sub.add_parser("ingerir", help="estrutura e grava no acervo")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--forcar", action="store_true",
                   help="ignora a porta de cobertura mínima")

    sub.add_parser("listar", help="mostra o acervo atual")

    p = sub.add_parser("remover", help="apaga o livro dos bancos")
    p.add_argument("ids", nargs="+", type=int)

    lidos = analisador.parse_args(argumentos)
    if lidos.comando == "descobrir":
        return _descobrir(lidos)
    if lidos.comando == "ingerir":
        return _ingerir(lidos)
    if lidos.comando == "listar":
        return _listar()
    return _remover(lidos)


if __name__ == "__main__":
    sys.exit(main())
```

`research/__main__.py`:

```python
import sys

from .cli import main

sys.exit(main())
```

- [ ] **Passo 3: Verificar o comando ponta a ponta**

Rodar: `python -m research descobrir "plato" --limite 5`
Esperado: tabela com id, título, autor, idioma, downloads, e a linha `ingerir: python -m research ingerir …`

Rodar: `python -m research ingerir 11 2680`
Esperado: dois blocos `=== livro N ===` com as quatro etapas e `balanço: 2 ingeridos · 0 falhos`

Rodar: `python -m research listar`
Esperado: tabela com os livros ingeridos, cobertura ≥ 90% e etapa `concluido`

- [ ] **Passo 4: Commit**

```bash
git add research/ingerir.py research/cli.py research/__main__.py
git commit -m "feat: comando research com descobrir, ingerir, listar e remover"
```

---

## Tarefa 9: Estratégias densa e esparsa

**Arquivos:**
- Criar: `search/__init__.py`, `search/preparar.py`, `search/estrategias/__init__.py`, `search/estrategias/densa.py`, `search/estrategias/esparsa.py`

**Interfaces:**
- Consome: `comum.bge.codificar_pergunta`, `comum.qdrant.cliente`, `comum.modelos.Filtros`, `comum.modelos.Resultado`.
- Produz:
  - `search.preparar.Consulta` (dataclass com `texto: str`, `denso: list[float]`, `esparso: dict[int, float]`)
  - `search.preparar.preparar(pergunta: str) -> Consulta`
  - `search.preparar.filtro_qdrant(filtros: Filtros) -> models.Filter | None`
  - `search.estrategias.densa.executar(consulta, filtros, limite) -> list[Resultado]`
  - `search.estrategias.esparsa.executar(consulta, filtros, limite) -> list[Resultado]`

- [ ] **Passo 1: Criar `search/preparar.py`**

```python
"""Pergunta → representações consultáveis. Sem LLM, tudo determinístico."""
from __future__ import annotations

from dataclasses import dataclass, field

from qdrant_client import models

from comum.bge import codificar_pergunta
from comum.modelos import Filtros


@dataclass
class Consulta:
    texto: str
    denso: list[float] = field(default_factory=list)
    esparso: dict[int, float] = field(default_factory=dict)


def preparar(pergunta: str) -> Consulta:
    """Um forward pass do BGE-M3 produz denso e esparso de uma vez."""
    denso, esparso = codificar_pergunta(pergunta)
    return Consulta(texto=pergunta, denso=denso, esparso=esparso)


def filtro_qdrant(filtros: Filtros) -> models.Filter | None:
    """Filtro de payload — aplicado ANTES da busca vetorial, não depois."""
    condicoes: list[models.FieldCondition] = []
    if filtros.livros:
        condicoes.append(models.FieldCondition(
            key="livro_id", match=models.MatchAny(any=filtros.livros)))
    if filtros.autores:
        condicoes.append(models.FieldCondition(
            key="autores", match=models.MatchAny(any=filtros.autores)))
    if filtros.idioma:
        condicoes.append(models.FieldCondition(
            key="idioma", match=models.MatchValue(value=filtros.idioma)))
    if filtros.papel:
        condicoes.append(models.FieldCondition(
            key="papel", match=models.MatchValue(value=filtros.papel)))
    if filtros.voz:
        condicoes.append(models.FieldCondition(
            key="voz", match=models.MatchValue(value=filtros.voz)))
    return models.Filter(must=condicoes) if condicoes else None
```

- [ ] **Passo 2: Criar `search/estrategias/densa.py`**

```python
"""E1 — busca densa. Resolve paráfrase: 'agir sem se abalar' acha 'apatheia'.

Não conhece nenhuma outra estratégia. Devolve Resultado[] e pronto.
"""
from __future__ import annotations

from comum import config
from comum.modelos import Filtros, Resultado
from comum.qdrant import cliente
from ..preparar import Consulta, filtro_qdrant

NOME = "densa"


def executar(consulta: Consulta, filtros: Filtros, limite: int = 60) -> list[Resultado]:
    achados = cliente().query_points(
        collection_name=config.COLECAO_FRAGMENTOS,
        query=consulta.denso,
        using="denso",
        query_filter=filtro_qdrant(filtros),
        limit=limite,
        with_payload=True,
    ).points
    return [
        Resultado(livro_id=p.payload["livro_id"], caminho=p.payload["caminho"],
                  score=float(p.score), estrategia=NOME)
        for p in achados
    ]
```

- [ ] **Passo 3: Criar `search/estrategias/esparsa.py`**

```python
"""E2 — busca esparsa (pesos lexicais aprendidos do BGE-M3).

Resolve termo raro, nome próprio e grafia de época ('elle', 'sciencia'),
onde o vetor denso treinado em língua moderna erra.
"""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.modelos import Filtros, Resultado
from comum.qdrant import cliente
from ..preparar import Consulta, filtro_qdrant

NOME = "esparsa"


def executar(consulta: Consulta, filtros: Filtros, limite: int = 60) -> list[Resultado]:
    if not consulta.esparso:
        return []
    vetor = models.SparseVector(
        indices=list(consulta.esparso.keys()),
        values=list(consulta.esparso.values()),
    )
    achados = cliente().query_points(
        collection_name=config.COLECAO_FRAGMENTOS,
        query=vetor,
        using="esparso",
        query_filter=filtro_qdrant(filtros),
        limit=limite,
        with_payload=True,
    ).points
    return [
        Resultado(livro_id=p.payload["livro_id"], caminho=p.payload["caminho"],
                  score=float(p.score), estrategia=NOME)
        for p in achados
    ]
```

- [ ] **Passo 4: Criar `search/__init__.py` e `search/estrategias/__init__.py` vazios**

- [ ] **Passo 5: Verificar as duas estratégias**

Rodar:

```bash
python -c "
from comum.modelos import Filtros
from search.preparar import preparar
from search.estrategias import densa, esparsa
c = preparar('what is justice?')
for nome, modulo in (('densa', densa), ('esparsa', esparsa)):
    r = modulo.executar(c, Filtros(), limite=5)
    print(nome, len(r), [(x.caminho, round(x.score,3)) for x in r[:3]])
"
```

Esperado: as duas linhas com 5 resultados cada e scores decrescentes. As listas devem ser **diferentes entre si** — é o sinal de que denso e esparso estão de fato consultando vetores distintos.

- [ ] **Passo 6: Commit**

```bash
git add search/
git commit -m "feat: estrategias de busca densa e esparsa"
```

---

## Tarefa 10: Fusão, apresentação e o comando `search`

**Arquivos:**
- Criar: `search/fusao.py`, `search/buscar.py`, `search/apresentar.py`, `search/serializar.py`, `search/lacuna.py`, `search/cli.py`, `search/__main__.py`

**Interfaces:**
- Consome: `search.preparar`, `search.estrategias.densa`, `search.estrategias.esparsa`, `comum.postgres`, `comum.modelos`.
- Produz:
  - `search.fusao.fundir(listas: dict[str, list[Resultado]], corte: int) -> list[tuple[str, float, dict[str, float]]]`
  - `search.buscar.buscar(pergunta: str, filtros: Filtros, top: int) -> list[Passagem]`
  - `search.apresentar.imprimir(pergunta, passagens, candidatos, ms, trecho, explicar) -> None`
  - `search.serializar.como_json(pergunta, passagens) -> str`
  - `search.lacuna.registrar(pergunta: str) -> None`

- [ ] **Passo 1: Criar `search/fusao.py`**

```python
"""Reciprocal Rank Fusion entre as listas das estratégias.

RRF combina rankings sem precisar que os scores sejam comparáveis entre si —
o score do Qdrant denso e o do esparso vivem em escalas diferentes, e é por
isso que somar score cru não funciona.
"""
from __future__ import annotations

from comum import config
from comum.modelos import Resultado


def fundir(listas: dict[str, list[Resultado]],
           corte: int = 40) -> list[tuple[str, float, dict[str, float]]]:
    """Devolve [(chave, score_fundido, {estrategia: score_bruto}), …] ordenado."""
    acumulado: dict[str, float] = {}
    detalhe: dict[str, dict[str, float]] = {}

    for estrategia, resultados in listas.items():
        peso = config.PESOS.get(estrategia, 1.0)
        for posicao, resultado in enumerate(resultados, start=1):
            chave = resultado.chave
            acumulado[chave] = acumulado.get(chave, 0.0) + peso / (config.RRF_K + posicao)
            detalhe.setdefault(chave, {})[estrategia] = resultado.score

    ordenado = sorted(acumulado.items(), key=lambda par: par[1], reverse=True)
    return [(chave, score, detalhe[chave]) for chave, score in ordenado[:corte]]
```

- [ ] **Passo 2: Criar `search/buscar.py`**

```python
"""Fan-out determinístico: dispara as estratégias em paralelo e funde.

Degradação graciosa: estratégia que estoura o timeout ou falha devolve lista
vazia e a busca segue com as outras. Só falha de vez se todas falharem.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as TempoEsgotado

from comum import config
from comum.modelos import Filtros, Fragmento, Passagem
from comum.postgres import conectar
from .estrategias import densa, esparsa
from .fusao import fundir
from .preparar import preparar

ESTRATEGIAS = {densa.NOME: densa, esparsa.NOME: esparsa}


def _rodar_estrategias(consulta, filtros: Filtros) -> tuple[dict, list[str]]:
    listas, avisos = {}, []
    with ThreadPoolExecutor(max_workers=len(ESTRATEGIAS)) as executor:
        tarefas = {
            nome: executor.submit(modulo.executar, consulta, filtros, 60)
            for nome, modulo in ESTRATEGIAS.items()
        }
        for nome, tarefa in tarefas.items():
            try:
                listas[nome] = tarefa.result(timeout=config.TIMEOUT_ESTRATEGIA)
            except TempoEsgotado:
                listas[nome] = []
                avisos.append(f"{nome}: tempo esgotado")
            except Exception as erro:                              # noqa: BLE001
                listas[nome] = []
                avisos.append(f"{nome}: {erro}")
    return listas, avisos


def _hidratar(chaves: list[str]) -> dict[str, tuple[Fragmento, str, list[str], str]]:
    """Busca no Postgres o texto e a procedência dos candidatos, em uma consulta."""
    if not chaves:
        return {}
    pares = [(int(c.split(":", 1)[0]), c.split(":", 1)[1]) for c in chaves]
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT f.livro_id, f.caminho, f.caminho_divisao, f.obra_chave,
                   f.ordem_global, f.trilha, f.titulo_divisao, f.texto, f.tipo,
                   f.papel, f.voz, f.idioma, f.config_fts, f.autores, f.ano,
                   f.n_palavras, f.pagina, f.ancora, f.confianca,
                   f.divisao_sintetica, f.estrutura, f.marcas,
                   l.titulo, l.url_gutenberg,
                   array_agg(a.nome) FILTER (WHERE a.nome IS NOT NULL) AS nomes
              FROM fragmento f
              JOIN livro l ON l.id = f.livro_id
              LEFT JOIN livro_autor la ON la.livro_id = f.livro_id AND la.papel='autor'
              LEFT JOIN autor a ON a.slug = la.slug
             WHERE (f.livro_id, f.caminho) IN (SELECT * FROM unnest(%s::int[], %s::text[]))
             GROUP BY f.livro_id, f.caminho, l.titulo, l.url_gutenberg
            """,
            ([p[0] for p in pares], [p[1] for p in pares]),
        ).fetchall()

    mapa = {}
    for linha in linhas:
        fragmento = Fragmento(
            livro_id=linha[0], caminho=linha[1], caminho_divisao=linha[2],
            obra_chave=linha[3], ordem_global=linha[4], trilha=linha[5],
            titulo_divisao=linha[6], texto=linha[7], texto_indexado="",
            tipo=linha[8], papel=linha[9], voz=linha[10], idioma=linha[11],
            config_fts=linha[12], autores=linha[13] or [], ano=linha[14],
            n_palavras=linha[15], pagina=linha[16], ancora=linha[17],
            confianca=linha[18] or 0.0, divisao_sintetica=linha[19],
            estrutura=linha[20] or {}, marcas=linha[21] or [],
        )
        mapa[fragmento.chave] = (fragmento, linha[22], list(linha[24] or []), linha[23])
    return mapa


def buscar(pergunta: str, filtros: Filtros, top: int = None) -> tuple[list[Passagem], int, list[str]]:
    """Devolve (passagens, nº de candidatos considerados, avisos)."""
    top = top or config.TOP_PADRAO
    consulta = preparar(pergunta)
    listas, avisos = _rodar_estrategias(consulta, filtros)

    fundidos = fundir(listas, corte=max(top * 4, 40))
    candidatos = len({r.chave for lista in listas.values() for r in lista})

    mapa = _hidratar([chave for chave, _, _ in fundidos])

    passagens: list[Passagem] = []
    obras_vistas: set[str] = set()
    for chave, score, detalhe in fundidos:
        if chave not in mapa:
            continue
        fragmento, titulo_livro, nomes, url = mapa[chave]
        # colapso por obra: mantém a primeira (melhor) ocorrência de cada obra+trecho
        assinatura = f"{fragmento.obra_chave}|{fragmento.texto[:120]}"
        if assinatura in obras_vistas:
            continue
        obras_vistas.add(assinatura)
        passagens.append(Passagem(
            fragmento=fragmento, score=score,
            estrategias=sorted(detalhe.keys()), scores_por_estrategia=detalhe,
            titulo_livro=titulo_livro, autores_nomes=nomes,
            url=f"{url}#{fragmento.ancora}" if fragmento.ancora else url,
        ))
        if len(passagens) >= top:
            break
    return passagens, candidatos, avisos
```

- [ ] **Passo 3: Criar `search/apresentar.py`**

```python
"""Apresentação no terminal. search NÃO usa LLM — isto é o resultado final."""
from __future__ import annotations

from comum.modelos import Passagem


def _cortar(texto: str, palavras: int) -> str:
    if palavras <= 0:
        return texto
    partes = texto.split()
    return " ".join(partes[:palavras]) + ("…" if len(partes) > palavras else "")


def imprimir(pergunta: str, passagens: list[Passagem], candidatos: int,
             milissegundos: int, trecho: int = 120, explicar: bool = False,
             avisos: list[str] | None = None) -> None:
    print(f'\n"{pergunta}"'
          f"          {len(passagens)} passagens · {candidatos} candidatos "
          f"· {milissegundos} ms\n")
    for aviso in avisos or []:
        print(f"  ! {aviso}")

    for posicao, passagem in enumerate(passagens, start=1):
        f = passagem.fragmento
        autores = ", ".join(passagem.autores_nomes) or "—"
        estrategias = "+".join(passagem.estrategias)
        print(f"┌ {posicao} ─ score {passagem.score:.3f} ─ {estrategias} "
              + "─" * max(0, 40 - len(estrategias)))
        print(f"│ {f.trilha}")
        print(f"│ {passagem.titulo_livro} · {autores}")
        detalhes = [f"caminho {f.caminho}"]
        if f.pagina:
            detalhes.append(f"página {f.pagina}")
        detalhes += [f"voz {f.voz}", f"confiança {f.confianca:.2f}"]
        if f.divisao_sintetica:
            detalhes.append("título sintético")
        print(f"│ {' · '.join(detalhes)}")
        print("│")
        for linha in _cortar(f.texto, trecho).splitlines():
            print(f"│ {linha}")
        if explicar:
            print("│")
            for estrategia, score in sorted(passagem.scores_por_estrategia.items()):
                print(f"│   {estrategia:11s} score bruto {score:.4f}")
        print(f"└ {passagem.url}\n")
```

- [ ] **Passo 4: Criar `search/serializar.py`**

```python
"""Saída --json: contrato estável para API, front-end e geração de resposta (fase 2)."""
from __future__ import annotations

import json
from dataclasses import asdict

from comum.modelos import Passagem


def como_json(pergunta: str, passagens: list[Passagem], candidatos: int,
              milissegundos: int, avisos: list[str] | None = None) -> str:
    return json.dumps({
        "pergunta": pergunta,
        "candidatos": candidatos,
        "milissegundos": milissegundos,
        "avisos": avisos or [],
        "passagens": [
            {
                "score": p.score,
                "estrategias": p.estrategias,
                "scores_por_estrategia": p.scores_por_estrategia,
                "titulo_livro": p.titulo_livro,
                "autores": p.autores_nomes,
                "url": p.url,
                "fragmento": asdict(p.fragmento),
            }
            for p in passagens
        ],
    }, ensure_ascii=False, indent=2)
```

- [ ] **Passo 5: Criar `search/lacuna.py`**

```python
"""Registro das perguntas que o acervo não respondeu.

Guarda APENAS a pergunta, sem duplicatas. É o único arquivo que search escreve.
"""
from __future__ import annotations

from comum import config


def registrar(pergunta: str) -> None:
    limpa = " ".join(pergunta.split())
    if not limpa:
        return
    config.ARQUIVO_LACUNAS.parent.mkdir(parents=True, exist_ok=True)
    existentes = set()
    if config.ARQUIVO_LACUNAS.exists():
        existentes = {
            l.strip() for l in
            config.ARQUIVO_LACUNAS.read_text(encoding="utf-8").splitlines() if l.strip()
        }
    if limpa in existentes:
        return
    with config.ARQUIVO_LACUNAS.open("a", encoding="utf-8") as arquivo:
        arquivo.write(limpa + "\n")
```

- [ ] **Passo 6: Criar `search/cli.py` e `search/__main__.py`**

```python
"""Comando de busca: python -m search "<pergunta>"

Esta camada só LÊ do acervo. Não usa LLM: o resultado são as passagens
recuperadas. A única escrita permitida é o registro de pergunta sem resposta.
"""
from __future__ import annotations

import argparse
import sys
import time

from comum import config
from comum.modelos import Filtros
from comum.postgres import conectar
from . import lacuna
from .apresentar import imprimir
from .buscar import buscar
from .serializar import como_json


def _acervo_vazio() -> bool:
    with conectar() as conexao:
        total = conexao.execute(
            "SELECT count(*) FROM ingestao WHERE etapa = 'concluido'"
        ).fetchone()[0]
    return total == 0


def _filtros(lidos) -> Filtros:
    return Filtros(
        livros=lidos.livro or [],
        autores=lidos.autor or [],
        idioma=lidos.idioma,
        papel=lidos.papel,
        voz=lidos.voz,
    )


def _uma_pergunta(pergunta: str, lidos) -> int:
    if _acervo_vazio():
        lacuna.registrar(pergunta)
        print("acervo vazio — nenhum livro ingerido.")
        print('rode:  python -m research descobrir "<termo>"')
        return 1

    inicio = time.perf_counter()
    passagens, candidatos, avisos = buscar(pergunta, _filtros(lidos), top=lidos.top)
    milissegundos = int((time.perf_counter() - inicio) * 1000)

    if not passagens:
        lacuna.registrar(pergunta)
        print("\nnão encontrei nada no acervo para esta pergunta.")
        print(f"a pergunta foi registrada em {config.ARQUIVO_LACUNAS}")
        print('para ampliar o acervo:  python -m research descobrir "<termo>"')
        return 1

    if lidos.json:
        print(como_json(pergunta, passagens, candidatos, milissegundos, avisos))
    else:
        imprimir(pergunta, passagens, candidatos, milissegundos,
                 trecho=lidos.trecho, explicar=lidos.explicar, avisos=avisos)
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m search", description="Busca no acervo. Não usa LLM."
    )
    analisador.add_argument("pergunta", nargs="?", default=None)
    analisador.add_argument("--interativo", action="store_true",
                            help="carrega os modelos uma vez e aceita várias perguntas")
    analisador.add_argument("--livro", type=int, action="append")
    analisador.add_argument("--autor", action="append")
    analisador.add_argument("--idioma", default=None)
    analisador.add_argument("--papel", default=None)
    analisador.add_argument("--voz", default=None)
    analisador.add_argument("--top", type=int, default=config.TOP_PADRAO)
    analisador.add_argument("--trecho", type=int, default=120,
                            help="palavras exibidas por passagem (0 = texto inteiro)")
    analisador.add_argument("--explicar", action="store_true")
    analisador.add_argument("--json", action="store_true")
    lidos = analisador.parse_args(argumentos)

    if lidos.interativo:
        print("modo interativo — Ctrl+C para sair\n")
        while True:
            try:
                pergunta = input("pergunta> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if pergunta:
                _uma_pergunta(pergunta, lidos)
        return 0

    if not lidos.pergunta:
        analisador.error("informe a pergunta ou use --interativo")
    return _uma_pergunta(lidos.pergunta, lidos)


if __name__ == "__main__":
    sys.exit(main())
```

`search/__main__.py`:

```python
import sys

from .cli import main

sys.exit(main())
```

- [ ] **Passo 7: Verificar a busca ponta a ponta**

Rodar: `python -m search "what is justice?"`
Esperado: cabeçalho com contagem de passagens/candidatos/ms e blocos `┌ 1 ─ score …` com trilha, autor, caminho, texto e URL.

Rodar: `python -m search "what is justice?" --explicar --top 3`
Esperado: mesmos blocos, agora com `densa score bruto …` e `esparsa score bruto …` em cada.

Rodar: `python -m search "what is justice?" --json | python -c "import sys,json; d=json.load(sys.stdin); print(len(d['passagens']), d['passagens'][0]['fragmento']['caminho'])"`
Esperado: número de passagens e um caminho como `2.1.f3`.

Rodar: `python -m search "receita de bolo de fubá com goiabada"` e depois `type dados\perguntas_sem_resposta.txt`
Esperado: mensagem de "não encontrei nada" e a pergunta gravada no arquivo, uma linha só.

- [ ] **Passo 8: Commit**

```bash
git add search/
git commit -m "feat: fusao RRF, apresentacao e comando search ponta a ponta"
```

---

## Tarefa 11: README e documentação de uso

**Arquivos:**
- Modificar: `README.md`
- Criar: `docs/COMO_USAR.md`
- Criar: `docs/COMANDOS.md`
- Modificar: `CLAUDE.md`

**Interfaces:**
- Consome: tudo o que foi construído.
- Produz: documentação. Nenhum código depende dela.

- [ ] **Passo 1: Reescrever o topo do `README.md`**

Colocar como primeira seção, antes de qualquer coisa existente:

```markdown
## Começando (4 comandos)

Pré-requisitos: Docker Desktop rodando, Python 3.11+.

```bash
pip install -r requirements.txt
copy .env.example .env          # Linux/macOS: cp .env.example .env

python -m infra start                        # 1. sobe os bancos
python -m research descobrir "plato"         # 2. procura livros
python -m research ingerir 1656              # 3. ingere um deles
python -m search "what is justice?"          # 4. pergunta
```

Todos os comandos rodam a partir da raiz do repositório.

Detalhes: [docs/COMO_USAR.md](docs/COMO_USAR.md) · [docs/COMANDOS.md](docs/COMANDOS.md)
```

- [ ] **Passo 2: Criar `docs/COMO_USAR.md`**

Escrever o passo a passo completo com estas seções, cada uma com o comando exato e a saída esperada:
1. Pré-requisitos (Docker Desktop, Python 3.11+, ~5 GB livres para modelo e bancos).
2. Instalação (`pip install -r requirements.txt`, cópia do `.env`).
3. Subir a infraestrutura (`python -m infra start`) e o que cada linha da saída significa.
4. Conferir (`python -m infra status`).
5. Encontrar livros (`python -m research descobrir "<termo>"`), explicando que `descobrir` consulta título/autor **e** assunto.
6. Ingerir (`python -m research ingerir <id>`), explicando as quatro etapas e a porta de cobertura de 90%.
7. Primeira busca (`python -m search "<pergunta>"`), explicando o cabeçalho e cada campo do bloco de passagem.
8. Modo interativo e por que ele existe (o modelo leva 15-25 s para carregar em CPU).
9. Perguntas sem resposta: onde ficam e para que servem.
10. Solução de problemas: banco fora do ar, modelo baixando, disco cheio.

- [ ] **Passo 3: Criar `docs/COMANDOS.md`**

Tabela de referência com uma linha por comando e por flag, nas três seções `infra`, `research` e `search`, cada uma com um exemplo de saída real copiado das verificações das tarefas anteriores.

- [ ] **Passo 4: Atualizar `CLAUDE.md`**

Acrescentar uma seção `## Acervo semântico (research / search)` registrando:
- o fim do *dependency-light*, com a lista das dependências novas e o motivo de cada uma;
- os três pacotes executáveis e a regra `research` escreve / `search` lê;
- que `gutendex_pro/` permanece inalterado e continua sendo a fonte da estrutura;
- ponteiro para a spec e para este plano.

- [ ] **Passo 5: Verificar que o README funciona do zero**

Rodar, na ordem, exatamente os quatro comandos do README numa máquina com os containers derrubados (`python -m infra stop` antes).
Esperado: os quatro passam sem erro e o quarto imprime passagens.

- [ ] **Passo 6: Commit**

```bash
git add README.md docs/COMO_USAR.md docs/COMANDOS.md CLAUDE.md
git commit -m "docs: README, guia de uso, referencia de comandos e atualizacao do CLAUDE.md"
```

---

## Verificação final do plano

Depois da Tarefa 11, com os containers no ar:

```bash
python -m infra status                       # três ok + contagens
python -m research listar                    # livros ingeridos, etapa concluido
python -m search "the nature of the soul" --explicar --top 5
python -m search "virtue and habit" --json | python -m json.tool | head -30
```

O sistema está pronto para o **Plano 2 — Estratégias** (grafo estrutural, E4 lexical, E5 grafo, E6 estrutural, E7 vizinhança, rerank cross-encoder) quando estes quatro comandos rodarem limpos.

## O que este plano deliberadamente NÃO faz

Cada item abaixo é do Plano 2 ou 3, e a ausência é intencional — não é lacuna:

- Escrita no Neo4j (as constraints são criadas, o grafo fica vazio).
- Estratégias E4 (lexical), E5 (grafo), E6 (estrutural), E7 (vizinhança).
- Rerank cross-encoder — a ordenação final aqui é a do RRF puro.
- `comum/llm.py`, enriquecimento, asserções, consolidação, `procedencia`, `lacunas`.
- `research reindexar`, `research enriquecer`, `research consolidar`.
- Coleções `divisoes` e `entidades` — criadas vazias pela Tarefa 3, povoadas no Plano 2/3.
