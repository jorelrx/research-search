# Mente de conhecimento — Fase 2: anotação por LLM (conceitos e afirmações) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cada fragmento indexável do acervo ganha, uma vez e fora da busca, conceitos (com rótulo moderno em português) e afirmações tipadas (`stance`, `speaker`), e **nada é gravado sem um trecho literal que o código conferiu contra o texto no Postgres**.

**Architecture:** Domínio puro em `domain/annotation` (rascunhos, âncora, normalização de rótulo, portas). `AnnotateBook` (`application/annotation`) seleciona fragmentos, chama a porta `Annotator` em lotes, confere âncoras, descarta o que não confere e grava por fragmento — retomável. O adaptador `LLMAnnotator` (`infrastructure/annotation`) fala com o `ChatModel` de `infrastructure/llm` (provider por `RESEARCH_LLM_PROVIDER`, padrão `codex`/`gpt-6.2-sol`). Postgres guarda tudo (tabelas novas, aditivas); o Neo4j não muda nesta fase (projeção é Fase 3). A anotação é a etapa 7 da ingestão, não fatal, e um job de backfill anota os livros já ingeridos **um por vez**.

**Tech Stack:** Python 3.12, Postgres 18 (psycopg 3), FastAPI, pytest (`-m live` para os bancos), `infrastructure/llm` (commit `5d3ba02`).

**Spec:** `docs/superpowers/specs/2026-11-20-mente-de-conhecimento-design.md` (6.1, 6.2, 6.3, 7 "Fase 2", 8, 9 D1–D3)

## Global Constraints

- **D1:** nenhuma LLM durante a busca; nada gravado sem trecho literal conferido. Rotas de leitura nunca chamam modelo.
- **Âncora literal:** `quote` precisa ser substring, normalizada (Unicode NFKC, casefold, aspas e travessões unificados, espaços colapsados), do `fragment.text`; mínimo **3 palavras**. Falhou → descartada e contada em `quotes_rejected`.
- `Claim.stance` ∈ `asserts | rejects | reports | hypothesis | reductio | example` (spec 6.1). `Claim.speaker` ∈ `author | editor | translator | quoted | character`, mais `speaker_name` livre.
- `domain/` stdlib-only; `application/` não importa `infrastructure`; só `infrastructure/` importa `infrastructure.llm` (`tests/test_dependency_rule.py`).
- **Schema aditivo:** tabelas novas com `CREATE TABLE IF NOT EXISTS` e seeds com `ON CONFLICT DO NOTHING`; `schema_version` **continua `'5.0'`** e `ACERVO_VERSION` não sobe — nada do que já está gravado muda de forma, e `acervo infra start` aplica sobre a 1.0.1 sem reset. **Nunca `acervo infra reset`.**
- Anotações referenciam `book(id) ON DELETE CASCADE`, **não** `fragment`: `FragmentRepository.save_many` apaga e reinsere o livro a cada reingest, e um FK para `fragment` jogaria fora o trabalho da LLM. A identidade de retomada é `(book_id, path, text_sha, prompt_version)`.
- Fragmentos anotados: `indexable` e `word_count >= ANNOTATE_MIN_WORDS` (40) e `role` em `ANNOTATED_ROLES = {content, preface, introduction, prologue, epilogue, afterword, appendix, notes, glossary, biography}`. Medido 2026-11-20 na 1.0.1: 9.995 fragmentos ≥ 40 palavras, 4,3 M palavras.
- **Falha nunca derruba a ingestão:** a etapa 7 roda depois de `completed`; provider fora deixa o livro pesquisável e a anotação pendente (`result["annotation"] = "failed: …"`).
- **Cota:** sem retry que gaste cota. `LLMAuthError`/`LLMUsageLimitError` viram `AnnotatorUnavailable` e param o livro (e o backfill) com o progresso já gravado. Outra falha de um lote marca os fragmentos do lote como `error` e segue; **3 lotes seguidos com falha** param como `AnnotatorUnavailable`.
- Etapas: `_STAGE_LABELS` passa a `1/7 … 6/7 graph`, `7/7 annotate`; o job `annotate` tem etapa única `1/1 annotate`.
- Identificadores/docstrings em inglês; prosa de docs em português.

