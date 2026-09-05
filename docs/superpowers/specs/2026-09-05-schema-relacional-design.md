# Schema relacional: guardar tudo o que chega, e deixar o Postgres impor o vocabulário — design

**Data:** 2026-09-05
**Branch sugerida:** `refactor/schema-relacional` (a partir de `main`)

---

## 1. Objetivo

Duas coisas, medidas antes de propostas.

**Primeira: o acervo descarta metade do que recebe.** O Gutendex devolve
`bookshelves`, `summaries`, `editors`, `formats`, `media_type`, `copyright` e
`download_count`. Nenhum desses chega ao Postgres. `bookshelves` chega até o
`BookStructure` e morre em `Book.from_structure`
(`domain/documents/book.py:44-58`); os outros nem entram no domínio, cortados em
`_structure_from_metadata` (`infrastructure/parsing/gutenberg_parser.py:49-63`).

**Segunda: o que sobra está guardado como se o Postgres fosse um armazém de
chave-valor.** Nenhum `CREATE TYPE`, nenhum `CHECK` de vocabulário, e as
colunas que carregam vocabulário — `role`, `type`, `voice`, `origin`,
`contribution`, `ingestion.stage`, `ingestion.status`, `job.kind`, `job.state`
— são `TEXT` sem restrição. Relacionamentos reais estão guardados como array
(`book.subjects`, `book.languages`, `note."references"`) ou como JSONB
(`fragment.marks`).
`fragment.division_path` não referencia `division`; `division.parent_path` não
se auto-referencia.

O objetivo é: **não perder nada do que chega**, e **fazer o banco recusar o que
não pertence ao vocabulário**.

### O que este spec não faz

- **Não muda vetor.** `book_embedding_text()` fica intacto (os `summaries`
  ficam fora dele por decisão explícita, §4.4), o texto de fragmento não muda,
  o chunker não muda, a política de janela não muda. As duas coleções do Qdrant
  saem numericamente idênticas.
- **Não muda busca.** Nenhum filtro de retrieval usa os campos removidos.
  `python tools/evaluate.py --refresh` deve produzir os mesmos números antes e
  depois — é o teste de regressão mais barato do spec (§9).
- **Não adiciona endpoint.** `GET /books` e `GET /books/{id}` passam a devolver
  o que passou a existir, e nada mais. Rotas de relação (`/shelves`,
  `/books/{id}/related`) ficam para um spec próprio, sobre schema estável.
- **Não guarda registro de como o parser decidiu.** Ver §5.
- **Não conflita com `2026-09-02-grafo-de-pensamentos-design.md`.** Aquele spec
  declara "nenhuma tabela nova, nenhuma coluna nova" no Postgres e liga
  fragmentos por eco semântico *derivado*, no Neo4j. Este liga livros por
  catálogo *factual*, no Postgres. Se ambos forem implementados, o do grafo
  precisa reler esta seção — a premissa dele sobre o Postgres deixa de valer.

---

## 2. Medição

49 livros, os que têm HTML em `.cache_gutendex/`, metadado puxado do Gutendex
em 2026-09-05.

```
subject headings distintos: 88   (49 deles com " -- ")   em 2+ livros: 19
shelves distintas:          45   (23 "Category:", 22 nomeadas)  em 2+ livros: 18

pares de livros possíveis: 1176
  ligados por subject:       64   (5,4%)
  ligados por bookshelf:    611  (52,0%)
  união:                    611  (52,0%)
  só por subject:             0
  só por shelf:             547

livros sem nenhuma aresta de subject:  23
livros sem nenhuma aresta de shelf:     3
```

**Toda aresta de subject já é aresta de shelf.** Subject não acrescenta nenhuma
ligação — 0 de 611. Descartar `bookshelves` era, sozinho, a perda que mais
custava.

Ressalva: 52% é conectividade densa demais para ser útil crua.
`Category: Philosophy & Ethics` cobre 29 dos 49 livros e responde por 406 dos
611 pares. Prateleira compartilhada com 28 outros livros informa pouco. Subject
é o oposto — raro e específico (`Stoics` 7x, `Ethics` 7x,
`Justice -- Early works to 1800` 3x). Os dois se pagam por motivos diferentes:
prateleira dá cobertura, assunto dá precisão. Uma consulta útil pondera pela
raridade (§8).

