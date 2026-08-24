# Gabarito gerado — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `python tools/generate_gold.py <book_id>` anexa perguntas `phrase`, `phrase_stopword` e `rare_term` a `tests/gold/books/<id>.json`, extraídas do texto que o Postgres já guarda, sem nenhum modelo generativo.

**Architecture:** Um script em `tools/`, no molde de `verify_gold.py`: lê fragmentos por `FragmentRepository.for_book`, extrai candidatos literais, e filtra cada um por `books_containing(candidato) == {book_id}` — a mesma função que o verificador usa, o que torna impossível gerar uma âncora que `verify_gold.py` reprovaria. O divisor de sentenças sai de dentro de `SliceWindows` e vira função pura em `domain/chunking/sentences.py`.

**Tech Stack:** Python 3.12, psycopg 3, pytest. Postgres 18.6 com `unaccent` e `pg_trgm`.

**Spec:** `docs/superpowers/specs/2026-08-24-gabarito-gerado-design.md`

## Global Constraints

- Identificadores, docstrings e comentários em **inglês**. Prosa em documentação, em português.
- `domain/` importa só stdlib. Verificado por `tests/test_dependency_rule.py`.
- `tools/` insere `ROOT / "src"` em `sys.path` antes de importar do projeto — padrão de `tools/evaluate.py:35-36`.
- Um `id` duplicado no gabarito derruba `tools/gold.py::load_by_book` com `GoldError`. Todo id gerado tem de ser único no diretório inteiro, não só no arquivo.
- Perguntas geradas levam `"source": "generated"` e **nunca** `"baseline": true`.
- Faixa de sentença: 5 a 16 palavras. Corte de stopword: `lexemas/palavras <= 0.35` é `phrase_stopword`, acima é `phrase`.
- Padrões da CLI: `--phrase 4 --phrase-stopword 3 --rare-term 3`.

---

### Task 1: `split_sentences` como função pura de domínio

Tira a divisão de sentenças de dentro de `SliceWindows` para que `tools/` possa usá-la sem tocar em membro privado de um caso de uso.

**Files:**
- Create: `src/domain/chunking/sentences.py`
- Modify: `src/application/chunking/slice_windows.py` (remove `_sentences`, passa a delegar)
- Test: `tests/test_sentences.py`

**Interfaces:**
- Produces: `domain.chunking.sentences.split_sentences(text: str) -> list[str]`

- [ ] **Step 1: Write the failing test**

Cria `tests/test_sentences.py`:

```python
"""The sentence boundary, pinned where two callers now share it.

`SliceWindows` slices windows for the embedder and `tools/generate_gold.py`
extracts literal questions from the same prose. A change to the boundary moves
both, so it is pinned here rather than inside either one.
"""
from __future__ import annotations

from application.chunking.slice_windows import SliceWindows
from domain.chunking.chunking_policy import WindowPolicy
from domain.chunking.sentences import split_sentences


def test_splits_on_sentence_final_punctuation() -> None:
    assert split_sentences("One. Two! Three?") == ["One.", "Two!", "Three?"]


def test_keeps_every_character() -> None:
    """No text may be dropped: a window is built by joining these back."""
    text = "The King and Queen were seated.  A great crowd assembled about them!"

    assert " ".join(split_sentences(text)) == " ".join(text.split())


def test_empty_text_yields_nothing() -> None:
    assert split_sentences("") == []
    assert split_sentences("   ") == []


def test_an_abbreviation_makes_an_extra_boundary() -> None:
    """Known cost of the simple heuristic, pinned so it is not mistaken for a
    regression later — `generate_gold` filters these out on its own side."""
    assert split_sentences("A dinner at Mr. Taylor's house.") == [
        "A dinner at Mr.", "Taylor's house."]


def test_slice_windows_uses_the_same_boundary() -> None:
    """The refactor must not move a single window edge."""
    text = ("The King and Queen of Hearts were seated upon their throne. "
            "A great crowd was assembled about them. "
            "The Knave was standing before them, in chains.")

    windows = SliceWindows(WindowPolicy(target=12, overlap_sentences=0))(text)

    assert [w.text for w in windows] == [
        " ".join(group) for group in (
            split_sentences(text)[0:1], split_sentences(text)[1:2],
            split_sentences(text)[2:3])
    ]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_sentences.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'domain.chunking.sentences'`

- [ ] **Step 3: Create the pure function**

Cria `src/domain/chunking/sentences.py`:

```python
"""Sentence boundaries in a fragment's prose. Pure function, stdlib only.

Two callers must agree on this: `application.chunking.SliceWindows` cuts the
windows the embedder sees, and `tools/generate_gold.py` lifts literal questions
out of the same prose. A boundary that moved in one and not the other would let
a generated gold question name a string no window ever carries.
"""
from __future__ import annotations

import re

_BOUNDARY = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    """Sentence boundary: .!? followed by whitespace.

    Deliberately simple heuristic. Abbreviation ("Mr. Smith") generates an
    extra boundary — the cost is a slightly smaller window, never lost text,
    because no character is discarded along the way.
    """
    parts = _BOUNDARY.split((text or "").strip())
    return [part for part in parts if part]
```

