# Gabarito por livro + relatório por livro — plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `python tools/evaluate.py` passa a dizer qual livro ingerido o sistema atende mal, que tipo de busca falha nele, e quais livros ninguém está medindo.

**Architecture:** `tests/gold/queries.json` vira a pasta `tests/gold/books/<id>.json`, um arquivo por livro. Um carregador novo (`tools/gold.py`) é o único módulo que sabe ler a pasta, e a cobertura passa a ser derivada dos arquivos que existem em vez de declarada numa lista. Um módulo novo (`tools/by_book.py`) cruza os livros ingeridos com os cobertos e imprime três seções recortadas por livro.

**Tech Stack:** Python 3.12, pytest, psycopg 3. Harnesses em `tools/`, gabarito em `tests/gold/`. Nada em `src/` é tocado.

**Spec:** `docs/superpowers/specs/2026-08-19-gabarito-por-livro-design.md`

## Global Constraints

- **Interpretador:** `py -3.12`. O `python` do PATH é outro ambiente e **não** tem `psycopg`/`qdrant_client`. Todo comando de teste deste plano usa `py -3.12 -m pytest`.
- **Baseline da suíte antes de começar, medido em 2026-08-19:** `289 passed, 1 skipped`. Zero falhas. O skip é `tests/test_verify_gold.py:151` (`11:1.f1 is not a path in this chunking`) e é esperado. Qualquer falha durante a execução deste plano é regressão desta implementação.
- **As 85 perguntas não podem mudar de texto.** `id`, `kind`, `question`, `expect`, `anchor_books`, `source` e `baseline` ficam byte a byte. A chave de reuso do cache de `tools/evaluate.py` é `id` + `question`; mudar qualquer um custa uma recaptura de minutos e quebra a comparabilidade com todas as medições em `docs/medicoes/`.
- **Não rodar** `python tools/snapshot.py --update` (nenhuma heurística de parsing muda) nem `python tools/evaluate.py --refresh` (nenhuma heurística de recuperação muda).
- **`src/` é somente leitura neste plano.** Se uma task parecer exigir mudança em `src/`, pare e reporte — é sinal de que o plano errou.
- **Idioma:** identificadores, docstrings, comentários e mensagens de CLI em **inglês**. Prosa de documentação (`CLAUDE.md`, `docs/*.md`) em **português**.
- **Estado do acervo em 2026-08-19:** 20 livros ingeridos (11, 12, 84, 1600, 1656, 1658, 2000, 2680, 4650, 8698, 16425, 22622, 24401, 34901, 54829, 55201, 55682, 55752, 57001, 67740), 4 deles cobertos pelo gabarito (11, 1656, 22622, 55752).

---

## Estrutura de arquivos

| arquivo | responsabilidade |
|---|---|
| `tools/gold.py` **(novo)** | ler e validar a pasta do gabarito; o único módulo que conhece o formato em disco |
| `tests/gold/books/<id>.json` **(novo, 4 arquivos)** | as perguntas de um livro, mais seus metadados |
| `tests/gold/_frozen_85.json` **(novo)** | cópia congelada do `queries.json` de hoje; existe só para o teste de fidelidade |
| `tests/gold/queries.json` **(removido)** | substituído pela pasta |
| `tools/by_book.py` **(novo)** | cruzar ingeridos × cobertos, calcular e renderizar as três seções |
| `tools/evaluate.py` **(modificado)** | passa a carregar pelo `gold`, chama `by_book` no fim, ganha `--book` |
| `tools/verify_gold.py` **(modificado)** | passa a carregar pelo `gold`; cobertura derivada dos arquivos |
| `tools/experiment_windows.py` **(modificado)** | passa a carregar pelo `gold` |
| `tests/test_gold.py` **(novo)** | validação do carregador, com arquivos de fixture em `tmp_path` |
| `tests/test_gold_migration.py` **(novo)** | prova que a migração não alterou nenhuma pergunta |
| `tests/test_by_book.py` **(novo)** | aritmética dos conjuntos, propriedade da pergunta, configuração de produção |
| `tests/test_gold_set.py` **(modificado)** | passa a ler pelo carregador |
| `tests/test_verify_gold.py` **(modificado)** | assinaturas mudam de `dict` para listas/conjuntos |

---

## Task 1: o carregador, contra fixtures

Constrói `tools/gold.py` isolado da migração: os testes escrevem seus próprios arquivos em `tmp_path`, então esta task não depende de nenhum dado real e pode ser revisada sozinha.

**Files:**
- Create: `tools/gold.py`
- Test: `tests/test_gold.py`

**Interfaces:**
- Consumes: nada.
- Produces:
  - `gold.KINDS: dict[str, str]` — a taxonomia dos seis tipos.
  - `gold.BOOKS: Path` — `tests/gold/books`, o diretório padrão.
  - `gold.GoldError(ValueError)`.
  - `gold.Book` — dataclass congelada com `id: int`, `title: str`, `language: str`, `note: str`, `queries: tuple[dict, ...]`.
  - `gold.load_by_book(directory: Path = BOOKS) -> dict[int, Book]`
  - `gold.load_all(directory: Path = BOOKS) -> list[dict]`
  - `gold.covered_books(directory: Path = BOOKS) -> set[int]`

- [ ] **Step 1: Escrever o teste que falha**

Criar `tests/test_gold.py`:

```python
"""The loader is the only module that knows the gold set's shape on disk.

Every check it makes is one that would otherwise surface as a silently wrong
score: a duplicate id drops a question, a `book` field that disagrees with its
filename attributes questions to the wrong book, an unknown `kind` produces a
column no report knows how to render.

These tests write their own files, so they say nothing about the real gold set
— `tests/test_gold_migration.py` covers that.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import gold


def write(directory: Path, book_id: int, queries: list[dict], **overrides) -> None:
    payload = {
        "book": overrides.get("book", book_id),
        "title": overrides.get("title", f"Book {book_id}"),
        "language": overrides.get("language", "en"),
        "queries": queries,
    }
    (directory / f"{book_id}.json").write_text(
        json.dumps(payload), encoding="utf-8")


def query(query_id: str, kind: str = "phrase") -> dict:
    return {
        "id": query_id,
        "kind": kind,
        "question": "a question",
        "expect": {"contains": "a literal"},
        "anchor_books": [11],
        "source": "hand",
    }


def test_load_all_concatenates_in_book_order(tmp_path: Path) -> None:
    write(tmp_path, 1656, [query("b-one"), query("b-two")])
    write(tmp_path, 11, [query("a-one")])

    assert [q["id"] for q in gold.load_all(tmp_path)] == ["a-one", "b-one", "b-two"]


def test_load_by_book_keeps_the_metadata(tmp_path: Path) -> None:
    write(tmp_path, 22622, [query("x")], title="Aves Migradoras", language="pt")

    book = gold.load_by_book(tmp_path)[22622]

    assert book.id == 22622
    assert book.title == "Aves Migradoras"
    assert book.language == "pt"
    assert [q["id"] for q in book.queries] == ["x"]


def test_covered_books_is_the_files_that_exist(tmp_path: Path) -> None:
    write(tmp_path, 11, [query("a")])
    write(tmp_path, 2680, [query("b")])

    assert gold.covered_books(tmp_path) == {11, 2680}


def test_an_id_used_in_two_books_is_refused(tmp_path: Path) -> None:
    """The whole reason the loader exists: `evaluate.py` keys per-query dicts by
    id, so the second occurrence overwrites the first and one question silently
    stops being measured."""
    write(tmp_path, 11, [query("shared")])
    write(tmp_path, 1656, [query("shared")])

    with pytest.raises(gold.GoldError, match="shared"):
        gold.load_all(tmp_path)


def test_a_book_field_disagreeing_with_the_filename_is_refused(tmp_path: Path) -> None:
    write(tmp_path, 11, [query("a")], book=99)

    with pytest.raises(gold.GoldError, match="11"):
        gold.load_all(tmp_path)


def test_an_unknown_kind_is_refused(tmp_path: Path) -> None:
    write(tmp_path, 11, [query("a", kind="vibes")])

    with pytest.raises(gold.GoldError, match="vibes"):
        gold.load_all(tmp_path)


def test_a_filename_that_is_not_a_book_id_is_refused(tmp_path: Path) -> None:
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")

    with pytest.raises(gold.GoldError, match="notes.json"):
        gold.load_all(tmp_path)


def test_an_empty_directory_is_not_an_error(tmp_path: Path) -> None:
    """A fresh checkout with no books covered yet is a state, not a defect."""
    assert gold.load_all(tmp_path) == []
    assert gold.covered_books(tmp_path) == set()
```

- [ ] **Step 2: Rodar para ver falhar**

Rodar: `py -3.12 -m pytest tests/test_gold.py -q`
Esperado: FAIL na coleta, `ModuleNotFoundError: No module named 'gold'`.

- [ ] **Step 3: Escrever o carregador**

Criar `tools/gold.py`:

```python
"""The gold set on disk: one file per book, under `tests/gold/books/`.

Every `contains` string in the set was copied from an indexable fragment, never
typed. Comparison normalises typographic quotes, so `We're` matches the corpus
`We’re`. `division` expectations name a chapter, which survives re-chunking;
`paths` are used where a book's divisions are too coarse to discriminate.

History: the first 48 queries (books 11 and 1656) keep the ids and wording they
had when the corpus was English-only, so ranks stay comparable across the two
ingestions. `thematic_en`/`thematic_pt` were renamed `thematic_native`/
`thematic_cross`: with books in both languages, what matters is whether the
question's language matches the target book's, not which language it happens to
be.

Why a directory rather than one file: coverage becomes a property of what
exists instead of a list somebody has to remember to update. `covered_books()`
is what lets a report name the ingested books nothing is measuring.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOKS = ROOT / "tests" / "gold" / "books"

KINDS: dict[str, str] = {
    "phrase": "an exact string from the corpus",
    "phrase_stopword": "an exact string a stopword filter would gut",
    "rare_term": "a single low-frequency token",
    "spelling_drift": (
        "asked in today's orthography against a corpus printed in the old one "
        "— the modern form does NOT occur in any fragment"
    ),
    "thematic_native": (
        "asked about meaning, in the language the target book is written in"
    ),
    "thematic_cross": "asked about meaning, in the other language",
}


class GoldError(ValueError):
    """The gold set on disk is malformed in a way that would corrupt a score."""


@dataclass(frozen=True)
class Book:
    id: int
    title: str
    language: str
    note: str
    queries: tuple[dict, ...]


def load_by_book(directory: Path = BOOKS) -> dict[int, Book]:
    """Every book file, keyed by book id, validated."""
    books: dict[int, Book] = {}
    seen: dict[str, int] = {}

    for path in sorted(directory.glob("*.json")):
        if not path.stem.isdigit():
            raise GoldError(
                f"{path.name}: a gold file is named after its book id")
        book_id = int(path.stem)
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("book") != book_id:
            raise GoldError(
                f"{path.name}: declares book {payload.get('book')!r} but is "
                f"named for {book_id}")
        for query in payload["queries"]:
            if query["kind"] not in KINDS:
                raise GoldError(
                    f"{path.name}: {query['id']} has unknown kind "
                    f"{query['kind']!r}")
            if query["id"] in seen:
                raise GoldError(
                    f"id {query['id']!r} is used by book {seen[query['id']]} "
                    f"and book {book_id} — the second silently drops the first")
            seen[query["id"]] = book_id
        books[book_id] = Book(
            id=book_id,
            title=payload["title"],
            language=payload["language"],
            note=payload.get("note", ""),
            queries=tuple(payload["queries"]),
        )
    return books


def load_all(directory: Path = BOOKS) -> list[dict]:
    """Every question, ordered by book id and then by position in its file."""
    return [query
            for book_id in sorted(load_by_book(directory))
            for query in load_by_book(directory)[book_id].queries]


def covered_books(directory: Path = BOOKS) -> set[int]:
    return set(load_by_book(directory))
```

- [ ] **Step 4: Rodar os testes**

Rodar: `py -3.12 -m pytest tests/test_gold.py -q`
Esperado: `8 passed`.

- [ ] **Step 5: Tirar a releitura dupla de `load_all`**

`load_all` como escrito acima chama `load_by_book` duas vezes por livro — lê e valida a pasta inteira N+1 vezes. Substituir por:

```python
def load_all(directory: Path = BOOKS) -> list[dict]:
    """Every question, ordered by book id and then by position in its file."""
    books = load_by_book(directory)
    return [query for book_id in sorted(books) for query in books[book_id].queries]
