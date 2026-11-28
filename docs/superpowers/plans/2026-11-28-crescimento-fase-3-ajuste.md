# Crescimento autônomo — Fase 3: o ajuste (gabarito do livro novo, configuração da busca, conceitos) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Quando o livro não fecha a lacuna, o ciclo tenta ajustes sem código:
gera o gabarito literal de todo livro de crescimento, mede uma grade pequena de
configurações da busca em torno da ativa (replay pelo `SearchAcervo` real) e só
troca a configuração com ganho além do ruído, e enfileira `resolve_concepts`
quando a rota por conceito já alcança a passagem certa — com cada troca medida,
registrada e reversível.

**Architecture:** A lógica reutilizável dos harnesses (`tools/evaluate.py`,
`tools/generate_gold.py`) vai para `application/evaluation` (portas puras em
`domain/evaluation`), e os scripts ficam fachadas com a mesma saída byte a
byte. A configuração da busca sai do ambiente e passa a morar em `search_config`
(Postgres, versionada); o `SearchAcervo` a lê por uma porta, com cache e TTL. O
ciclo ganha a etapa `6/6 tune` (`TuneGaps` → `TuneSearch` → `ConceptRoute` →
`stuck` das lacunas que já tiveram livro e ajuste); o `growth_followup` gera o
gabarito do livro antes de conferir a lacuna; `POST /search/config/tune` roda o
ajuste à mão.