- [ ] **Step 4: Make `SliceWindows` delegate**

Em `src/application/chunking/slice_windows.py`: apaga o método `_sentences` inteiro (linhas 47-55), troca a linha 16 e ajusta os imports.

Import, junto dos outros `domain.chunking`:

```python
from domain.chunking.sentences import split_sentences
```

Linha 16 vira:

```python
        sentences = split_sentences(text)
```

O `import re` no topo do arquivo fica sem uso — remove.

- [ ] **Step 5: Run the tests**

Run: `.venv/Scripts/python.exe -m pytest tests/test_sentences.py tests/test_windows.py tests/test_store_vectors.py tests/test_dependency_rule.py -v`
Expected: PASS. `test_windows.py` é a rede de segurança do refactor — 12 testes que fixam o fatiamento de janelas e não podem mudar.

- [ ] **Step 6: Commit**

```bash
git add src/domain/chunking/sentences.py src/application/chunking/slice_windows.py tests/test_sentences.py
git commit -m "refactor: the sentence boundary becomes a domain function two callers share"
```

---

### Task 2: Extração de candidatos, sem banco

Toda a lógica de escolha em funções puras, testáveis sem Postgres. Nada aqui fala com banco: recebe fragmentos e devolve strings.

**Files:**
- Create: `tools/gold_candidates.py`
- Test: `tests/test_gold_candidates.py`

**Interfaces:**
- Consumes: `domain.chunking.sentences.split_sentences` (Task 1)
- Produces:
  - `gold_candidates.usable(fragments: list[Fragment]) -> list[Fragment]`
  - `gold_candidates.sentence_candidates(fragments: list[Fragment]) -> list[str]`
  - `gold_candidates.term_candidates(fragments: list[Fragment]) -> list[str]`
  - `gold_candidates.spread(items: list[str], n: int) -> list[str]`
  - `gold_candidates.MIN_WORDS = 5`, `MAX_WORDS = 16`, `MIN_TERM_LENGTH = 6`

- [ ] **Step 1: Write the failing test**

Cria `tests/test_gold_candidates.py`:

```python
"""Choosing what becomes a gold question, without a database.

Correctness of a generated anchor is guaranteed elsewhere (the corpus filter in
tools/generate_gold.py). What is pinned here is QUALITY: the prototype that
preceded this code offered "The Walter Scott Publishing Co., Ltd." and "With an
Introduction by W." as the first two questions for On Liberty. Each test below
is one of those failures.
"""
from __future__ import annotations

import gold_candidates

from domain.chunking.fragment import Fragment


def _fragment(text: str, role: str = "content", order: int = 0,
              indexable: bool = True) -> Fragment:
    return Fragment(
        book_id=34901, path=f"1.f{order}", work_key="on-liberty|mill",
        global_order=order, text=text, role=role, indexable=indexable,
        word_count=len(text.split()),
    )


def test_a_sentence_shorter_than_the_band_is_rejected() -> None:
    fragments = [_fragment("Too short here.")]

    assert gold_candidates.sentence_candidates(fragments) == []


def test_a_sentence_longer_than_the_band_is_rejected() -> None:
    long_text = " ".join(["word"] * 20) + "."
    fragments = [_fragment(long_text)]

    assert gold_candidates.sentence_candidates(fragments) == []


def test_the_final_punctuation_is_stripped() -> None:
    """Hand-written questions carry no trailing period, and the string stays a
    literal substring of the corpus either way."""
    fragments = [_fragment("The individual has no chance against the social organism.")]

    assert gold_candidates.sentence_candidates(fragments) == [
        "The individual has no chance against the social organism"]


def test_front_matter_is_not_a_source_of_questions() -> None:
    """`role` separates the book from the publisher's title page and the
    editor's introduction."""
    fragments = [
        _fragment("The Walter Scott Publishing Company sells this.", role="title_page"),
        _fragment("Mill was born on the twentieth of May in the year.", role="introduction"),
        _fragment("The individual has no chance against the social organism.", role="content"),
    ]

    assert gold_candidates.sentence_candidates(fragments) == [
        "The individual has no chance against the social organism"]


def test_a_non_indexable_fragment_is_not_a_source_of_questions() -> None:
    """Search never sees it, so a question anchored there can never be hit."""
    fragments = [_fragment("The individual has no chance against it.", indexable=False)]

    assert gold_candidates.sentence_candidates(fragments) == []


def test_a_sentence_truncated_by_an_abbreviation_is_rejected() -> None:
    """`split_sentences` breaks at 'Mr.', leaving a fragment nobody would search."""
    fragments = [_fragment("Mill was introduced to her at a dinner-party at Mr. "
                            "Taylor's house, where others were also present.")]

    candidates = gold_candidates.sentence_candidates(fragments)

    assert not any(c.endswith("Mr") for c in candidates)


def test_a_sentence_ending_in_a_single_initial_is_rejected() -> None:
    fragments = [_fragment("There were present, amongst several others, Roebuck and W. "
                            "Fox arrived later with Miss Harriet Martineau also.")]

    candidates = gold_candidates.sentence_candidates(fragments)

    assert not any(c.endswith(" W") for c in candidates)


def test_candidates_keep_reading_order() -> None:
    fragments = [
        _fragment("The very first sentence of the whole book here.", order=0),
        _fragment("The very last sentence of the whole book here.", order=1),
    ]

    assert gold_candidates.sentence_candidates(fragments) == [
        "The very first sentence of the whole book here",
        "The very last sentence of the whole book here",
    ]


def test_spread_samples_across_the_whole_range_not_the_start() -> None:
    """Taking the first n concentrates every question in the opening pages."""
    items = [str(i) for i in range(100)]

    assert gold_candidates.spread(items, 4) == ["12", "37", "62", "87"]


def test_spread_returns_everything_when_asked_for_more_than_exists() -> None:
    assert gold_candidates.spread(["a", "b"], 5) == ["a", "b"]


def test_spread_of_nothing_is_nothing() -> None:
    assert gold_candidates.spread([], 3) == []


def test_a_term_shorter_than_the_minimum_is_rejected() -> None:
    fragments = [_fragment("The cat sat upon the mat and slept all day.")]

    assert gold_candidates.term_candidates(fragments) == []


def test_terms_come_back_rarest_first() -> None:
    """`Carnuntum` appearing once beats a word appearing throughout the book."""
    fragments = [_fragment("Carnuntum appears once. Frequent frequent frequent frequent.")]

    assert gold_candidates.term_candidates(fragments)[0] == "Carnuntum"


def test_a_term_keeps_the_surface_form() -> None:
    """`Gryphon`, never `gryphon` — the gold set carries what the page carries."""
    fragments = [_fragment("The Gryphon spoke to Alice about the lobster dance.")]

    assert "Gryphon" in gold_candidates.term_candidates(fragments)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_candidates.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'gold_candidates'`