## Review Focus

- **Provider fora do ar no meio do backfill** (cota esgotada no livro 12 de 41): o job termina `failed` com a mensagem da cota, os livros 1–11 e os fragmentos já feitos do 12 ficam gravados, e relançar o backfill não repete nenhuma chamada para eles. Teste em Task 5 (`test_backfill_stops_on_unavailable_and_resumes`).
- **Reingest de um livro já anotado com o mesmo texto:** nenhuma chamada nova à LLM; fragmento cujo texto mudou é reanotado; path que sumiu é podado. Teste em Task 4 (`test_reannotates_only_changed_text_and_prunes_vanished_paths`).
- **LLM devolve chave de fragmento que não estava no lote, ou omite uma:** a estranha é ignorada, a omitida vira `error` ("no annotation returned") e é retentada na próxima execução. Teste em Task 4 (`test_unknown_and_missing_keys`).
- **Citação com aspas curvas / travessão / quebra de linha diferente do texto:** confere (normalização); citação parafraseada ou de 2 palavras não confere. Teste em Task 1 (`test_anchor_normalisation_cases`).
- **Mesmo conceito vindo de dois livros com caixa/acento diferente** ("Free Will" e "free-will"): um único `concept`. Teste em Task 2 (`test_concept_resolves_across_books_by_normalised_label`).

---

### Task 1: Domínio da anotação — rascunhos, âncora, rótulo e portas

**Files:**
- Create: `src/domain/annotation/__init__.py`, `drafts.py`, `anchor.py`, `ports.py`
- Modify: `src/shared/exceptions/__init__.py` (`AnnotatorUnavailable(AcervoError)`)
- Test: `tests/test_annotation_domain.py`

**Interfaces:**
- Produces (em `domain/annotation/drafts.py`, todos `@dataclass(frozen=True)`):
  - `STANCES = ("asserts", "rejects", "reports", "hypothesis", "reductio", "example")`, `SPEAKERS = ("author", "editor", "translator", "quoted", "character")`, `ANNOTATED_ROLES` (frozenset acima).
  - `AnnotationInput(key: str, text: str, breadcrumb: str, role: str, voice: str, language: str, authors: tuple[str, ...])` — `key` é o `path` do fragmento.
  - `ConceptDraft(label_en: str, label_pt: str, aliases_pt: tuple[str, ...], quote: str)`
  - `ClaimDraft(text_pt: str, stance: str, speaker: str, speaker_name: str, quote: str, concepts: tuple[str, ...])` — `concepts` são `label_en`.
  - `FragmentDraft(key: str, concepts: tuple[ConceptDraft, ...], claims: tuple[ClaimDraft, ...])`
- Produces (em `anchor.py`): `normalise(text: str) -> str`, `anchored(quote: str, text: str, min_words: int = 3) -> bool`, `concept_key(label: str) -> str` (NFKD sem diacríticos, casefold, não-alfanumérico vira espaço, espaços colapsados: `"Free-Will"` e `"free will"` → `"free will"`), `text_sha(text: str) -> str` (sha256 hex do texto cru).
- Produces (em `ports.py`):
  - `Annotator(Protocol)`: atributos `provider: str`, `model: str`, `prompt_version: str`; `annotate(inputs: list[AnnotationInput]) -> list[FragmentDraft]`.
  - `AnnotationStore(Protocol)`: `done(book_id: int, prompt_version: str) -> dict[str, str]` (path → text_sha dos fragmentos `ok`); `start_run(book_id: int, provider: str, model: str, prompt_version: str, total: int) -> int`; `save_fragment(run_id: int, book_id: int, path: str, sha: str, concepts: list[ConceptDraft], claims: list[ClaimDraft]) -> None`; `mark_failed(run_id: int, book_id: int, path: str, sha: str, error: str) -> None`; `prune(book_id: int, keep: dict[str, str]) -> int`; `finish_run(run_id: int, status: str, counters: dict, error: str | None = None) -> None`.