**Tech Stack:** Python 3, FastAPI, psycopg (pool de `connect()`), BGE-M3
(`PrepareQuery`), `SearchAcervo` real com estratégias `Replay`, `SearchConcepts`
+ `ConceptReader.positions`, `JudgeSample.judge_one`, pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-crescimento-autonomo-design.md`
— seção 6.8 (os três ajustes), 6.4 (tentativas de ajuste antes do `stuck`), 6.2
(`config_version` por busca), seção 9 ("Mover a lógica reutilizável de
`tools/evaluate.py` … e de `tools/generate_gold.py` para `application`" e
"Escrita no repositório pela API", a parte do gabarito). Plano anterior, cujo
formato este segue: `docs/superpowers/plans/2026-11-28-crescimento-fase-2-livro.md`;
decisões da execução dela: `.superpowers/sdd/2026-11-28-crescimento-fase-2-livro/progress.md`.

## O que já existe (Fases 1–2, neste branch) e muda de forma aqui

- O ciclo tem 5 etapas (`run_cycle.STAGES`); passa a ter 6 (decisão T4).
- `CheckGap.settle(gap_id, book_attempts, max_book_attempts)` é a costura da
  Fase 3: hoje `stuck` no limite de livros; passa a exigir um ajuste antes.
- `search_is_broken(passages, warnings, strategies)`
  (`application/growth/search_and_judge.py`) é a regra 503 dentro do
  crescimento; `SearchAndJudge` grava e julga. Uma busca quebrada nunca vira
  evidência (regra P4 da Fase 2), e uma queda (Gutendex, Qdrant) nunca grava
  estado permanente (regra de queda da Fase 2, Task 11).
- `DiagnoseGaps` grava `evidence = {"relevant": [keys], "questions": [search_ids]}`
  e para na primeira pergunta com passagem `relevant`: as chaves de `relevant`
  são da **última** busca de `questions` (`tests/test_diagnose_gaps.py:124`).
- A configuração da busca vem de `settings()` (`strategies`, `weights`, `rrf_k`,
  `sparse_min_top_score`, `rerank_candidates`); o piso do esparso mora dentro do
  `SparseStrategy`; `?strategy=` troca a lista por requisição
  (`routers/search.py::_search_for`).

## Decisões do controlador (vinculantes; copiadas para cá)

- **T1.** Mover a lógica reutilizável de `tools/evaluate.py` (`satisfies`,
  `rank_of_hit`, captura dos rankings por estratégia, replay pelo
  `SearchAcervo` real, métricas, tabela de degradação) e de
  `tools/generate_gold.py` (geração de perguntas literais + a guarda
  `books_containing(c) == {id}`) para um pacote novo `application/evaluation`
  (portas em `domain/evaluation`, só stdlib). `tools/evaluate.py`,
  `tools/generate_gold.py` e `tools/verify_gold.py` ficam fachadas finas cuja
  saída impressa é idêntica byte a byte à de hoje — provado por um teste que
  compara a saída das fachadas com arquivos de referência gravados pelo código
  de antes — e os testes existentes continuam verdes. Isto vem primeiro (é o
  refactor mais arriscado), em mais de uma task.
- **T2.** Tabela `search_config` (versionada: `version`, `params` JSONB,
  `created_at`, `origin` `env|growth|user`, `active`, `measures` JSONB).
  `params`: `strategies`, `weights`, `rrf_k`, `sparse_min_top_score`,
  `rerank_candidates`. Na primeira subida sem linha, as settings do ambiente são
  gravadas como versão 1 (origem `env`) — pelo provisionamento do `acervo infra
  start` **e**, preguiçosamente, pelo leitor quando faltar (a API nunca aplica o
  schema; tabela ausente vira aviso no log e cai nas settings, como a postura da
  Fase 1). O `SearchAcervo` lê a ativa por uma porta (cacheada; invalidada
  quando `activate`/aceite muda, mais um TTL curto para um segundo processo ver
  a troca); `?strategy=` continua sobrepondo por requisição. `GET
  /search/config` (ativa + lista), `POST /search/config/{version}/activate`.
  `search_log` grava `config_version` por busca (coluna aditiva).
- **T3.** Gabarito gerado dos livros de crescimento: a API escreve
  `<GROWTH_GOLD_DIR>/<book_id>.json` com `"source": "generated"`, padrão
  `GROWTH_GOLD_DIR = dados/gold/<ACERVO_VERSION>/books` (fora do git, por
  versão), nunca em `tests/gold/`. `tools/gold.py` carrega `tests/gold/books`
  mais essa pasta (quando existe), para o harness ver os livros de crescimento;
  documentado. A geração roda no `growth_followup` depois de um ingest de
  crescimento `completed` (sem LLM), antes do `CheckGap`. Falha ao gerar vira
  log, nunca falha o followup.
- **T4.** `TuneSearch` (`application/growth/tune_search.py`), etapa `6/6 tune`
  do ciclo (renumerado: `1/6 import backlog`, `2/6 judge sample`, `3/6 group
  gaps`, `4/6 diagnose`, `5/6 grow`, `6/6 tune`; a lista numa constante só).
  Roda no máximo uma vez por ciclo, e só se alguma lacuna está `misranked`, ou
  `missing` com `book_attempts ≥ 1` e ainda aberta. Também um job manual
  `tune_search` por `POST /search/config/tune` (202). Grade em torno da ativa:
  cada peso ±0,2 (com piso 0), `rrf_k ∈ {30, 60, 90}`, subconjuntos não vazios
  das estratégias configuradas; rerank fora da grade. Rankings capturados uma
  vez por pergunta por estratégia, replay de todas as candidatas pela fusão do
  `SearchAcervo` real (como `tools/evaluate.py`). Conjunto de medida: perguntas
  do gabarito cujos livros estão ingeridos + perguntas das lacunas
  (`open`/`diagnosed`/`closed`) + buscas marcadas `useful` pelo cliente ou
  `served` pelo juiz. Acerto: pergunta do gabarito ⇒ a sua expectativa; as
  outras ⇒ o top-8 contém um `(book_id, path)` marcado relevante (juiz
  `relevant` ou passagem do cliente) para aquela pergunta. Só a melhor
  candidata tem as passagens novas e não julgadas do top-8 das perguntas sem
  gabarito julgadas, no máximo `tune_judge_calls` (padrão 15) chamadas do
  `LlmBudget` do ciclo, e o aceite é recalculado. Aceite se os três: ganho
  líquido (acertos só da candidata menos acertos só da ativa, par a par) ≥
  `tune_min_net_wins` (padrão 3); tabela de degradação do gabarito não piora;
  nenhuma pergunta de lacuna `closed` perde o acerto. Aceita ⇒ versão nova ativa
  (origem `growth`, medidas gravadas); rejeitada ⇒ registrada também (linha com
  `active=false` e as medidas). Ajustes novos `tune_min_net_wins`,
  `tune_judge_calls` (faixas validadas, `PATCH`áveis, nos schemas da API).
- **T5.** A costura `CheckGap.settle` da Fase 2: uma lacuna em
  `max_book_attempts` só vira `stuck` depois que ao menos um ajuste a cobriu
  (coluna nova `gap.tune_attempts`, incrementada quando um `TuneSearch` incluiu
  as perguntas dela); senão fica aberta para o ajuste do próximo ciclo. Lacuna
  que teve os dois e continua aberta ⇒ `stuck`. Os testes da Fase 2 mantêm a
  semântica onde não conflitam; os que conflitam são atualizados.
- **T6.** Conceitos (6.8.3): para uma lacuna `misranked`, se a rota por conceito
  (o `SearchConcepts` + `ConceptReader.positions` existentes, no processo, sem
  HTTP) alcança um fragmento de passagem que o juiz marcou relevante para a
  lacuna, enfileira um `resolve_concepts` por ciclo no máximo e registra na
  evidência da lacuna (`concept_route: true`). Sem LLM nessa conferência.
- **T7.** Orçamento, falhas, camadas: as regras da Fase 2 (`BudgetExhausted` ⇒ a
  etapa para com `"budget_exhausted": true`; `AnnotatorUnavailable` para o job
  com o progresso gravado; a regra de busca quebrada de
  `application/growth/search_and_judge.py`; uma queda nunca grava estado
  permanente — um ajuste cuja captura falhou não é aceito nem contado como
  tentativa de ajuste). `domain` só stdlib; `application` importa só `domain` +
  `shared`.
- **T8.** Schema aditivo (`search_config`, `search_log.config_version`,
  `gap.tune_attempts`, colunas novas de `growth_settings`), vocabulário por FK,
  `schema_version` `'5.0'`. `openapi.json` regenerado com `PYTHONPATH=src` +
  `tests/test_openapi_contract.py`. Task final: docs (`CLAUDE.md` seção do
  crescimento → "Fases 1 a 3", a seção de `GET /search` dizendo que a
  configuração das estratégias mora em `search_config`, `docs/COMANDOS.md`,
  `docs/COMO_USAR.md`) e um ensaio offline na 0.0.98 (sem cota de LLM;
  `PYTHONPATH='src;tools'` para `python` puro) escrito em
  `docs/medicoes/2026-11-28-crescimento-fase-3.txt`. Nunca escrever na 1.0.1/
  1.1.0, nunca parar as portas 8000/8001.

## Decisões deste plano (onde o spec e as regras deixavam escolha)

- **E-a. `POST /search/config` cria uma versão de origem `user`.** Sem rota,
  `user` do vocabulário (T2) seria inalcançável, e a grade (só subconjuntos da
  ativa) nunca poderia devolver uma estratégia removida: pôr o `sparse` de volta
  é decisão do usuário, por essa rota. Campos ausentes herdam da ativa;
  `activate` opcional (padrão `false`).
- **E-b. A grade colapsa o que não muda o ranking.** Um subconjunto de uma
  estratégia só gera uma candidata (peso e `rrf_k` não mudam a ordem de uma lista
  sozinha); `rrf_k` percorre `{30, 60, 90} ∪ {rrf_k da ativa}`; candidatas com a
  mesma `SearchParams.key()` (pesos só das estratégias usadas) contam uma vez; a
  ativa fica fora da grade. Com a ativa `dense,lexical` (1,0 / 1,2, `k` 60): 2
  candidatas de uma estratégia + 9 pares de pesos × 3 valores de `k` − a ativa
  = 28.
- **E-c. Acerto é no top-8 para as três classes de pergunta** (o gabarito pela
  expectativa via `rank_of_hit`, as outras pelo veredito). A "tabela de
  degradação" é a do `tools/evaluate.py` (`application.evaluation.metrics.degradation`)
  sobre a família de uma configuração: todos os subconjuntos não vazios das suas
  estratégias com os mesmos pesos e `rrf_k`, nas perguntas do gabarito. "Não
  piora" = `len(degradação da candidata) <= len(degradação da ativa)`.
- **E-d. Relevante para uma pergunta** = qualquer busca com o mesmo
  `question_norm`: passagem `relevant` em algum `search_judgement_passage`,
  passagem de um aviso `useful`/`partial` do cliente (`client`) e, numa lacuna
  `misranked`, as chaves `evidence["relevant"]` do diagnóstico, atribuídas à
  pergunta da busca `evidence["questions"][-1]` (o `DiagnoseGaps` para nela).
  "Julgada" = qualquer veredito ou menção do cliente.
- **E-e. O juízo do ajuste grava buscas de origem nova `tune`** (fora de
  `TRAFFIC_ORIGINS`): uma por pergunta julgada, com **só** as passagens novas do
  top-8 da melhor candidata como `hits`, `params = {"tune": run_id, "config":
  params.to_dict(), "unjudged_only": true}`. O veredito volta a valer para o
  `question_norm` (E-d): retomar um ajuste interrompido não paga o juízo de novo.
- **E-f. Juízo só quando pode mudar o aceite.** Com `net + potential <
  tune_min_net_wins` (`potential` = perguntas sem gabarito que a melhor erra e
  têm passagem não julgada no top-8) nenhuma chamada é feita. Ordem das
  perguntas julgadas: de lacuna aberta, de lacuna fechada, `served`; dentro de
  cada uma, a ordem do conjunto.
- **E-g. A melhor candidata** = ordenação estável por `(-net, -mrr no gabarito,
  distância à ativa, posição na grade)`; `distance` conta estratégias trocadas +
  pesos mudados (das estratégias usadas) + `rrf_k` mudado.
- **E-h. Tentativa de ajuste** = um `TuneSearch` que capturou e reproduziu sem
  falha (aceito ou não, com ou sem candidata); conta +1 em `tune_attempts` das
  lacunas `open`/`diagnosed` com ao menos uma pergunta no conjunto, **no fim** da
  execução (uma falha de cota no meio do juízo não conta). O job manual conta
  igual. Reabrir uma lacuna zera `tune_attempts` (como `book_attempts`, D-e).
- **E-i. O `stuck` depois do ajuste é só das lacunas elegíveis**: `missing` com
  `book_attempts >= max_book_attempts`, ou `misranked` com `tune_attempts >=
  MAX_TUNE_ATTEMPTS = 3` (sem isso uma `misranked` voltaria todo dia). Com o
  ajuste aceito, a elegível é reconferida (`CheckGap` sem tentativa de livro):
  `closed` fecha, `open` vira `stuck`, `deferred` espera; rejeitado ⇒ `stuck`.
  Reconferir as outras lacunas depois de uma troca é o "close and propose" da
  Fase 4.
- **E-j. Lacuna esperando o ajuste não ganha livro.** `GrowBooks` pula a lacuna
  `missing` com `book_attempts >= max_book_attempts`.
- **E-k. O piso do esparso passa para o `SearchAcervo`** (`sparse_floor`, a lista
  `sparse` inteira cai quando o primeiro score fica abaixo), lido da
  configuração; as estratégias de produção são construídas com
  `SparseStrategy(min_top_score=0.0)`. É o mesmo corte que o replay aplica às
  linhas capturadas, então produção e medida cortam no mesmo lugar.
- **E-l. Leitor tolerante.** `ActiveSearchConfig` (TTL 30 s): sem linha ativa grava
  a versão 1 (`ensure_initial`); erro (tabela ausente) ⇒ settings, versão `None`,
  um aviso por TTL. Um `TuneSearch` sem configuração gravada (versão `None`) não
  roda (`{"ran": false, "reason": "no search config"}`).
- **E-m. O harness mede as settings do ambiente por padrão.** `tools/evaluate.py
  --config active|<versão>` mede uma configuração gravada; sem a flag, a saída
  não muda.
- **E-n. Gabarito em duas pastas.** `tools/gold.py`: diretório explícito = só ele
  (os testes existentes); sem argumento = `tests/gold/books` + `GROWTH_GOLD_DIR`
  se existir. Um livro com arquivo nas duas ⇒ `GoldError` nomeando as duas.
  `GenerateGrowthGold` nunca escreve para um livro com arquivo à mão.
  `verify_gold.py --books` passa a ter padrão `None` (as duas pastas).
  `tools/test_instance.py down` apaga `dados/gold/<versão>/`.
- **E-o. Conceitos:** até `diagnose_questions` perguntas por lacuna, até 3
  conceitos por pergunta (`SearchConcepts(q, 3)`), `positions(id, 500)`; o
  `resolve_concepts` só é enfileirado quando alguma lacuna **passou** a ter
  `concept_route` neste ciclo e não há um na fila.
- **E-p. Conjunto de medida:** gabarito só com todos os `anchor_books` ingeridos;
  perguntas `served` limitadas às 200 mais recentes (`MAX_SERVED_QUESTIONS`);
  perguntas sem gabarito deduplicadas por `question_norm` (lacuna `closed` >
  lacuna aberta > `served`).

## Global Constraints

- D1: `GET /search` nunca chama LLM; o juízo do ajuste roda só dentro de jobs.
- `domain/*` importa só stdlib (e `domain.*`); `application/*` só `domain` +
  `shared` (+ `application.*`) (`tests/test_dependency_rule.py`).
- Toda tabela nova é aditiva em `schema.sql`, num bloco `-- Growth loop (Fase 3:
  tuning)` depois do da Fase 2 e antes de `schema_version`; coluna nova em tabela
  existente por `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`; `schema_version`
  continua `'5.0'`; vocabulário por FK, semeado com `INSERT ... ON CONFLICT DO
  NOTHING`. Os seeds que `tests/test_growth_schema.py` lê pelo **primeiro**
  `INSERT INTO <tabela>` são editados no lugar (`search_origin`, o `job_kind`
  do bloco da Fase 1).
- LLM: `LLMAuthError`/`LLMUsageLimitError` ⇒ `AnnotatorUnavailable` (para o job,
  progresso gravado); outra falha conta e segue; 3 seguidas ⇒
  `AnnotatorUnavailable`. Sem retry. `BudgetExhausted` ⇒ a etapa para com
  `"budget_exhausted": True` (D-b da Fase 2).
- Valores novos: `tune_min_net_wins = 3` (1..100), `tune_judge_calls = 15`
  (0..100), `WEIGHT_STEP = 0.2`, `RRF_KS = (30, 60, 90)`, `TOP = 8`,
  `MAX_TUNE_ATTEMPTS = 3`, `MAX_SERVED_QUESTIONS = 200`, TTL da configuração
  30 s, `GROWTH_GOLD_DIR` padrão `dados/gold/<ACERVO_VERSION>/books`.
- Faixas de `SearchParams`: estratégias não vazias, de `("dense", "sparse",
  "lexical")`, sem repetir; peso 0..10; `rrf_k` 1..1000;
  `sparse_min_top_score` 0..1; `rerank_candidates` 1..200.
- As fachadas `tools/evaluate.py`, `tools/generate_gold.py`, `tools/verify_gold.py`
  imprimem byte a byte o que imprimem hoje (Task 1 grava a referência antes de
  mexer em qualquer coisa).
- Livro nunca é apagado; nada escreve em `tests/gold/` a partir da API.
- Teste nenhum chama gutendex.com/gutenberg.org (fixture `no_external_calls`).
  Testes live que escrevem usam `isolated_instance` (`ACERVO_VERSION=0.0.98`).
- Numeração de etapa: só `RunGrowthCycle` (as 6) e `TuneSearchJob` (`1/1 tune`)
  a conhecem; `TuneGaps`, `TuneSearch`, `TuneMeasure`, `ConceptRoute` só fazem
  `set_total`/`advance`/`detail`.
- Identificadores, docstrings e comentários em inglês; prosa de docs em
  português.
- Todo commit termina com a linha
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Uma busca de produção depois de o ajuste tirar uma estratégia** — a regra
   503 conta as estratégias que de fato rodaram (as da configuração resolvida),
   não as do objeto montado no boot; senão uma queda do Qdrant com a ativa só
   `dense` nunca é "quebrada" e vira lacuna falsa. Teste: Task 7
   `test_the_broken_rule_counts_the_resolved_strategies`.
2. **API reiniciada sem `acervo infra start` (sem a tabela `search_config`)** —
   `/search` responde 200 com as settings, `config_version` nulo, um aviso por
   TTL em vez de um por busca. Teste: Task 7
   `test_a_missing_table_falls_back_to_the_settings_and_warns_once_per_ttl`.
3. **Qdrant fora às 03:00, no meio da captura** — nenhuma linha em
   `search_config`, nenhuma `tune_attempts`, nenhuma lacuna `stuck` por causa
   disso. Teste: Task 10
   `test_a_failed_capture_records_nothing_and_counts_no_tune_attempt`; Task 12
   `test_an_outage_in_the_tune_makes_nothing_stuck`.
4. **Ativação num processo, leitura no outro** (a 8000 e um standby) — a troca
   aparece no outro processo em até um TTL, e no próprio na hora. Teste: Task 7
   `test_a_change_made_elsewhere_is_seen_after_the_ttl` e
   `test_invalidate_reads_the_store_again_at_once`.
5. **Livro de crescimento que também tem gabarito à mão** (ou arquivo deixado nas
   duas pastas) — a API não escreve o arquivo gerado; o carregador recusa um
   livro nas duas pastas nomeando ambas, em vez de perder um em silêncio. Teste:
   Task 3 `test_a_book_with_hand_written_gold_gets_no_growth_file` e
   `test_a_book_in_both_directories_is_refused`.

---

## File Structure

```
src/domain/evaluation/__init__.py
src/domain/evaluation/ports.py         GoldCorpus, GoldSource, GoldFileStore
src/domain/evaluation/gold.py          KINDS, GoldError, GoldBook, validate_books
src/domain/evaluation/tuning.py        MeasureQuestion, grid, family, distance, is_hit, compare, acceptance, rank_scored
src/domain/retrieval/search_config.py  KNOWN_STRATEGIES, DEFAULT_STRATEGIES, CONFIG_ORIGINS, parse_strategy_names, SearchParams, SearchConfig
src/domain/retrieval/ports.py          (+ SearchConfigStore, SearchConfigSource)
src/domain/growth/{records,settings,gaps,ports}.py  (+ tune origin, tune_* settings, tune_attempts, GapStore/SearchLog ampliados)
src/domain/jobs/job.py                 (+ TUNE_SEARCH)
src/application/evaluation/__init__.py
src/application/evaluation/matching.py       normalise, satisfies, rank_of_hit
src/application/evaluation/replay.py         CAPTURE_LIMIT, Replay, NoNeighbours, CachingHydrator, ReplayDefaults, capture, replay_search
src/application/evaluation/metrics.py        metrics, lost, degradation_pairs, degradation
src/application/evaluation/gold_candidates.py  (movido de tools/)
src/application/evaluation/gold_file.py        (movido de tools/)
src/application/evaluation/generate_gold.py    STOPWORD_RATIO, DEFAULTS, generate, GenerateGrowthGold
src/application/retrieval/active_config.py     ActiveSearchConfig
src/application/retrieval/search_acervo.py     (+ config, strategy_factory, sparse_floor, config_version, resolve)
src/application/growth/search_and_judge.py     (+ resolved_search, judge_passages)
src/application/growth/{diagnose_gaps,import_backlog,record_search,check_gap,followup,grow_books,run_cycle}.py
src/application/growth/tune_measure.py   TuneMeasure, Replayed, CaptureFailed
src/application/growth/tune_search.py    TuneSearch, TuneSearchJob
src/application/growth/concept_route.py  ConceptRoute
src/application/growth/tune_gaps.py      TuneGaps
src/infrastructure/config/settings.py          (+ hand_gold_dir, growth_gold_dir)
src/infrastructure/config/search_params.py     env_search_params, replay_defaults
src/infrastructure/evaluation/__init__.py
src/infrastructure/evaluation/gold_files.py    load_gold, GoldFiles
src/infrastructure/persistence/postgres/repositories/gold_corpus.py           PostgresGoldCorpus
src/infrastructure/persistence/postgres/repositories/search_config_repository.py  SearchConfigRepository
src/infrastructure/persistence/postgres/repositories/{search_log,gap,growth_settings}_repository.py (ampliados)
src/infrastructure/persistence/postgres/schema.sql   (bloco Fase 3)
src/infrastructure/provisioning/lifecycle.py   (versão 1 da configuração)
src/presentation/strategies.py                 (re-exporta parse; build_strategies com sparse_floor)
src/presentation/api/routers/search.py         (config resolvida, config_version)
src/presentation/api/routers/search_config.py  GET/POST /search/config, activate, tune
src/presentation/api/schemas/search_config.py
src/presentation/api/schemas/growth.py         (+ tune_*, tune_attempts)
src/presentation/api/handlers.py               (+ tune_search)
src/presentation/container.py
tools/evaluate.py, tools/generate_gold.py, tools/verify_gold.py, tools/gold.py, tools/gold_candidates.py, tools/gold_file.py  (fachadas)
tools/test_instance.py, tools/growth_rehearsal.py
tests/fixtures/facades/*.txt                   referências da saída das fachadas (Task 1)
```

---

### Task 1: Referência das fachadas; `application/evaluation` — comparação, captura, replay, métricas, degradação

**Files:**
- Create: `tests/test_evaluation_facades.py`, `tests/fixtures/facades/` (gerados no Step 2), `src/application/evaluation/__init__.py`, `matching.py`, `replay.py`, `metrics.py`, `tests/test_evaluation_package.py`
- Modify: `tools/evaluate.py`
- Test: os novos + `tests/test_gold_matching.py`, `tests/test_evaluation_cache.py`, `tests/test_fusion.py`, `tests/test_rerank.py` sem edição

**Interfaces:**
- Produces (`application/evaluation/matching.py`, corpo movido verbatim de `tools/evaluate.py`): `normalise(text: str) -> str` (o antigo `_normalise`), `satisfies(expect: dict, fragment, anchor_books: list[int]) -> bool`, `rank_of_hit(expect: dict, passages, anchor_books: list[int]) -> int | None`.
- Produces (`application/evaluation/replay.py`):
  - `CAPTURE_LIMIT = 150`
  - `class Replay(name: str, rows: list)` com `execute(query, filters, limit) -> list[Result]` (o antigo `_Replay`); `class NoNeighbours` com `expand(passages) -> None`.
  - `class CachingHydrator(inner: PassageHydrator)` — `hydrate(keys)` pede ao `inner` só as chaves ainda não vistas e devolve do cache (chave ausente no `inner` fica ausente).
  - `@dataclass(frozen=True) ReplayDefaults(weights: dict, rrf_k: int, strategy_limit: int, strategy_timeout: float, default_top: int, rerank_candidates: int, rerank_min_top_score: float, sparse_min_top_score: float)`
  - `capture(questions: list[tuple[str, str]], strategies: list[RetrievalStrategy], prepare_query: Callable[[str], Query], limit: int = CAPTURE_LIMIT, on_question: Callable[[int, int, str], None] | None = None) -> dict[str, dict[str, list[list]]]` — `questions` = `(id, texto)`; para cada uma, `on_question(i, n, id)` antes, `query = prepare_query(texto)`, e `{s.name: [[r.book_id, r.path, r.score] for r in s.execute(query, Filters(), limit)]}`. Exceções sobem.
  - `replay_search(rankings: dict[str, list], strategies: Sequence[str], defaults: ReplayDefaults, hydrator: PassageHydrator, *, weights: dict[str, float] | None = None, rrf_k: int | None = None, sparse_floor: float | None = None, reranker: Reranker | None = None, rerank_floor: bool = True) -> SearchAcervo` — o corpo de `evaluate.build`: linhas de `sparse` descartadas quando vazias ou com `rows[0][2] < sparse_floor` (sem piso com `None`); `weights = {**defaults.weights, **(weights or {})}`; `rrf_k = rrf_k or defaults.rrf_k`; `prepare_query=lambda q: Query(text=q)`; `neighborhood=NoNeighbours()`; `rerank_min_top_score = defaults.rerank_min_top_score if rerank_floor else 0.0`.
- Produces (`application/evaluation/metrics.py`, verbatim): `metrics(ranks: dict) -> dict` (`top1`, `top3`, `recall`, `mrr`); `lost(results, smaller, bigger) -> list[tuple[str, int | None]]`; `degradation_pairs(configs: list[dict]) -> list[tuple[str, str]]` (o laço de pares de `report`, mesma ordem); `degradation(results: dict, configs: list[dict]) -> list[tuple[str, str, str, int | None]]` = `[(s, b, q, now) for s, b in degradation_pairs(configs) for q, now in lost(results, s, b)]`.
- `tools/evaluate.py` continua expondo, com o mesmo comportamento: `CACHE`, `CAPTURE_LIMIT`, `CONFIGS`, `RERANK_CONFIGS`, `satisfies`, `rank_of_hit`, `_normalise`, `corpus_fingerprint`, `reusable`, `capture(queries)`, `_Replay`, `_NoNeighbours`, `CachingReranker`, `build(config, rankings, hydrator, reranker)`, `evaluate(configs, queries, captured, reranker)`, `metrics`, `_lost`, `report`, `main`, e os nomes de módulo `settings` e `PassageHydrationRepository` (o teste os troca). `build` = `replay_search(rankings, config["strategies"], replay_defaults(settings()), hydrator, weights=config.get("weights"), sparse_floor=(s.sparse_min_top_score if config.get("sparse_floor", True) else None), reranker=reranker if config.get("rerank") else None, rerank_floor=config.get("rerank_floor", True))` — `replay_defaults` vem da Task 2; nesta task, um `_defaults(s)` local em `tools/evaluate.py` com os oito campos (a Task 2 o troca). `capture(queries)` monta `BgeM3`, `[DenseStrategy(), SparseStrategy(min_top_score=0.0), LexicalStrategy()]`, `PrepareQuery(model)` e chama a de `application` com `on_question=lambda i, n, qid: print(f"  [{i:>2}/{n}] {qid}", flush=True)`. `report` imprime a seção DEGRADATION a partir de `degradation(results, configs)`.

- [ ] **Step 1: Write the golden tests** (`tests/test_evaluation_facades.py`), against the code as it is now:

```python
GOLDEN = Path(__file__).parent / "fixtures" / "facades"
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"

def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    assert text == path.read_text(encoding="utf-8")

FIXED = SimpleNamespace(weights={"dense": 1.0, "sparse": 1.0, "lexical": 1.2}, rrf_k=60,
                        strategy_limit=150, strategy_timeout=5, default_top=8,
                        rerank_candidates=12, rerank_min_top_score=0.05,
                        sparse_min_top_score=0.05, strategies="dense,lexical")
KINDS_CYCLE = ["phrase", "rare_term", "thematic_native", "phrase", "spelling_drift", "rare_term"]
QUERIES = [{"id": f"q{i}", "kind": k, "question": f"question {i}",
            "expect": {"contains": f"<{i}>"}, "anchor_books": [11]}
           for i, k in enumerate(KINDS_CYCLE)]

def _rows(order, top):
    return [[11, f"p{j}", round(top - k * 0.01, 3)] for k, j in enumerate(order)]

def _captured():
    base = list(range(20))
    return {q["id"]: {"dense": _rows(base[i:] + base[:i], 0.9),
                      "sparse": _rows(base[::-1], 0.01 if i % 2 else 0.6),
                      "lexical": _rows(base[2 * i:] + base[:2 * i], 0.8)}
            for i, q in enumerate(QUERIES)}

class _Hydrator:      # fragment text "<j>" for path "pj", one work per key
    def hydrate(self, keys):
        return {k: HydratedFragment(
            fragment=Fragment(book_id=11, path=k.split(":")[1], work_key=f"w|{k}",
                              global_order=0, text=f"<{k.split(':')[1][1:]}>",
                              division_title="D"),
            book_title="B", author_names=["A"], url="u") for k in keys}

def _results(monkeypatch):
    monkeypatch.setattr(evaluate, "settings", lambda: FIXED)
    monkeypatch.setattr(evaluate, "PassageHydrationRepository", _Hydrator)
    return evaluate.evaluate(evaluate.CONFIGS, QUERIES, _captured(), None)

def test_evaluate_prints_and_ranks_the_same(monkeypatch, capsys):
    results = _results(monkeypatch)
    _golden("evaluate_evaluate.txt",
            capsys.readouterr().out + json.dumps(results, indent=1, sort_keys=True) + "\n")

def test_evaluate_report_is_byte_identical(monkeypatch, capsys):
    results = _results(monkeypatch)
    capsys.readouterr()
    evaluate.report(results, QUERIES, evaluate.CONFIGS)
    _golden("evaluate_report.txt", capsys.readouterr().out)

def test_verify_gold_output_is_byte_identical(tmp_path, monkeypatch, capsys):
    # tmp_path/11.json: q "a" contains "alpha" (book 11 only), "b" contains "beta" (11 and 12),
    # "c" division [11, "Nowhere"], "d" paths ["11:gone"]; tmp_path/12.json: one "phrase" "gamma"
    corpus = FakeCorpus(texts={11: ["alpha beta"], 12: ["beta gamma"], 13: ["x"]})
    monkeypatch.setattr(verify_gold, "PostgresCorpus", lambda: corpus)
    monkeypatch.setattr(sys, "argv", ["verify_gold.py", "--books", str(tmp_path)])
    code = verify_gold.main()
    _golden("verify_gold.txt", capsys.readouterr().out + f"exit {code}\n")

FRAGMENTS = [_fragment(f"Sentence number {i} speaks of Wordx{chr(97 + i)} beside the "
                       f"quiet harbour today. The tide turned slowly near Wordy{chr(97 + i)} "
                       f"this evening.", order=i) for i in range(26)]

def test_generate_gold_dry_run_is_byte_identical(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(verify_gold, "PostgresCorpus", _AcceptAllCorpus)
    monkeypatch.setattr(fragment_repository, "FragmentRepository", lambda: _Fragments(FRAGMENTS))
    monkeypatch.setattr(gold, "BOOKS", tmp_path)
    (tmp_path / "1.json").write_text(json.dumps(gold_file.empty(1, "T", "en")), encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["generate_gold.py", "1", "--dry-run"])
    code = generate_gold.main()
    _golden("generate_gold_dry_run.txt", capsys.readouterr().out + f"exit {code}\n")
```

(`FakeCorpus` importado de `tests/test_verify_gold.py`; `_fragment`/`_AcceptAllCorpus` de `tests/test_generate_gold.py`; `fragment_repository` = `infrastructure.persistence.postgres.repositories.fragment_repository`; `_Fragments(frags).for_book(id)` devolve `frags`. Os quatro testes leem só seams que a refatoração mantém: `evaluate.settings`, `evaluate.PassageHydrationRepository`, `verify_gold.PostgresCorpus`, o `FragmentRepository` importado dentro de `generate_gold.main`, `gold.BOOKS`.)

- [ ] **Step 2: Record the golden files from the unchanged code.** Run `$env:UPDATE_GOLDEN='1'; python -m pytest -q tests/test_evaluation_facades.py; Remove-Item Env:UPDATE_GOLDEN`, then `python -m pytest -q tests/test_evaluation_facades.py` — Expected: 4 passed both times. Open the four `.txt` files and check they are not empty and that `evaluate_report.txt` has a non-empty DEGRADATION section (if it says `none`, change the `lexical` rotation to `3 * i` and record again). `git diff --stat src tools` must be empty at this point.
- [ ] **Step 3: Commit the reference alone**

```powershell
git add tests/test_evaluation_facades.py tests/fixtures/facades
git commit -m "test(evaluation): pin the harness facades' output before moving their logic" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 4: Write the failing package tests** (`tests/test_evaluation_package.py`; `DEFAULTS = ReplayDefaults(weights={"dense": 1.0, "sparse": 1.0, "lexical": 1.2}, rrf_k=60, strategy_limit=150, strategy_timeout=5, default_top=8, rerank_candidates=12, rerank_min_top_score=0.05, sparse_min_top_score=0.05)`; `_Hydrator` copiado do arquivo de fachadas; `_FixedStrategy(name, rows)` devolve `Result`s das linhas; `_CountingHydrator` grava cada lista pedida e devolve um `HydratedFragment` por chave):

```python
def test_degradation_lists_a_top1_lost_by_a_bigger_config():
    results = {"dense": {"a": 1, "b": 2}, "dense+lexical": {"a": 3, "b": 1}}
    configs = [{"name": "dense", "strategies": ["dense"]},
               {"name": "dense+lexical", "strategies": ["dense", "lexical"]}]
    assert degradation(results, configs) == [("dense", "dense+lexical", "a", 3)]

def test_declared_pairs_follow_adds_to_and_weaker_than():
    configs = [{"name": "x", "strategies": ["dense"]},
               {"name": "x+r", "strategies": ["dense"], "adds_to": "x"},
               {"name": "x nf", "strategies": ["dense"], "weaker_than": "x"}]
    assert degradation_pairs(configs) == [("x", "x+r"), ("x nf", "x")]

def test_capture_calls_back_and_keeps_rows_as_lists():
    seen = []
    out = capture([("q1", "text")], [_FixedStrategy("dense", [(11, "p", 0.5)])],
                  lambda q: Query(text=q), on_question=lambda i, n, qid: seen.append((i, n, qid)))
    assert out == {"q1": {"dense": [[11, "p", 0.5]]}} and seen == [(1, 1, "q1")]

def test_replay_drops_a_sparse_ranking_below_the_floor():
    search = replay_search({"sparse": [[11, "p0", 0.01]], "dense": [[11, "p1", 0.9]]},
                           ["dense", "sparse"], DEFAULTS, _Hydrator(), sparse_floor=0.05)
    passages, _, _ = search("q", Filters())
    assert [p.fragment.path for p in passages] == ["p1"]

def test_caching_hydrator_asks_each_key_once():
    inner = _CountingHydrator()
    h = CachingHydrator(inner)
    h.hydrate(["11:a", "11:b"]); h.hydrate(["11:b", "11:c"])
    assert inner.asked == [["11:a", "11:b"], ["11:c"]]
```

- [ ] **Step 5: Run** `python -m pytest -q tests/test_evaluation_package.py` — Expected: FAIL (`ModuleNotFoundError: application.evaluation`).
- [ ] **Step 6: Implement** the three modules, then turn `tools/evaluate.py` into the facade described above (move, don't rewrite: the function bodies are cut from `tools/evaluate.py` and pasted).
- [ ] **Step 7: Run** `python -m pytest -q tests/test_evaluation_package.py tests/test_evaluation_facades.py tests/test_gold_matching.py tests/test_evaluation_cache.py tests/test_rerank.py tests/test_dependency_rule.py` — Expected: PASS (the facade tests unchanged, without `UPDATE_GOLDEN`).
- [ ] **Step 8: Commit**

```powershell
git add src/application/evaluation tools/evaluate.py tests/test_evaluation_package.py
git commit -m "refactor(evaluation): matching, capture, replay, metrics and degradation move to application" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Geração do gabarito em `application/evaluation`; `GoldCorpus`; fachadas `generate_gold`/`verify_gold`

**Files:**
- Create: `src/domain/evaluation/__init__.py`, `src/domain/evaluation/ports.py`, `src/application/evaluation/gold_candidates.py`, `gold_file.py`, `generate_gold.py`, `src/infrastructure/persistence/postgres/repositories/gold_corpus.py`, `src/infrastructure/config/search_params.py` (só `replay_defaults` nesta task)
- Modify: `tools/gold_candidates.py`, `tools/gold_file.py`, `tools/generate_gold.py`, `tools/verify_gold.py`, `tools/evaluate.py` (troca `_defaults` por `replay_defaults`), `tests/test_port_conformance.py`
- Test: `tests/test_evaluation_facades.py`, `tests/test_generate_gold.py`, `tests/test_gold_candidates.py`, `tests/test_gold_file.py`, `tests/test_verify_gold.py` sem edição; `tests/test_port_conformance.py` (um par)

**Interfaces:**
- Produces (`domain/evaluation/ports.py`): `class GoldCorpus(Protocol)` com `books() -> set[int]`, `books_containing(text: str) -> set[int]`, `lexeme_count(text: str, fts_config: str) -> int`, `divisions_titled(book_id: int, title: str) -> int`, `missing_paths(keys: list[str]) -> list[str]` (o `verify_gold.Corpus` de hoje). `GoldSource` e `GoldFileStore` são da Task 3 (o arquivo os recebe lá).
- Produces (`application/evaluation/gold_candidates.py`, `gold_file.py`): os módulos de `tools/` movidos verbatim (sem o `sys.path.insert`). `tools/gold_candidates.py` e `tools/gold_file.py` viram `from application.evaluation.gold_candidates import *  # noqa: F401,F403` (idem `gold_file`).
- Produces (`application/evaluation/generate_gold.py`): `STOPWORD_RATIO = 0.35`, `_MAX_LOOKUPS = 60`, `DEFAULTS = {"phrase": 4, "phrase_stopword": 3, "rare_term": 3}`, `unique_to(corpus: GoldCorpus, book_id: int, text: str) -> bool` (o `_unique_to`), `generate(book_id: int, corpus: GoldCorpus, fragments: list[Fragment], wanted: dict[str, int]) -> list[dict]` — verbatim.
- Produces (`infrastructure/persistence/postgres/repositories/gold_corpus.py`): `class PostgresGoldCorpus` (o `verify_gold.PostgresCorpus` movido verbatim, com `_CURLY`/`_STRAIGHT`).
- Produces (`infrastructure/config/search_params.py`): `replay_defaults(s) -> ReplayDefaults` lendo os oito atributos de `s` (aceita qualquer objeto com eles — o `FIXED` do teste).
- Fachadas: `tools/verify_gold.py` mantém `Problem`, `Corpus = GoldCorpus`, `PostgresCorpus = PostgresGoldCorpus`, `_CURLY`, `_STRAIGHT`, `exit_code`, `corpus_problems`, `anchor_problems`, `balance`, `main` (as checagens ficam em `tools/`: só servem ao script). `tools/generate_gold.py` mantém `STOPWORD_RATIO`, `DEFAULTS`, `_unique_to = unique_to`, `generate`, `_book_row`, `main`; `main` continua chamando `verify_gold.PostgresCorpus()` e importando `FragmentRepository` dentro da função.

- [ ] **Step 1: Add the port pair** to `PAIRS` in `tests/test_port_conformance.py`: `(GoldCorpus, PostgresGoldCorpus)`.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_port_conformance.py` — Expected: FAIL (import).
- [ ] **Step 3: Implement** the moves and facades.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_evaluation_facades.py tests/test_generate_gold.py tests/test_gold_candidates.py tests/test_gold_file.py tests/test_verify_gold.py tests/test_port_conformance.py tests/test_dependency_rule.py` — Expected: PASS (live ones skip without Postgres). With the 0.0.98 instance up, also `$env:ACERVO_VERSION='0.0.98'; python -m pytest -q -m live tests/test_gold_generation_live.py` — Expected: PASS or skip (empty acervo).
- [ ] **Step 5: Commit**

```powershell
git add src/domain/evaluation src/application/evaluation src/infrastructure/persistence/postgres/repositories/gold_corpus.py src/infrastructure/config/search_params.py tools/gold_candidates.py tools/gold_file.py tools/generate_gold.py tools/verify_gold.py tools/evaluate.py tests/test_port_conformance.py
git commit -m "refactor(evaluation): literal gold generation and its corpus port move out of tools" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Gabarito dos livros de crescimento — duas pastas, `GenerateGrowthGold`, o followup gera

**Files:**
- Create: `src/domain/evaluation/gold.py`, `src/infrastructure/evaluation/__init__.py`, `src/infrastructure/evaluation/gold_files.py`, `tests/test_growth_gold.py`
- Modify: `src/domain/evaluation/ports.py`, `src/application/evaluation/generate_gold.py`, `src/infrastructure/config/settings.py`, `tools/gold.py`, `tools/verify_gold.py` (padrão de `--books`), `tools/test_instance.py`, `src/application/growth/followup.py`, `src/presentation/container.py`
- Test: `tests/test_growth_gold.py`, `tests/test_growth_followup.py` (acrescentar), `tests/test_test_instance.py` (acrescentar); `tests/test_gold.py`, `tests/test_gold_set.py`, `tests/test_gold_migration.py`, `tests/test_by_book.py` sem edição

**Interfaces:**
- Produces (`domain/evaluation/gold.py`, movido de `tools/gold.py` com as mesmas mensagens): `KINDS`, `class GoldError(ValueError)`, `@dataclass(frozen=True) GoldBook(id, title, language, note, queries)`, `validate_books(files: list[tuple[str, str, dict]]) -> dict[int, GoldBook]` — `files` = `(nome da pasta, nome do arquivo, conteúdo)`, na ordem de leitura; a validação de `load_by_book` sem o I/O, com as mensagens de hoje (que nomeiam só o arquivo), mais uma: o mesmo `book` em duas pastas ⇒ `GoldError(f"book {id} has a gold file in {pasta_a}/{arquivo} and {pasta_b}/{arquivo}")`.
- Produces (`domain/evaluation/ports.py`): `GoldSource(Protocol).questions() -> list[dict]`; `GoldFileStore(Protocol)`: `hand_written(book_id: int) -> bool`, `read(book_id: int) -> dict | None`, `write(book_id: int, payload: dict) -> str` (o caminho escrito).
- Produces (`infrastructure/config/settings.py`): campo `growth_gold_dir_override: str` (env `GROWTH_GOLD_DIR`, padrão `""`); propriedades `hand_gold_dir -> Path` (`ROOT / "tests" / "gold" / "books"`) e `growth_gold_dir -> Path` (o override, ou `data_dir / "gold" / acervo_version / "books"`).
- Produces (`infrastructure/evaluation/gold_files.py`):
  - `load_gold(directories: list[Path], optional: tuple[Path, ...] = ()) -> dict[int, GoldBook]` — toda pasta de `directories` tem de existir (`GoldError("gold directory does not exist: …")`, a mensagem de hoje); as de `optional` são lidas só se existirem; os `*.json` de cada uma, ordenados, vão juntos para `validate_books` como `(pasta.name, arquivo.name, json)`.
  - `class GoldFiles(hand_dir: Path, growth_dir: Path)` implementa `GoldSource` (`questions()` = todas as perguntas de `load_gold([hand_dir], (growth_dir,))` por id de livro) e `GoldFileStore` (`hand_written` = existe `hand_dir/<id>.json`; `read` lê `growth_dir/<id>.json` ou `None`; `write` cria a pasta, grava em `<id>.json.tmp` e troca com `os.replace`, JSON `ensure_ascii=False, indent=2` + `"\n"`).
- Produces (`application/evaluation/generate_gold.py`): `@dataclass GenerateGrowthGold(corpus: GoldCorpus, fragments: Callable[[int], list[Fragment]], metadata: Callable[[int], tuple[str, str] | None], files: GoldFileStore)`, `__call__(book_id: int) -> dict`:
  - `files.hand_written(book_id)` ⇒ `{"book_id": id, "skipped": "hand-written gold exists"}`;
  - sem fragmentos ⇒ `{"book_id": id, "skipped": "no fragments"}`;
  - `entries = generate(book_id, corpus, fragments, DEFAULTS)`; `existing = files.read(book_id) or {**gold_file.empty(id, title, language), "source": "generated"}` (`metadata` ausente ⇒ título `""`, língua `"en"`); `merged, added = gold_file.merge(existing, entries)`; escreve só com `added`; devolve `{"book_id", "added": len(added), "path": <caminho ou None>}`.
- `tools/gold.py` (fachada): `BOOKS`, `KINDS`, `GoldError`, `Book = GoldBook`, `load_by_book(directory: Path | None = None)` — `directory` dado ⇒ `load_gold([directory])`; `None` ⇒ `load_gold([BOOKS], (settings().growth_gold_dir,))`; `load_all`, `load_required`, `covered`, `covered_books` com o mesmo `directory=None`. Docstring: os livros de crescimento vêm da segunda pasta. `verify_gold.py --books` padrão `None`.
- `GrowthFollowup` ganha `generate_gold: Callable[[int], dict] | None = None` (depois de `today`). Em `_completed`, só no ramo **não** pulado, logo depois de `record_book` e antes de `check_gap`: `out["gold"] = self._gold(book_id)`, onde `_gold` devolve o resultado, ou `{"error": str(exc)}` e loga `warning` para qualquer `Exception` (`JobCancelled` sobe).
- Container: `GoldFiles(s.hand_gold_dir, s.growth_gold_dir)`; `GenerateGrowthGold(corpus=PostgresGoldCorpus(), fragments=fragments.for_book, metadata=lambda i: (m.title, (m.languages or ["en"])[0]) if (m := books.metadata_for(i)) else None, files=gold_files)` ligado ao `growth_followup`.
- `tools/test_instance.py down` remove `settings().data_dir / "gold" / <versão>` (`shutil.rmtree(..., ignore_errors=True)`), depois do `DROP DATABASE`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_growth_gold.py
def test_the_default_load_reads_both_directories(tmp_path):
    hand, grown = tmp_path / "hand", tmp_path / "grown"
    _book(hand, 11, ["a-1"]); _book(grown, 99, ["ph-99-x"])
    assert sorted(load_gold([hand], (grown,))) == [11, 99]

def test_a_missing_growth_directory_is_not_an_error(tmp_path):
    _book(tmp_path / "hand", 11, ["a-1"])
    assert list(load_gold([tmp_path / "hand"], (tmp_path / "none",))) == [11]

def test_a_book_in_both_directories_is_refused(tmp_path):
    _book(tmp_path / "hand", 11, ["a-1"]); _book(tmp_path / "grown", 11, ["b-1"])
    with pytest.raises(GoldError, match="hand/11.json.*grown/11.json"):
        load_gold([tmp_path / "hand"], (tmp_path / "grown",))

def test_growth_gold_is_written_with_the_generated_source(tmp_path):
    files = GoldFiles(tmp_path / "hand", tmp_path / "grown")
    use = GenerateGrowthGold(_AcceptAllCorpus(), lambda i: FRAGMENTS, lambda i: ("Title", "pt"), files)
    out = use(1)
    payload = json.loads((tmp_path / "grown" / "1.json").read_text(encoding="utf-8"))
    assert out["added"] > 0 and payload["source"] == "generated" and payload["language"] == "pt"
    assert all(q["source"] == "generated" for q in payload["queries"])

def test_generating_twice_adds_nothing(tmp_path):
    # second call → {"added": 0, "path": None}; file unchanged

def test_a_book_with_hand_written_gold_gets_no_growth_file(tmp_path):
    _book(tmp_path / "hand", 1, ["a-1"])
    out = GenerateGrowthGold(_AcceptAllCorpus(), lambda i: FRAGMENTS, lambda i: None,
                             GoldFiles(tmp_path / "hand", tmp_path / "grown"))(1)
    assert out["skipped"] == "hand-written gold exists" and not (tmp_path / "grown").exists()

def test_the_growth_gold_dir_is_per_version(monkeypatch):
    monkeypatch.delenv("GROWTH_GOLD_DIR", raising=False)
    s = Settings(acervo_version="0.0.98")
    assert s.growth_gold_dir.parts[-4:] == ("dados", "gold", "0.0.98", "books")

def test_tools_gold_without_a_directory_includes_the_growth_books(tmp_path, monkeypatch):
    _book(tmp_path / "hand", 11, ["a-1"]); _book(tmp_path / "grown", 99, ["ph-99-x"])
    monkeypatch.setattr(gold, "BOOKS", tmp_path / "hand")
    monkeypatch.setattr(gold, "settings", lambda: SimpleNamespace(growth_gold_dir=tmp_path / "grown"))
    assert gold.covered_books() == {11, 99} and gold.covered_books(tmp_path / "hand") == {11}

# tests/test_growth_followup.py
def test_a_completed_growth_book_gets_its_gold_before_the_check():
    # generate_gold records calls; check_gap records calls → order ["gold 11", "check 4"]; out["gold"] present
def test_a_gold_failure_is_logged_and_the_gap_is_still_checked():
    # generate_gold raises RuntimeError → out["gold"] == {"error": "..."}; check_gap called
def test_a_skipped_ingest_generates_no_gold():

# tests/test_test_instance.py
def test_down_removes_the_versions_gold_directory(tmp_path, monkeypatch):
```

(`_book(dir, id, ids)` escreve `{"book": id, "title": "T", "language": "en", "queries": [{"id": i, "kind": "phrase", "question": i, "expect": {"contains": i}, "anchor_books": [id]} …]}`; `FRAGMENTS` e `_AcceptAllCorpus` importados de `tests/test_evaluation_facades.py`/`tests/test_generate_gold.py`. Os stubs acima sem corpo: `test_generating_twice_adds_nothing` — a segunda chamada devolve `{"added": 0, "path": None}` e o arquivo não muda (`stat().st_mtime_ns` igual); `test_a_skipped_ingest_generates_no_gold` — `result {"skipped": True}` ⇒ `generate_gold` nunca chamado e `"gold"` fora do resultado; `test_down_removes_the_versions_gold_directory` — com `settings().data_dir` apontado para `tmp_path` e `tmp_path/gold/0.0.98/books/1.json` criado, `down` deixa `tmp_path/gold/0.0.98` inexistente e `tmp_path/gold/1.1.0` intacto. O teste de `down` troca o `DROP`/coleções/grafo do script por gravadores, como os testes existentes do arquivo fazem — confira-os e siga a mesma forma.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_gold.py tests/test_growth_followup.py tests/test_test_instance.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.** In `tools/gold.py` import `settings` at module level (`from infrastructure.config.settings import settings`) so the test can swap it.
- [ ] **Step 4: Run** the same plus `tests/test_gold.py tests/test_gold_set.py tests/test_gold_migration.py tests/test_by_book.py tests/test_evaluation_facades.py tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/domain/evaluation src/application/evaluation/generate_gold.py src/infrastructure/evaluation src/infrastructure/config/settings.py src/application/growth/followup.py src/presentation/container.py tools/gold.py tools/verify_gold.py tools/test_instance.py tests/test_growth_gold.py tests/test_growth_followup.py tests/test_test_instance.py
git commit -m "feat(growth): literal gold for every growth book, in a per-version directory outside the repo" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Domínio — `SearchParams`, a grade, acerto, ganho, aceite; ajustes e vocabulário da Fase 3

**Files:**
- Create: `src/domain/retrieval/search_config.py`, `src/domain/evaluation/tuning.py`, `tests/test_search_config_domain.py`, `tests/test_tuning_domain.py`
- Modify: `src/domain/retrieval/ports.py`, `src/domain/growth/records.py`, `settings.py`, `gaps.py`, `ports.py`; `src/domain/jobs/job.py`; `src/presentation/strategies.py`; `src/presentation/api/schemas/growth.py` (`tune_*` em `GrowthSettingsOut`/`In`, `tune_attempts` em `GapOut`); `src/infrastructure/persistence/postgres/schema.sql` (só os seeds e as duas colunas de ajuste, abaixo)
- Test: os novos; `tests/test_growth_book_domain.py` (a asserção de `SEARCH_ORIGINS`), `tests/test_growth_schema.py`, `tests/test_api_growth.py`, `tests/test_strategy_selection.py`, `tests/test_growth_domain.py` sem outra edição

**Interfaces:**
- Produces (`domain/retrieval/search_config.py`):
  - `KNOWN_STRATEGIES = ("dense", "sparse", "lexical")`, `DEFAULT_STRATEGIES = ("dense", "lexical")`, `CONFIG_ORIGINS = ("env", "growth", "user")`.
  - `parse_strategy_names(configured: str) -> list[str]` — movido verbatim de `presentation/strategies.py` (que passa a re-exportar `parse_strategy_names`, `KNOWN = KNOWN_STRATEGIES`, `DEFAULT = list(DEFAULT_STRATEGIES)`).
  - `@dataclass(frozen=True) SearchParams(strategies: tuple[str, ...], weights: tuple[tuple[str, float], ...], rrf_k: int, sparse_min_top_score: float, rerank_candidates: int)`:
    - `of(strategies, weights: dict, rrf_k, sparse_min_top_score, rerank_candidates)` (classmethod) — `weights` ordenados por nome, cada um `round(float(w), 4)`.
    - `weight_map() -> dict[str, float]`; `to_dict() -> dict` (`strategies` lista, `weights` dict, os três números); `from_dict(d)` (classmethod; ausentes ⇒ `KeyError`).
    - `key() -> tuple` — uma estratégia: `(strategies, sparse_min_top_score, rerank_candidates)`; mais: `(strategies, tuple(w.get(n, 1.0) for n in strategies), rrf_k, sparse_min_top_score, rerank_candidates)`.
    - `validate(known=KNOWN_STRATEGIES) -> list[str]`, mensagens: `"strategies must name at least one strategy"`, `f"unknown strategy {n!r} — known: {', '.join(known)}"`, `f"strategy {n!r} is listed twice"`, `f"weight of {n!r} must be between 0 and 10, got {w}"`, `f"rrf_k must be between 1 and 1000, got {k}"`, `f"sparse_min_top_score must be between 0 and 1, got {x}"`, `f"rerank_candidates must be between 1 and 200, got {n}"`.
  - `@dataclass(frozen=True) SearchConfig(version: int, params: SearchParams, origin: str, active: bool, created_at: datetime | None = None, measures: dict = field(default_factory=dict), activated_at: datetime | None = None)`.
- Produces (`domain/retrieval/ports.py`):
  - `SearchConfigStore(Protocol)`: `active() -> SearchConfig | None`; `ensure_initial(params: SearchParams) -> SearchConfig` (grava a versão 1, `env`, ativa, só com a tabela vazia; devolve a ativa); `add(params: SearchParams, origin: str, active: bool, measures: dict) -> SearchConfig`; `activate(version: int) -> SearchConfig | None`; `get(version: int) -> SearchConfig | None`; `list(limit: int) -> list[SearchConfig]` (mais nova primeiro).
  - `SearchConfigSource(Protocol)`: `current() -> tuple[SearchParams, int | None]`.
- Produces (`domain/evaluation/tuning.py`): `WEIGHT_STEP = 0.2`, `RRF_KS = (30, 60, 90)`, `TOP = 8`, `RELEVANT_MARKS = ("relevant", "client")`;
  - `@dataclass(frozen=True) MeasureQuestion(id: str, question: str, kind: str, norm: str = "", expect: dict | None = None, anchor_books: tuple[int, ...] = (), gap_id: int | None = None, gap_state: str | None = None)` — `kind ∈ ("gold", "gap", "served")`; o `id` das sem gabarito é `f"q:{norm}"`.
  - `grid(active: SearchParams) -> list[SearchParams]`, `family(p: SearchParams) -> list[SearchParams]` (todos os subconjuntos não vazios de `p.strategies`, por tamanho e na ordem de `itertools.combinations`, mesmos pesos e `rrf_k`), `distance(a, b) -> int`, `is_hit(q, rank, top_keys, verdicts) -> bool`, `compare(active_hits: dict[str, bool], candidate_hits: dict[str, bool]) -> tuple[int, list[str], list[str]]` (`net`, ids só da candidata, ids só da ativa — ordenados), `acceptance(net, min_net_wins, degradation_active, degradation_candidate, closed_lost) -> tuple[bool, list[str]]` (motivos: `f"net wins {net} < {min}"`, `f"degradation {c} > {a}"`, `f"closed gap questions lost: {', '.join(ids)}"`), `@dataclass(frozen=True) Scored(params, net: int, gold_mrr: float)`, `rank_scored(scored: list[Scored], active: SearchParams) -> list[Scored]` (E-g).
- Produces (`domain/growth`):
  - `records.SEARCH_ORIGINS = ("api", "backlog", "invented", "request", "rerun", "tune")`.
  - `settings.GrowthSettings` ganha, nesta ordem no fim: `tune_min_net_wins: int = 3`, `tune_judge_calls: int = 15`; `validate` acrescenta `f"tune_min_net_wins must be between 1 and 100, got {v}"` e `f"tune_judge_calls must be between 0 and 100, got {v}"`.
  - `gaps.GapSummary` ganha `tune_attempts: int = 0` (último campo); `MAX_TUNE_ATTEMPTS = 3`; `waiting_for_tune(g: GapSummary, max_book_attempts: int) -> bool` (= `g.diagnosis == "missing" and g.book_attempts >= max_book_attempts`); `stuck_after_tune(g, max_book_attempts) -> bool` (= `g.tune_attempts >= 1 and (waiting_for_tune(g, max) or (g.diagnosis == "misranked" and g.tune_attempts >= MAX_TUNE_ATTEMPTS))`).
  - `ports.GapStore` ganha: `tune_targets() -> list[GapSummary]` (`open`/`diagnosed` e (`misranked` ou `missing` com `book_attempts >= 1`), por `gap_priority`); `measured(states: tuple[str, ...]) -> list[GapSummary]`; `tune_attempts(gap_id: int) -> int`; `add_tune_attempt(gap_ids: list[int]) -> None`; `evidence(gap_id: int) -> dict`; `add_evidence(gap_id: int, patch: dict) -> None`.
  - `ports.SearchLog` ganha: `passage_verdicts(norms: list[str]) -> dict[str, dict[tuple[int, str], str]]` (valor ∈ `PASSAGE_VERDICTS` ∪ `{"client"}`, precedência `client` > `relevant` > `partial` > `irrelevant`); `served_questions(limit: int) -> list[tuple[str, str]]` (`(question, norm)`).
- Produces (`job.py`): `JobKind.TUNE_SEARCH = "tune_search"`.
- Schema nesta task (o resto é da Task 5): o `INSERT INTO search_origin` do bloco da Fase 1 ganha `('tune')`; o `INSERT INTO job_kind (kind) VALUES ('growth_cycle'), ('growth_followup'), ('growth_mind')` ganha `('tune_search')`; num bloco novo `-- Growth loop (Fase 3: tuning)` antes de `schema_version`: `ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS tune_min_net_wins INTEGER NOT NULL DEFAULT 3;` e `... tune_judge_calls INTEGER NOT NULL DEFAULT 15;`.

`grid` (a ordem e o colapso são E-b, não determinados pela assinatura):

```python
def grid(active: SearchParams) -> list[SearchParams]:
    """Every configuration one step around `active`, `active` itself left out."""
    names, weights = active.strategies, active.weight_map()
    ks = sorted({*RRF_KS, active.rrf_k})
    seen, out = {active.key()}, []

    def keep(p: SearchParams) -> None:
        if p.key() not in seen:
            seen.add(p.key())
            out.append(p)

    for size in range(1, len(names) + 1):
        for subset in itertools.combinations(names, size):
            if size == 1:
                # One list alone: neither its weight nor k changes its order.
                keep(replace(active, strategies=subset))
                continue
            steps = [sorted({max(0.0, round(weights.get(n, 1.0) + d, 4))
                             for d in (-WEIGHT_STEP, 0.0, WEIGHT_STEP)}) for n in subset]
            for k in ks:
                for combo in itertools.product(*steps):
                    keep(SearchParams.of(subset, {**weights, **dict(zip(subset, combo))},
                                         k, active.sparse_min_top_score,
                                         active.rerank_candidates))
    return out
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_search_config_domain.py
ACTIVE = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "sparse": 1.0, "lexical": 1.2}, 60, 0.05, 12)

def test_params_round_trip_through_a_dict():
    assert SearchParams.from_dict(ACTIVE.to_dict()) == ACTIVE
    assert ACTIVE.to_dict()["weights"] == {"dense": 1.0, "lexical": 1.2, "sparse": 1.0}

def test_validation_names_every_problem():
    bad = SearchParams.of(("dense", "dense", "graph"), {"dense": -1}, 0, 2.0, 0)
    assert len(bad.validate()) == 6

def test_a_single_strategy_key_ignores_weights_and_k():
    a = SearchParams.of(("dense",), {"dense": 1.0}, 60, 0.05, 12)
    assert a.key() == replace(a, rrf_k=30, weights=(("dense", 5.0),)).key()

def test_parse_strategy_names_is_still_reachable_from_presentation():
    assert presentation.strategies.parse_strategy_names(" Dense,lexical ") == ["dense", "lexical"]

# tests/test_tuning_domain.py
def test_the_grid_around_dense_lexical_has_28_candidates_and_never_the_active():
    g = grid(ACTIVE)
    assert len(g) == 28 and ACTIVE.key() not in {p.key() for p in g}
    assert {p.rrf_k for p in g if len(p.strategies) == 2} == {30, 60, 90}
    assert {p.weight_map()["lexical"] for p in g if len(p.strategies) == 2} == {1.0, 1.2, 1.4}

def test_weights_never_go_below_zero():
    low = SearchParams.of(("dense", "lexical"), {"dense": 0.1, "lexical": 1.0}, 60, 0.05, 12)
    assert min(p.weight_map()["dense"] for p in grid(low)) == 0.0

def test_the_family_is_every_subset_with_the_same_weights():
    assert [p.strategies for p in family(ACTIVE)] == [("dense",), ("lexical",), ("dense", "lexical")]

def test_a_gold_hit_is_its_rank_and_any_other_hit_is_a_relevant_passage():
    gold_q = MeasureQuestion("g1", "q", "gold", expect={"contains": "x"}, anchor_books=(1,))
    gap_q = MeasureQuestion("q:n", "q", "gap", norm="n", gap_id=4, gap_state="open")
    assert is_hit(gold_q, 3, [], {}) and not is_hit(gold_q, None, [(1, "a")], {(1, "a"): "relevant"})
    assert is_hit(gap_q, None, [(1, "a")], {(1, "a"): "client"})
    assert not is_hit(gap_q, None, [(1, "a")], {(1, "a"): "partial"})
    assert not is_hit(gap_q, None, [(1, str(i)) for i in range(9)], {(1, "8"): "relevant"})

def test_net_wins_are_pairwise():
    assert compare({"a": True, "b": False, "c": True}, {"a": False, "b": True, "c": True}) == (0, ["b"], ["a"])

@pytest.mark.parametrize("net,deg_a,deg_c,lost,accepted", [
    (3, 1, 1, [], True), (2, 1, 1, [], False), (5, 0, 1, [], False), (5, 2, 1, ["q:x"], False)])
def test_acceptance_needs_all_three(net, deg_a, deg_c, lost, accepted):
    assert acceptance(net, 3, deg_a, deg_c, lost)[0] is accepted

def test_the_best_candidate_wins_on_net_then_mrr_then_distance():
    near = replace(ACTIVE, rrf_k=30)
    far = SearchParams.of(("dense", "lexical"), {"dense": 1.2, "lexical": 1.4}, 90, 0.05, 12)
    ranked = rank_scored([Scored(far, 4, 0.5), Scored(near, 4, 0.5), Scored(ACTIVE, 2, 0.9)], ACTIVE)
    assert [s.params for s in ranked] == [near, far, ACTIVE]

def test_phase_three_vocabulary_and_settings():
    assert "tune" in SEARCH_ORIGINS and "tune" not in TRAFFIC_ORIGINS
    assert JobKind.TUNE_SEARCH == "tune_search"
    gs = GrowthSettings()
    assert (gs.tune_min_net_wins, gs.tune_judge_calls) == (3, 15)
    assert len(GrowthSettings(tune_min_net_wins=0, tune_judge_calls=101).validate(("codex",))) == 2

def test_stuck_after_tune_needs_a_tune_and_the_book_limit():
    g = lambda **kw: GapSummary(4, "demand", "diagnosed", kw.pop("diagnosis", "missing"), "", 1, False,
                                datetime(2026, 11, 1), kw.pop("books", 3), **kw)
    assert not stuck_after_tune(g(tune_attempts=0), 3) and stuck_after_tune(g(tune_attempts=1), 3)
    assert not stuck_after_tune(g(books=2, tune_attempts=1), 3)
    assert stuck_after_tune(g(diagnosis="misranked", books=0, tune_attempts=3), 3)
```

(`tests/test_growth_book_domain.py::test_the_vocabulary_of_phase_two` passa a esperar o `SEARCH_ORIGINS` com `"tune"` no fim.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_search_config_domain.py tests/test_tuning_domain.py` — Expected: FAIL (import).
- [ ] **Step 3: Implement** the modules, the schema seeds/columns, and the API settings/gap fields (`GrowthSettingsOut.tune_min_net_wins: int`, `tune_judge_calls: int`; `GrowthSettingsIn` com os dois opcionais; `GapOut.tune_attempts: int = 0`).
- [ ] **Step 4: Run** `python -m pytest -q tests/test_search_config_domain.py tests/test_tuning_domain.py tests/test_growth_book_domain.py tests/test_growth_domain.py tests/test_growth_schema.py tests/test_api_growth.py tests/test_strategy_selection.py tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/domain src/presentation/strategies.py src/presentation/api/schemas/growth.py src/infrastructure/persistence/postgres/schema.sql tests/test_search_config_domain.py tests/test_tuning_domain.py tests/test_growth_book_domain.py
git commit -m "feat(tuning): search params, the tuning grid, hits, net wins and acceptance" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Schema da configuração; `SearchConfigRepository`; versão 1 no provisionamento

**Files:**
- Create: `src/infrastructure/persistence/postgres/repositories/search_config_repository.py`, `tests/test_search_config_repository_live.py`
- Modify: `src/infrastructure/persistence/postgres/schema.sql`, `src/infrastructure/config/search_params.py` (+ `env_search_params`), `src/infrastructure/provisioning/lifecycle.py`, `tests/test_growth_schema.py`, `tests/test_port_conformance.py`
- Test: os dois acima; `tests/test_growth_settings_repository_live.py` (acrescentar)

**Interfaces:**
- Consumes: `SearchParams`, `SearchConfig`, `SearchConfigStore`, `CONFIG_ORIGINS`, `parse_strategy_names` (Task 4).
- Produces (schema, no bloco da Fase 3):
  - `search_config_origin(origin TEXT PRIMARY KEY)` semeada com `('env'), ('growth'), ('user')`.
  - `search_config(version INTEGER PRIMARY KEY, params JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now(), origin TEXT NOT NULL REFERENCES search_config_origin(origin), active BOOLEAN NOT NULL DEFAULT false, measures JSONB NOT NULL DEFAULT '{}', activated_at TIMESTAMPTZ)` + `CREATE UNIQUE INDEX IF NOT EXISTS search_config_one_active ON search_config (active) WHERE active;`
  - `ALTER TABLE search_log ADD COLUMN IF NOT EXISTS config_version INTEGER;` (sem FK, comentário: o histórico da busca não depende da tabela de configurações).
  - `ALTER TABLE gap ADD COLUMN IF NOT EXISTS tune_attempts INTEGER NOT NULL DEFAULT 0;`
- Produces: `env_search_params(s) -> SearchParams` = `SearchParams.of(parse_strategy_names(s.strategies), s.weights, s.rrf_k, s.sparse_min_top_score, s.rerank_candidates)`.
- Produces: `SearchConfigRepository` implementa `SearchConfigStore`. Toda escrita numa transação com `LOCK TABLE search_config IN EXCLUSIVE MODE`; `version` = `coalesce(max(version), 0) + 1`; `add(..., active=True)` e `activate` desligam a ativa anterior e gravam `activated_at = now()` na nova; `activate` de versão ausente ⇒ `None` sem mudar nada; `ensure_initial` = `INSERT ... SELECT 1, ... WHERE NOT EXISTS (SELECT 1 FROM search_config) ON CONFLICT DO NOTHING` (origem `env`, ativa) e depois `active()`. `params` lido por `SearchParams.from_dict`.
- `provision()`: depois do schema e do `backfill_label_pt_keys`, `created = SearchConfigRepository().ensure_initial(env_search_params(s))`; nota `f"search config: version {cfg.version} active ({cfg.origin})"`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_growth_schema.py
def test_phase_three_schema():
    sql = SCHEMA.read_text(encoding="utf-8")
    insert = re.search(r"INSERT INTO search_config_origin .*?;", sql, re.S).group(0)
    assert all(f"'{v}'" in insert for v in CONFIG_ORIGINS)
    table = _table(sql, "search_config")
    assert "REFERENCES search_config_origin(origin)" in table and "measures" in table
    assert "search_config_one_active" in sql and "WHERE active" in sql
    assert re.search(r"ALTER TABLE search_log ADD COLUMN IF NOT EXISTS config_version INTEGER", sql)
    assert re.search(r"ALTER TABLE gap ADD COLUMN IF NOT EXISTS tune_attempts INTEGER", sql)
    assert "'tune_search'" in sql

# tests/test_search_config_repository_live.py  (pytestmark live; fixture repo(isolated_instance)
# that saves the rows, clears the table, and restores them afterwards)
def test_the_first_config_is_version_one_from_env(repo):
    cfg = repo.ensure_initial(P1)
    assert (cfg.version, cfg.origin, cfg.active, cfg.params) == (1, "env", True, P1)
    assert repo.ensure_initial(P2).params == P1          # a second call writes nothing

def test_adding_an_active_config_deactivates_the_previous(repo):
    repo.ensure_initial(P1)
    two = repo.add(P2, "growth", True, {"net_wins": 4})
    assert two.version == 2 and repo.active().version == 2 and not repo.get(1).active
    assert repo.get(2).measures == {"net_wins": 4}

def test_a_rejected_config_is_recorded_inactive(repo):
    repo.ensure_initial(P1)
    assert not repo.add(P2, "growth", False, {"accepted": False}).active
    assert repo.active().version == 1

def test_activate_goes_back_to_any_version_and_refuses_an_unknown_one(repo):
    repo.ensure_initial(P1); repo.add(P2, "user", True, {})
    assert repo.activate(1).active and repo.active().version == 1
    assert repo.activate(99) is None and repo.active().version == 1

def test_the_list_is_newest_first(repo):
    # ensure_initial(P1); add(P2, "growth", False, {}) → [c.version for c in repo.list(10)] == [2, 1];
    # repo.list(1) has one row

# tests/test_growth_settings_repository_live.py
def test_phase_three_settings_round_trip(isolated_instance):
    # update(tune_min_net_wins=4, tune_judge_calls=0) → get() carries both; restore afterwards
```

(`P1 = SearchParams.of(("dense", "lexical"), {"dense": 1.0, "lexical": 1.2}, 60, 0.05, 12)`, `P2 = replace(P1, rrf_k=30)`.) Add `(SearchConfigStore, SearchConfigRepository)` to `PAIRS`.
- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_schema.py tests/test_port_conformance.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest -q tests/test_growth_schema.py tests/test_port_conformance.py`, then `$env:ACERVO_VERSION='0.0.98'; python tools/test_instance.py up; python tools/test_instance.py up; python -m pytest -q -m live tests/test_search_config_repository_live.py tests/test_growth_settings_repository_live.py` — Expected: PASS; both `up` exit 0 and the second prints `search config: version 1 active (env)` again (idempotent).
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/persistence/postgres/schema.sql src/infrastructure/persistence/postgres/repositories/search_config_repository.py src/infrastructure/config/search_params.py src/infrastructure/provisioning/lifecycle.py tests/test_growth_schema.py tests/test_port_conformance.py tests/test_search_config_repository_live.py tests/test_growth_settings_repository_live.py
git commit -m "feat(search): versioned search_config, version 1 written from the environment at provisioning" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Repositórios — `config_version` no log, vereditos por pergunta, lacunas e tentativas de ajuste

**Files:**
- Modify: `src/domain/growth/records.py` (`SearchRecord.config_version: int | None = None`, último campo), `src/application/growth/record_search.py`, `src/infrastructure/persistence/postgres/repositories/search_log_repository.py`, `gap_repository.py`
- Test: `tests/test_search_log_repository_live.py`, `tests/test_gap_repository_live.py`, `tests/test_record_search.py` (acrescentar)

**Interfaces:**
- Consumes: os métodos de porta da Task 4; colunas da Task 5.
- Produces:
  - `RecordSearch.__call__(question, params, passages, took_ms, status, origin="api", config_version: int | None = None) -> int | None` — passa para `SearchRecord`.
  - `SearchLogRepository.record` grava `config_version`; `_COLUMNS` acrescenta `l.config_version` no fim e `_records` o lê.
  - `SearchLogRepository.passage_verdicts(norms)`: duas leituras por `question_norm = ANY(%s)` — `search_judgement_passage` (todas as versões do prompt) e `search_feedback_passage` de avisos `useful`/`partial` (marca `client`); combinadas em Python pela precedência da Task 4. Normas sem nada não aparecem.
  - `SearchLogRepository.served_questions(limit)`: por `question_norm` das buscas `status = 200` com `origin = ANY(TRAFFIC_ORIGINS)`, a busca mais recente cujo aviso mais recente é `useful`, ou que não tem aviso e cujo veredito mais recente é `served`; `(question, norm)` da busca mais recente de cada norma, mais recentes primeiro, até `limit`.
  - `GapRepository`: `_COLUMNS`/`_KEYS` ganham `tune_attempts` (em `list`/`get`); `_SUMMARY` seleciona `g.tune_attempts` e `_summaries` o passa a `GapSummary`; `tune_targets()` com o `where` da Task 4; `measured(states)` = `state = ANY(%s)`; `tune_attempts(gap_id)` (0 para lacuna ausente); `add_tune_attempt(ids)` = `UPDATE gap SET tune_attempts = tune_attempts + 1, updated_at = now() WHERE id = ANY(%s)` (lista vazia não executa nada); `evidence(gap_id)` (`{}` ausente); `add_evidence(gap_id, patch)` = `evidence = evidence || %s`; `_REOPEN_SET` ganha `tune_attempts = 0`.

- [ ] **Step 1: Write the failing tests** (live; prefixo `test-growth ` e a limpeza dos arquivos existentes):

```python
# tests/test_search_log_repository_live.py
def test_a_search_keeps_its_config_version(repo):
    sid = repo.record(SearchRecord(P + "cv", {}, [], 1, 200, config_version=7))
    assert repo.get(sid).config_version == 7

def test_passage_verdicts_join_every_search_of_the_question(repo):
    # two searches of P+"v" (same norm): judgement 1 says (1,"a") relevant, (1,"b") irrelevant;
    # judgement 2 says (1,"b") partial; a useful feedback names (2,"c")
    # → {(1,"a"): "relevant", (1,"b"): "partial", (2,"c"): "client"}

def test_served_questions_are_traffic_only_and_the_client_wins(repo):
    # api search judged served → in; api search judged served but feedback useless → out;
    # rerun search judged served → out; api search with feedback useful → in; newest first

# tests/test_gap_repository_live.py
def test_tune_targets_are_misranked_or_missing_after_a_book(repos):
    # gaps: open (no diagnosis), diagnosed/missing book_attempts 0, diagnosed/missing 1,
    # diagnosed/misranked, closed/misranked → targets == [missing 1, misranked] (by priority)

def test_tune_attempts_count_and_reopen_resets_them(repos):
    # add_tune_attempt([g]) twice → tune_attempts(g) == 2 and summaries carry 2;
    # set_state(g, "stuck"); reopen(g) → tune_attempts(g) == 0

def test_evidence_is_merged_not_replaced(repos):
    # set_diagnosis(g, "misranked", {"relevant": ["1:a"]}); add_evidence(g, {"concept_route": True})
    # → evidence(g) == {"relevant": ["1:a"], "concept_route": True}

# tests/test_record_search.py
def test_the_config_version_reaches_the_record():
    # RecordSearch(FakeLog())("q", {}, [], 3, 200, config_version=7) → FakeLog.records[0].config_version == 7;
    # without the argument → None
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_record_search.py` and `$env:ACERVO_VERSION='0.0.98'; python -m pytest -q -m live tests/test_search_log_repository_live.py tests/test_gap_repository_live.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same and `python -m pytest -q tests/test_api_growth.py tests/test_group_gaps.py tests/test_grow_books.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/domain/growth/records.py src/application/growth/record_search.py src/infrastructure/persistence/postgres/repositories/search_log_repository.py src/infrastructure/persistence/postgres/repositories/gap_repository.py tests/test_search_log_repository_live.py tests/test_gap_repository_live.py tests/test_record_search.py
git commit -m "feat(growth): searches carry their config version; verdicts per question; tune attempts on gaps" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: `ActiveSearchConfig`; o `SearchAcervo` resolve a configuração ativa

**Files:**
- Create: `src/application/retrieval/active_config.py`, `tests/test_active_config.py`, `tests/test_search_config_resolution.py`
- Modify: `src/application/retrieval/search_acervo.py`, `src/presentation/strategies.py` (`build_strategies(names, sparse_floor: float | None = None)`), `src/application/growth/search_and_judge.py`, `diagnose_gaps.py`, `import_backlog.py`, `src/presentation/container.py`
- Test: os novos; `tests/test_search_and_judge.py`, `tests/test_diagnose_gaps.py`, `tests/test_import_backlog.py` (acrescentar); `tests/test_rerank.py`, `tests/test_search_deadline.py`, `tests/test_sparse_strategy.py` sem edição

**Interfaces:**
- Consumes: `SearchConfigStore`, `SearchConfigSource`, `SearchParams` (Task 4); `env_search_params` (Task 5).
- Produces (`application/retrieval/active_config.py`): `@dataclass ActiveSearchConfig(store: SearchConfigStore, fallback: SearchParams, ttl: float = 30.0, clock: Callable[[], float] = time.monotonic)` implementa `SearchConfigSource`:
  - `current() -> tuple[SearchParams, int | None]` — devolve o cache enquanto `clock() - lido_em < ttl` e não invalidado; senão relê sob um `threading.Lock`: `cfg = store.active()`; `None` ⇒ `cfg = store.ensure_initial(fallback)`; `(cfg.params, cfg.version)`. Qualquer exceção ⇒ `log.warning("search config unavailable, using the settings: %s", exc)` e cache `(fallback, None)` pelo TTL.
  - `invalidate() -> None` — a próxima `current()` relê.
- Produces (`SearchAcervo`), campos novos no fim, todos com padrão: `config: SearchConfigSource | None = None`, `strategy_factory: Callable[[tuple[str, ...]], list[RetrievalStrategy]] | None = None`, `sparse_floor: float | None = None`, `config_version: int | None = None`.
  - `resolve() -> SearchAcervo` — sem `config`, `self`; com: `params, version = config.current()` e `replace(self, config=None, strategies=strategy_factory(params.strategies), weights=params.weight_map(), rrf_k=params.rrf_k, sparse_floor=params.sparse_min_top_score, rerank_candidates=params.rerank_candidates, config_version=version)`.
  - `__call__`: com `config`, `return self.resolve()(question, filters, top)`; sem, como hoje, e depois de `_run_strategies`: com `sparse_floor` e `lists.get("sparse")` cujo `[0].score < sparse_floor`, `lists["sparse"] = []` (E-k).
- Produces (`search_and_judge.py`): `resolved_search(search)` = `search.resolve()` quando o objeto tem `resolve`, senão o próprio objeto (as fakes dos testes). `SearchAndJudge.__call__`, `DiagnoseGaps._keys` e `ImportBacklog._import_one` resolvem **uma vez** por busca e usam esse objeto para buscar, para `search_is_broken(..., search.strategies)` e para gravar `config_version=getattr(search, "config_version", None)` (as duas que gravam).
- Container: `search_configs = SearchConfigRepository()`; `active_search_config = ActiveSearchConfig(search_configs, env_search_params(s))`; o `SearchAcervo` ganha `config=active_search_config`, `strategy_factory=lambda names: build_strategies(list(names), sparse_floor=0.0)`, e `strategies` inicial = `build_strategies(parse_strategy_names(s.strategies), sparse_floor=0.0)`. Campos novos do `Container`: `search_configs`, `active_search_config`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_active_config.py — FakeStore with .active_cfg, .calls, .raises
def test_the_active_config_is_read_once_per_ttl():
    clock = Clock(0.0); store = FakeStore(active=CFG2)
    cfg = ActiveSearchConfig(store, P1, ttl=30, clock=clock)
    assert cfg.current() == (CFG2.params, 2) and cfg.current() == (CFG2.params, 2)
    assert store.calls == ["active"]

def test_a_change_made_elsewhere_is_seen_after_the_ttl():
    clock = Clock(0.0); store = FakeStore(active=CFG2); cfg = ActiveSearchConfig(store, P1, 30, clock)
    cfg.current(); store.active_cfg = CFG3; clock.t = 29.9
    assert cfg.current()[1] == 2
    clock.t = 30.0
    assert cfg.current()[1] == 3

def test_invalidate_reads_the_store_again_at_once():
    # current() at t=0 (v2); store.active_cfg = CFG3; invalidate(); current() at t=0 → version 3;
    # store.calls == ["active", "active"]

def test_an_empty_table_gets_version_one_from_the_fallback():
    store = FakeStore(active=None)
    assert ActiveSearchConfig(store, P1).current() == (P1, 1) and store.calls == ["active", "ensure_initial"]

def test_a_missing_table_falls_back_to_the_settings_and_warns_once_per_ttl(caplog):
    clock = Clock(0.0); cfg = ActiveSearchConfig(FakeStore(raises=RuntimeError("relation does not exist")), P1, 30, clock)
    assert cfg.current() == (P1, None) and cfg.current() == (P1, None)
    assert sum("search config unavailable" in r.message for r in caplog.records) == 1

# tests/test_search_config_resolution.py — strategies are _Fixed(name, rows) fakes
def test_resolve_applies_the_active_params():
    search = _search(config=FixedSource(P_LEX, 5))      # P_LEX: only lexical, k 30
    r = search.resolve()
    assert [s.name for s in r.strategies] == ["lexical"] and r.rrf_k == 30 and r.config_version == 5

def test_a_resolved_search_answers_with_the_config_strategies():
    passages, _, _ = _search(config=FixedSource(P_LEX, 5))("q", Filters())
    assert {p.fragment.path for p in passages} == {"lex-only"}

def test_the_sparse_floor_drops_a_weak_sparse_list():
    # sparse rows top score 0.01, floor 0.05 → no passage comes from sparse

def test_the_broken_rule_counts_the_resolved_strategies():
    # base strategies [dense, lexical]; config says only dense; dense raises →
    # SearchAndJudge(...)("q", {}, "rerun", judge, budget).broken is True and the record has status 503

def test_growth_searches_record_the_config_version():
    # SearchAndJudge over a configured search → FakeLog.records[0].config_version == 5
```

(Acrescente a `tests/test_diagnose_gaps.py` e `tests/test_import_backlog.py` um teste cada, `test_..._resolves_the_search_once_per_question`, com uma fake que conta `resolve()`.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_active_config.py tests/test_search_config_resolution.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same plus `tests/test_search_and_judge.py tests/test_diagnose_gaps.py tests/test_import_backlog.py tests/test_rerank.py tests/test_search_deadline.py tests/test_sparse_strategy.py tests/test_strategy_selection.py tests/test_dependency_rule.py` and `python -c "import presentation.container"` — Expected: PASS, import ok.
- [ ] **Step 5: Commit**

```powershell
git add src/application/retrieval src/presentation/strategies.py src/application/growth/search_and_judge.py src/application/growth/diagnose_gaps.py src/application/growth/import_backlog.py src/presentation/container.py tests/test_active_config.py tests/test_search_config_resolution.py tests/test_search_and_judge.py tests/test_diagnose_gaps.py tests/test_import_backlog.py
git commit -m "feat(search): SearchAcervo resolves the active search config through a cached port" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Rotas da configuração; `/search` grava a versão

**Files:**
- Create: `src/presentation/api/routers/search_config.py`, `src/presentation/api/schemas/search_config.py`, `tests/test_api_search_config.py`
- Modify: `src/presentation/api/routers/search.py`, `src/presentation/api/main.py` (`include_router`)
- Test: o novo; `tests/test_api_search.py`, `tests/test_api_search_feedback.py` (acrescentar)

**Interfaces:**
- Consumes: `container.search_configs`, `container.active_search_config` (Task 7); `SearchParams.validate`.
- Produces (`routers/search.py`): `_search_for(request, names)` devolve `get_container(request).search_acervo.resolve()`, com `replace_strategies(resolved, build_strategies(names, sparse_floor=0.0))` quando há `names` — os pesos, `rrf_k`, piso e `config_version` da ativa continuam valendo sob `?strategy=`. `_record(container, q, params, passages, took_ms, status, config_version)` passa `config_version=` a `container.record_search`; `config_version = getattr(search_acervo, "config_version", None)`.
- Produces (schemas): `SearchParamsOut(strategies: list[str], weights: dict[str, float], rrf_k: int, sparse_min_top_score: float, rerank_candidates: int)`; `SearchConfigOut(version: int, origin: str, active: bool, created_at: datetime | None, activated_at: datetime | None, params: SearchParamsOut, measures: dict)`; `SearchConfigListOut(active: SearchConfigOut | None, configs: list[SearchConfigOut])`; `SearchConfigIn(strategies: list[str] | None = None, weights: dict[str, float] | None = None, rrf_k: int | None = None, sparse_min_top_score: float | None = None, rerank_candidates: int | None = None, activate: bool = False)`.
- Produces (rotas, tag `search`):
  - `GET /search/config?limit=50` (1..500) → `SearchConfigListOut` (`active` = `store.active()`).
  - `POST /search/config` → **201** `SearchConfigOut`: campos ausentes herdam da ativa (`weights` mescla sobre os da ativa); `validate()` ⇒ 422 com a lista inteira, nada gravado; `store.add(params, "user", body.activate, {})`; com `activate`, `active_search_config.invalidate()`.
  - `POST /search/config/{version}/activate` (`version` `ge=1`) → 404 `search config <v> not found`; 200 `SearchConfigOut`; `invalidate()`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_api_search_config.py — FakeStore + FakeActive (counts invalidate) in a SimpleNamespace container
def test_the_config_list_carries_the_active_one(client):
    body = client.get("/search/config").json()
    assert body["active"]["version"] == 2 and [c["version"] for c in body["configs"]] == [2, 1]

def test_activate_switches_and_invalidates_the_cache(client):
    assert client.post("/search/config/1/activate").json()["active"] is True
    assert active.invalidated == 1

def test_activate_an_unknown_version_is_404(client):
    # POST /search/config/99/activate → 404 {"detail": "search config 99 not found"}; invalidated == 0

def test_a_user_config_inherits_what_it_leaves_out(client):
    r = client.post("/search/config", json={"strategies": ["dense", "sparse", "lexical"]})
    assert r.status_code == 201 and r.json()["origin"] == "user" and r.json()["active"] is False
    assert r.json()["params"]["rrf_k"] == 60 and active.invalidated == 0

def test_an_invalid_user_config_is_422_with_every_error(client):
    r = client.post("/search/config", json={"strategies": [], "rrf_k": 0})
    assert r.status_code == 422 and len(r.json()["detail"]) == 2 and store.added == []

# tests/test_api_search.py
def test_the_strategy_override_keeps_the_active_weights(client, monkeypatch):
    # container.search_acervo is a FakeResolvable whose resolve() returns a search with
    # weights {"lexical": 1.4}; GET /search?q=x&strategy=dense → the search that ran has weights {"lexical": 1.4}

# tests/test_api_search_feedback.py
def test_the_search_records_its_config_version():
    # fake _search_for returns a search with config_version 3 → record called with config_version=3
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_api_search_config.py tests/test_api_search.py tests/test_api_search_feedback.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/presentation/api/routers/search_config.py src/presentation/api/schemas/search_config.py src/presentation/api/routers/search.py src/presentation/api/main.py tests/test_api_search_config.py tests/test_api_search.py tests/test_api_search_feedback.py
git commit -m "feat(search): GET/POST /search/config and activate; every search records its config version" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: `TuneMeasure` — o conjunto de medida, a captura e o replay

**Files:**
- Create: `src/application/growth/tune_measure.py`, `tests/test_tune_measure.py`

**Interfaces:**
- Consumes: `GoldSource` (Task 3), `GapStore.measured/questions/evidence`, `SearchLog.passage_verdicts/served_questions`, `MeasureQuestion`, `SearchParams`, `capture`, `replay_search`, `CachingHydrator`, `ReplayDefaults`, `rank_of_hit`, `split_passage_key`.
- Produces: `MAX_SERVED_QUESTIONS = 200`; `class CaptureFailed(Exception)`; `@dataclass(frozen=True) Replayed(ranks: dict[str, int | None], top: dict[str, list[Passage]])` (`ranks` só das perguntas do gabarito; `top` de todas, os primeiros `TOP`);
  `@dataclass TuneMeasure(gold: GoldSource, book_ids: Callable[[], list[int]], gaps: GapStore, log: SearchLog, strategy_factory: Callable[[tuple[str, ...]], list[RetrievalStrategy]], prepare_query: Callable[[str], Query], hydrator: PassageHydrator, defaults: ReplayDefaults, progress: ProgressReporter = NullProgress())`:
  - `questions() -> tuple[list[MeasureQuestion], dict[str, dict[tuple[int, str], str]], list[int]]` — (perguntas, vereditos por `norm`, ids das lacunas `open`/`diagnosed` cobertas). Ordem: gabarito (ordem de `gold.questions()`, só com todo `anchor_books` em `book_ids()`), depois lacunas de `gaps.measured(("closed", "open", "diagnosed"))` (as perguntas de `gaps.questions(id)`), depois `log.served_questions(MAX_SERVED_QUESTIONS)`; sem gabarito, uma por `norm`, a primeira que aparece (E-p). Vereditos: `log.passage_verdicts(normas)`, mais, para cada lacuna `misranked`, `evidence["relevant"]` como `"relevant"` na `norm` da busca `evidence["questions"][-1]` (procurada entre os `record` de `gaps.questions(id)`, senão `log.get`) — sem sobrescrever `client`.
  - `capture(questions, names: tuple[str, ...]) -> dict` — `application.evaluation.replay.capture([(q.id, q.question) …], strategy_factory(names), prepare_query, on_question=lambda i, n, _: progress.detail(f"capturing {i}/{n}"))`; qualquer `Exception` vira `CaptureFailed(str(exc))` (`JobCancelled` sobe).
  - `replay(params: SearchParams, questions, captured) -> Replayed` — por pergunta, `passages, _, _ = replay_search(captured[q.id], params.strategies, defaults, self._hydrator, weights=params.weight_map(), rrf_k=params.rrf_k, sparse_floor=params.sparse_min_top_score)(q.question, Filters())`; `top[q.id] = passages[:TOP]`; gabarito: `ranks[q.id] = rank_of_hit(q.expect, passages, list(q.anchor_books))`; `_hydrator = CachingHydrator(hydrator)` criado uma vez por `TuneMeasure` (em `__post_init__`); exceção da hidratação vira `CaptureFailed`.

- [ ] **Step 1: Write the failing tests** (fakes: `FakeGold(list)`, `FakeGaps` com `measured`, `questions`, `evidence`; `FakeLog` com `passage_verdicts`, `served_questions`, `get`; `_Fixed` strategies; o `_Hydrator` da Task 1):

```python
def test_gold_questions_need_every_anchor_book_ingested():
    # gold [g1 anchors (11,), g2 anchors (11, 12)], book_ids [11] → only g1

def test_the_set_holds_gold_then_gaps_then_served_deduplicated_by_question():
    # gap 4 (open) question "Que é ética?", gap 5 (closed) the same norm, served same norm too
    # → one non-gold question, kind "gap", gap_id 5, gap_state "closed"

def test_covered_gaps_are_the_open_and_diagnosed_ones_with_a_question():
    # gaps 4 open, 5 closed, 6 diagnosed without questions → covered == [4]

def test_a_misranked_gap_lends_its_diagnosis_to_the_last_judged_question():
    # evidence {"relevant": ["2:x"], "questions": [100, 101]}; record 101 norm "b"
    # → verdicts["b"][(2, "x")] == "relevant" and "a" has nothing from the evidence

def test_a_client_mark_is_never_downgraded_by_the_evidence():

def test_a_strategy_failure_during_capture_is_a_capture_failure():
    # strategy raises → pytest.raises(CaptureFailed)

def test_replay_ranks_gold_and_keeps_the_top_eight_of_every_question():
    # 1 gold question whose "<3>" is at fused #2, 1 gap question → ranks == {"g1": 2}; len(top["q:n"]) == 8

def test_replay_hydrates_each_passage_once_across_candidates():
    # replay two params over the same capture → the inner hydrator saw each key once
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_tune_measure.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/tune_measure.py tests/test_tune_measure.py
git commit -m "feat(tuning): the measurement set, one capture per question, replays through SearchAcervo" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: `TuneSearch` — a melhor candidata, o juízo, o aceite, o registro; `TuneSearchJob`

**Files:**
- Create: `src/application/growth/tune_search.py`, `tests/test_tune_search.py`
- Modify: `src/application/growth/search_and_judge.py` (`judge_passages`)
- Test: o novo; `tests/test_search_and_judge.py` (acrescentar)

**Interfaces:**
- Consumes: Tasks 4, 6, 7, 9; `SearchAndJudge`, `LlmBudget`, `BudgetExhausted`, `degradation` (Task 1), `split_passage_key`.
- Produces (`search_and_judge.py`): `SearchAndJudge.judge_passages(question: str, params: dict, origin: str, passages: list[Passage], judge, budget) -> JudgedSearch` — grava `passages` (status 200, `took_ms` 0) e julga como `__call__` já faz depois de buscar; `__call__` passa a usá-la (comportamento igual).
- Produces (`tune_search.py`):
  - `@dataclass TuneSearch(measure: TuneMeasure, configs: SearchConfigStore, active: ActiveSearchConfig, judge_search: SearchAndJudge, gaps: GapStore, progress: ProgressReporter = NullProgress())`, `__call__(judge: RelevanceJudge, budget: LlmBudget, min_net_wins: int, judge_calls: int, run_id: str = "", origin: str = "growth") -> dict`:
    1. `params, version = active.current()`; `version is None` ⇒ `{"ran": False, "reason": "no search config"}`.
    2. `questions, verdicts, covered = measure.questions()`; vazio ⇒ `{"ran": True, "captured": True, "questions": 0}` (nada gravado, nada contado).
    3. `captured = measure.capture(questions, params.strategies)`; replay da ativa e de cada `grid(params)` (`set_total(1 + len(grid))`, `advance` por configuração); a família de cada configuração (para a degradação) é replay sob demanda, memoizado por `key()`. `CaptureFailed` em 3 ⇒ `{"ran": True, "captured": False, "error": str}` — nada gravado, nada contado (T7).
    4. Acertos por `is_hit(q, ranks.get(q.id), [(p.fragment.book_id, p.fragment.path) for p in top[q.id]], verdicts.get(q.norm, {}))`; `Scored(p, net, metrics(gold ranks)["mrr"])` por candidata; `best = rank_scored(...)[0]`. Sem candidata: grava nada, conta as cobertas, `{"captured": True, "candidates": 0, "covered_gaps": covered}`.
    5. Juízo (E-e, E-f) até `judge_calls`: para cada pergunta sem gabarito que a melhor erra e tem passagem do top-8 sem veredito em `verdicts[q.norm]`, na ordem de E-f, e enquanto `net + potencial >= min_net_wins`: `judge_search.judge_passages(q.question, {"tune": run_id, "config": best.params.to_dict(), "unjudged_only": True}, "tune", <só as passagens novas>, judge, budget)`; os vereditos de `judgement.passages` entram em `verdicts[q.norm]` (sem rebaixar `client`/`relevant`). `BudgetExhausted` ⇒ para, `budget_exhausted = True`. `AnnotatorUnavailable`/`JobCancelled` sobem (nada gravado em `search_config`, nada contado). Outra exceção conta `judge_failed`; 3 seguidas ⇒ `AnnotatorUnavailable`.
    6. Recalcula acertos da ativa e da melhor; `degradation(results_por_nome, configs_da_família)` só com as perguntas do gabarito, para a ativa e para a melhor (o nome de cada membro é `",".join(strategies)`); `closed_lost` = ids de perguntas de lacuna `closed` que a ativa acerta e a melhor não; `accepted, reasons = acceptance(...)`.
    7. `measures = {"run": run_id, "compared_to": version, "questions": {"gold": n, "gap": n, "served": n}, "candidates": n, "net_wins", "candidate_only", "active_only", "gold": {"active": metrics, "candidate": metrics}, "degradation": {"active": a, "candidate": c}, "closed_lost", "judged", "budget_exhausted", "accepted", "reasons"}`; `row = configs.add(best.params, origin, accepted, measures)`; aceito ⇒ `active.invalidate()`.
    8. `gaps.add_tune_attempt(covered)`; devolve `{"ran": True, "captured": True, "candidates", "accepted", "version": row.version, "net_wins", "judged", "covered_gaps": covered}` (+ `"budget_exhausted": True` quando for o caso).
  - `@dataclass TuneSearchJob(tune: TuneSearch, settings: GrowthSettingsStore, ledger: GrowthLedger, judge_factory: Callable[[GrowthSettings], RelevanceJudge], progress: ProgressReporter = NullProgress())`, `STAGES = ("1/1 tune",)`, `__call__(run_id: str) -> dict` — abre a sua etapa; `gs = settings.get()`; `LlmBudget(ledger, run_id, gs.max_llm_calls)`; `replace(tune, progress=self.progress)(judge_factory(gs), budget, gs.tune_min_net_wins, gs.tune_judge_calls, run_id=run_id)`.

- [ ] **Step 1: Write the failing tests** (`FakeMeasure` com perguntas, vereditos e `Replayed` roteirizados por `params.key()`; `FakeConfigs` grava `add`; `FakeActive(P, 2)`; `FakeGaps.add_tune_attempt`; `FakeJudgeSearch.judge_passages` devolve vereditos roteirizados):

```python
def test_a_candidate_with_enough_net_wins_becomes_the_active_config():
    # best wins 3 gap questions the active misses (all already judged relevant) → configs.added ==
    # [(best, "growth", True, measures)] with measures["net_wins"] == 3; active.invalidated == 1

def test_a_rejected_candidate_is_recorded_inactive_with_its_reasons():
    # net 2 → added[0][2] is False and "net wins 2 < 3" in measures["reasons"]; no invalidate

def test_only_the_best_candidate_gets_its_unjudged_passages_judged():
    # judge_passages called only with the best's params in params["config"], origin "tune",
    # and only the passages without a verdict

def test_judging_stops_at_tune_judge_calls():
    # 5 questions with unjudged passages, judge_calls 2 → judge_passages called twice

def test_no_call_when_the_judge_cannot_change_the_verdict():
    # net 0, potential 2, min 3 → judge_passages never called

def test_newly_judged_relevant_passages_turn_into_wins():
    # before judging net 1; judge marks 2 more questions relevant → accepted

def test_a_degraded_gold_table_rejects_the_candidate():
    # net 5; the best's single-strategy member keeps gold g1 at #1 and the best itself drops it to #2,
    # the active's family loses nothing → added[0][2] is False, measures["degradation"] == {"active": 0, "candidate": 1}

def test_a_closed_gap_question_that_loses_its_hit_rejects_the_candidate():
    # net 5; the active hits the question of a closed gap and the best misses it
    # → rejected, measures["closed_lost"] == ["q:<norm>"]

def test_a_failed_capture_records_nothing_and_counts_no_tune_attempt():
    # measure.capture raises CaptureFailed → {"captured": False}; configs.added == []; gaps.tuned == []

def test_covered_gaps_get_one_tune_attempt_when_the_run_completes():
    # covered [4, 7] → gaps.tuned == [[4, 7]], also when rejected

def test_the_budget_running_out_keeps_the_verdicts_and_still_decides():
    # budget limit 1, 3 questions to judge → one call, result["budget_exhausted"] is True, one row added

def test_quota_stops_the_job_and_records_no_config():
    # judge_passages raises AnnotatorUnavailable → raises; configs.added == []; gaps.tuned == []

def test_without_a_stored_config_nothing_runs():
    # FakeActive(P, None) → {"ran": False, "reason": "no search config"}; measure untouched

def test_the_manual_job_owns_one_stage_and_its_own_budget():
    # TuneSearchJob(...)("j7") → plan(("1/1 tune",)); tune called with budget.cycle_id "j7",
    # min_net_wins/judge_calls from the settings

# tests/test_search_and_judge.py
def test_judge_passages_records_the_given_passages_and_judges_them():
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_tune_search.py tests/test_search_and_judge.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/tune_search.py src/application/growth/search_and_judge.py tests/test_tune_search.py tests/test_search_and_judge.py
git commit -m "feat(tuning): TuneSearch measures the grid, judges the best candidate, accepts beyond noise" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: `ConceptRoute` — a rota por conceito alcança a passagem certa?

**Files:**
- Create: `src/application/growth/concept_route.py`, `tests/test_concept_route.py`

**Interfaces:**
- Consumes: `GapStore.questions/evidence/add_evidence`, `JobStore.enqueue/list_jobs`, `JobKind.RESOLVE_CONCEPTS`, `split_passage_key`; `EmptyConceptQuery` (`application/annotation/search_concepts.py`).
- Produces: `MAX_CONCEPTS = 3`, `POSITIONS_LIMIT = 500`; `@dataclass ConceptRoute(find_concepts: Callable[[str, int], tuple[list[dict], list[str]]], positions: Callable[[int, int], list[dict]], gaps: GapStore, jobs: JobStore, progress: ProgressReporter = NullProgress())`, `__call__(targets: list[GapSummary], max_questions: int) -> dict` com `checked`, `reached` (ids das lacunas que passaram a ter a rota), `failed`, `resolve_job_id` (`None` sem enfileirar):
  - só `targets` com `diagnosis == "misranked"`; `relevant = {split_passage_key(k) for k in gaps.evidence(id).get("relevant", [])}`; vazio ⇒ pula; `concept_route` já `True` na evidência ⇒ pula (já registrado).
  - até `max_questions` perguntas de `gaps.questions(id)`: `concepts, _ = find_concepts(q, MAX_CONCEPTS)` (`EmptyConceptQuery` ⇒ próxima pergunta); para cada conceito, `keys = {(g["book_id"], c["path"]) for g in positions(concept["id"], POSITIONS_LIMIT) for c in g["claims"]}`; interseção com `relevant` ⇒ `gaps.add_evidence(id, {"concept_route": True, "concept_id": concept["id"], "concept_question": q})` e próxima lacuna.
  - outra exceção numa lacuna (Postgres/Qdrant) ⇒ log, `failed += 1`, próxima (nada gravado para ela).
  - no fim, com `reached` e nenhum `RESOLVE_CONCEPTS` `queued` (`jobs.list_jobs(1, state=JobState.QUEUED, kind=JobKind.RESOLVE_CONCEPTS)`): `resolve_job_id = jobs.enqueue(JobKind.RESOLVE_CONCEPTS, None, {"growth": True, "gaps": reached})`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_concept_whose_claim_sits_in_a_relevant_passage_marks_the_gap():
    # evidence {"relevant": ["2:x"]}; find_concepts → [{"id": 9}]; positions(9, 500) →
    # [{"book_id": 2, "claims": [{"path": "x"}]}] → add_evidence(4, {"concept_route": True, "concept_id": 9, ...})
    # → jobs saw ("resolve_concepts", None, {"growth": True, "gaps": [4]}); out["reached"] == [4]

def test_a_claim_in_another_book_with_the_same_path_does_not_count():
    # positions → book 3, path "x" → nothing marked

def test_one_resolve_job_for_many_reached_gaps():
    # gaps 4 and 5 both reached → one enqueue, params {"growth": True, "gaps": [4, 5]}

def test_no_resolve_job_when_one_is_already_queued():
    # list_jobs returns a queued resolve_concepts → gap still marked, nothing enqueued, resolve_job_id None

def test_a_gap_already_marked_is_not_checked_again():
    # evidence already {"concept_route": True, ...} → find_concepts never called, nothing enqueued

def test_missing_gaps_are_not_checked():
    # a target with diagnosis "missing" → find_concepts never called, checked == 0

def test_a_question_without_a_concept_key_is_skipped():
    # first question raises EmptyConceptQuery, the second reaches → gap marked from the second

def test_an_error_on_one_gap_moves_on_to_the_next():
    # positions raises for gap 4, gap 5 reaches → failed == 1, reached == [5], no evidence on 4
```

- [ ] **Step 2: Run** `python -m pytest -q tests/test_concept_route.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/concept_route.py tests/test_concept_route.py
git commit -m "feat(growth): misranked gaps the concept route already reaches queue one resolve_concepts" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: A etapa `6/6 tune`, a costura do `stuck`, o job manual e a ligação

**Files:**
- Create: `src/application/growth/tune_gaps.py`, `tests/test_tune_gaps.py`
- Modify: `src/application/growth/check_gap.py`, `grow_books.py`, `run_cycle.py`, `src/presentation/api/handlers.py`, `src/presentation/api/routers/search_config.py` (`POST /search/config/tune`), `src/presentation/container.py`
- Test: `tests/test_check_gap.py`, `tests/test_grow_books.py`, `tests/test_growth_followup.py`, `tests/test_run_cycle.py`, `tests/test_job_handlers.py`, `tests/test_growth_handlers.py`, `tests/test_api_search_config.py` (atualizar/acrescentar)

**Interfaces:**
- Consumes: Tasks 4, 6, 9–11; `LlmBudget`.
- Produces (`check_gap.py`):
  - `CheckGap.__call__(gap_id, judge, budget, attempt_id: int | None)` — com `attempt_id=None` não chama `books.check_attempt` (em nenhum ramo, exceção incluída); o resto igual.
  - `settle(gap_id, book_attempts, max_book_attempts) -> str` — no limite: `"stuck"` (e `set_state`) só com `gaps.tune_attempts(gap_id) >= 1`; senão `"open"` (esperando o ajuste, T5). Abaixo do limite, `"open"` como hoje. A docstring diz isso.
- Produces (`grow_books.py`): em `_demand`, uma lacuna com `waiting_for_tune(gap, gs.max_book_attempts)` é pulada (E-j), contada em `out["awaiting_tune"]` (lista de ids, chave nova sempre presente).
- Produces (`tune_gaps.py`): `@dataclass TuneGaps(gaps: GapStore, tune: TuneSearch, concept_route: ConceptRoute, check_gap: CheckGap, progress: ProgressReporter = NullProgress())`, `__call__(gs: GrowthSettings, judge: RelevanceJudge, budget: LlmBudget, run_id: str) -> dict`:
  1. `targets = gaps.tune_targets()`; vazio ⇒ `{"ran": False, "reason": "no gap to tune"}`.
  2. `out["tune"] = replace(tune, progress=self.progress)(judge, budget, gs.tune_min_net_wins, gs.tune_judge_calls, run_id=run_id)`.
  3. `out["concepts"] = replace(concept_route, progress=self.progress)(targets, gs.diagnose_questions)`.
  4. Só com `out["tune"].get("captured")`: para cada lacuna de `gaps.tune_targets()` (relida: `tune_attempts` mudou) com `stuck_after_tune(g, gs.max_book_attempts)`: ajuste aceito e sem `budget_exhausted` ⇒ `check_gap(g.id, judge, budget, None)` — `closed` ⇒ `out["closed"]`, `open` ⇒ `set_state(g.id, "stuck")` e `out["stuck"]`, `deferred` ⇒ nada (com `budget_exhausted` no resultado do check, para o laço e marca `budget_exhausted`); aceito **com** `budget_exhausted` ⇒ nada (a reconferência espera o próximo ciclo); não aceito ⇒ `set_state(g.id, "stuck")` e `out["stuck"]` (E-i).
  5. `budget_exhausted` do ajuste ou dos checks ⇒ `out["budget_exhausted"] = True`.
- Produces (`run_cycle.py`): `STAGES = ("1/6 import backlog", "2/6 judge sample", "3/6 group gaps", "4/6 diagnose", "5/6 grow", "6/6 tune")`; `RunGrowthCycle` ganha `tune_gaps: TuneGaps` depois de `jobs`; a sexta etapa (`"tune"`) = `tune_gaps(gs, judge, budget, budget.cycle_id)` rebindado ao `progress` como as outras; a regra de `budget_exhausted` e o `growth_mind` no fim não mudam.
- Produces (handlers/rota/container):
  - handler `tune_search(job, progress)` → `_with_progress(container.tune_search_job, progress)(job.id)`, registrado em `JobKind.TUNE_SEARCH`.
  - `POST /search/config/tune` → 202 `JobAccepted` (`get_jobs(request).enqueue(JobKind.TUNE_SEARCH, None, {"manual": True})`).
  - Container: `tune_measure = TuneMeasure(gold=gold_files, book_ids=books.all_ids, gaps=gaps, log=search_log, strategy_factory=lambda names: build_strategies(list(names), sparse_floor=0.0), prepare_query=PrepareQuery(embedding_model), hydrator=PassageHydrationRepository(), defaults=replay_defaults(s))`; `tune_search = TuneSearch(tune_measure, search_configs, active_search_config, SearchAndJudge(search_acervo, record_search, search_log, judge_sample), gaps)`; `concept_route = ConceptRoute(find_concepts=<o SearchConcepts do container>, positions=concept_reader.positions, gaps=gaps, jobs=jobs)`; `TuneGaps(gaps, tune_search, concept_route, check_gap)` no `RunGrowthCycle`; campo novo `tune_search_job: TuneSearchJob(tune_search, growth_settings, ledger, judge_factory)`. O `SearchConcepts` hoje é montado inline no `Container(...)`: tire-o para uma variável `search_concepts` e use-a nos dois lugares.

- [ ] **Step 1: Write/update the tests**

```python
# tests/test_check_gap.py — FakeGaps gains tune_attempts(gap_id) from a dict (default 0)
def test_settle_waits_for_a_tune_at_the_limit():
    use_case, gaps, *_ = check_gap([])
    assert use_case.settle(GAP, 3, 3) == "open" and gaps.states == []

def test_settle_is_stuck_at_the_limit_after_a_tune():   # replaces test_settle_is_stuck_only_at_the_limit
    use_case, gaps, *_ = check_gap([], tune_attempts={GAP: 1})
    assert use_case.settle(GAP, 2, 3) == "open" and use_case.settle(GAP, 3, 3) == "stuck"
    assert gaps.states == [(GAP, "stuck")]

def test_a_check_without_an_attempt_records_no_attempt():
    # attempt_id None, majority served → set_state closed; books.checked == []

# tests/test_grow_books.py
def test_a_gap_without_candidates_spends_an_attempt_and_ends_stuck():
    # unchanged scenario, World's FakeGaps returns tune_attempts 1 for gap 4 → still stuck
def test_a_gap_without_candidates_at_the_limit_waits_for_its_tune():
    # same with tune_attempts 0 → no "stuck"; gaps.states == []
def test_a_gap_waiting_for_its_tune_gets_no_book():
    # queue [gap(4, book_attempts=3)], max 3 → launch never called; out["awaiting_tune"] == [4]

# tests/test_growth_followup.py — the existing settle tests keep their names;
# FakeGaps gains tune_attempts (1 where the test expects "stuck")

# tests/test_tune_gaps.py
def test_no_target_no_tune():
    # tune_targets() == [] → {"ran": False, "reason": "no gap to tune"}; tune and concept_route never called

def test_a_rejected_tune_makes_the_gaps_that_had_both_stuck():
    # targets [missing 4 (books 3, tune 0 → 1 after the run), missing 5 (books 1)], tune rejected
    # → states == [(4, "stuck")]
def test_an_accepted_tune_rechecks_the_eligible_gaps_first():
    # accepted; check_gap(4, ..., None) → "closed" → no stuck; out["closed"] == [4]
def test_an_accepted_tune_that_did_not_close_the_gap_makes_it_stuck():
    # accepted; check_gap → "open" → states == [(4, "stuck")], out["stuck"] == [4]

def test_a_deferred_recheck_leaves_the_gap_for_the_next_tune():
    # accepted; check_gap → "deferred" → states == []

def test_a_misranked_gap_is_stuck_after_three_tunes():
    # misranked gap with tune_attempts 2 before the run (3 after), tune rejected → stuck;
    # with 1 before (2 after) → not stuck

def test_an_outage_in_the_tune_makes_nothing_stuck():
    # tune returns {"captured": False} → no set_state, no check_gap

def test_the_concept_route_runs_on_the_targets():
    # concept_route called once with (the targets, gs.diagnose_questions); its result in out["concepts"]

def test_an_exhausted_budget_in_the_tune_is_reported():
    # tune returns {"captured": True, "accepted": True, "budget_exhausted": True} → no check_gap,
    # out["budget_exhausted"] is True; eligible gaps are not made stuck either (the accepted config
    # waits for the next cycle's recheck)

# tests/test_run_cycle.py — replaces test_the_cycle_runs_five_stages_in_order
def test_the_cycle_runs_six_stages_in_order():
    # STAGES[5] == "6/6 tune"; begin/end for each of the six; FakeTuneGaps called with (gs, judge, budget, "j9")
def test_budget_exhausted_in_the_grow_stage_skips_the_tune():
    # FakeGrow returns {"budget_exhausted": True} → FakeTuneGaps never called, result["note"] == "budget exhausted",
    # growth_mind still enqueued

# tests/test_job_handlers.py — the exact handler set gains JobKind.TUNE_SEARCH;
# FakeContainer gains tune_search_job
# tests/test_growth_handlers.py
def test_the_tune_handler_passes_its_job_id():
    # container.tune_search_job is a Recorder → called with ("j5",) and the job's Progress
# tests/test_api_search_config.py
def test_tune_enqueues_a_tune_search_job(client):
    # 202, FakeJobs saw ("tune_search", None, {"manual": True})
```

(Os outros testes de `tests/test_run_cycle.py` que nomeiam `"5/5 grow"` passam a `"5/6 grow"`; `_cycle` ganha `tune_gaps=FakeTuneGaps()`.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_tune_gaps.py tests/test_check_gap.py tests/test_grow_books.py tests/test_growth_followup.py tests/test_run_cycle.py tests/test_job_handlers.py tests/test_growth_handlers.py tests/test_api_search_config.py` — Expected: new and updated tests FAIL.
- [ ] **Step 3: Implement** check_gap/grow_books, then tune_gaps, the cycle, handlers, route, container.
- [ ] **Step 4: Run** the same and `python -c "import presentation.container"` — Expected: PASS, import ok.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/tune_gaps.py src/application/growth/check_gap.py src/application/growth/grow_books.py src/application/growth/run_cycle.py src/presentation/api/handlers.py src/presentation/api/routers/search_config.py src/presentation/container.py tests/test_tune_gaps.py tests/test_check_gap.py tests/test_grow_books.py tests/test_growth_followup.py tests/test_run_cycle.py tests/test_job_handlers.py tests/test_growth_handlers.py tests/test_api_search_config.py
git commit -m "feat(growth): six-stage cycle with tune; a gap is stuck only after a book and a tune" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 13: Contrato, `evaluate --config`, documentação e ensaio na 0.0.98

**Files:**
- Modify: `openapi.json`, `tests/test_openapi_contract.py`, `tools/evaluate.py`, `tests/test_evaluation_facades.py`, `tools/growth_rehearsal.py`, `CLAUDE.md`, `docs/COMANDOS.md`, `docs/COMO_USAR.md`
- Create: `docs/medicoes/2026-11-28-crescimento-fase-3.txt`

**Interfaces:**
- `tools/evaluate.py --config active|<versão>`: lê `SearchConfigRepository().active()`/`.get(v)` (ausente ⇒ `parser.error`); o `build` usa os `weights`, `rrf_k` e `sparse_min_top_score` dela (via `replay_defaults` com esses três trocados) e o `production_config` do `by_book` recebe `",".join(params.strategies)`; imprime `config: version <v> (<origin>)` antes de `corpus:`. Sem a flag, nada muda (os testes da Task 1 provam).
- `tools/growth_rehearsal.py`: o `script(...)` também troca o `judge_factory` do `tune_search_job`; flag nova `--tune` (enfileira um `tune_search` depois do ciclo); o relatório acrescenta as linhas de `search_config` (versão, origem, ativa, `measures.net_wins`, `measures.accepted`, `measures.reasons`), as lacunas com `tune_attempts`, e os arquivos de `settings().growth_gold_dir` com o número de perguntas.

- [ ] **Step 1: Contract and flag tests**

```python
# tests/test_openapi_contract.py
def test_growth_phase_three_contract() -> None:
    schemas, paths = _schemas(), app.openapi()["paths"]
    assert {"/search/config", "/search/config/{version}/activate", "/search/config/tune"} <= set(paths)
    assert {"get", "post"} <= set(paths["/search/config"])
    assert {"tune_min_net_wins", "tune_judge_calls"} <= set(schemas["GrowthSettingsOut"]["properties"])
    assert "tune_attempts" in schemas["GapOut"]["properties"]
    assert {"version", "origin", "active", "params", "measures"} <= set(schemas["SearchConfigOut"]["properties"])

# tests/test_evaluation_facades.py
def test_evaluate_with_a_stored_config_uses_its_weights(monkeypatch):
    # FakeConfigs.get(3) → params lexical 1.4, k 30; build(...) under --config 3 → SearchAcervo.rrf_k == 30
```

- [ ] **Step 2: Regenerate** `openapi.json`:

```powershell
$env:PYTHONPATH='src'; python -c "import json; from presentation.api.main import app; open('openapi.json','w',encoding='utf-8',newline='\n').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"; Remove-Item Env:PYTHONPATH
```

- [ ] **Step 3: Run** `python -m pytest -q` — Expected: PASS (suite offline inteira, contrato e referências das fachadas incluídos).
- [ ] **Step 4: Ensaio.** Sem tocar 8000/8001 nem as versões 1.0.1/1.1.0, sem cota:

```powershell
$env:ACERVO_VERSION='0.0.98'; $env:API_PORT='8098'; $env:PYTHONPATH='src;tools'
python tools/test_instance.py up
python tools/growth_rehearsal.py --request "Alice e a toca do coelho" --daily-limit 1 --tune
python tools/evaluate.py --config active
python tools/test_instance.py down
```

  Esperado: `up` imprime `search config: version 1 active (env)`; o ciclo com as seis etapas; o `growth_followup` com `gold: {"added": N}` e o arquivo `dados/gold/0.0.98/books/<id>.json`; a etapa `6/6 tune` com `captured: true`, `candidates: 28` (ativa `dense,lexical`), o juízo roteirizado gastando no máximo 15 chamadas `judge`, uma linha nova em `search_config` (aceita ou rejeitada, com `measures`), `tune_attempts = 1` nas lacunas cobertas; o `tune_search` manual com a sua própria linha; `evaluate.py --config active` com a linha `config: version …` e o livro de crescimento nas seções por livro; `down` apaga `dados/gold/0.0.98`. Grave comandos, saídas e contagens em `docs/medicoes/2026-11-28-crescimento-fase-3.txt`, dizendo explicitamente que **o juiz `j1` não foi exercitado** (papel roteirizado, sem cota) e que a grade e a captura foram reais (BGE-M3 local, Qdrant e Postgres da 0.0.98).
- [ ] **Step 5: Docs.** `CLAUDE.md`: "O crescimento (Fases 1 e 2)" vira "O crescimento (Fases 1 a 3)", com: as seis etapas; o gabarito dos livros de crescimento em `GROWTH_GOLD_DIR` (por versão, fora do git) e as duas pastas do `tools/gold.py`; `search_config`, a versão 1 do provisionamento, o leitor com TTL e a queda para as settings, `config_version` em `search_log`; a grade, o conjunto de medida, o acerto, o juízo só da melhor, os três critérios de aceite, o registro das rejeitadas, `POST /search/config/tune`, `activate`, `POST /search/config`; `tune_attempts` e o `stuck` (T5, E-i, E-j); a rota por conceito; as decisões E-a…E-p. A seção de `GET /search`: o conjunto de estratégias, os pesos, `rrf_k`, o piso do esparso e `rerank_candidates` moram em `search_config` (as variáveis de ambiente só semeiam a versão 1); `?strategy=` sobrepõe só a lista. A seção dos harnesses: `tools/evaluate.py` mede as settings, `--config` mede uma versão gravada; a lógica mora em `application/evaluation`. "Persisted data": as tabelas novas e a contagem total; "Jobs": `tune_search`. `docs/COMANDOS.md` e `docs/COMO_USAR.md`: um `curl` por rota nova e os campos novos de `PATCH /growth/settings`.
- [ ] **Step 6: Run** `python -m pytest -q` again — Expected: PASS.
- [ ] **Step 7: Commit**

```powershell
git add openapi.json tests/test_openapi_contract.py tools/evaluate.py tests/test_evaluation_facades.py tools/growth_rehearsal.py CLAUDE.md docs/COMANDOS.md docs/COMO_USAR.md docs/medicoes/2026-11-28-crescimento-fase-3.txt
git commit -m "docs(growth): Fase 3 — search config, tuning, growth gold; openapi.json regenerated; rehearsal" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