- [ ] **Step 3: Write the implementation**

Cria `tools/gold_candidates.py`:

```python
"""Choosing which literals from a book could become gold questions.

Pure selection, no database: it takes fragments and returns strings. Whether a
string is a VALID anchor is decided in `generate_gold.py`, against the corpus.
What is decided here is whether it is a question worth asking at all.

Every rule below is a failure the first prototype produced against On Liberty
(34901), where the opening candidates were the publisher's imprint and the
editor's introduction rather than a word Mill wrote.
"""
from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from domain.chunking.fragment import Fragment          # noqa: E402
from domain.chunking.sentences import split_sentences  # noqa: E402

# The band the hand-written questions occupy. The shortest in use is "the
# unexamined life is not worth living" at 7 words; the ceiling keeps a question
# from being a paragraph.
MIN_WORDS = 5
MAX_WORDS = 16

# Below this a token is too common to be rare anywhere. The real examples —
# Carnuntum, Matacavallos, Aeantodorus — are all well above it.
MIN_TERM_LENGTH = 6

_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
_SENTENCE_FINAL = ".!?"


def usable(fragments: list[Fragment]) -> list[Fragment]:
    """The fragments a question may be drawn from, in reading order.

    `indexable` because search never returns anything else — a question
    anchored outside it could never be hit. `role` because the title page and
    the editor's introduction are not the book.
    """
    return sorted(
        (f for f in fragments if f.indexable and f.role == "content"),
        key=lambda f: f.global_order,
    )


def _truncated_by_abbreviation(sentence: str) -> bool:
    """Whether the boundary fell inside 'Mr. Taylor' rather than after a stop.

    `split_sentences` breaks at any '.' followed by space, so an abbreviation
    or an initial ends a "sentence" that reads as a fragment. A short final
    word starting with a capital is what those all have in common, and it costs
    no list of abbreviations to spot.
    """
    words = sentence.rstrip(_SENTENCE_FINAL).split()
    if not words:
        return True
    last = words[-1]
    return len(last) <= 3 and last[:1].isupper()


def sentence_candidates(fragments: list[Fragment]) -> list[str]:
    """Every sentence that could be a question, in reading order, unpunctuated."""
    candidates: list[str] = []
    for fragment in usable(fragments):
        for sentence in split_sentences(fragment.text):
            sentence = sentence.strip()
            if not MIN_WORDS <= len(sentence.split()) <= MAX_WORDS:
                continue
            if _truncated_by_abbreviation(sentence):
                continue
            # Stripped of its full stop to match the hand-written style, and
            # still a literal substring of the fragment either way.
            candidates.append(sentence.rstrip(_SENTENCE_FINAL).strip())
    return candidates


def term_candidates(fragments: list[Fragment]) -> list[str]:
    """Tokens of the book, rarest first, in the surface form the page carries.

    Rarity inside the book is only a pre-filter; what makes a term a good
    question is being absent from every OTHER book, and that is a corpus
    question `generate_gold.py` asks next.
    """
    counts: collections.Counter[str] = collections.Counter()
    for fragment in usable(fragments):
        for token in _WORD.findall(fragment.text):
            if len(token) >= MIN_TERM_LENGTH:
                counts[token] += 1
    return [term for term, _ in sorted(counts.items(), key=lambda p: (p[1], p[0]))]


def spread(items: list[str], n: int) -> list[str]:
    """`n` items sampled across the whole list, never the first `n`.

    Taking from the front concentrates every question in the opening pages,
    which is where a book keeps its dedication and its preface. Midpoints of n
    equal bands avoid both ends.
    """
    if n <= 0 or not items:
        return []
    if len(items) <= n:
        return list(items)
    return [items[(2 * i + 1) * len(items) // (2 * n)] for i in range(n)]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_candidates.py -v`