- Produces: `shared.exceptions.AnnotatorUnavailable` — provider sem sessão, sem cota ou falhando em sequência.

- [ ] **Step 1: Write the failing tests** (`tests/test_annotation_domain.py`)
  - `test_anchor_normalisation_cases` — `anchored("the will is “obstructed”", "…when the will is \"obstructed\"…")` True; `anchored("a  long\nquote here", "a long quote here")` True; `anchored("Duration — real", "duration - real")` True; `anchored("not in text at all", text)` False; `anchored("two words", "two words")` False (mínimo 3).
  - `test_concept_key` — `concept_key("Free-Will") == concept_key(" free  will ") == "free will"`; `concept_key("Liberdade é Ação") == "liberdade e acao"`.
  - `test_text_sha_is_stable` — mesmo texto, mesmo hash; um espaço a mais, hash diferente.
  - `test_vocabularies` — `STANCES` e `SPEAKERS` exatamente como nas constraints; `"title_page" not in ANNOTATED_ROLES`, `"content" in ANNOTATED_ROLES`.
- [ ] **Step 2: Run** `python -m pytest tests/test_annotation_domain.py -q` — Expected: FAIL (módulo inexistente).
- [ ] **Step 3: Implement** os quatro arquivos. `normalise`: `unicodedata.normalize("NFKC")`, `casefold()`, `‘’‚‛′` → `'`, `“”„‟″«»` → `"`, `–—―‐‑` → `-`, `\s+` → `" "`, `strip()`. `anchored` também tira pontuação/aspas das pontas da citação antes de procurar.
- [ ] **Step 4: Run** `python -m pytest tests/test_annotation_domain.py tests/test_dependency_rule.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(annotation): domínio puro — rascunhos, âncora literal e portas`

### Task 2: Tabelas de anotação e `AnnotationRepository`

**Files:**
- Modify: `src/infrastructure/persistence/postgres/schema.sql`
- Create: `src/infrastructure/persistence/postgres/repositories/annotation_repository.py`
- Test: `tests/test_annotation_repository_live.py` (`@pytest.mark.live`), `tests/test_schema_annotation.py`

**Interfaces:**
- Consumes: Task 1 (`ConceptDraft`, `ClaimDraft`, `concept_key`, `AnnotationStore`).
- Produces: `AnnotationRepository` implementando `AnnotationStore`, mais `summary(book_id: int, limit: int = 50) -> dict` (`{"runs": [...últimas 5...], "fragments": {"ok": n, "error": n}, "concepts": [{"label_en", "label_pt", "fragments"}], "claims": [{"path", "text_pt", "stance", "speaker", "speaker_name", "quote", "concepts"}]}`).

Schema (aditivo; vocabulários semeados com `ON CONFLICT DO NOTHING`):
- vocabulário `claim_stance(stance)`, `claim_speaker(speaker)`, `annotation_status(status)` = `running, completed, partial, failed, cancelled`; `job_kind` ganha `annotate`, `annotate_backfill`.
- `annotation_run(id BIGSERIAL PK, book_id → book ON DELETE CASCADE, provider, model, prompt_version, status → annotation_status, started_at, finished_at, fragments_total, fragments_done, fragments_failed, concepts_kept, claims_kept, quotes_rejected, error)`.
- `fragment_annotation(book_id → book CASCADE, path, text_sha, prompt_version, model, run_id → annotation_run ON DELETE SET NULL, status TEXT CHECK (status IN ('ok','error')), error, annotated_at, PK (book_id, path))`.
- `concept(id BIGSERIAL PK, key TEXT UNIQUE NOT NULL, label_en, label_pt)`; `concept_alias(concept_id → concept CASCADE, alias, key, PK (concept_id, key))`, índice em `concept_alias(key)`.
- `fragment_concept(book_id → book CASCADE, path, concept_id → concept CASCADE, quote, PK (book_id, path, concept_id))`.
- `claim(id BIGSERIAL PK, book_id → book CASCADE, path, text_pt, stance → claim_stance, speaker → claim_speaker, speaker_name, quote, run_id → annotation_run ON DELETE SET NULL)`, índice `(book_id, path)`; `claim_concept(claim_id → claim CASCADE, concept_id → concept CASCADE, PK)`.