O acervo é enviesado (29/49 em filosofia). Os números descrevem este corpus,
não o Gutenberg.

---

## 3. Decisões tomadas

| # | Decisão | Alternativa recusada, e por quê |
|---|---------|--------------------------------|
| 1 | JSONB cru **e** tabelas normalizadas | Só normalizado: campo novo do Gutendex volta a ser descartado em silêncio até alguém escrever DDL — que é o bug de hoje. Só JSONB: consultar JSONB não é usar o banco como relacional. |
| 2 | `subject` guarda o heading LCSH **verbatim** | Facetar em ` -- ` produziria termos de forma (`Fiction`, `Juvenile fiction`) que ligam livros sem nada em comum. O dado de §2 mostra que a aresta útil vem de `shelf`, não de subject facetado. |
| 3 | Tabela de lookup + FK, não `CREATE TYPE ... AS ENUM` | Enum nativo não carrega metadado (`editorial`, `fts_config`, `terminal`), e `ALTER TYPE ADD VALUE` tem restrição transacional. Lookup é joinable e cresce com `INSERT`. |
| 4 | Vocabulário semeado por `INSERT` no `schema.sql`; Python lê do banco | Seed a partir do domínio deixaria o banco correto só depois do boot. Duas cópias com teste de consistência mantém duas cópias. |
| 5 | `summaries` guardado, **fora** do vetor de catálogo | Entrar no vetor mudaria o contrato documentado de `/books/search` sem medição, e exigiria backfill de todos os vetores de livro. |
| 6 | `marks` vira tabela; `structure` fica JSONB | `marks` tem forma fixa e `type` é vocabulário de 3 valores. `structure` guarda `lines`/`items`/`cells`, forma que varia por tipo de parágrafo e é sempre lida inteira. |
| 7 | Reset e reingest, não migração | Preserva a convenção do repositório (`schema.sql` é a única verdade). Custa re-embed dos livros; aceito. |
| 8 | Registro de processo do parser **não** é persistido | Ver §5. |

---

## 4. Captura: parar de descartar

### 4.1 Cache do JSON do Gutendex

`fetch_metadata` (`infrastructure/gutendex/client.py:42-45`) não tem cache
nenhum, enquanto `fetch_html` grava em `.cache_gutendex/{id}-h.html`. Toda
ingestão e todo reingest refazem a chamada de rede.

```python
def fetch_metadata(self, book_id: int) -> Dict[str, Any]:
    path = self.cache_dir / f"{int(book_id)}.json" if self.cache_dir else None
    if path and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    data = self._get_json(f"{self.api_url}/{int(book_id)}")
    if path:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data
```

Ganho independente do resto: com os 49 HTMLs já em cache, o reingest exigido
por este spec (§10) passa a ser inteiramente offline. O Gutendex devolveu 403 e
timeout em metade das chamadas durante a medição de §2.

### 4.2 `BookStructure` recebe o que falta

```python
editors: list[Author] = field(default_factory=list)
summaries: list[str] = field(default_factory=list)
media_type: str = ""
raw_title: str = ""                                   # antes do partition(":")
copyright: bool | None = None
source_metadata: dict = field(default_factory=dict)   # payload Gutendex exato
```

`source_metadata` fica aqui porque o parser é quem tem o payload na mão, e
`dict` é stdlib — a regra de dependência do `domain` continua valendo.

`raw_title` existe porque `title.partition(":")`
(`infrastructure/parsing/gutenberg_parser.py:51`) é lossy de forma
inconsistente: `"The Odyssey: Rendered into English prose…"` separa,
`"Frankenstein; or, the modern prometheus"` não, e o subtítulo depois do `;`
fica escondido dentro do título.

### 4.3 `Book.from_structure` deixa de ser funil

O que se perde hoje se perde na **escrita**, em `Book.from_structure`. A
correção é o dado deixar de passar por lá: `save_structure` — que já recebe o
`BookStructure` inteiro — passa a persistir o catálogo também
(`book_shelf`, `book_subject`, `book_language`, `book_format`, `book_summary`,
os `editors`, e as colunas escalares novas de `book`). `Book.from_structure`
continua produzindo exatamente o que produz hoje, menos os campos de §5.