Expected: PASS, 15 testes.

- [ ] **Step 5: Commit**

```bash
git add tools/gold_candidates.py tests/test_gold_candidates.py
git commit -m "feat: pick the literals of a book that could become gold questions"
```

---

### Task 3: `lexeme_count` — separar `phrase` de `phrase_stopword`

O corte usa o dicionário do próprio Postgres, não uma lista embutida, para que a classificação signifique literalmente "o que o filtro da busca vai destruir" e funcione nos quatro idiomas do corpus.

**Files:**
- Modify: `tools/verify_gold.py` (adiciona `lexeme_count` a `PostgresCorpus`)
- Test: `tests/test_gold_generation_live.py` (criado aqui, estendido na Task 5)

**Interfaces:**
- Produces: `verify_gold.PostgresCorpus.lexeme_count(text: str, fts_config: str) -> int`

- [ ] **Step 1: Write the failing test**

Cria `tests/test_gold_generation_live.py`:

```python
"""Gold generation against the real corpus. Skips when there is no Postgres.

The stopword split is measured, not guessed: the numbers below are the ones the
hand-written gold set actually produces, and the cut at 0.35 sits in an
eleven-point gap between the two classes.
"""
from __future__ import annotations

import pytest

import verify_gold


def _corpus_or_skip() -> verify_gold.PostgresCorpus:
    corpus = verify_gold.PostgresCorpus()
    try:
        if not corpus.books():
            pytest.skip("no book ingested")
    except Exception as error:                          # noqa: BLE001
        pytest.skip(f"no Postgres: {error}")
    return corpus


@pytest.mark.parametrize("text, config, words, lexemes", [
    ("If it be not fitting, do it not", "english", 8, 1),
    ("There is nothing that is new", "english", 6, 2),
    ("the unexamined life is not worth living", "english", 7, 4),
    ("Our life is a warfare, and a mere pilgrimage", "english", 9, 4),
    ("o que e que voce tem", "portuguese", 6, 1),
])
def test_the_dictionary_separates_the_two_phrase_kinds(
        text: str, config: str, words: int, lexemes: int) -> None:
    corpus = _corpus_or_skip()

    assert corpus.lexeme_count(text, config) == lexemes
    assert len(text.split()) == words
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_generation_live.py -v`
Expected: FAIL — `AttributeError: 'PostgresCorpus' object has no attribute 'lexeme_count'`

- [ ] **Step 3: Add the method**

Em `tools/verify_gold.py`, dentro da classe `PostgresCorpus`, logo depois de `books_containing`:

```python
    def lexeme_count(self, text: str, fts_config: str) -> int:
        """How many lexemes survive the dictionary — the stopword measure.

        `LexicalStrategy` searches `tsv`, built as
        `to_tsvector(fts_config, unaccent(text))`. Asking the same question of a
        candidate phrase says how much of it that half of the search can even
        see: "If it be not fitting, do it not" keeps one lexeme out of eight
        words, which is what makes it a `phrase_stopword`.
        """
        rows = self._query(
            """
            select coalesce(array_length(tsvector_to_array(
                       to_tsvector(%(cfg)s::regconfig, unaccent(%(text)s))), 1), 0)
            """,
            {"cfg": fts_config, "text": text},
        )
        return int(rows[0][0])
```

Também adiciona a assinatura ao `Protocol` `Corpus` no mesmo arquivo, junto das outras:

```python
    def lexeme_count(self, text: str, fts_config: str) -> int: ...
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_generation_live.py -v`
Expected: PASS, 5 testes (ou SKIP se o Postgres estiver fora).

- [ ] **Step 5: Commit**

```bash
git add tools/verify_gold.py tests/test_gold_generation_live.py
git commit -m "feat: ask Postgres how much of a phrase its dictionary keeps"
```

---

### Task 4: Montagem e merge do arquivo de gabarito

A parte que constrói a entrada JSON e a funde no arquivo. Sem banco, testável sozinha.

**Files:**
- Create: `tools/gold_file.py`
- Test: `tests/test_gold_file.py`

**Interfaces:**
- Produces:
  - `gold_file.entry(kind: str, text: str, book_id: int) -> dict`
  - `gold_file.merge(existing: dict, new_entries: list[dict]) -> tuple[dict, list[dict]]`
  - `gold_file.empty(book_id: int, title: str, language: str) -> dict`
  - `gold_file.PREFIXES: dict[str, str]`