- [ ] **Step 1: Write the failing tests**
  - `test_schema_annotation.py::test_schema_declares_the_annotation_tables` — o texto de `schema.sql` declara as 10 tabelas novas com `IF NOT EXISTS`, semeia os 6 stances e 5 speakers, e o `INSERT INTO schema_version` continua `'5.0'`.
  - live `test_concept_resolves_across_books_by_normalised_label` — `save_fragment` no livro A com `ConceptDraft("Free Will", …)` e no livro B com `"free-will"` deixam **um** `concept` e duas linhas em `fragment_concept`; o `aliases_pt` dos dois fica unido em `concept_alias`.
  - live `test_save_fragment_replaces_previous_annotation` — gravar duas vezes o mesmo `(book_id, path)` deixa só as afirmações da segunda; `done()` devolve o novo `sha`.
  - live `test_prune_drops_vanished_and_changed` — `prune(book, keep={"1.p1": sha1})` apaga `1.p2` e um `1.p1` com outro sha, devolve a contagem, não toca outro livro.
  - live `test_delete_book_cascades` — apagar o `book` apaga run, fragment_annotation, fragment_concept, claim; `concept` fica.
  - Os testes live criam livros sintéticos com ids altos (ex.: 990001) e apagam no teardown — nunca tocam livros reais.