Na **leitura** é outra história: `GET /books/{id}` precisa devolver as colunas
novas, então `Book` — que é a dataclass da linha — as carrega de volta. Cresce
como modelo de leitura, não como funil de escrita. As coleções (`shelves`,
`subjects`, `languages`, `formats`, `summaries`) não entram em `Book`; vêm por
join no repositório, como `authors` já vêm.

### 4.4 `summaries` não entra no vetor

`book_embedding_text(title, subtitle, authors, subjects)`
(`domain/documents/book_embedding_input.py`) fica inalterado. O resumo é
servido por `GET /books/{id}` e nada mais. O contrato documentado no CLAUDE.md
— `/books/search` casa como o livro está **catalogado** — continua verdadeiro.

---

## 5. O que não é guardado

Registro de *como o parser decidiu* não é dado extraído do livro nem da
requisição, e não é persistido.

**Sai do schema atual:**

- `book.strategy`, `book.confidence`, `book.coverage`, `book.warnings`
- `division.origin`, `division.synthetic`, `division.confidence`
- `fragment.confidence`, `fragment.synthetic_division`
- `confidence` do payload do Qdrant, por coerência

**Não entra:** `Diagnostics` (os 10 campos), `Statistics` (os 10 contadores),
`Division.source_tag`, `Division.classes`, `Division.confirmed_by_toc`,
`TocEntry.found_in_text`.

**Verificado antes de propor:** nenhum caminho de busca lê esses campos. Eles
são copiados para o `Fragment` (`application/chunking/chunk_book.py:66-67`) e
daí para o payload do Qdrant (`application/vector_store/store_vectors.py:113`),
mas os filtros de retrieval são `role`, `voice` e `language`
(`infrastructure/persistence/qdrant/repositories/filters.py`).

**Consequências, aceitas:**

- `GET /books/{id}` perde `coverage`, `parse_strategy`, `confidence` e
  `warnings` (`presentation/api/routers/books.py:115-117`). `BookDetail`
  encolhe.
- Deixa de ser possível perguntar "quais livros passaram raspando no portão de
  coverage" sem reparsear. O portão em si continua funcionando: roda sobre o
  parse fresco, nunca sobre o banco.
- `GET /books/preview` (`presentation/api/routers/gutendex.py:122`) não é
  afetado — lê de um parse ao vivo.

**`role`, `voice` e `type` ficam**, apesar de inferidos. Não são registro de
processo: são os rótulos semânticos que `GET /search?role=`, `?voice=` e o
payload do Qdrant filtram.

---

## 6. Schema 5.0

### 6.1 Lookups (12 tabelas)

Semeadas por `INSERT ... ON CONFLICT DO NOTHING` no próprio `schema.sql`. O
Postgres passa a ser a única fonte do vocabulário; o Python lê de lá via porta
(§7.2).

```sql
CREATE TABLE division_role (
  role      TEXT PRIMARY KEY,
  editorial BOOLEAN NOT NULL DEFAULT false      -- deriva `voice`
);
CREATE TABLE division_type    (type TEXT PRIMARY KEY);
CREATE TABLE voice            (voice TEXT PRIMARY KEY);
CREATE TABLE fragment_type    (type TEXT PRIMARY KEY);
CREATE TABLE mark_type        (type TEXT PRIMARY KEY);
CREATE TABLE contribution     (contribution TEXT PRIMARY KEY);
CREATE TABLE shelf_kind       (kind TEXT PRIMARY KEY);
CREATE TABLE job_kind         (kind TEXT PRIMARY KEY);
CREATE TABLE job_state        (state TEXT PRIMARY KEY, terminal BOOLEAN NOT NULL);
CREATE TABLE ingestion_stage  (stage TEXT PRIMARY KEY);
CREATE TABLE ingestion_status (status TEXT PRIMARY KEY);
CREATE TABLE language (
  code       TEXT PRIMARY KEY,                  -- "pt", "en"
  fts_config TEXT NOT NULL                      -- "portuguese", "english", "simple"
);
```

