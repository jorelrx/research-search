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