- [ ] **Step 2: Run** `python -m pytest tests/test_schema_annotation.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** o schema e o repositório. `save_fragment` numa transação (`connect()`): apaga `fragment_concept`/`claim` do `(book_id, path)`, resolve cada conceito por `concept_key(label_en)` com `INSERT … ON CONFLICT (key) DO UPDATE SET label_pt = COALESCE(NULLIF(concept.label_pt,''), EXCLUDED.label_pt) RETURNING id`, grava aliases (`concept_key(alias)`), `fragment_concept`, `claim` e `claim_concept` (só para `label_en` resolvidos neste fragmento), e faz upsert em `fragment_annotation` com `status='ok'`. `finish_run` grava contadores e `finished_at`.
- [ ] **Step 4: Run** `python -m pytest -q` e, com a API 1.0.1 parada ou não, `ACERVO_VERSION=1.0.1 acervo infra start` (aplica o schema aditivo) e `ACERVO_VERSION=1.0.1 python -m pytest -m live tests/test_annotation_repository_live.py -q` — Expected: PASS. Atualizar a contagem de tabelas em `CLAUDE.md` ("Persisted data": 32 → 42, listas de dado e vocabulário).
- [ ] **Step 5: Commit** — `feat(annotation): tabelas aditivas de conceitos e afirmações`

### Task 3: `LLMAnnotator` — prompt, schema e mapeamento de falhas

**Files:**
- Create: `src/infrastructure/annotation/__init__.py`, `llm_annotator.py`
- Test: `tests/test_llm_annotator.py`

**Interfaces:**
- Consumes: Task 1 (`AnnotationInput`, `FragmentDraft`, `ConceptDraft`, `ClaimDraft`, `STANCES`, `SPEAKERS`, `AnnotatorUnavailable`); `infrastructure.llm.base` (`ChatModel`, `Message`, `LLMAuthError`, `LLMUsageLimitError`).
- Produces: `PROMPT_VERSION = "a1"`; `ANNOTATION_SCHEMA: dict`; `LLMAnnotator(chat: ChatModel)` com `provider`/`model` vindos de `chat`, `prompt_version = PROMPT_VERSION`, `annotate(inputs) -> list[FragmentDraft]`.

Contrato da chamada: uma mensagem `system` (as regras) e uma `user` com os fragmentos do lote, cada um com `key`, autores do livro, `breadcrumb`, `role`, `voice`, `language` e o texto. Saída: `{"fragments": [{"key", "concepts": [{"label_en", "label_pt", "aliases_pt", "quote"}], "claims": [{"text_pt", "stance", "speaker", "speaker_name", "quote", "concepts"}]}]}`, `stance`/`speaker` como `enum`. As regras do prompt, em inglês, dizem: no máximo 5 conceitos e 4 afirmações por fragmento; `quote` copiado **literalmente** do fragmento, na língua original, 3 a 40 palavras; `label_en` é o termo filosófico em inglês, `label_pt` e `aliases_pt` em português do Brasil e incluem o vocabulário moderno que um leitor de hoje usaria ("procrastinação", "culpa por descansar"); `stance` descreve o que a passagem faz com a afirmação (`reductio` para passo de redução ao absurdo, `reports` para posição de outro relatada, `rejects` para posição recusada); `speaker` é quem de fato afirma (`editor` para comentário do organizador ou da introdução, `quoted` para autor citado, com `speaker_name`); `text_pt` é a afirmação parafraseada em uma frase, sem acrescentar causa ou conclusão que o trecho não tem; fragmento sem conteúdo argumentativo → listas vazias.

- [ ] **Step 1: Write the failing tests** (com um `FakeChat` que grava as mensagens e devolve um `Completion` pronto)
  - `test_sends_schema_and_every_fragment` — `complete` recebe `schema=ANNOTATION_SCHEMA`; a mensagem `user` contém cada `key` e cada texto do lote; o schema tem `enum` igual a `STANCES` e `SPEAKERS`.
  - `test_parses_drafts` — JSON válido vira `FragmentDraft`s com tuplas; `aliases_pt`/`concepts` ausentes viram `()`.
  - `test_quota_and_auth_become_unavailable` — `LLMUsageLimitError` e `LLMAuthError` levantam `AnnotatorUnavailable`; um `LLMError` comum propaga como está.
  - `test_invalid_json_is_an_error` — texto que não é JSON ou sem `fragments` levanta `ValueError`.
- [ ] **Step 2: Run** `python -m pytest tests/test_llm_annotator.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `llm_annotator.py`.
- [ ] **Step 4: Run** `python -m pytest tests/test_llm_annotator.py tests/test_dependency_rule.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(annotation): LLMAnnotator sobre o ChatModel selecionável`

### Task 4: `AnnotateBook` — lotes, âncora, retomada e poda

**Files:**
- Create: `src/application/annotation/__init__.py`, `annotate_book.py`
- Test: `tests/test_annotate_book.py`

**Interfaces:**
- Consumes: Task 1 (portas, `anchored`, `text_sha`, `ANNOTATED_ROLES`, `STANCES`, `SPEAKERS`); `domain.documents.ports.FragmentReader.for_book`; `shared.contracts.progress.ProgressReporter`; `shared.exceptions.JobCancelled`, `AnnotatorUnavailable`.
- Produces: `AnnotateBook(fragments: FragmentReader, annotator: Annotator, store: AnnotationStore, min_words: int = 40, batch_words: int = 1800, batch_max: int = 6, progress: ProgressReporter = NullProgress(), own_stages: bool = True)`; `__call__(book_id: int, force: bool = False) -> dict` com `{"book_id", "eligible", "annotated", "skipped", "failed", "concepts", "claims", "quotes_rejected", "anchor_rate", "pruned"}` (`anchor_rate` = citações aceitas / (aceitas + rejeitadas), `None` sem citações).