`preferred_position` **não** entra em `division_role`: é entrada da decisão do
parser (`domain/parsing/label_rules.py:91`), coberto por §5. Continua só lá.

**`language` é a única lookup semeada em aberto.** As outras onze têm
vocabulário fechado, definido pelo código. `language` não: o Gutendex devolve
qualquer código ISO, e `fragment.language` e `book_language.code` referenciam
essa tabela — um livro em holandês travaria a ingestão numa FK. O `schema.sql`
semeia os seis com dicionário FTS real (`pt`, `en`, `es`, `fr`, `de`, `it`), e
a escrita insere sob demanda antes de gravar o livro:

```sql
INSERT INTO language (code, fts_config) VALUES (%s, 'simple')
ON CONFLICT (code) DO NOTHING;
```

`'simple'` é o mesmo fallback que `_fts_config_of` já aplica hoje
(`book_repository.py:121-126`). Idioma novo entra com o comportamento atual, e
a FK protege contra código malformado sem bloquear livro legítimo.

Três dessas apagam duplicação de código real:

- `division_role.editorial` — o conjunto `editorial_roles` está escrito duas
  vezes hoje, em
  `infrastructure/persistence/postgres/repositories/book_repository.py:110-114`
  e em `ChunkingPolicy` (`application/chunking/chunk_book.py:96-107`).
- `language.fts_config` — o dicionário `{"pt": "portuguese", …}` está escrito
  **três** vezes: `chunk_book.py:90-94`, `book_repository.py:121-126` e
  `infrastructure/config/settings.py:_DICTIONARIES`, esta última servindo
  `fts_config_for` e `fts_config_case_sql`. A terceira gera um `CASE` SQL por
  linha para `GET /divisions/search`, que com a tabela `language` vira um
  `JOIN` — melhor que um `CASE` gerado, e sem cópia nenhuma.
- `job_state.terminal` — hoje é a tupla `JobState.TERMINAL` em
  `domain/jobs/job.py`, o que torna "quantos jobs terminaram" uma pergunta que
  só o Python responde.

### 6.2 Catálogo

`book` ganha as colunas abaixo e perde `subjects`, `languages`, `strategy`,
`confidence`, `coverage` e `warnings` (o `schema.sql` é reescrito; o `ALTER`
aqui é notação):

```sql
ALTER TABLE book
  ADD COLUMN raw_title            TEXT NOT NULL DEFAULT '',
  ADD COLUMN media_type           TEXT,
  ADD COLUMN download_count       INTEGER,
  ADD COLUMN copyright            BOOLEAN,
  ADD COLUMN rights               TEXT,
  ADD COLUMN credits              TEXT,
  ADD COLUMN release_date         TEXT,
  ADD COLUMN publication_place    TEXT,
  ADD COLUMN original_publication TEXT,
  ADD COLUMN source_metadata      JSONB,
  ADD COLUMN source_fetched_at    TIMESTAMPTZ;
```

`source_metadata` é a garantia de fonte da verdade: campo que o Gutendex
inventar amanhã já estará gravado, e vira coluna com
`UPDATE book SET x = source_metadata->>'x'`, sem rede e sem reingest.

```sql
CREATE TABLE shelf (
  label TEXT PRIMARY KEY,                       -- "Philosophy & Ethics", "Harvard Classics"
  kind  TEXT NOT NULL REFERENCES shelf_kind(kind)
);
CREATE TABLE book_shelf (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  shelf   TEXT    NOT NULL REFERENCES shelf(label) ON UPDATE CASCADE,
  PRIMARY KEY (book_id, shelf)
);
CREATE INDEX book_shelf_shelf ON book_shelf (shelf);

CREATE TABLE subject (label TEXT PRIMARY KEY);  -- heading LCSH inteiro, verbatim
CREATE TABLE book_subject (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  subject TEXT    NOT NULL REFERENCES subject(label) ON UPDATE CASCADE,
  PRIMARY KEY (book_id, subject)
);
CREATE INDEX book_subject_subject ON book_subject (subject);

CREATE TABLE book_format (
  book_id INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  mime    TEXT    NOT NULL,
  url     TEXT    NOT NULL,
  PRIMARY KEY (book_id, mime)
);
CREATE TABLE book_summary (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  text     TEXT    NOT NULL,
  PRIMARY KEY (book_id, position)
);

CREATE TABLE book_language (
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  code     TEXT    NOT NULL REFERENCES language(code),
  position INTEGER NOT NULL,                   -- ordem do Gutendex; a 1ª é a principal
  PRIMARY KEY (book_id, code)
);
```