- [ ] **Step 1: Write the failing test**

Cria `tests/test_gold_file.py`:

```python
"""Building a gold entry and merging it into a book's file.

The merge is additive and idempotent by contract: `tools/gold.py` raises
GoldError on a duplicate id, and a second run over the same book must not
produce one.
"""
from __future__ import annotations

import gold_file


def test_the_question_is_the_expectation() -> None:
    """True of all 49 hand-written questions of these three kinds."""
    built = gold_file.entry("phrase", "the unexamined life is not worth living", 1656)

    assert built["question"] == built["expect"]["contains"]


def test_the_entry_carries_the_generated_source() -> None:
    built = gold_file.entry("phrase", "some sentence from the book here", 1656)

    assert built["source"] == "generated"
    assert "baseline" not in built, "baseline marks the 48 original questions only"


def test_the_id_names_kind_book_and_text() -> None:
    built = gold_file.entry("rare_term", "Carnuntum", 2680)

    assert built["id"] == "rt-2680-carnuntum"


def test_each_kind_has_its_own_prefix() -> None:
    assert gold_file.entry("phrase", "a b c d e", 11)["id"].startswith("ph-")
    assert gold_file.entry("phrase_stopword", "a b c d e", 11)["id"].startswith("st-")
    assert gold_file.entry("rare_term", "Gryphon", 11)["id"].startswith("rt-")


def test_the_entry_anchors_the_book() -> None:
    built = gold_file.entry("phrase", "some sentence from the book here", 2680)

    assert built["anchor_books"] == [2680]
    assert built["kind"] == "phrase"


def test_a_long_sentence_gives_a_bounded_id() -> None:
    text = " ".join(["word"] * 16)

    built = gold_file.entry("phrase", text, 11)

    assert len(built["id"]) <= 60, "an unbounded id makes the file unreadable"


def test_merge_appends_without_touching_what_is_there() -> None:
    existing = {"book": 11, "queries": [{"id": "ph-old", "expect": {"contains": "old"}}]}
    new = [gold_file.entry("phrase", "a brand new sentence from the book", 11)]

    merged, added = gold_file.merge(existing, new)

    assert merged["queries"][0] == existing["queries"][0]
    assert len(merged["queries"]) == 2
    assert added == new


def test_merge_drops_a_duplicate_id() -> None:
    entry = gold_file.entry("phrase", "a brand new sentence from the book", 11)
    existing = {"book": 11, "queries": [entry]}

    merged, added = gold_file.merge(existing, [dict(entry)])

    assert added == []
    assert len(merged["queries"]) == 1


def test_merge_drops_a_duplicate_literal_under_a_different_id() -> None:
    """Same string, hand-written earlier under another id — still a duplicate."""
    existing = {"book": 11, "queries": [
        {"id": "ph-hand-written", "kind": "phrase", "question": "the very same words",
         "expect": {"contains": "the very same words"}},
    ]}
    new = [gold_file.entry("phrase", "the very same words", 11)]

    merged, added = gold_file.merge(existing, new)

    assert added == []
    assert len(merged["queries"]) == 1


def test_merge_drops_a_duplicate_inside_the_same_batch() -> None:
    entry = gold_file.entry("phrase", "a brand new sentence from the book", 11)
    existing = {"book": 11, "queries": []}

    merged, added = gold_file.merge(existing, [entry, dict(entry)])

    assert len(added) == 1
    assert len(merged["queries"]) == 1


def test_an_empty_file_carries_what_the_loader_requires() -> None:
    """`tools/gold.py::load_by_book` reads book, title and queries; `language`
    is read by nothing yet and is written for the reader."""
    built = gold_file.empty(34901, "On Liberty", "en")

    assert built == {"book": 34901, "title": "On Liberty",
                     "language": "en", "queries": []}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_file.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'gold_file'`

- [ ] **Step 3: Write the implementation**

Cria `tools/gold_file.py`:

```python
"""Building one gold entry, and merging entries into a book's file.

The merge is additive and never edits what is already there: a hand-written
question is the product of a person reading the book, and nothing generated has
standing to change it.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from shared.utils.text import slug                      # noqa: E402

# The prefixes the hand-written files already use (2680, 22622, 55752).
PREFIXES = {"phrase": "ph", "phrase_stopword": "st", "rare_term": "rt"}

# Enough of the text to tell two ids apart, short enough to read in a diff.
_SLUG_WORDS = 4


def entry(kind: str, text: str, book_id: int) -> dict:
    """One gold question. `question` IS the expectation, as in all 49
    hand-written questions of these three kinds."""
    tail = slug(" ".join(text.split()[:_SLUG_WORDS]))
    return {
        "id": f"{PREFIXES[kind]}-{book_id}-{tail}",
        "kind": kind,
        "question": text,
        "expect": {"contains": text},
        "anchor_books": [book_id],
        "source": "generated",
    }


def empty(book_id: int, title: str, language: str) -> dict:
    """The skeleton for a book with no gold file yet."""
    return {"book": book_id, "title": title, "language": language, "queries": []}


def merge(existing: dict, new_entries: list[dict]) -> tuple[dict, list[dict]]:
    """Returns (file with the new entries appended, the entries actually added).

    A candidate is dropped when its id or its literal is already present — by
    hand or from an earlier run. Running twice over the same book adds nothing
    the second time, which matters because a duplicate id makes
    `tools/gold.py::load_by_book` raise GoldError on the whole directory.
    """
    queries = list(existing.get("queries", []))
    ids = {query["id"] for query in queries}
    literals = {query["expect"]["contains"] for query in queries
                if "contains" in query.get("expect", {})}

    added: list[dict] = []
    for candidate in new_entries:
        literal = candidate["expect"]["contains"]
        if candidate["id"] in ids or literal in literals:
            continue
        ids.add(candidate["id"])
        literals.add(literal)
        queries.append(candidate)
        added.append(candidate)

    return {**existing, "queries": queries}, added
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_file.py -v`
Expected: PASS, 11 testes.

- [ ] **Step 5: Commit**

```bash
git add tools/gold_file.py tests/test_gold_file.py
git commit -m "feat: build a gold entry and merge it without touching what is there"
```

---

### Task 5: O comando `generate_gold.py`

Junta as três peças e adiciona o filtro que garante a correção: `books_containing(candidato) == {book_id}`.

**Files:**
- Create: `tools/generate_gold.py`
- Modify: `tests/test_gold_generation_live.py` (estende o criado na Task 3)

**Interfaces:**
- Consumes: `gold_candidates.sentence_candidates`, `gold_candidates.term_candidates`, `gold_candidates.spread` (Task 2); `verify_gold.PostgresCorpus.books_containing`, `.lexeme_count` (Task 3); `gold_file.entry`, `.merge`, `.empty` (Task 4)
- Produces: `generate_gold.generate(book_id, corpus, fragments, wanted) -> list[dict]`

- [ ] **Step 1: Write the failing test**

Anexa a `tests/test_gold_generation_live.py`:

```python
def test_nothing_it_generates_can_fail_the_verifier() -> None:
    """The point of the whole design: generation enters through the verifier's
    own door, so `python tools/verify_gold.py` cannot reject what comes out —
    warnings included, since an ambiguous literal measures luck, not retrieval."""
    import generate_gold
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = _corpus_or_skip()
    book_id = sorted(corpus.books())[0]
    fragments = FragmentRepository().for_book(book_id)

    entries = generate_gold.generate(
        book_id, corpus, fragments,
        wanted={"phrase": 2, "phrase_stopword": 1, "rare_term": 2})

    assert entries, "a real book must yield at least one question"
    assert verify_gold.anchor_problems(entries, corpus) == []


def test_every_generated_literal_is_unique_to_its_book() -> None:
    import generate_gold
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = _corpus_or_skip()
    book_id = sorted(corpus.books())[0]
    fragments = FragmentRepository().for_book(book_id)

    entries = generate_gold.generate(
        book_id, corpus, fragments,
        wanted={"phrase": 2, "phrase_stopword": 0, "rare_term": 2})

    for built in entries:
        assert corpus.books_containing(built["expect"]["contains"]) == {book_id}


def test_the_stopword_kind_is_assigned_by_the_dictionary() -> None:
    import generate_gold
    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = _corpus_or_skip()
    book_id = sorted(corpus.books())[0]
    fragments = FragmentRepository().for_book(book_id)
    config = next((f.fts_config for f in fragments if f.indexable), "simple")

    entries = generate_gold.generate(
        book_id, corpus, fragments,
        wanted={"phrase": 3, "phrase_stopword": 3, "rare_term": 0})

    for built in entries:
        text = built["expect"]["contains"]
        ratio = corpus.lexeme_count(text, config) / len(text.split())
        if built["kind"] == "phrase_stopword":
            assert ratio <= generate_gold.STOPWORD_RATIO
        else:
            assert ratio > generate_gold.STOPWORD_RATIO
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_generation_live.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'generate_gold'`

- [ ] **Step 3: Write the implementation**

Cria `tools/generate_gold.py`:

```python
"""Generates literal gold questions for a book the acervo already holds.

    python tools/generate_gold.py 34901
    python tools/generate_gold.py 34901 --phrase 6 --rare-term 2 --dry-run

Covers the three kinds that need no judgement about meaning — `phrase`,
`phrase_stopword` and `rare_term` — because for those the question IS a string
of the book. `spelling_drift`, `thematic_native` and `thematic_cross` need a
person who read it, and stay hand-written.

The guarantee: every candidate is filtered through
`verify_gold.PostgresCorpus.books_containing`, the same function the verifier
uses. A literal that occurs nowhere is the verifier's error, and one that occurs
in several books is its warning; neither can reach the file, because both are
excluded by the same comparison that lets a candidate through.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

import gold                                             # noqa: E402
import gold_candidates                                  # noqa: E402
import gold_file                                        # noqa: E402
import verify_gold                                      # noqa: E402
from domain.chunking.fragment import Fragment           # noqa: E402

# Below this share of surviving lexemes a phrase is one the search's lexical
# half can barely see. Measured against the hand-written set: the stopword
# questions sit at 0.13-0.33 and the plain ones at 0.44-0.57.
STOPWORD_RATIO = 0.35

# How many corpus lookups to spend before giving up on a kind. Each is one
# trigram-indexed query; the cap keeps a book with poor candidates from
# scanning its whole text.
_MAX_LOOKUPS = 60

DEFAULTS = {"phrase": 4, "phrase_stopword": 3, "rare_term": 3}


def _unique_to(corpus, book_id: int, text: str) -> bool:
    """The whole correctness argument, in one comparison.

    Empty would be the verifier's `literal not found`; more than one would be
    its `literal occurs in N books`, and an ambiguous literal measures luck
    rather than retrieval.
    """
    return corpus.books_containing(text) == {book_id}


def generate(book_id: int, corpus, fragments: list[Fragment],
             wanted: dict[str, int]) -> list[dict]:
    """The gold entries for one book, in file order: phrases then terms."""
    usable = gold_candidates.usable(fragments)
    config = next((f.fts_config for f in usable), "simple")

    sentences = gold_candidates.sentence_candidates(fragments)
    phrases: list[str] = []
    stopword_phrases: list[str] = []
    # Spread the lookups across the book, so a run does not spend its whole
    # budget on the opening pages.
    for sentence in gold_candidates.spread(sentences, _MAX_LOOKUPS):
        need_phrase = len(phrases) < wanted.get("phrase", 0)
        need_stopword = len(stopword_phrases) < wanted.get("phrase_stopword", 0)
        if not (need_phrase or need_stopword):
            break
        ratio = corpus.lexeme_count(sentence, config) / len(sentence.split())
        target = stopword_phrases if ratio <= STOPWORD_RATIO else phrases
        limit = wanted.get(
            "phrase_stopword" if ratio <= STOPWORD_RATIO else "phrase", 0)
        if len(target) >= limit:
            continue
        if _unique_to(corpus, book_id, sentence):
            target.append(sentence)

    terms: list[str] = []
    for term in gold_candidates.term_candidates(fragments)[:_MAX_LOOKUPS]:
        if len(terms) >= wanted.get("rare_term", 0):
            break
        if _unique_to(corpus, book_id, term):
            terms.append(term)

    return (
        [gold_file.entry("phrase", text, book_id) for text in phrases]
        + [gold_file.entry("phrase_stopword", text, book_id)
           for text in stopword_phrases]
        + [gold_file.entry("rare_term", text, book_id) for text in terms]
    )


def _book_row(book_id: int) -> tuple[str, str]:
    """(title, language) for a book, from the acervo's own table."""
    from infrastructure.persistence.postgres.connection import connect

    with connect() as connection:
        row = connection.execute(
            # `languages` is an array in the schema; the gold file carries the
            # single code the book is written in.
            "SELECT title, coalesce(languages[1], 'en') FROM book WHERE id = %s",
            (book_id,),
        ).fetchone()
    if row is None:
        raise SystemExit(f"book {book_id} is not ingested. run:  acervo ingest {book_id}")
    return row[0], row[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("book_id", type=int)
    parser.add_argument("--phrase", type=int, default=DEFAULTS["phrase"])
    parser.add_argument("--phrase-stopword", type=int,
                        default=DEFAULTS["phrase_stopword"], dest="phrase_stopword")
    parser.add_argument("--rare-term", type=int, default=DEFAULTS["rare_term"],
                        dest="rare_term")
    parser.add_argument("--dry-run", action="store_true", dest="dry_run",
                        help="print the candidates without writing the file")
    args = parser.parse_args()

    from infrastructure.persistence.postgres.repositories.fragment_repository import (
        FragmentRepository,
    )

    corpus = verify_gold.PostgresCorpus()
    fragments = FragmentRepository().for_book(args.book_id)
    if not fragments:
        raise SystemExit(
            f"book {args.book_id} has no fragment in Postgres. "
            f"run:  acervo ingest {args.book_id}")

    entries = generate(args.book_id, corpus, fragments, wanted={
        "phrase": args.phrase, "phrase_stopword": args.phrase_stopword,
        "rare_term": args.rare_term,
    })

    path = gold.BOOKS / f"{args.book_id}.json"
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    else:
        title, language = _book_row(args.book_id)
        existing = gold_file.empty(args.book_id, title, language)

    merged, added = gold_file.merge(existing, entries)

    # A silent write into tests/ is the one thing here nobody would see happen.
    for built in added:
        print(f"  {built['id']:<32} {built['kind']:<16} "
              f"{built['expect']['contains']}")
    skipped = len(entries) - len(added)
    print(f"\n{len(added)} added, {skipped} already present"
          f"{' (dry run, nothing written)' if args.dry_run else ''}")

    if not args.dry_run and added:
        path.write_text(
            json.dumps(merged, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_generation_live.py -v`