Algoritmo: elegíveis = `for_book` filtrado pela regra global; `keep = {path: text_sha(text)}`; `pruned = store.prune(book_id, keep)`; `done = store.done(book_id, prompt_version)`; pendentes = elegíveis cujo sha difere de `done` (todos se `force`). Sem pendentes → não abre run, não chama a LLM. Lotes em ordem de `global_order`, fechados ao passar `batch_words` palavras ou `batch_max` fragmentos (um fragmento maior que o limite vai sozinho). Por lote: `annotate`; para cada `FragmentDraft` cuja `key` está no lote, mantém conceitos e afirmações com `anchored(quote, text)` e `stance`/`speaker` no vocabulário, conta o resto em `quotes_rejected`, e chama `save_fragment`; chave fora do lote é ignorada; chave do lote sem resposta → `mark_failed(..., "no annotation returned")`. Exceção que não é `AnnotatorUnavailable`/`JobCancelled` → todos do lote `mark_failed` com a mensagem, contador de falhas seguidas +1; 3 seguidas → `AnnotatorUnavailable`. `progress.advance(len(lote))` depois de gravar o lote (é onde o cancelamento chega). `finish_run` sempre (`completed`, `partial` se houve falha, `failed`/`cancelled` na exceção, que é relançada). Com `own_stages=True` abre `1/1 annotate`; com `False` só `set_total`/`advance`/`detail`.

- [ ] **Step 1: Write the failing tests** (fakes em memória para `FragmentReader`, `Annotator`, `AnnotationStore`)
  - `test_keeps_only_anchored_quotes` — um conceito e uma afirmação com citação literal e uma afirmação parafraseada: grava 1 + 1, `quotes_rejected == 1`, `anchor_rate == 2/3`.
  - `test_selects_eligible_fragments` — fragmento de 39 palavras, `indexable=False` e `role="index"` não vão à LLM.
  - `test_batches_by_words_and_count` — 10 fragmentos de 400 palavras com `batch_words=1800` → lotes de 4, 4, 2; `batch_max=3` → 3, 3, 3, 1.
  - `test_reannotates_only_changed_text_and_prunes_vanished_paths` — segunda execução com o mesmo texto não chama a LLM; um texto alterado gera uma chamada só com ele; um path que sumiu é podado (`pruned == 1`).
  - `test_unknown_and_missing_keys` — resposta com uma chave estranha e sem uma do lote: a estranha não é gravada, a ausente vira `mark_failed("… no annotation returned")`.
  - `test_unavailable_stops_and_keeps_progress` — `AnnotatorUnavailable` no 2º lote: o 1º lote fica gravado, `finish_run("failed", …)`, a exceção sobe.
  - `test_three_failed_batches_in_a_row_stop` — três `ValueError` seguidos → `AnnotatorUnavailable`; um sucesso entre falhas zera a contagem.
  - `test_cancel_propagates` — `progress.advance` levantando `JobCancelled` → `finish_run("cancelled", …)` e a exceção sobe.
- [ ] **Step 2: Run** `python -m pytest tests/test_annotate_book.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** `annotate_book.py`.
- [ ] **Step 4: Run** `python -m pytest tests/test_annotate_book.py tests/test_dependency_rule.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `feat(annotation): AnnotateBook retomável com âncora conferida`

### Task 5: Etapa 7 da ingestão, jobs `annotate` e `annotate_backfill`, rotas