`book.languages TEXT[]` vira `book_language` pelo mesmo motivo que
`book.subjects` vira `book_subject`: é relacionamento guardado como array, e
agora existe uma tabela `language` para referenciar. `position` preserva a
ordem, que hoje é significativa — `_save_divisions`
(`book_repository.py:97`) usa `structure.languages[0]` para escolher o
dicionário FTS.

`shelf.kind` sai do prefixo literal `"Category: "` — com prefixo é `category`
(taxonomia de navegação do PG), sem prefixo é `named` (prateleira curada:
`Harvard Classics`, `PT Contos`, `Precursors of Science Fiction`). O prefixo é
removido do `label`. Leitura de prefixo, não heurística.

`label` como PK em vez de `id SERIAL` ou de slug: exato por construção. `slug()`
(`shared/utils/text.py:19`) colapsaria `"Ethics -- Fiction"` e
`"Ethics, Fiction"` no mesmo `ethics-fiction`, que são headings LCSH
diferentes. Também é coerente com o resto do schema, que usa chave natural em
toda parte (`book.id` do Gutenberg, `author.slug`, `division(book_id, path)`).

`editors` entram em `book_author` como terceira `contribution`. Nenhuma tabela
nova.

`book_format` resolve de passagem duas strings montadas à mão: `html_url` e
`gutenberg_url` são derivadas hoje, e a URL da capa (`image/jpeg`) nunca esteve
disponível.

### 6.3 Extraído do livro

```sql
CREATE TABLE book_toc_entry (                   -- o sumário impresso do livro
  book_id  INTEGER NOT NULL REFERENCES book(id) ON DELETE CASCADE,
  position INTEGER NOT NULL,
  title    TEXT NOT NULL,
  anchor   TEXT NOT NULL DEFAULT '',
  level    INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (book_id, position)
);

CREATE TABLE illustration (
  book_id       INTEGER NOT NULL,
  division_path TEXT    NOT NULL,
  position      INTEGER NOT NULL,
  src           TEXT    NOT NULL,
  alt           TEXT    NOT NULL DEFAULT '',
  FOREIGN KEY (book_id, division_path) REFERENCES division(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, division_path, position)
);

CREATE TABLE fragment_mark (                    -- nota, página impressa, sidenote
  book_id     INTEGER NOT NULL,
  path        TEXT    NOT NULL,
  word_offset INTEGER NOT NULL CHECK (word_offset >= 0),
  type        TEXT    NOT NULL REFERENCES mark_type(type),
  value       TEXT    NOT NULL,
  FOREIGN KEY (book_id, path) REFERENCES fragment(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, path, word_offset, type)
);
CREATE INDEX fragment_mark_type ON fragment_mark (type, value);

CREATE TABLE note_reference (
  book_id       INTEGER NOT NULL,
  note_id       TEXT    NOT NULL,
  fragment_path TEXT    NOT NULL,
  FOREIGN KEY (book_id, note_id)       REFERENCES note(book_id, note_id) ON DELETE CASCADE,
  FOREIGN KEY (book_id, fragment_path) REFERENCES fragment(book_id, path) ON DELETE CASCADE,
  PRIMARY KEY (book_id, note_id, fragment_path)
);
```

`division` ganha `paragraph_count INTEGER NOT NULL DEFAULT 0`.
`note."references" TEXT[]` sai; `fragment.marks JSONB` sai.

`book_toc_entry` fica porque é conteúdo — está impresso nas páginas do livro.
`found_in_text` é que era veredito do parser, e sai (§5).

`note_reference` torna "quais notas esta passagem cita" um join em vez de um
scan de array — que é o que `Neighborhood` faz ao expandir o top-3.