```

- [ ] **Step 6: Rodar os testes de novo**

Rodar: `py -3.12 -m pytest tests/test_gold.py -q`
Esperado: `8 passed`.

- [ ] **Step 7: Commit**

```bash
git add tools/gold.py tests/test_gold.py
git commit -m "feat: a loader that refuses a gold set which would score wrong"
```

---

## Task 2: a migração, provada byte a byte

Converte as 85 perguntas para a pasta e aponta os quatro consumidores para o carregador. O teste de fidelidade é o que autoriza tudo o mais: sem ele não há como afirmar que as medições em `docs/medicoes/` continuam comparáveis.

**Files:**
- Create: `tests/gold/books/11.json`, `1656.json`, `22622.json`, `55752.json`
- Create: `tests/gold/_frozen_85.json`
- Create: `tests/test_gold_migration.py`
- Delete: `tests/gold/queries.json`
- Modify: `tools/evaluate.py` (constante `GOLD` e leitura em `main`)
- Modify: `tools/verify_gold.py` (`corpus_problems`, `anchor_problems`, `balance`, `main`)
- Modify: `tools/experiment_windows.py:250`
- Modify: `tests/test_gold_set.py`
- Modify: `tests/test_verify_gold.py` (call sites)

**Interfaces:**
- Consumes: `gold.load_all`, `gold.load_by_book`, `gold.covered_books`, `gold.KINDS` (Task 1).
- Produces:
  - `verify_gold.corpus_problems(covered: set[int], corpus: Corpus) -> list[Problem]`
  - `verify_gold.anchor_problems(queries: list[dict], corpus: Corpus) -> list[Problem]`
  - `verify_gold.balance(queries: list[dict]) -> str`

- [ ] **Step 1: Congelar o arquivo atual**

```bash
cp tests/gold/queries.json tests/gold/_frozen_85.json
```

Este arquivo nunca mais muda. Ele não é o gabarito — é a testemunha de como o gabarito era antes da migração.

- [ ] **Step 2: Escrever o teste de fidelidade, que ainda falha**

Criar `tests/test_gold_migration.py`:

```python
"""The migration from one file to one-file-per-book changed no question.

`tools/evaluate.py` caches a captured ranking under `id` + `question`, and
every measurement in `docs/medicoes/` was taken against these exact 85. A
question whose text drifted during the split would invalidate its cache
entry silently and stop being comparable with everything already measured.

Order is deliberately not compared: the loader sorts by book id, the old file
did not, and nothing downstream depends on the order (the cache is keyed by
id, and `evaluate.py` only prints a running index).
"""
from __future__ import annotations

import json
from pathlib import Path

import gold

FROZEN = Path(__file__).resolve().parents[1] / "tests" / "gold" / "_frozen_85.json"


def test_every_question_survived_the_split_unchanged() -> None:
    before = {q["id"]: q for q in json.loads(
        FROZEN.read_text(encoding="utf-8"))["queries"]}

    after = {q["id"]: q for q in gold.load_all()}

    assert after == before


def test_the_count_is_still_eighty_five() -> None:
    assert len(gold.load_all()) == 85


def test_the_four_books_are_covered() -> None:
    assert gold.covered_books() == {11, 1656, 22622, 55752}


def test_each_question_lives_in_the_book_its_anchor_names() -> None:
    """The split was mechanical because every one of the 85 anchors exactly one
    book. This pins that, so a future question with two anchors has to be
    filed deliberately rather than by accident."""
    for book_id, book in gold.load_by_book().items():
        for query in book.queries:
            assert query["anchor_books"] == [book_id], query["id"]
```

- [ ] **Step 3: Rodar para ver falhar**

Rodar: `py -3.12 -m pytest tests/test_gold_migration.py -q`
Esperado: FAIL — `tests/gold/books` não existe, então `gold.load_all()` levanta `FileNotFoundError` na coleta do diretório (ou devolve `[]` se o diretório for criado vazio). Qualquer um dos dois é a falha esperada.

- [ ] **Step 4: Gerar os quatro arquivos**

Rodar este script uma única vez. Ele não é código do projeto — não commitar o script, só a saída.

```bash
py -3.12 - <<'PY'
import json
from pathlib import Path

root = Path(".")
data = json.loads((root / "tests/gold/queries.json").read_text(encoding="utf-8"))
titles = data["corpus"]["titles"]
books = root / "tests/gold/books"
books.mkdir(parents=True, exist_ok=True)

# The old `titles` values carried "<title> — <lang>[, note]" in one string and
# were written with a mojibake dash. Split by hand rather than by parsing it.
meta = {
    11:    ("Alice's Adventures in Wonderland (Carroll)", "en", ""),
    1656:  ("Apology (Plato, tr. Jowett)", "en", ""),
    22622: ("Aves Migradoras (Fialho de Almeida)", "pt", "1890s orthography"),
    55752: ("Dom Casmurro (Machado de Assis)", "pt", "1899 orthography"),
}

grouped: dict[int, list[dict]] = {book_id: [] for book_id in meta}
for query in data["queries"]:
    anchors = query["anchor_books"]
    assert len(anchors) == 1, f"{query['id']} anchors {anchors}, split by hand"
    grouped[anchors[0]].append(query)

for book_id, queries in grouped.items():
    title, language, note = meta[book_id]
    payload = {"book": book_id, "title": title, "language": language,
               "queries": queries}
    if note:
        payload["note"] = note
    (books / f"{book_id}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8")
    print(f"{book_id}.json  {len(queries)} queries")
PY
```

Esperado na saída: `11.json 30`, `1656.json 18`, `22622.json 12`, `55752.json 25`.

- [ ] **Step 5: Rodar o teste de fidelidade**

Rodar: `py -3.12 -m pytest tests/test_gold_migration.py -q`
Esperado: `4 passed`.

Se `test_every_question_survived_the_split_unchanged` falhar, o diff dirá qual pergunta mudou. **Não "consertar" o teste** — consertar o script.

- [ ] **Step 6: Apontar `tools/evaluate.py` para o carregador**

Em `tools/evaluate.py`, remover a constante `GOLD` (linha 43) e importar o carregador junto dos outros imports pós-`sys.path`:

```python
import gold                                                           # noqa: E402
```

Em `main()`, trocar:

```python
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    queries = gold["queries"]
```

por:

```python
    queries = gold.load_all()
```

Atenção ao nome: a variável local se chamava `gold` e agora o módulo se chama `gold`. A variável some junto com a linha.

- [ ] **Step 7: Apontar `tools/experiment_windows.py` para o carregador**

Em `tools/experiment_windows.py`, junto do `import evaluate` (linha 53):

```python
import gold                                                           # noqa: E402
```

E na linha 250, trocar:

```python
    queries = json.loads(evaluate.GOLD.read_text(encoding="utf-8"))["queries"]
```

por:

```python
    queries = gold.load_all()