**Files:**
- Modify: `src/infrastructure/config/settings.py` (`annotate_on_ingest` = `ANNOTATE_ON_INGEST`, padrão `true`; `annotate_min_words` = `ANNOTATE_MIN_WORDS`, 40; `annotate_batch_words` = `ANNOTATE_BATCH_WORDS`, 1800; `annotate_batch_max` = `ANNOTATE_BATCH_MAX`, 6)
- Modify: `src/application/ingestion/ingest_book.py` (`annotate_book: Callable[[int], dict] | None = None`; etapa `7/7 annotate` depois da 6, mesma forma não fatal; `JobCancelled` sobe)
- Modify: `src/domain/jobs/job.py` (`JobKind.ANNOTATE = "annotate"`, `ANNOTATE_BACKFILL = "annotate_backfill"`)
- Modify: `src/presentation/container.py` (`annotate_book` com `own_stages=True`, `annotate_book_inline` com `False`, `annotations: AnnotationRepository`; `IngestBook.annotate_book = annotate_book_inline` só se `annotate_on_ingest`)
- Modify: `src/presentation/api/handlers.py` (`annotate`, `annotate_backfill`; `_with_progress` reenlaça `annotate_book`)
- Create: `src/presentation/api/routers/annotations.py`, `src/presentation/api/schemas/annotations.py`; Modify: `src/presentation/api/main.py` (inclui o router)
- Modify: `.env.example`, `CLAUDE.md` (pipeline de **sete** etapas, seção "A anotação (Fase 2)"), `docs/COMANDOS.md`, `docs/COMO_USAR.md`
- Test: `tests/test_ingest_annotation_stage.py`, `tests/test_annotation_jobs.py`, `tests/test_api_annotations.py`; ajustar os testes que conferem `_STAGE_LABELS`

**Interfaces:**
- Consumes: Task 2 (`AnnotationRepository`, `summary`), Task 3 (`LLMAnnotator`), Task 4 (`AnnotateBook`); `infrastructure.llm.factory.chat_model()`.
- Produces: `POST /books/{id}/annotate` (corpo opcional `{"force": bool}`) → 202 `JobAccepted`, job `annotate`; `POST /admin/annotations/backfill` → 202, job `annotate_backfill`; `GET /books/{id}/annotations?limit=50` → 200 com `summary` (livro sem anotação: listas vazias e `runs: []`; livro inexistente: 404 como `GET /books/{id}`).
- Backfill: `container.book_ids()` em ordem, etapa única `1/1 annotate books` (total = livros), `annotate_book_inline` por livro com `_DetailOnly`; `AnnotatorUnavailable` **para o laço** e o job falha com a mensagem (os livros feitos ficam); outra exceção por livro vai a `failed` e o laço segue; resultado `{"books", "annotated", "claims", "concepts", "failed"?}`.

- [ ] **Step 1: Write the failing tests**
  - `test_ingest_annotation_stage.py::test_stage_seven_runs_after_completed` — com fakes, os rótulos são `1/7 … 7/7 annotate`, `annotate_book` é chamado depois de `mark_stage(COMPLETED)` e o resultado tem `annotation`.
  - `…::test_stage_seven_failure_is_not_fatal` — `annotate_book` levantando `AnnotatorUnavailable("quota")` → ingestão devolve resultado com `annotation == "failed: quota"`, sem exceção.
  - `…::test_stage_seven_skipped_when_not_wired` — `annotate_book=None` → nota `annotation: not configured`.
  - `test_annotation_jobs.py::test_backfill_stops_on_unavailable_and_resumes` — três livros, o 2º levanta `AnnotatorUnavailable`: job falha com a mensagem, o 1º foi anotado, o 3º não foi tentado; uma segunda execução com o provider de volta percorre os três e completa (não repetir trabalho dentro de um livro é propriedade do `AnnotateBook`, coberta na Task 4).
  - `…::test_backfill_records_other_failures_and_continues`.
  - `test_api_annotations.py::test_post_annotate_enqueues`, `test_post_backfill_enqueues`, `test_get_annotations_empty_book_is_200`, `test_get_annotations_unknown_book_is_404` — `TestClient` sem lifespan, container falso como nos testes de `graph.py`.