Expected: PASS, 8 testes.

- [ ] **Step 5: Run it for real, dry, on an uncovered book**

Run: `.venv/Scripts/python.exe tools/generate_gold.py 34901 --dry-run`
Expected: candidatos impressos, `On Liberty` reconhecível neles, `(dry run, nothing written)` no fim, e `git status` limpo.

- [ ] **Step 6: Commit**

```bash
git add tools/generate_gold.py tests/test_gold_generation_live.py
git commit -m "feat: generate literal gold questions from a book already ingested"
```

---

### Task 6: Cobrir um livro de verdade e documentar

Usa a ferramenta para o que ela existe: tirar um livro da lista de não medidos, e provar no relatório.

**Files:**
- Create: `tests/gold/books/34901.json` (gerado pela ferramenta)
- Modify: `CLAUDE.md` (seção do gabarito), `docs/COMANDOS.md` (seção de avaliação)

- [ ] **Step 1: Generate for On Liberty**

Run: `.venv/Scripts/python.exe tools/generate_gold.py 34901`
Expected: arquivo criado, entradas impressas.

- [ ] **Step 2: Read what it wrote, and cut what is weak**

Run: `git diff --stat && cat tests/gold/books/34901.json`

Abre o arquivo e apaga à mão qualquer pergunta que não sirva. A ferramenta garante que a âncora é **correta e discriminante**; se a frase é *interessante* é julgamento humano, e este é o momento dele. Não conserta frases — apaga.

- [ ] **Step 3: Verify the anchors and the shape**

Run: `.venv/Scripts/python.exe tools/verify_gold.py`
Expected: `every anchor holds.`, e o aviso de livros sem gabarito agora lista 14, não 15.

Run: `.venv/Scripts/python.exe -m pytest tests/test_gold_set.py tests/test_gold.py -v`
Expected: PASS.

- [ ] **Step 4: Measure the book that nothing measured**

Run: `.venv/Scripts/python.exe tools/evaluate.py --refresh --book 34901`
Expected: `34901 On Liberty` com números na seção `BY BOOK`, em vez de `no gold coverage`.

- [ ] **Step 5: Update the docs**

Em `CLAUDE.md`, na seção do gabarito (procura `Gabarito: tests/gold/books/`), acrescenta ao fim do parágrafo:

```markdown
`python tools/generate_gold.py <id>` gera as perguntas dos três kinds
puramente literais (`phrase`, `phrase_stopword`, `rare_term`) a partir do texto
que o Postgres já guarda, e as anexa ao arquivo do livro com
`"source": "generated"`. Todo candidato passa por
`verify_gold.books_containing(c) == {id}` antes de ser escrito, então o
verificador não consegue reprovar o que a geração produz — nem por âncora
inexistente, nem por âncora ambígua. Os outros três kinds continuam à mão:
`spelling_drift` exige conhecer duas ortografias, e os dois `thematic` exigem
ter lido o livro. Ver
`docs/superpowers/specs/2026-08-24-gabarito-gerado-design.md`.
```

Em `docs/COMANDOS.md`, na seção `## Avaliação da busca`, acrescenta antes da parte de `evaluate.py`:

```markdown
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
```

- [ ] **Step 6: Run the whole suite**

Run: `.venv/Scripts/python.exe -m pytest -q`
Expected: tudo verde.

- [ ] **Step 7: Commit**

```bash
git add tests/gold/books/34901.json CLAUDE.md docs/COMANDOS.md
git commit -m "test: gold questions for On Liberty, generated then pruned by hand"
```

---

## Notas para quem executa

**`tools/` já está no path do pytest.** `pyproject.toml` traz
`pythonpath = ["src", "tools"]`, então um teste importa `gold_candidates` ou
`verify_gold` direto. Os módulos em `tools/` fazem o próprio
`sys.path.insert(ROOT / "src")` porque também rodam como script, fora do pytest
— é o padrão de `tools/evaluate.py`.

**O que a ferramenta garante e o que não garante.** Garante que a âncora existe
no corpus indexável e que só aquele livro a contém. Não garante que a pergunta
seja interessante — é por isso que a Task 6 tem um passo explícito de apagar à
mão, e por isso `--dry-run` existe.

**A cobertura gerada é rasa por natureza.** `thematic_native` e
`thematic_cross` são 46 das 100 perguntas atuais e são as que discriminam
configurações de busca. Um livro coberto só por geração tem alarme contra índice
morto — que é o que faltou em 2026-08-03 e 2026-08-24 — e não medida de
compreensão. O `"source": "generated"` no arquivo é o que permite contar essa
diferença depois.

**Não estenda para os outros três kinds sem outra conversa.** Precisariam de
LLM, e o projeto não usa modelo generativo em lugar nenhum — nem na ingestão,
nem na busca. Introduzir um numa ferramenta de teste é decisão de arquitetura,
não detalhe de implementação.