```

- [ ] **Step 8: Apontar `tools/verify_gold.py` para o carregador**

Três funções recebem `dict` hoje e passam a receber exatamente o que usam. Em `tools/verify_gold.py`:

Remover a constante `GOLD` (linha 22) e importar `gold` junto dos demais imports.

`corpus_problems` — a assinatura muda, a regra não:

```python
def corpus_problems(covered: set[int], corpus: Corpus) -> list[Problem]:
    """Whether the acervo holds the books the gold set was written against.

    Asymmetric on purpose. A covered book that is not ingested is an error: its
    questions cannot be answered and count as retrieval failures forever. An
    ingested book with no gold file is a warning: it is the work queue, and an
    acervo always runs ahead of its gold set.
    """
    present = corpus.books()
    problems: list[Problem] = []
    if missing := covered - present:
        problems.append(Problem(
            "", "corpus", "error",
            f"gold set covers {len(missing)} book(s) not ingested: "
            f"{', '.join(str(b) for b in sorted(missing))} - every question "
            f"about them misses for a reason that is not retrieval"))
    if uncovered := present - covered:
        problems.append(Problem(
            "", "corpus", "warning",
            f"{len(uncovered)} ingested book(s) have no gold file: "
            f"{', '.join(str(b) for b in sorted(uncovered))} - nothing measures "
            f"whether search serves them"))
    return problems
```

`anchor_problems` — trocar a primeira linha da assinatura e o laço:

```python
def anchor_problems(queries: list[dict], corpus: Corpus) -> list[Problem]:
    """Every broken or loose anchor in the gold set, in load order."""
    problems: list[Problem] = []
    for query in queries:
```

(o corpo do laço não muda)

`balance` — mesma troca:

```python
def balance(queries: list[dict]) -> str:
    """Counts per kind and per anchored book — a target to write against, never a failure."""
    kinds = collections.Counter(query["kind"] for query in queries)
```

(o resto do corpo não muda; a linha `queries = gold["queries"]` some)

`main` — a flag `--gold` apontava para um arquivo e passa a apontar para o diretório:

```python
    parser.add_argument("--books", type=Path, default=gold.BOOKS,
                        help="the gold set directory (one file per book)")
    parser.add_argument("--quiet", action="store_true",
                        help="problems only, no balance tables")
    args = parser.parse_args()

    queries = gold.load_all(args.books)
    covered = gold.covered_books(args.books)
    corpus = PostgresCorpus()
    problems = corpus_problems(covered, corpus) + anchor_problems(queries, corpus)
```

e mais abaixo:

```python
    if not args.quiet:
        print(f"\nBALANCE\n{'-' * 78}")
        print(balance(queries))
```

- [ ] **Step 9: Apontar `tests/test_gold_set.py` para o carregador**

Trocar o cabeçalho do módulo:

```python
import gold

QUERIES = gold.load_all()
```

(remover as linhas `GOLD = ...`, `DATA = ...`, `QUERIES = DATA["queries"]` e o `import json` / `from pathlib import Path` se ficarem sem uso)

Em `test_query_is_well_formed`, trocar `DATA["corpus"]["kinds"]` por `gold.KINDS`.

Em `test_structural_expectations_name_a_book_in_the_corpus`, trocar `set(DATA["corpus"]["books"])` por `gold.covered_books()`.

`test_ids_are_unique` fica: agora ele é redundante com o carregador, mas custa nada e documenta a regra no lugar onde alguém procuraria por ela.

- [ ] **Step 10: Acertar as chamadas em `tests/test_verify_gold.py`**

As chamadas passam `dict` e agora passam listas/conjuntos. Onde o teste montar um gabarito falso, trocar:

```python
    problems = anchor_problems({"queries": [query]}, corpus)
```

por:

```python
    problems = anchor_problems([query], corpus)
```

e, se houver chamada a `corpus_problems`, passar `{11, 1656}` em vez de `{"corpus": {"books": [...]}}`.

Rodar `py -3.12 -m pytest tests/test_verify_gold.py -q` e corrigir cada `TypeError`/`KeyError` que aparecer; nenhuma asserção muda de valor esperado.

- [ ] **Step 11: Remover o arquivo antigo**

```bash
git rm tests/gold/queries.json
```

- [ ] **Step 12: Rodar a suíte inteira**

Rodar: `py -3.12 -m pytest -q`
Esperado: `301 passed, 1 skipped` (289 do baseline + 8 do Task 1 + 4 do Task 2; nenhum teste é removido). O que **não** pode aparecer é qualquer `failed`.

- [ ] **Step 13: Verificar que o `verify_gold` roda de verdade**

Rodar: `py -3.12 tools/verify_gold.py`
Esperado: o bloco `WARNING` nomeia os 16 livros ingeridos sem gabarito, e a tabela `BALANCE` continua somando 85 perguntas.

- [ ] **Step 14: Commit**

```bash
git add tests/gold tools/gold.py tools/evaluate.py tools/verify_gold.py \
        tools/experiment_windows.py tests/test_gold_set.py \
        tests/test_verify_gold.py tests/test_gold_migration.py
git commit -m "refactor: the gold set becomes a directory, one file per book"
```

---

## Task 3: os três conjuntos e as contagens por livro

Só cálculo, nenhuma impressão e nenhum banco. É a task que decide o que o relatório pode afirmar.

**Files:**
- Create: `tools/by_book.py`
- Test: `tests/test_by_book.py`

**Interfaces:**
- Consumes: `gold.Book`, `gold.load_by_book` (Task 1).
- Produces:
  - `by_book.Coverage` — dataclass congelada com `measured: list[int]`, `uncovered: list[int]`, `orphaned: list[int]`, todas ordenadas.
  - `by_book.coverage(ingested: set[int], covered: set[int]) -> Coverage`
  - `by_book.Score` — dataclass congelada com `n: int`, `top1: int`, `top3: int`, `recall: int`, `mrr: float`.
  - `by_book.score(query_ids: list[str], ranks: dict[str, int | None]) -> Score`

- [ ] **Step 1: Escrever os testes que falham**

Criar `tests/test_by_book.py`:

```python
"""What the per-book report is allowed to claim.

Two decisions live here and nowhere else. First, a question belongs to the file
it is in, never to `anchor_books` — otherwise a question anchored to two books
would count twice and the per-book counts would not sum to the total. Second,
the report carries absolute counts, not only percentages: a book with 12
questions has a standard error near 14pp, and a bare percentage invites reading
noise as signal.
"""
from __future__ import annotations

import by_book


def test_coverage_splits_the_three_sets() -> None:
    result = by_book.coverage(ingested={11, 1656, 2680}, covered={11, 1656, 9999})

    assert result.measured == [11, 1656]
    assert result.uncovered == [2680]
    assert result.orphaned == [9999]