- [ ] **Step 2: Run** `python -m pytest tests/test_ingest_annotation_stage.py tests/test_annotation_jobs.py tests/test_api_annotations.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** tudo acima e a documentação. Em `CLAUDE.md`: a regra D1 já está; acrescentar a seção da anotação (tabelas, âncora, retomada por `text_sha` + `prompt_version`, falha não fatal, cota para o backfill, rotas) e trocar "seis etapas" por sete onde aparecer.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS (suíte inteira não-live).
- [ ] **Step 5: Commit** — `feat(annotation): etapa 7 da ingestão, jobs annotate/backfill e rotas`

### Task 6: Gabarito de anotação e medição

**Files:**
- Create: `tests/gold/annotations/<book_id>.json` (30 fragmentos no total), `tools/evaluate_annotations.py`
- Modify: `CLAUDE.md` (como medir), `docs/COMANDOS.md`
- Test: `tests/test_evaluate_annotations.py`

**Interfaces:**
- Consumes: tabelas da Task 2 (leitura direta por SQL no tool, como `tools/evaluate.py` faz com o acervo).
- Produces: arquivo de gabarito `{"book_id": int, "source": "claude-draft" | "human", "fragments": [{"path": str, "claims": [{"anchor": str, "stance": str, "speaker": str}], "concepts": [str], "note": str}]}` — `anchor` é substring literal **copiada** de `fragment.text` (verificada pelo tool, nunca digitada); `match(predicted_quote, gold_anchor) -> bool` (uma contém a outra após `normalise`, ou ≥ 50% das palavras da menor em comum); relatório com `anchor_rate` (dos `annotation_run` dos livros do gabarito), cobertura (afirmações do gabarito com par previsto), precisão de `stance` e de `speaker` sobre os pares, e a lista de desacordos.

Composição: 30 fragmentos de 1.0.1, pelo menos 6 do Bergson *Time and Free Will* (56852) com passos de redução ao absurdo e posições relatadas (o caso F2 da spec), pelo menos 6 do 60333 com comentário do organizador (`editor`) e fala de Kierkegaard (`author`) — o caso F4 —, e o resto espalhado entre James (57628), Kant (4280), Nietzsche (4363), Platão (55201) e Steiner (55761). Rascunho feito por quem implementa lendo o texto no Postgres, marcado `"source": "claude-draft"` até o usuário revisar.

- [ ] **Step 1: Write the failing tests** — `test_match_rules` (contém / 50% / disjunto) e `test_gold_anchors_are_literal` (todo `anchor` dos arquivos é substring normalizada do texto do fragmento — `@pytest.mark.live`, lê o Postgres da 1.0.1) e `test_report_counts` sobre dados sintéticos.
- [ ] **Step 2: Run** `python -m pytest tests/test_evaluate_annotations.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement** o tool e escrever o gabarito.
- [ ] **Step 4: Run** `python -m pytest -q` e `ACERVO_VERSION=1.0.1 python -m pytest -m live tests/test_evaluate_annotations.py -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `test(annotation): gabarito de 30 fragmentos e tools/evaluate_annotations.py`

### Depois das tarefas: execução real (orquestrador, não subagente)

1. Reiniciar a API 1.0.1 (`:8001`) para carregar o código; `acervo infra start` com `ACERVO_VERSION=1.0.1` já aplicou o schema na Task 2.
2. `POST /books/56852/annotate` e `POST /books/60333/annotate`; medir com `python tools/evaluate_annotations.py`. **Pronto quando** (spec, Fase 2): `anchor_rate ≥ 0.95`; precisão de `stance` e de `speaker` ≥ 0.85 no gabarito. Abaixo disso: ajustar o prompt (sobe `PROMPT_VERSION` para `a2`, o que reanota) antes de gastar cota no resto.
3. Atingido o corte: `POST /admin/annotations/backfill` em segundo plano. ~10 mil fragmentos em lotes de até 6 → ~2 mil chamadas; a cota da assinatura deve interromper antes do fim, e relançar retoma.

**Fora desta fase (registrado):** resolução de conceito por vizinhança densa do rótulo com desempate da LLM (spec 7, Fase 2 item 3) — aqui só rótulo normalizado e aliases; medir duplicatas depois do backfill decide se entra na Fase 3. Projeção no Neo4j e `/concepts/*` são da Fase 3.