`fragment.page` **fica**, apesar de `fragment_mark` passar a conter a mesma
informação. É lida na hidratação de toda passagem, e o join custaria mais que a
duplicação. Denormalização deliberada e anotada — não esquecimento.
`fragment.structure JSONB` fica pelo motivo da decisão 6 em §3.

### 6.4 FKs e CHECKs

```sql
-- vocabulário
ALTER TABLE division    ADD FOREIGN KEY (role)     REFERENCES division_role(role),
                        ADD FOREIGN KEY (voice)    REFERENCES voice(voice),
                        ADD FOREIGN KEY (type)     REFERENCES division_type(type);
ALTER TABLE fragment    ADD FOREIGN KEY (role)     REFERENCES division_role(role),
                        ADD FOREIGN KEY (voice)    REFERENCES voice(voice),
                        ADD FOREIGN KEY (type)     REFERENCES fragment_type(type),
                        ADD FOREIGN KEY (language) REFERENCES language(code);
ALTER TABLE book_author ADD FOREIGN KEY (contribution) REFERENCES contribution(contribution);
ALTER TABLE job         ADD FOREIGN KEY (kind)   REFERENCES job_kind(kind),
                        ADD FOREIGN KEY (state)  REFERENCES job_state(state);
ALTER TABLE ingestion   ADD FOREIGN KEY (stage)  REFERENCES ingestion_stage(stage),
                        ADD FOREIGN KEY (status) REFERENCES ingestion_status(status);

-- estruturais
ALTER TABLE division ADD FOREIGN KEY (book_id, parent_path)
  REFERENCES division(book_id, path) ON DELETE CASCADE;
ALTER TABLE fragment ADD FOREIGN KEY (book_id, division_path)
  REFERENCES division(book_id, path) ON DELETE CASCADE;

-- faixas
ALTER TABLE division ADD CHECK (depth >= 0), ADD CHECK ("order" > 0);
ALTER TABLE fragment ADD CHECK (word_count >= 0), ADD CHECK (global_order >= 0);
ALTER TABLE job      ADD CHECK (done >= 0), ADD CHECK (total IS NULL OR total >= 0);
```

`division.type` passa a ser **nullable**: `division_type_of`
(`domain/parsing/label_rules.py:162`) devolve `""` quando não reconhece o
rótulo, e `""` não é um tipo. Vira `NULL`, não string vazia com FK.

`job.book_id` continua **sem** FK, pelo motivo já documentado no `schema.sql`:
um job para um livro nunca visto é enfileirado antes de existir linha em
`book`, e um `backfill` não é sobre um livro.

**As FKs estruturais exigem uma transação só na ingestão.**
`application/ingestion/ingest_book.py:117-119` chama `books.save`,
`structure_writer.save_structure` e `fragments.save_many`, cada um abrindo seu
próprio `connect()`. Hoje um crash no meio passa despercebido porque não há FK;
com FK, vira um banco meio escrito que a próxima escrita rejeita. Porta
`UnitOfWork` em `shared/contracts/`, os três writes numa transação.

**Verificação antes de aplicar** (§9.1): as FKs estruturais reprovam se algum
fragmento apontar para divisão inexistente. Isso se mede com uma query antes de
escrever o DDL. Se der > 0, é bug de parsing a consertar — não FK a afrouxar.

### 6.5 Contagem

**9 tabelas hoje → 32.**

20 de dado: `book`, `author`, `book_author`, `book_language`, `book_shelf`,
`book_subject`, `book_format`, `book_summary`, `book_toc_entry`, `shelf`,
`subject`, `division`, `illustration`, `fragment`, `fragment_mark`, `note`,
`note_reference`, `ingestion`, `job`, `schema_version`.

12 de lookup: `division_role`, `division_type`, `voice`, `fragment_type`,
`mark_type`, `contribution`, `shelf_kind`, `job_kind`, `job_state`,
`ingestion_stage`, `ingestion_status`, `language`.

Por tabela: `division` perde 3 colunas e ganha 1 (líquido −2); `fragment` perde
3 (`confidence`, `synthetic_division`, `marks`). `book` perde 6 (`subjects`,
`languages`, `strategy`, `confidence`, `coverage`, `warnings`) e ganha 11 —
**cresce**, líquido +5, porque é onde os atributos escalares do Gutendex
passam a morar. Só o que é relacionamento ou coleção é que virou tabela.