def test_coverage_sorts_every_set() -> None:
    result = by_book.coverage(ingested={2680, 11, 84}, covered=set())

    assert result.uncovered == [11, 84, 2680]


def test_score_counts_hits_rather_than_only_rates() -> None:
    ranks = {"a": 1, "b": 1, "c": 3, "d": 7, "e": None}

    result = by_book.score(["a", "b", "c", "d", "e"], ranks)

    assert result.n == 5
    assert result.top1 == 2
    assert result.top3 == 3
    assert result.recall == 4
    assert round(result.mrr, 3) == round((1 + 1 + 1 / 3 + 1 / 7) / 5, 3)


def test_score_of_a_book_with_no_questions_is_empty_not_a_crash() -> None:
    result = by_book.score([], {})

    assert result.n == 0
    assert result.mrr == 0.0


def test_score_ignores_ranks_belonging_to_other_books() -> None:
    """`ranks` is the whole run; a book scores only its own questions."""
    ranks = {"mine": 1, "theirs": 1}

    assert by_book.score(["mine"], ranks).n == 1
```

- [ ] **Step 2: Rodar para ver falhar**

Rodar: `py -3.12 -m pytest tests/test_by_book.py -q`
Esperado: FAIL na coleta, `ModuleNotFoundError: No module named 'by_book'`.

- [ ] **Step 3: Escrever o módulo**

Criar `tools/by_book.py`:

```python
"""The evaluation, cut by book.

`tools/evaluate.py` answers "does adding a method cost a hit?" over the whole
gold set. That average hides two things by construction: which book search
serves badly, and which ingested books nothing is measuring at all. This module
answers both.

It reports counts alongside rates on purpose. Per book the sample is small —
around 15 questions, a standard error near 12pp — which is enough to separate a
broken book from a healthy one and not enough to separate 80% from 85%. Showing
`7/12 (58%)` says that; showing `58%` does not.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Coverage:
    measured: list[int]   # ingested and covered by the gold set
    uncovered: list[int]  # ingested, no gold file — the work queue
    orphaned: list[int]   # gold file, not ingested — questions that cannot hit


def coverage(ingested: set[int], covered: set[int]) -> Coverage:
    return Coverage(
        measured=sorted(ingested & covered),
        uncovered=sorted(ingested - covered),
        orphaned=sorted(covered - ingested),
    )


@dataclass(frozen=True)
class Score:
    n: int
    top1: int
    top3: int
    recall: int
    mrr: float


def score(query_ids: list[str], ranks: dict[str, int | None]) -> Score:
    """One book's numbers, from the run's ranks restricted to its questions."""
    found = [ranks[qid] for qid in query_ids if ranks.get(qid)]
    total = len(query_ids)
    return Score(
        n=total,
        top1=sum(1 for rank in found if rank == 1),
        top3=sum(1 for rank in found if rank <= 3),
        recall=len(found),
        mrr=(sum(1 / rank for rank in found) / total) if total else 0.0,
    )
```

- [ ] **Step 4: Rodar os testes**

Rodar: `py -3.12 -m pytest tests/test_by_book.py -q`
Esperado: `5 passed`.

- [ ] **Step 5: Commit**

```bash
git add tools/by_book.py tests/test_by_book.py
git commit -m "feat: coverage sets and per-book counts for the evaluation"
```

---

## Task 4: qual configuração é a de produção

`CONFIGS` marca `{"name": "all", "production": True}`, mas o que embarca é `dense,lexical`. A flag é lida por ninguém — confirmado por `grep -rn "production" tools/`, onde o único leitor (`experiment_windows.py:222`) lê a `CONFIGS` de janelas, outra lista. Sem esta task, as duas primeiras seções do relatório nasceriam medindo a configuração errada.

**Files:**
- Modify: `tools/by_book.py`
- Modify: `tools/evaluate.py:59` (remover a flag)
- Test: `tests/test_by_book.py`

**Interfaces:**
- Consumes: `by_book.Score`, `by_book.coverage` (Task 3).
- Produces: `by_book.production_config(configs: list[dict], strategies: str) -> tuple[dict, str | None]` — a configuração e, quando houve fallback, a mensagem de aviso.

- [ ] **Step 1: Escrever os testes que falham**

Acrescentar a `tests/test_by_book.py`:

```python
CONFIGS = [
    {"name": "dense", "strategies": ["dense"]},
    {"name": "dense+lexical", "strategies": ["dense", "lexical"]},
    {"name": "all", "strategies": ["dense", "sparse", "lexical"]},
    {"name": "all+rerank", "strategies": ["dense", "sparse", "lexical"],
     "rerank": True},
]


def test_production_config_is_what_settings_say_ships() -> None:
    config, warning = by_book.production_config(CONFIGS, "dense,lexical")

    assert config["name"] == "dense+lexical"
    assert warning is None


def test_production_config_ignores_order_and_spacing() -> None:
    config, _ = by_book.production_config(CONFIGS, " lexical , dense ")

    assert config["name"] == "dense+lexical"


def test_production_config_refuses_an_entry_carrying_extra_stages() -> None:
    """`all+rerank` fans out the same strategies as `all` but is not what a
    plain `acervo search` runs."""
    config, _ = by_book.production_config(CONFIGS, "dense,sparse,lexical")

    assert config["name"] == "all"


def test_an_unenumerated_strategy_set_warns_and_falls_back() -> None:
    """Someone exported STRATEGIES with a set the ablation does not enumerate.
    Losing the section is not worth losing the whole evaluation run."""
    config, warning = by_book.production_config(CONFIGS, "dense,structural")

    assert config["name"] == "all"
    assert "dense,structural" in warning
```

- [ ] **Step 2: Rodar para ver falhar**

Rodar: `py -3.12 -m pytest tests/test_by_book.py -q`
Esperado: FAIL, `AttributeError: module 'by_book' has no attribute 'production_config'`.

- [ ] **Step 3: Implementar**

Acrescentar a `tools/by_book.py`:

```python
# A configuration that adds a stage on top of the same fan-out is not what a
# plain `acervo search` runs, so these keys disqualify an entry from being the
# production one even when its `strategies` match.
_EXTRA_STAGES = ("rerank", "weights", "sparse_floor", "rerank_floor")


def production_config(configs: list[dict],
                      strategies: str) -> tuple[dict, str | None]:
    """The enumerated configuration that matches what actually ships.

    Read from `settings().strategies` rather than a flag in `CONFIGS`, because
    a flag drifts: the one that used to live there marked `all` long after
    `dense,lexical` became the default.
    """
    wanted = {name.strip() for name in strategies.split(",") if name.strip()}
    for config in configs:
        if set(config["strategies"]) != wanted:
            continue
        if any(key in config for key in _EXTRA_STAGES):
            continue
        return config, None

    widest = max(configs, key=lambda c: len(c["strategies"]))
    return widest, (
        f"STRATEGIES is {strategies!r}, which the ablation does not enumerate; "
        f"the per-book sections below measure {widest['name']!r} instead")
```

- [ ] **Step 4: Remover a flag morta**

Em `tools/evaluate.py`, linhas 58-59, trocar:

```python
    {"name": "all",              "strategies": ["dense", "sparse", "lexical"],
     "production": True},
```

por:

```python
    {"name": "all",              "strategies": ["dense", "sparse", "lexical"]},
```

- [ ] **Step 5: Rodar os testes**

Rodar: `py -3.12 -m pytest tests/test_by_book.py -q`
Esperado: `9 passed`.

- [ ] **Step 6: Confirmar que a flag não deixou órfão**

Rodar: `grep -rn "get(\"production\")\|\[\"production\"\]" tools/ tests/`
Esperado: apenas `tools/experiment_windows.py:222`, que lê a `CONFIGS` de janelas do próprio módulo. Se aparecer qualquer leitor apontando para `evaluate.CONFIGS`, pare e reporte.

- [ ] **Step 7: Commit**

```bash
git add tools/by_book.py tools/evaluate.py tests/test_by_book.py
git commit -m "fix: the production config comes from settings, not a stale flag"
```

---

## Task 5: as três seções, impressas

**Files:**
- Modify: `tools/by_book.py`
- Modify: `tools/evaluate.py` (`main`, e a chamada depois de `report`)
- Test: `tests/test_by_book.py`

**Interfaces:**
- Consumes: `by_book.coverage`, `by_book.score`, `by_book.production_config` (Tasks 3 e 4); `gold.load_by_book` (Task 1); `evaluate.CONFIGS`.
- Produces:
  - `by_book.ingested_books() -> dict[int, str]` — id para título, do Postgres.
  - `by_book.render(books, ingested, results, configs, strategies, only=None) -> str`

- [ ] **Step 1: Escrever os testes que falham**

Acrescentar a `tests/test_by_book.py`:

```python
import gold


def a_book(book_id: int, title: str, queries: list[dict]) -> gold.Book:
    return gold.Book(id=book_id, title=title, language="en", note="",
                     queries=tuple(queries))


def a_query(query_id: str, kind: str = "phrase") -> dict:
    return {"id": query_id, "kind": kind, "question": "q",
            "expect": {"contains": "x"}, "anchor_books": [11]}


def test_render_names_the_ingested_books_nobody_measures() -> None:
    books = {11: a_book(11, "Alice", [a_query("a")])}
    ingested = {11: "Alice", 2680: "Meditations"}
    results = {"dense+lexical": {"a": 1}}

    output = by_book.render(books, ingested, results, CONFIGS, "dense,lexical")

    assert "2680" in output
    assert "Meditations" in output
    assert "sem cobertura" in output


def test_render_shows_counts_beside_the_rate() -> None:
    books = {11: a_book(11, "Alice", [a_query("a"), a_query("b")])}
    results = {"dense+lexical": {"a": 1, "b": 4}}

    output = by_book.render(books, {11: "Alice"}, results, CONFIGS,
                            "dense,lexical")

    assert "1 (50%)" in output


def test_render_warns_when_a_covered_book_is_not_ingested() -> None:
    books = {9999: a_book(9999, "Gone", [a_query("a")])}
    results = {"dense+lexical": {"a": None}}

    output = by_book.render(books, {11: "Alice"}, results, CONFIGS,
                            "dense,lexical")

    assert "9999" in output
    assert "gabarito órfão" in output


def test_render_restricted_to_one_book_leaves_the_others_out() -> None:
    books = {11: a_book(11, "Alice", [a_query("a")]),
             1656: a_book(1656, "Apology", [a_query("b")])}
    results = {"dense+lexical": {"a": 1, "b": 1}}

    output = by_book.render(books, {11: "Alice", 1656: "Apology"}, results,
                            CONFIGS, "dense,lexical", only=[1656])

    assert "Apology" in output
    assert "Alice" not in output


def test_a_kind_the_book_has_no_questions_for_renders_as_a_dash() -> None:
    """A dash means the book has none of that kind; `0/2` means it has two and
    misses both. Collapsing them would hide the difference that matters."""
    books = {11: a_book(11, "Alice", [a_query("a", kind="phrase")])}
    results = {"dense+lexical": {"a": 1}}

    output = by_book.render(books, {11: "Alice"}, results, CONFIGS,
                            "dense,lexical")
    row = next(line for line in output.splitlines()
               if line.startswith("11 ") and "—" in line)

    assert "—" in row
```

- [ ] **Step 2: Rodar para ver falhar**

Rodar: `py -3.12 -m pytest tests/test_by_book.py -q`
Esperado: FAIL, `AttributeError: module 'by_book' has no attribute 'render'`.

- [ ] **Step 3: Implementar a renderização**

Acrescentar a `tools/by_book.py` (o `import gold` vai no topo do módulo):

```python
def ingested_books() -> dict[int, str]:
    """Every book in the acervo, by id — including the ones nothing measures."""
    from infrastructure.persistence.postgres.connection import connect

    with connect() as connection, connection.cursor() as cursor:
        cursor.execute("select id, title from book order by id")
        return {book_id: title for book_id, title in cursor.fetchall()}


def _label(book_id: int, title: str, width: int = 22) -> str:
    text = f"{book_id} {title}"
    return text[:width]


def _rate(hits: int, total: int) -> str:
    return f"{hits:>2} ({hits / total:.0%})" if total else "—"


def render(books: dict[int, gold.Book],
           ingested: dict[int, str],
           results: dict[str, dict[str, int | None]],
           configs: list[dict],
           strategies: str,
           only: list[int] | None = None) -> str:
    """The three per-book sections, as one block of text."""
    config, warning = production_config(configs, strategies)
    ranks = results[config["name"]]
    sets = coverage(set(ingested), set(books))

    wanted = set(only) if only else None
    def keep(book_id: int) -> bool:
        return wanted is None or book_id in wanted

    # A book file with no questions has nothing to divide by; it reads as
    # uncovered, which is what it is.
    measured = [b for b in sets.measured if keep(b) and books[b].queries]
    lines: list[str] = []
    if warning:
        lines += [f"  ! {warning}", ""]

    # ---- section 1: one line per book
    lines += ["=" * 78,
              f"BY BOOK  (config: {config['name']} · "
              f"{len(measured)} measured, {len(sets.uncovered)} uncovered)",
              "=" * 78,
              f"{'book':<24}{'n':>4}{'top-1':>11}{'top-3':>11}"
              f"{'rec@8':>11}{'MRR':>8}"]
    for book_id in measured:
        book = books[book_id]
        result = score([q["id"] for q in book.queries], ranks)
        lines.append(
            f"{_label(book_id, ingested[book_id]):<24}{result.n:>4}"
            f"{_rate(result.top1, result.n):>11}"
            f"{_rate(result.top3, result.n):>11}"
            f"{_rate(result.recall, result.n):>11}"
            f"{result.mrr:>8.3f}")
    for book_id in sets.uncovered:
        if keep(book_id):
            lines.append(f"{_label(book_id, ingested[book_id]):<24}"
                         f"{'—':>4}   sem cobertura")
    for book_id in sets.orphaned:
        if keep(book_id):
            lines.append(f"{_label(book_id, books[book_id].title):<24}"
                         f"{'—':>4}   gabarito órfão — livro não ingerido")

    # ---- section 2: book x kind, top-1
    kinds = sorted(gold.KINDS)
    lines += ["", "=" * 78,
              f"BY BOOK x KIND  (top-1, config: {config['name']})",
              "=" * 78,
              f"{'book':<24}" + "".join(f"{k[:13]:>15}" for k in kinds)]
    for book_id in measured:
        book = books[book_id]
        cells = ""
        for kind in kinds:
            ids = [q["id"] for q in book.queries if q["kind"] == kind]
            if not ids:
                cells += f"{'—':>15}"
            else:
                hits = sum(1 for qid in ids if ranks.get(qid) == 1)
                cells += f"{f'{hits}/{len(ids)}':>15}"
        lines.append(f"{_label(book_id, ingested[book_id]):<24}{cells}")

    # ---- section 3: the whole ablation, per book
    lines += ["", "=" * 78, "ABLATION BY BOOK", "=" * 78]
    for book_id in measured:
        book = books[book_id]
        ids = [q["id"] for q in book.queries]
        lines += ["", f"{_label(book_id, ingested[book_id], 40)}  n={len(ids)}",
                  f"  {'config':<18}{'top-1':>8}{'top-3':>8}"
                  f"{'rec@8':>8}{'MRR':>8}"]
        for name, config_ranks in results.items():
            result = score(ids, config_ranks)
            lines.append(
                f"  {name:<18}{result.top1 / result.n:>7.0%}"
                f"{result.top3 / result.n:>8.0%}"
                f"{result.recall / result.n:>8.0%}"
                f"{result.mrr:>8.3f}")

    return "\n".join(lines)
```

- [ ] **Step 4: Rodar os testes**

Rodar: `py -3.12 -m pytest tests/test_by_book.py -q`
Esperado: `14 passed`.

- [ ] **Step 5: Ligar no `evaluate.py`**

Em `tools/evaluate.py`, no bloco de imports pós-`sys.path`:

```python
import by_book                                                        # noqa: E402
```

Em `main()`, acrescentar a flag junto das outras:

```python
    parser.add_argument("--book", type=int, action="append", default=None,
                        help="restrict the per-book sections to this book "
                             "(repeatable)")
```

E depois da chamada `report(results, queries, configs)`:

```python
    print("\n" + by_book.render(
        gold.load_by_book(), by_book.ingested_books(), results, configs,
        settings().strategies, only=args.book))
```

`settings` já está importado no topo do módulo (`from infrastructure.config.settings import settings`).

- [ ] **Step 6: Rodar a suíte inteira**

Rodar: `py -3.12 -m pytest -q`
Esperado: nenhum `failed`.

- [ ] **Step 7: Ver o relatório de verdade**

Rodar: `py -3.12 tools/evaluate.py`
Esperado: as três seções aparecem depois de `DEGRADATION`. `BY BOOK` lista 4 livros medidos e 16 com `sem cobertura`. Nenhuma linha de `gabarito órfão`.

Conferir à mão: a soma dos `n` das 4 linhas medidas é **85**. Se não for, uma pergunta está sendo contada duas vezes ou nenhuma.

- [ ] **Step 8: Commit**

```bash
git add tools/by_book.py tools/evaluate.py tests/test_by_book.py
git commit -m "feat: report the evaluation cut by book, and name what nobody measures"
```

---

## Task 6: documentação

**Files:**
- Modify: `CLAUDE.md`
- Modify: `docs/COMANDOS.md`
- Modify: `docs/busca_semantica.md`

- [ ] **Step 1: Achar o que ficou desatualizado**

Rodar: `grep -rn "queries.json\|85 quest\|85 perguntas\|gold" CLAUDE.md docs/COMANDOS.md docs/busca_semantica.md`

Cada ocorrência que cite `tests/gold/queries.json` ou "85 perguntas sobre os quatro livros" descreve um arquivo que não existe mais.

- [ ] **Step 2: Atualizar `CLAUDE.md`**

Na seção do harness de avaliação, trocar a descrição do gabarito por:

```markdown
Gabarito: `tests/gold/books/<id>.json`, **um arquivo por livro**, carregado por
`tools/gold.py` — o único módulo que sabe ler a pasta. Hoje 85 perguntas sobre
4 livros (11, 1656, 22622, 55752), tagueadas `phrase`, `phrase_stopword`,
`rare_term`, `spelling_drift`, `thematic_native` e `thematic_cross`.

A cobertura é **derivada dos arquivos que existem**, não declarada: um livro
ingerido sem arquivo aparece no relatório como `sem cobertura`, e um arquivo
sem livro ingerido é erro no `verify_gold.py`. O acervo corre na frente do
gabarito por construção — em 2026-08-19 são 20 livros ingeridos e 4 cobertos.

O relatório termina com três seções recortadas por livro: `BY BOOK`,
`BY BOOK x KIND` e `ABLATION BY BOOK`. As duas primeiras medem a configuração
que embarca, lida de `settings().strategies`. `--book <id>` restringe as três.
Por livro o n é pequeno (~15 perguntas, ±12pp): serve para achar um livro
quebrado, não para ajuste fino.
```

- [ ] **Step 3: Atualizar `docs/COMANDOS.md` e `docs/busca_semantica.md`**

Trocar toda menção a `tests/gold/queries.json` por `tests/gold/books/`. Acrescentar `--book <id>` à referência de flags de `tools/evaluate.py`.

- [ ] **Step 4: Marcar a spec de 2026-08-03 como parcialmente superseded**

Acrescentar logo abaixo do título de `docs/superpowers/specs/2026-08-03-gabarito-ampliado-design.md`:

```markdown
> **Parcialmente superseded** por `2026-08-19-gabarito-por-livro-design.md`
> (§8 daquela spec detalha o que ficou de pé). §4 e §6.2 desta foram
> substituídos; §5 foi implementada e depois alterada; §6.1 e o objetivo de
> 200 perguntas continuam válidos, agora perseguidos um livro por vez.
```

Não editar mais nada naquele arquivo: ele é registro do que se pensou em 2026-08-03.

- [ ] **Step 5: Conferir que nada sobrou**

Rodar: `grep -rn "queries.json" . --include=*.md --include=*.py`
Esperado: nenhuma ocorrência fora de `docs/superpowers/` (specs e planos são registro histórico e ficam como estão).

- [ ] **Step 6: Commit**

```bash
git add CLAUDE.md docs/COMANDOS.md docs/busca_semantica.md \
        docs/superpowers/specs/2026-08-03-gabarito-ampliado-design.md
git commit -m "docs: the gold set is a directory, and the report cuts by book"
```

---

## Task 7: o primeiro livro novo, ponta a ponta

Prova que o fluxo de autoria de §4 da spec funciona, e transforma a seção `sem cobertura` de 16 livros em 15. **Meditations (2680)**, 184 fragmentos indexáveis, inglês — escolhido por ser prosa filosófica em inglês, o que exercita `thematic_cross` contra as perguntas em português sem depender de grafia de época.

**Files:**
- Create: `tests/gold/books/2680.json`

- [ ] **Step 1: Ler o livro no acervo, não na internet**

```bash
py -3.12 -c "
import sys; sys.path.insert(0, 'src')
from infrastructure.persistence.postgres.connection import connect
with connect() as c, c.cursor() as cur:
    cur.execute('''select d.title, f.path, left(f.text, 400)
                   from fragment f join division d on d.id = f.division_id
                   where f.book_id = 2680 and f.indexable
                   order by f.path limit 40''')
    for title, path, text in cur.fetchall():
        print(f'--- {path} [{title}] ---'); print(text); print()
"
```

Ler o suficiente para escolher as âncoras. Repetir com `offset` para cobrir o livro inteiro, não só o começo.

- [ ] **Step 2: Escrever as 15 perguntas**

Criar `tests/gold/books/2680.json` seguindo a distribuição de §4.2 da spec:

| kind | quantas |
|---|---|
| `phrase` | 3 |
| `phrase_stopword` | 2 |
| `rare_term` | 2 |
| `thematic_native` | 5 |
| `thematic_cross` | 3 |

`spelling_drift` fica de fora: só existe em livro de grafia de época, e Meditations é tradução inglesa moderna.

Formato, com `id` na convenção nova `<kind-abrev>-2680-<slug>`:

```json
{
  "book": 2680,
  "title": "Meditations (Marcus Aurelius, tr. Long)",
  "language": "en",
  "queries": [
    {
      "id": "ph-2680-<slug>",
      "kind": "phrase",
      "question": "<a frase, copiada do corpus>",
      "expect": { "contains": "<a mesma frase, copiada do corpus>" },
      "anchor_books": [2680],
      "source": "hand"
    }
  ]
}
```

Regras de higiene, de §4.3 da spec:

- Todo `contains` é **copiado** da saída do Step 1, nunca digitado. Digitar reintroduz a grafia de hoje e a pergunta vira impossível em silêncio.
- `thematic_cross` é perguntada em **português** sobre um livro em inglês, e não pode ser respondível por casamento literal.
- `rare_term` é um token de baixa frequência — conferir com `books_containing` no Step 4 que ele não ocorre em livro nenhum além do 2680.
- Sem `baseline`: essa chave marca as 85 originais e só elas.

- [ ] **Step 3: Rodar os testes de forma**

Rodar: `py -3.12 -m pytest tests/test_gold.py tests/test_gold_set.py tests/test_gold_migration.py -q`
Esperado: tudo passa. `test_gold_migration.py` continua verde porque compara por `id` e as perguntas novas não estão no arquivo congelado — se ele falhar, uma pergunta nova reusou um `id` antigo.

- [ ] **Step 4: Verificar as âncoras contra o corpus**

Rodar: `py -3.12 tools/verify_gold.py`
Esperado: **zero ERROR**. Um `literal not found` significa que a frase foi digitada em vez de copiada. Um `literal occurs in N books` num `rare_term` significa que o termo não é raro — trocar a pergunta.

O bloco WARNING deve agora listar 15 livros sem gabarito, não 16.

- [ ] **Step 5: Medir**

Rodar: `py -3.12 tools/evaluate.py`

Isto captura 15 perguntas novas contra os stores (carrega o BGE-M3, alguns minutos). As 85 antigas vêm do cache — a menos que o corpus tenha mudado desde a última captura, caso em que tudo recaptura, o que é correto e não é problema deste plano.

Esperado: `BY BOOK` mostra 5 livros medidos e a soma dos `n` é 100.

- [ ] **Step 6: Registrar a medição**

Criar `docs/medicoes/2026-08-19-por-livro.txt` com a saída completa das três seções novas, precedida de um parágrafo dizendo o que a leitura mostra: qual livro é o pior, em que `kind` ele falha, e se a ablação por livro discorda da ablação geral em algum livro.

Esse último ponto é o que justifica a seção 3 existir. Se `sparse` ajudar num livro e atrapalhar noutro, é aqui que aparece pela primeira vez.

- [ ] **Step 7: Commit**

```bash
git add tests/gold/books/2680.json docs/medicoes/2026-08-19-por-livro.txt
git commit -m "test: gold questions for Meditations, and the first per-book measurement"
```

---

## Notas para quem executa

- **Nunca edite as 85 perguntas.** Se um teste reclamar do texto de uma delas, o teste está certo e a mudança está errada. `tests/gold/_frozen_85.json` é a testemunha e também não muda.
- **`--refresh` não é remédio.** Nenhuma task deste plano muda heurística de recuperação; se o cache invalidar, foi porque o corpus mudou, e recapturar é o comportamento correto.
- **A ordem das tasks 1 e 2 importa.** O carregador é testado contra fixtures justamente para que a migração possa ser revisada como uma mudança de dados, não de código.
- **Task 4 antes da 5.** Renderizar primeiro e só depois descobrir qual é a configuração de produção significaria imprimir números da configuração errada e ter que reler tudo.
- **Se `py -3.12 tools/evaluate.py` pedir para carregar o BGE-M3 em qualquer task que não seja a 7**, algo invalidou o cache. Pare e investigue antes de deixar rodar: a causa provável é uma pergunta cujo texto mudou, que é exatamente o que o plano proíbe.