`schema_version` passa a `'5.0'`.

---

## 7. Impacto por camada

### 7.1 `domain/`

| arquivo | mudança |
|---|---|
| `parsing/book_structure.py` | `BookStructure` += `editors`, `summaries`, `media_type`, `raw_title`, `copyright`, `source_metadata`; `TocEntry` −= `found_in_text` |
| `documents/book.py` | `Book` −= `strategy`, `confidence`, `coverage`, `warnings`, `subjects`, `languages`; += `media_type`, `download_count`, `copyright`, `rights`, `credits`, `release_date`, `publication_place`, `original_publication`, `raw_title`. **Não** ganha `source_metadata`: o payload cru é do `BookStructure`, e quem o grava é `save_structure`, não a conversão. |
| `documents/division.py` | `Division` −= `origin`, `synthetic`, `confidence`, `confirmed_by_toc` |
| `chunking/fragment.py` | `Fragment` −= `confidence`, `synthetic_division` |
| `jobs/job.py`, `ingestion/ingestion_stage.py` | classes de constante → `enum.StrEnum` |
| `documents/ports.py` | novo `VocabularyReader`: `editorial_roles()`, `fts_config(code)` |

`StrEnum` e não `Enum` porque o valor precisa continuar serializando como
string crua para o psycopg, para o payload do Qdrant e para o JSON da API, sem
tocar em nenhum call site. `enum` é stdlib — a regra do `domain` continua
valendo.

### 7.2 `application/`

- `chunking/chunk_book.py`: `_voice_from` e `_fts_config` consultam o
  `VocabularyReader`. Somem a segunda cópia do dicionário FTS e a segunda cópia
  de `editorial_roles`.
- `ingestion/ingest_book.py`: os três writes numa transação, via `UnitOfWork`.
  As 5 etapas e seus rótulos não mudam.
- `vector_store/store_vectors.py`: payload sem `confidence`.

### 7.3 `infrastructure/`

- `gutendex/client.py`: cache JSON (§4.1)
- `parsing/gutenberg_parser.py`: captura os 6 campos novos (§4.2)
- `persistence/postgres/schema.sql`: reescrita completa, versão `'5.0'`
- `repositories/book_repository.py`: `_save_book` com as colunas novas;
  `_save_catalogue` novo (shelf/subject/format/summary/editors);
  `_save_divisions` sem 3 colunas, com `paragraph_count`, TOC e ilustrações;
  `_voice_of` e `_fts_config_of` deixam de existir
- `repositories/vocabulary_repository.py`: novo, implementa `VocabularyReader`
- `repositories/division_repository.py`: a projeção de `tree()` perde
  `synthetic` e `confidence`; `search_titles` deixa de montar
  `fts_config_case_sql("b.languages[1]")` e passa a juntar com `language`
- `config/settings.py`: `_DICTIONARIES`, `fts_config_for` e
  `fts_config_case_sql` saem — a tabela `language` os substitui
- `repositories/note_repository.py`: grava `note_reference`
- `repositories/passage_hydration_repository.py`: `marks` vira join
- `qdrant/repositories/fragment_vector_repository.py`: payload sem `confidence`

### 7.4 `presentation/`

- `container.py`: injeta `VocabularyReader` e `UnitOfWork`
- `api/schemas/books.py`: `BookDetail` −= `coverage`, `parse_strategy`,
  `confidence`, `warnings`; += `shelves`, `formats`, `summaries`, `editors`.
  `DivisionOut` −= `synthetic`, `confidence`
- `api/routers/books.py`, `discovery.py`: `subjects` vem de join

---

## 8. O que o schema passa a responder

Livros relacionados, ponderados por raridade da prateleira — porque uma
prateleira com 29 livros informa menos que uma com 3:

```sql
SELECT b2.id, b2.title, sum(1.0 / c.books) AS affinity
  FROM book_shelf s1
  JOIN book_shelf s2 USING (shelf)
  JOIN (SELECT shelf, count(*) books FROM book_shelf GROUP BY shelf) c USING (shelf)
  JOIN book b2 ON b2.id = s2.book_id
 WHERE s1.book_id = 1497 AND s2.book_id <> 1497
 GROUP BY b2.id, b2.title
 ORDER BY affinity DESC;
```

Autor × assunto é **derivado**, e por isso view, não tabela — a fonte da verdade
é livro↔assunto e livro↔autor:

```sql
CREATE VIEW author_subject AS
  SELECT ba.slug, bs.subject, count(DISTINCT ba.book_id) AS books
    FROM book_author ba
    JOIN book_subject bs USING (book_id)
   WHERE ba.contribution = 'author'
   GROUP BY ba.slug, bs.subject;
```

Nenhuma dessas consultas ganha endpoint neste spec (§1).

---

## 9. Verificação

### 9.1 Antes de escrever o DDL

Contra o banco de `main` (`acervo infra start`, que hoje não está no ar — os
containers `grafo-*` rodando são da worktree `grafo-de-pensamentos` e apontam
para `dados1/`, outro cluster):

```sql
-- fragmentos órfãos: se > 0, é bug de parsing, não FK a afrouxar
SELECT count(*) FROM fragment f
  LEFT JOIN division d ON (d.book_id, d.path) = (f.book_id, f.division_path)
 WHERE d.path IS NULL;

-- divisões com parent inexistente
SELECT count(*) FROM division c
  LEFT JOIN division p ON (p.book_id, p.path) = (c.book_id, c.parent_path)
 WHERE c.parent_path IS NOT NULL AND p.path IS NULL;

-- vocabulário fora da lista semeada
SELECT DISTINCT role  FROM division;
SELECT DISTINCT type  FROM division;
SELECT DISTINCT voice FROM division;
SELECT DISTINCT type, role, voice, language FROM fragment;

-- a lista de ids a reingerir (não há de onde tirá-la depois do reset)
SELECT id FROM book ORDER BY id;
```

### 9.2 Depois

- `python tools/snapshot.py` — **espera-se diff**, porque `BookStructure` ganha
  campos e perde `found_in_text`. Conferir que só isso aparece, então
  `--update`.
- `pytest tests/test_dependency_rule.py tests/test_stores.py` — as camadas e a
  proibição de terceiros em `domain/` não mudam; os módulos novos precisam
  passar.
- `python tools/evaluate.py --refresh` — **espera-se nenhuma mudança**. Nada
  aqui toca embedding, chunking ou filtro de retrieval. Diferença nos números é
  sinal de erro, não de melhoria.
- `pytest tests/test_dense_integrity_live.py` — depois do reingest, varre todos
  os pontos e falha se algum vetor denso for zero.

### 9.3 Testes novos

- FK de vocabulário recusa `role`/`voice`/`type`/`state` inválido
- FK estrutural recusa `fragment.division_path` órfão
- `fetch_metadata` acerta o cache na segunda chamada e não vai à rede
- `shelf.kind` sai correto para os dois formatos (`"Category: X"` e `"X"`)
- ingestão interrompida entre os writes não deixa livro sem divisões
  (a transação de §6.4)

---

## 10. Sequência

Reset e reingest, seguindo a convenção do repositório — não há script de
migração.

1. **Captura** (§4.1, §4.2) — cache JSON + `BookStructure` completo. Sozinho já
   vale: torna todo o resto offline.
2. **Verificação** (§9.1) contra o banco de `main`, com a lista de ids salva.
3. **`schema.sql` 5.0** (§6) — reescrita completa.
4. **Domínio e vocabulário** (§7.1, §7.2) — `StrEnum`, `VocabularyReader`,
   `UnitOfWork`.
5. **Repositórios** (§7.3) — escrita e leitura das tabelas novas.
6. **API** (§7.4) — schemas e routers.
7. **`acervo infra reset`**, reingest da lista de ids, verificação (§9.2).
8. **CLAUDE.md** — "Persisted data" descreve 15 tabelas e `schema_version 4.0`;
   passa a descrever 28 e `5.0`. A seção sobre `book.subjects` e o vetor de
   catálogo continua válida e deve dizer explicitamente que `summaries` ficou
   fora dele.
