# Crescimento autônomo — Fase 4: propostas, diário, herança e troca de versão Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** O ciclo fecha o laço: uma sétima etapa `7/7 close and propose` rejulga as
lacunas cobertas por uma configuração aceita no ciclo e fecha as que passaram,
escreve uma proposta de melhoria (`improvement`, redigida pelo `p1`, espelhada em
`docs/melhorias/`) para toda lacuna `stuck` e todo livro de crescimento recusado
por cobertura, e cada ação do crescimento fica num diário (`growth_event`) legível
por `GET /growth/runs`. Uma versão nova herda a lista de livros de outra
(`POST /admin/inherit`), e o código passa a desenvolver na `1.2.0`, com a `1.1.0`
como produção.

**Architecture:** O diário é derivado: funções puras de `domain/growth/diary.py`
traduzem o resultado de cada etapa (e do `growth_followup`/`growth_mind`) em
eventos, e o `GrowthDiary` (application) os grava sem nunca falhar quem chamou;
só o `LaunchIngest` grava direto (`book_chosen`, `ingest_launched`), porque é o
único ponto que conhece a justificativa do bibliotecário. As propostas são um caso
de uso (`ProposeImprovements`) sobre duas portas novas (`ImprovementStore`,
`ImprovementWriter`) e um espelho em arquivo (`ImprovementMirror`); a etapa 7
(`CloseAndPropose`) roda **sempre**, mesmo depois de o orçamento acabar, gastando o
que sobrou: primeiro o juiz, depois o redator. A herança lê o database de outra
versão por uma conexão só-leitura fora do pool (`PostgresInheritSource`) e
enfileira um `ingest` por livro.

**Tech Stack:** Python 3, FastAPI, psycopg (pool de `connect()`; conexão
`read_only` própria para a herança), `chat_model()` por papel, `JobWorker`,
pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-crescimento-autonomo-design.md`
— seções 6.9 (propostas), 6.11 (diário e orçamento por papel), 6.1 (a etapa
`close and propose`), 6.4 (fechamento depois de uma troca de configuração), 6.13
(1.1.0 vira produção, herança) e 9 (escrita no repositório pela API; `CLAUDE.md`
"Versões do acervo"). Plano anterior, cujo formato este segue:
`docs/superpowers/plans/2026-11-28-crescimento-fase-3-ajuste.md`; decisões da
execução das Fases 2 e 3: `.superpowers/sdd/2026-11-28-crescimento-fase-2-livro/progress.md`
e `.superpowers/sdd/2026-11-28-crescimento-fase-3-ajuste/progress.md`.

## O que já existe (Fases 1–3, neste branch) e muda de forma aqui

- O ciclo termina a Fase 3 com seis etapas numa constante só
  (`run_cycle.STAGES`, `"1/6 import backlog"` … `"6/6 tune"`) e `RunGrowthCycle`
  com o campo `tune_gaps: TuneGaps` antes de `progress`. Depois de um
  `budget_exhausted` ele "não roda etapa nenhuma depois"; aqui a etapa 7 passa a
  rodar sempre.
- `TuneGaps(...)(gs, judge, budget, run_id)` devolve `{"ran": False, "reason": …}`
  sem alvo, ou `{"ran": True, "closed": [ids], "stuck": [ids], "tune": <resultado
  do TuneSearch>, "concepts": <resultado do ConceptRoute>, "budget_exhausted"?}`.
  O resultado do `TuneSearch` tem `measured`, `accepted`, `version`, `net_wins`,
  `judged`, `candidates`, `covered_gaps`, `tuned_gaps` (e `budget_exhausted`).
  O do `ConceptRoute` tem `reached` (ids) e `resolve_job_id`.
- `CheckGap.__call__(gap_id, judge, budget, attempt_id: int | None)` — com
  `None` reconfere sem tocar tentativa de livro (Fase 3, Task 12). Uma busca
  quebrada (regra 503) ⇒ `deferred`, nada gravado na lacuna.
- `LlmBudget.spend(role)` recusa papel fora de `LLM_ROLES =
  ("judge", "librarian", "inventor")`; `growth_llm_call` conta por `(cycle_id, role)`.
  `cycle_id` = id do job `growth_cycle`; os `growth_followup` e o `growth_mind`
  que ele enfileira carregam o mesmo `cycle_id` nos `params`.
- `growth_attempt` guarda `cycle_id`, `reason` (a justificativa do bibliotecário),
  `state = 'failed'` com `error` começando por `coverage 42.0% below 90%.` quando
  o portão de cobertura recusou o livro (`domain/growth/books._BOOK_CAUSED`).
- `growth_book.completed_day` é `DATE NOT NULL`; `counted_on(day)` conta só
  `completed_day = day`.
- `GapRepository.attach` reabre uma lacuna `stuck` em silêncio; `reopen` é a rota
  `POST /growth/gaps/{id}/reopen`. `GapRepository.get(id)` devolve o dict da
  lacuna com `questions` e `attempts` (não está na porta `GapStore`).
- `Settings`: `ROOT` (`settings.py:24`), `growth_gold_dir_override` +
  `growth_gold_dir` é o padrão de diretório configurável; `ACERVO_VERSION =
  "1.1.0"`; `_store_suffix` deriva database e coleções de `acervo_version`, e
  `dataclasses.replace(settings(), acervo_version=v)` revalida a versão em
  `__post_init__`.

## Decisões do controlador (vinculantes; copiadas para cá)

- **U1.** Etapa `7/7 close and propose` (todas renumeradas para `/7` na constante
  única). Ela: (a) re-executa e rejulga (`SearchAndJudge`, origem `rerun`, via
  `CheckGap` sem tentativa) as perguntas das lacunas `open`/`diagnosed` cobertas
  por uma `search_config` que a etapa de ajuste aceitou **neste ciclo**, e fecha as
  que passam (maioria, `closure_outcome`); (b) escreve uma proposta para toda
  lacuna que virou `stuck` (neste ciclo ou antes, sem proposta ainda); (c) escreve
  os eventos do diário do ciclo. Rejuízo e redator gastam o `LlmBudget` do ciclo
  depois de tudo (o juiz primeiro, spec 6.11); `BudgetExhausted` termina a etapa
  com `budget_exhausted`; `AnnotatorUnavailable` para o job com o progresso
  gravado; uma queda nunca grava estado permanente (rerun quebrado ⇒ lacuna
  intocada).
- **U2.** Tabela `improvement` (spec 6.9: `gap_id` anulável, `kind` do vocabulário
  `parsing|chunking|retrieval|annotation|other`, `title`, `evidence` JSONB montado
  por código, `diagnosis`, `suggestion`, `status` do vocabulário
  `open|accepted|dismissed|done`, `note`, `created_at`, `updated_at`, `drafted`
  bool). Porta `ImprovementWriter` + `LLMImprovementWriter` (prompt `p1`, exemplos
  inventados, nunca copiados do gabarito nem do acervo; a mesma tipagem de falha do
  `l1`/`q1`) redige `diagnosis` + `suggestion` só a partir da evidência gravada,
  citando arquivos; se o redator falha ou o orçamento acaba a linha fica com
  `drafted=false` e é redigida no próximo ciclo. Fontes: lacunas `stuck` (kind pelo
  diagnóstico: `missing` ⇒ `other`/`retrieval` conforme a evidência, `misranked` ⇒
  `retrieval`) e ingestões de crescimento recusadas por cobertura (kind `parsing`,
  evidência: livro, cobertura, a lacuna). No máximo uma proposta por `gap_id` e uma
  por `(book_id, kind)` — idempotente. Papel do redator em `growth_settings`
  (`writer_provider`, `writer_model`, vazio herda). Rotas: `GET
  /improvements?status=&limit=`, `GET /improvements/{id}`, `PATCH
  /improvements/{id}` `{status, note}` (validado; 404; 422).
- **U3.** Espelho em Markdown: `GROWTH_IMPROVEMENTS_DIR`, padrão `<raiz do
  projeto>/docs/melhorias` (a raiz é o `ROOT` de `settings.py`, o mesmo de onde sai
  `data_dir`), um arquivo `<YYYY-MM-DD>-<id>-<slug>.md` por proposta, reescrito
  quando muda estado, nota ou redação; nunca apagado pelo sistema; falha de escrita
  vira log e nunca falha o job; sem commit (o usuário vê no `git status`). Testes
  escrevem num diretório temporário; `tools/test_instance.py` nunca toca
  `docs/melhorias`.
- **U4.** Diário: tabela `growth_event` (`id`, `cycle_job_id TEXT`, `ts`, `kind` do
  vocabulário, `gap_id`, `book_id`, `data JSONB`), escrita pelas etapas do ciclo,
  pelo `growth_followup` e pelo `growth_mind` (eles já carregam o id do ciclo);
  kinds no mínimo: `gap_opened`, `gap_diagnosed`, `book_chosen` (com a
  justificativa), `ingest_launched`, `ingest_finished`, `gap_closed`, `gap_stuck`,
  `gap_reopened`, `tune_accepted`, `tune_rejected` (com medidas), `concept_route`,
  `improvement_written`, `budget_exhausted`. `GET /growth/runs?limit=` lista os
  jobs `growth_cycle` (tabela `job`) com um resumo; `GET /growth/runs/{job_id}`
  devolve o resultado do job, os eventos, as chamadas de LLM por papel
  (`growth_llm_call`) e, por livro de crescimento lançado por aquele ciclo, a fase
  da mente. Gravar um evento nunca falha quem chamou (log no erro).
- **U5.** Herança: `POST /admin/inherit {"from": "<versão>"}` → job
  `inherit_books`: abre uma conexão só-leitura ao database da versão de origem
  (nunca escreve nele; recusa `from` = versão atual, e versão desconhecida ou sem
  database com 404/422 **antes** de enfileirar), lê os ids dos livros e a
  `growth_book.origin`, e enfileira um `ingest` por livro que a versão atual ainda
  não tem (worker FIFO serial = um por vez); livros de origem crescimento mantêm a
  origem (linha `growth_book` com a origem preservada, `completed_day` NULL para
  nunca contar no `daily_limit` de hoje, `mind_phase` `pending`, ingest com
  `annotate=false`, 6.11); livros do usuário e os outros ingerem normalmente, com a
  etapa 7. O estado do crescimento (`gap`, `search_log`, `search_config`,
  `improvement`) nunca é herdado. A CLI opcional `acervo infra start --inherit
  <versão>` **não** é construída (o spec a deixa opcional).
- **U6.** Troca de versão (última task de código, pequena): constante
  `ACERVO_VERSION` → `"1.2.0"` com o comentário de sempre; não tocar `.env`
  (arquivo do usuário); `CLAUDE.md` "Versões do acervo" reescrita: 1.1.0 =
  produção/forge na 8000 (`$env:ACERVO_VERSION='1.1.0'; $env:API_PORT='8000';
  acervo-api`), 1.2.0 = desenvolvimento (porta do `.env`, 8001), 1.0.1 guardada
  sem processo; como provisionar a 1.2.0 (`acervo infra start` e depois `POST
  /admin/inherit {"from": "1.1.0"}`); testes live e ferramentas passam a medir a
  1.2.0 por padrão; o `enabled` do crescimento é para ser ligado só na 1.1.0.
  Conferir todo teste/ferramenta que fixa expectativas de 1.1.0 a partir da
  constante e atualizar ou parametrizar; nada pode escrever na 1.0.1/1.1.0.
- **U7.** As mesmas regras de antes: schema aditivo, vocabulário por FK,
  `schema_version` `'5.0'`; `domain` só stdlib; `application` importa `domain` +
  `shared`; o container é a raiz de composição; `openapi.json` regenerado
  (`PYTHONPATH=src`) em toda task que muda rota ou schema, contrato verde; nenhum
  teste chama gutendex/gutenberg; testes live só na 0.0.98; nunca escrever na
  1.0.1/1.1.0; nunca parar processos das portas 8000/8001. Task final: docs
  (`CLAUDE.md` seção do crescimento → "Fases 1 a 4", `COMANDOS.md`,
  `COMO_USAR.md`) e um ensaio offline na 0.0.98 (papéis LLM roteirizados, sem
  cota; `PYTHONPATH='src;tools'` para `python` puro) exercitando close-and-propose,
  as rotas do diário e uma herança de uma segunda versão descartável (0.0.97 →
  0.0.98, as duas criadas e derrubadas pelo ensaio), escrito em
  `docs/medicoes/2026-11-28-crescimento-fase-4.txt`.

## Decisões deste plano (onde o spec e as regras deixavam escolha)

- **P-a. O diário é gravado ao fim de cada etapa, não só na sétima.** U1(c) diz que
  a etapa 7 escreve o diário do ciclo; gravá-lo só ali perderia os eventos das
  etapas que rodaram quando a cota para o job na etapa 4. Então `RunGrowthCycle`
  grava `stage_events(key, resultado)` logo depois de cada etapa (a sétima
  inclusive), e a etapa 7 acrescenta os seus (`gap_closed` por rerun,
  `improvement_written`, `improvement_drafted`).
- **P-b. A etapa 7 roda sempre.** Depois de um `budget_exhausted` nas etapas 1–6 o
  ciclo pula para a 7: as linhas de `improvement` (sem LLM) e o diário são
  escritos; os reruns e o redator encontram o orçamento vazio e param na primeira
  chamada (`budget_exhausted`, linhas `drafted=false`). O D-b da Fase 2 vale para
  as etapas 1–6.
- **P-c. Rerun só depois de ajuste aceito neste ciclo.** Alvos de U1(a) =
  `covered_gaps` do `TuneSearch` aceito ∩ lacunas `open`/`diagnosed` relidas
  agora (as que o `TuneGaps` já fechou ou prendeu ficam de fora). Um `tune_search`
  manual aceito ou um `activate` não disparam rerun: a próxima reconferência da
  lacuna é a do `TuneGaps`/followup de sempre. Um rerun que sai `open` não prende
  a lacuna (ela não é elegível ao `stuck`; isso é do `TuneGaps`).
- **P-d. Uma proposta por lacuna, uma por `(livro, kind)`.** A recusa de cobertura
  guarda a lacuna **na evidência** (`evidence.gap_id`) e `improvement.gap_id =
  NULL`, `improvement.book_id = <livro>`; assim a mesma lacuna, quando virar
  `stuck`, ainda ganha a sua. Dois índices únicos parciais
  (`(gap_id) WHERE gap_id IS NOT NULL`, `(book_id, kind) WHERE book_id IS NOT
  NULL`) e `INSERT … ON CONFLICT DO NOTHING` fazem a idempotência no banco. Uma
  lacuna reaberta que volta a `stuck` **não** ganha segunda proposta: a primeira
  continua lá para o usuário decidir.
- **P-e. Kind da lacuna presa:** `misranked` ⇒ `retrieval`; `missing` com alguma
  tentativa `completed` (o livro entrou e a busca não o achou) ⇒ `retrieval`;
  `missing` sem nenhuma ⇒ `other` (falta de livro no Gutendex não se conserta com
  código, mas o usuário precisa ver).
- **P-f. Título montado por código, redação em português.** Título:
  `f"Lacuna {id} sem saída: {label[:80]}"` ou
  `f"Livro {book_id} recusado: cobertura {cov:.1f}% abaixo de {min:.0f}%"`. O
  título nunca muda depois de criado (o `PATCH` só mexe em `status`/`note`), então
  o nome do arquivo espelho é estável. O `p1` escreve `diagnosis`/`suggestion` em
  português, como os `text_pt` da anotação.
- **P-g. O `p1` só é aceito citando um arquivo da lista.** O redator recebe
  `KIND_FILES[kind]` (caminhos conferidos por teste); `suggestion` que não contém
  nenhum caminho de `ALL_FILES` é resposta malformada (`ValueError`, conta como
  falha, a linha fica `drafted=false`). Até `MAX_DRAFT_CHARS = 3000` caracteres
  cada campo. A linha grava `prompt_version`, `provider`, `model` do redator.
- **P-h. No máximo `MAX_DRAFTS_PER_CYCLE = 10` redações por ciclo**, mais antigas
  primeiro; o resto espera.
- **P-i. O espelho é responsabilidade do caso de uso.** `ImprovementFiles.write`
  pode levantar `OSError`; `ProposeImprovements._mirror` captura qualquer
  `Exception`, loga e segue — vale para o ciclo e para o `PATCH`. O arquivo é
  escrito em `<nome>.tmp` e trocado com `os.replace`.
- **P-j. O ensaio nunca escreve em `docs/melhorias`.** `tools/growth_rehearsal.py`
  põe `GROWTH_IMPROVEMENTS_DIR = dados/melhorias/<versão>` antes da primeira
  leitura de `settings()` (salvo se já definido), e `tools/test_instance.py down`
  apaga `dados/melhorias/<versão>` (fora de `docs/`).
- **P-k. Os resultados ganham ids para o diário.** `GroupGaps` devolve também
  `opened` e `reopened` (ids; `GapStore.attach` passa a devolver `bool` =
  reabriu uma `stuck`); `DiagnoseGaps`, `diagnoses` (`[[gap_id, diagnosis], …]`);
  todo resultado do `GrowthFollowup` que tem `attempt` ganha `book_id` e `gap_id`.
  As lacunas que o inventor abre (`InventQuestions` via `place`) **não** ganham
  `gap_opened`: o diário as vê só nas contagens do `grow` (limitação documentada).
- **P-l. `gap_reopened` pela rota** é gravado com `cycle_job_id = ''` e
  `data = {"by": "api"}`; pela pergunta nova (`attach`), no ciclo, com
  `{"by": "question"}`.
- **P-m. A herança termina com um `growth_mind`.** Numa versão de desenvolvimento
  o relógio fica desligado e nenhum ciclo enfileiraria o `growth_mind`, então os
  livros de crescimento herdados ficariam `pending` para sempre. O job
  `inherit_books` enfileira um (`{"cycle_id": <id do job>, "inherited_from": v}`)
  depois dos ingests, se houver livro de crescimento e nenhum `growth_mind` na
  fila; o FIFO garante que ele roda depois deles.
- **P-n. "Livros de uma versão"** = `book` com `ingestion` `completed`/`ok`.
  "Já na versão atual" = os mesmos critérios na atual
  (`IngestionStateRepository.completed_ids()`), mais os livros com um `ingest`
  `queued`/`running`: relançar a herança (ou um restart no meio) não duplica nada.
  A linha `growth_book` é gravada **antes** do enqueue do seu ingest (`ON CONFLICT
  DO NOTHING`), com `inherited_from = v`; um ingest herdado que falhar deixa a
  linha e o `growth_mind` o lista em `missing` (sem proposta: a recusa de cobertura
  só é lida de `growth_attempt`). Origem `user` na fonte, ou sem linha
  `growth_book`, é ingest normal sem linha.
- **P-o. `completed_day` passa a aceitar NULL** (`ALTER TABLE growth_book ALTER
  COLUMN completed_day DROP NOT NULL`, idempotente) e `growth_book` ganha
  `inherited_from TEXT NOT NULL DEFAULT ''`. Nada mais muda de semântica:
  `counted_on` já compara por igualdade.
- **P-p. O painel não muda.** `tools/painel/serve.py` segue com
  `DEFAULT_READ_ONLY = ("1.0.1",)`: a 1.1.0 como produção aceita os pedidos do
  usuário (ingerir um livro por id).

## Global Constraints

- D1: `GET /search` nunca chama LLM; o redator `p1` e os rejuízos rodam só dentro
  de jobs.
- `domain/*` importa só stdlib (e `domain.*`); `application/*` só `domain` +
  `shared` (+ `application.*`) (`tests/test_dependency_rule.py`).
- Schema num bloco novo `-- Growth loop (Fase 4: proposals, diary, inheritance)`
  depois do da Fase 3 e antes de `schema_version`; colunas novas por `ALTER TABLE
  ... ADD COLUMN IF NOT EXISTS`; `schema_version` continua `'5.0'`; vocabulário por
  FK, semeado com `INSERT ... ON CONFLICT DO NOTHING`. Os seeds que os testes leem
  pelo **primeiro** `INSERT INTO <tabela>` são editados no lugar (`llm_role` do
  bloco da Fase 2, `job_kind` do bloco da Fase 1).
- LLM: `LLMAuthError`/`LLMUsageLimitError` (e provider inválido) ⇒
  `AnnotatorUnavailable` (para o job, progresso gravado); outra falha conta e
  segue; 3 seguidas ⇒ `AnnotatorUnavailable`. Sem retry. `BudgetExhausted` ⇒ a
  etapa para com `"budget_exhausted": True`.
- Valores novos: `LLM_ROLES = ("judge", "librarian", "inventor", "writer")`,
  `writer_provider = ""`, `writer_model = ""`, `MAX_DRAFTS_PER_CYCLE = 10`,
  `MAX_DRAFT_CHARS = 3000`, `MAX_NOTE_CHARS = 2000`, `MAX_EVIDENCE_QUESTIONS = 20`,
  `GROWTH_IMPROVEMENTS_DIR` padrão `ROOT / "docs" / "melhorias"`,
  `ACERVO_VERSION = "1.2.0"` (Task 12).
- Uma escrita do diário ou do espelho nunca falha o job nem a rota.
- Nada escreve no database de outra versão: a fonte da herança é aberta com
  `read_only = True`, fora do pool.
- Numeração de etapa: só `RunGrowthCycle` (as 7) e `InheritBooks` (`1/1 inherit
  books`) a conhecem; `CloseAndPropose`, `ProposeImprovements` só fazem
  `set_total`/`advance`/`detail`.
- `openapi.json` regenerado em toda task que muda rota ou schema da API:

  ```powershell
  $env:PYTHONPATH='src'; python -c "import json; from presentation.api.main import app; open('openapi.json','w',encoding='utf-8',newline='\n').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"; Remove-Item Env:PYTHONPATH
  ```
- Teste nenhum chama gutendex.com/gutenberg.org (fixture `no_external_calls`).
  Testes live que escrevem usam `isolated_instance` (`ACERVO_VERSION=0.0.98`); o da
  herança cria e derruba também a `0.0.97`.
- Identificadores, docstrings e comentários em inglês; prosa de docs e o texto do
  espelho/redação em português.
- Todo commit termina com a linha
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Herdar da produção (`from: "1.1.0"`, com o forge lendo)** — nada é escrito no
   database de origem, nem por engano de código: a conexão é só-leitura e uma
   escrita por ela levanta. Teste: Task 10
   `test_the_source_connection_refuses_writes`.
2. **`POST /admin/inherit` com a própria versão, uma versão malformada, uma versão
   sem database, o Postgres fora** — 422, 422, 404, 503, e nenhum job na fila.
   Testes: Task 11 `test_inherit_refuses_the_current_version`,
   `test_inherit_refuses_a_malformed_version`,
   `test_inherit_404_for_a_version_without_a_database`,
   `test_inherit_503_when_the_source_cannot_be_read`.
3. **Herança relançada, ou o processo reiniciado no meio** — nenhum ingest
   duplicado, a linha `growth_book` uma vez só. Teste: Task 11
   `test_running_twice_enqueues_nothing_new`.
4. **Orçamento esgotado na etapa 2** — a etapa 7 ainda escreve as propostas (sem
   redação) e o diário, o ciclo termina `completed` com a nota. Teste: Task 7
   `test_an_exhausted_budget_still_runs_close_and_propose`.
5. **`docs/melhorias` sem permissão de escrita (ou num disco ausente)** — o ciclo
   termina e o `PATCH` responde 200; o arquivo só falta. Testes: Task 5
   `test_a_mirror_failure_never_fails_the_proposal`; Task 8
   `test_patch_succeeds_when_the_mirror_fails`.

---

## File Structure

```
src/domain/growth/records.py              (+ "writer" em LLM_ROLES)
src/domain/growth/settings.py             (+ writer_provider, writer_model)
src/domain/growth/diary.py                EVENT_KINDS, GrowthEvent, stage_events, followup_events, mind_events, launch_events
src/domain/growth/improvements.py         IMPROVEMENT_KINDS/STATUSES, KIND_FILES, ALL_FILES, Improvement, gap_kind, from_stuck_gap, coverage_of, from_coverage_refusal, cites_a_file, slug, mirror_name, render_markdown, validate_decision
src/domain/growth/inheritance.py          GROWTH_ORIGINS, InheritedBook, UnknownVersion, InheritancePlan, plan_inheritance
src/domain/growth/ports.py                (+ GrowthEventStore, ImprovementStore, ImprovementWriter, ImprovementMirror, InheritSource; GapStore.get/attach->bool; GrowthBooks.of_cycle/coverage_refusals/record_book; GrowthLedger.llm_calls)
src/domain/jobs/job.py                    (+ INHERIT_BOOKS)
src/application/growth/diary.py           GrowthDiary
src/application/growth/propose.py         MAX_DRAFTS_PER_CYCLE, ProposeImprovements
src/application/growth/close_and_propose.py  CloseAndPropose
src/application/growth/runs.py            GrowthRuns
src/application/growth/inherit_books.py   InheritBooks
src/application/growth/{group_gaps,diagnose_gaps,launch_ingest,followup,run_cycle}.py  (ids nos resultados, diário, etapa 7)
src/infrastructure/config/settings.py     (+ growth_improvements_dir; ACERVO_VERSION 1.2.0 na Task 12)
src/infrastructure/growth/llm_improvement_writer.py  PROMPT_VERSION "p1", LLMImprovementWriter
src/infrastructure/growth/improvement_files.py       ImprovementFiles
src/infrastructure/persistence/postgres/repositories/growth_event_repository.py  GrowthEventRepository
src/infrastructure/persistence/postgres/repositories/improvement_repository.py   ImprovementRepository
src/infrastructure/persistence/postgres/repositories/inherit_source.py           PostgresInheritSource
src/infrastructure/persistence/postgres/repositories/{gap,growth_book,growth_ledger,ingestion}_repository.py  (ampliados)
src/infrastructure/persistence/postgres/schema.sql   (bloco Fase 4; seeds llm_role/job_kind)
src/presentation/api/routers/improvements.py  GET/PATCH /improvements
src/presentation/api/routers/growth.py        (+ /growth/runs, evento no reopen)
src/presentation/api/routers/ingestion.py     (+ POST /admin/inherit)
src/presentation/api/schemas/{growth,improvements}.py
src/presentation/api/handlers.py              (+ diário do followup/mind, inherit_books)
src/presentation/api/main.py                  (include_router improvements)
src/presentation/container.py
tools/growth_rehearsal.py, tools/test_instance.py
```

---

### Task 1: Domínio — vocabulário, diário e propostas puros; o papel `writer`; o schema da Fase 4

**Files:**
- Create: `src/domain/growth/diary.py`, `src/domain/growth/improvements.py`, `tests/test_growth_diary_domain.py`, `tests/test_improvements_domain.py`
- Modify: `src/domain/growth/records.py`, `src/domain/growth/settings.py`, `src/domain/growth/ports.py`, `src/infrastructure/persistence/postgres/schema.sql`, `src/presentation/api/schemas/growth.py`, `openapi.json`, `tests/test_growth_schema.py`, `tests/test_llm_budget.py` (se ele fixar `LLM_ROLES`)
- Test: os novos; `tests/test_growth_schema.py`, `tests/test_growth_domain.py`, `tests/test_api_growth.py`, `tests/test_openapi_contract.py` sem outra edição

**Interfaces:**
- Produces (`records.py`): `LLM_ROLES = ("judge", "librarian", "inventor", "writer")`.
- Produces (`settings.py`): `GrowthSettings` ganha no fim `writer_provider: str = ""`, `writer_model: str = ""`; o laço de providers de `validate` passa a ser `("judge_provider", "librarian_provider", "inventor_provider", "writer_provider")`.
- Produces (`diary.py`):
  - `EVENT_KINDS = ("gap_opened", "gap_reopened", "gap_diagnosed", "book_chosen", "ingest_launched", "ingest_finished", "gap_closed", "gap_stuck", "tune_accepted", "tune_rejected", "concept_route", "improvement_written", "improvement_drafted", "budget_exhausted", "mind_phase")`.
  - `@dataclass(frozen=True) GrowthEvent(kind: str, gap_id: int | None = None, book_id: int | None = None, data: dict = field(default_factory=dict))`.
  - `stage_events(key: str, result: dict) -> list[GrowthEvent]`, `followup_events(result: dict) -> list[GrowthEvent]`, `mind_events(result: dict) -> list[GrowthEvent]`, `launch_events(attempt_id: int, book_id: int, gap_id: int | None, origin: str, reason: str, title: str, ingest_job_id: str, followup_job_id: str) -> list[GrowthEvent]` — tolerantes: chave ausente ⇒ nenhum evento (os resultados de fakes e de etapas puladas).
- Produces (`improvements.py`):
  - `IMPROVEMENT_KINDS = ("parsing", "chunking", "retrieval", "annotation", "other")`, `IMPROVEMENT_STATUSES = ("open", "accepted", "dismissed", "done")`, `MAX_NOTE_CHARS = 2000`, `MAX_DRAFT_CHARS = 3000`, `MAX_EVIDENCE_QUESTIONS = 20`.
  - `KIND_FILES: dict[str, tuple[str, ...]]` = `parsing`: `src/infrastructure/parsing/gutenberg_parser.py`, `src/infrastructure/parsing/strategies.py`, `src/infrastructure/parsing/html_utils.py`, `src/domain/parsing/label_rules.py`; `chunking`: `src/application/chunking/chunk_book.py`, `src/application/chunking/slice_windows.py`; `retrieval`: `src/application/retrieval/search_acervo.py`, `src/domain/retrieval/rrf.py`, `src/domain/retrieval/search_config.py`, `src/infrastructure/persistence/postgres/repositories/lexical_strategy.py`; `annotation`: `src/infrastructure/annotation/llm_annotator.py`, `src/application/annotation/annotate_book.py`; `other`: `src/application/growth/choose_book.py`, `src/infrastructure/growth/llm_librarian.py`. `ALL_FILES = tuple(sorted({f for fs in KIND_FILES.values() for f in fs}))`.
  - `@dataclass(frozen=True) Improvement(kind: str, title: str, evidence: dict, gap_id: int | None = None, book_id: int | None = None, diagnosis: str = "", suggestion: str = "", status: str = "open", note: str = "", drafted: bool = False, prompt_version: str = "", provider: str = "", model: str = "", id: int | None = None, created_at: datetime | None = None, updated_at: datetime | None = None)`.
  - `gap_kind(diagnosis: str | None, attempts: list[dict]) -> str` (P-e).
  - `from_stuck_gap(gap: dict) -> Improvement` — `gap` é o dict de `GapRepository.get`; título P-f; `evidence = {"source": "stuck_gap", "gap": {id, label, origin, diagnosis, book_attempts, tune_attempts}, "questions": [{search_id, question, feedback, judgement}][:MAX_EVIDENCE_QUESTIONS], "diagnosis": gap["evidence"], "attempts": [{id, book_id, state, reason, outcome, served, total, error}]}`, datetimes como `isoformat()`.
  - `coverage_of(error: str) -> tuple[float, float] | None` — `re.match(r"^coverage ([\d.]+)% below ([\d.]+)%", error)`.
  - `from_coverage_refusal(a: Attempt) -> Improvement | None` — `None` sem livro ou sem `coverage_of`; `kind="parsing"`, `book_id=a.book_id`, `gap_id=None` (P-d), `evidence = {"source": "coverage_refusal", "book_id", "coverage", "min_coverage", "gap_id": a.gap_id, "attempt_id": a.id, "reason": a.reason, "title": <título do candidato de mesmo id no shortlist, ou "">, "questions": list(a.questions)[:5]}`.
  - `cites_a_file(suggestion: str) -> bool` (algum de `ALL_FILES` é substring).
  - `slug(title: str) -> str`, `mirror_name(imp: Improvement) -> str` = `f"{imp.created_at.astimezone():%Y-%m-%d}-{imp.id}-{slug(imp.title)}.md"`, `render_markdown(imp: Improvement) -> str` (texto exato abaixo).
  - `validate_decision(status: str | None, note: str | None) -> list[str]` — mensagens: `"nothing to change: send status or note"`, `f"status must be one of {', '.join(IMPROVEMENT_STATUSES)}, got {status!r}"`, `f"note must be at most {MAX_NOTE_CHARS} characters, got {len(note)}"`.
- Produces (`ports.py`), só as declarações (as implementações vêm nas Tasks 2, 4 e 10):
  - `GrowthEventStore`: `add(cycle_job_id: str, events: list[GrowthEvent]) -> int`, `for_cycle(cycle_job_id: str) -> list[dict]` (chaves `id, ts, kind, gap_id, book_id, data`, por `id`), `counts(cycle_job_ids: list[str]) -> dict[str, int]`.
  - `ImprovementStore`: `add(imp: Improvement) -> Improvement | None` (`None` quando já há uma para a lacuna ou para `(book_id, kind)`), `get(improvement_id: int) -> Improvement | None`, `list(status: str | None, limit: int) -> list[Improvement]` (mais nova primeiro), `undrafted(limit: int) -> list[Improvement]` (mais antiga primeiro), `set_draft(improvement_id: int, diagnosis: str, suggestion: str, prompt_version: str, provider: str, model: str) -> Improvement | None`, `decide(improvement_id: int, status: str | None, note: str | None) -> Improvement | None` (`None` mantém o campo), `gap_ids() -> set[int]`, `book_kinds() -> set[tuple[int, str]]`.
  - `ImprovementWriter`: `prompt_version`, `provider`, `model`; `draft(kind: str, title: str, evidence: dict, files: tuple[str, ...]) -> tuple[str, str]`.
  - `ImprovementMirror`: `write(imp: Improvement) -> str` (o caminho escrito; pode levantar `OSError`).
  - `GapStore`: `attach(...) -> bool` (reabriu uma `stuck`), `get(gap_id: int) -> dict | None`.
  - `GrowthBooks`: `record_book(book_id, origin, gap_id, attempt_id, completed_day: date | None, mind_phase, inherited_from: str = "") -> None`, `of_cycle(cycle_id: str) -> list[dict]` (chaves `book_id, origin, gap_id, attempt_id, attempt_state, mind_phase`), `coverage_refusals() -> list[Attempt]`.
  - `GrowthLedger.llm_calls(cycle_id: str) -> dict[str, int]`.
- Schema (bloco novo, antes de `schema_version`; o seed de `llm_role` da Fase 2 ganha `('writer')` no lugar):

```sql
-- Growth loop (Fase 4: proposals, diary, inheritance). Additive; schema_version stays '5.0'.
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS writer_provider TEXT NOT NULL DEFAULT '';
ALTER TABLE growth_settings ADD COLUMN IF NOT EXISTS writer_model TEXT NOT NULL DEFAULT '';

-- An inherited growth book never counts against a day's limit: no completed day.
ALTER TABLE growth_book ALTER COLUMN completed_day DROP NOT NULL;
ALTER TABLE growth_book ADD COLUMN IF NOT EXISTS inherited_from TEXT NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS growth_event_kind (kind TEXT PRIMARY KEY);
INSERT INTO growth_event_kind (kind) VALUES ('gap_opened'), ('gap_reopened'), ('gap_diagnosed'),
  ('book_chosen'), ('ingest_launched'), ('ingest_finished'), ('gap_closed'), ('gap_stuck'),
  ('tune_accepted'), ('tune_rejected'), ('concept_route'), ('improvement_written'),
  ('improvement_drafted'), ('budget_exhausted'), ('mind_phase')
ON CONFLICT DO NOTHING;

-- The diary outlives the gaps and books it names: no foreign keys there.
CREATE TABLE IF NOT EXISTS growth_event (
  id            BIGSERIAL PRIMARY KEY,
  cycle_job_id  TEXT NOT NULL DEFAULT '',
  ts            TIMESTAMPTZ NOT NULL DEFAULT now(),
  kind          TEXT NOT NULL REFERENCES growth_event_kind(kind),
  gap_id        BIGINT,
  book_id       INTEGER,
  data          JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS growth_event_cycle ON growth_event (cycle_job_id, id);

CREATE TABLE IF NOT EXISTS improvement_kind (kind TEXT PRIMARY KEY);
INSERT INTO improvement_kind (kind) VALUES ('parsing'), ('chunking'), ('retrieval'), ('annotation'), ('other')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS improvement_status (status TEXT PRIMARY KEY);
INSERT INTO improvement_status (status) VALUES ('open'), ('accepted'), ('dismissed'), ('done')
ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS improvement (
  id              BIGSERIAL PRIMARY KEY,
  gap_id          BIGINT REFERENCES gap(id) ON DELETE SET NULL,
  book_id         INTEGER,
  kind            TEXT NOT NULL REFERENCES improvement_kind(kind),
  title           TEXT NOT NULL,
  evidence        JSONB NOT NULL DEFAULT '{}',
  diagnosis       TEXT NOT NULL DEFAULT '',
  suggestion      TEXT NOT NULL DEFAULT '',
  status          TEXT NOT NULL DEFAULT 'open' REFERENCES improvement_status(status),
  note            TEXT NOT NULL DEFAULT '',
  drafted         BOOLEAN NOT NULL DEFAULT false,
  prompt_version  TEXT NOT NULL DEFAULT '',
  provider        TEXT NOT NULL DEFAULT '',
  model           TEXT NOT NULL DEFAULT '',
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- One proposal per gap, one per (book, kind): the cycle writes them idempotently.
CREATE UNIQUE INDEX IF NOT EXISTS improvement_one_per_gap ON improvement (gap_id) WHERE gap_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS improvement_one_per_book_kind ON improvement (book_id, kind) WHERE book_id IS NOT NULL;
```

`stage_events` (a tabela de tradução não é determinada pela assinatura):

```python
def stage_events(key: str, result: dict) -> list[GrowthEvent]:
    """The diary of one cycle stage, read off its result."""
    out: list[GrowthEvent] = []
    if key == "gaps":
        out += [GrowthEvent("gap_opened", gap_id=g) for g in result.get("opened", [])]
        out += [GrowthEvent("gap_reopened", gap_id=g, data={"by": "question"})
                for g in result.get("reopened", [])]
    elif key == "diagnose":
        out += [GrowthEvent("gap_diagnosed", gap_id=g, data={"diagnosis": d})
                for g, d in result.get("diagnoses", [])]
    elif key == "grow":
        out += [GrowthEvent("gap_stuck", gap_id=g, data={"by": "grow"})
                for g in result.get("stuck", [])]
    elif key == "tune":
        tune = result.get("tune") or {}
        if tune.get("measured"):
            kind = "tune_accepted" if tune.get("accepted") else "tune_rejected"
            out.append(GrowthEvent(kind, data={k: tune[k] for k in _TUNE_FIELDS if k in tune}))
        concepts = result.get("concepts") or {}
        out += [GrowthEvent("concept_route", gap_id=g,
                            data={"resolve_job_id": concepts.get("resolve_job_id")})
                for g in concepts.get("reached", [])]
        out += [GrowthEvent("gap_closed", gap_id=g, data={"by": "tune"})
                for g in result.get("closed", [])]
        out += [GrowthEvent("gap_stuck", gap_id=g, data={"by": "tune"})
                for g in result.get("stuck", [])]
    elif key == "close":
        out += [GrowthEvent("gap_closed", gap_id=g, data={"by": "rerun"})
                for g in result.get("closed", [])]
        proposals = result.get("improvements") or {}
        for name, kind in (("written", "improvement_written"), ("drafted", "improvement_drafted")):
            out += [GrowthEvent(kind, gap_id=i.get("gap_id"), book_id=i.get("book_id"),
                                data={"improvement_id": i["id"], "kind": i["kind"],
                                      "drafted": i["drafted"]})
                    for i in proposals.get(name, [])]
    if result.get("budget_exhausted"):
        out.append(GrowthEvent("budget_exhausted", data={"stage": key}))
    return out
```

(`_TUNE_FIELDS = ("version", "net_wins", "judged", "candidates", "covered_gaps", "tuned_gaps")`. `followup_events`: com `"ingest"` no resultado ⇒ `ingest_finished(gap_id, book_id, {"attempt_id": result["attempt"], "state": result["ingest"], "skipped": result.get("skipped", False)})`; `result["check"]["outcome"] == "closed"` ⇒ `gap_closed(gap_id, data={"by": "book", "attempt_id": …})`; `result.get("gap") == "stuck"` ⇒ `gap_stuck(gap_id, data={"by": "book"})`. `mind_events`: para cada fase de `("annotated", "related", "projected")`, um `mind_phase(book_id=b, data={"phase": fase})` por livro da lista de mesmo nome. `launch_events`: `book_chosen(gap, book, {"attempt_id", "origin", "reason", "title"})` e `ingest_launched(gap, book, {"attempt_id", "ingest_job_id", "followup_job_id"})`.)

`render_markdown` (texto exato; `—` para ausente):

````python
def render_markdown(imp: Improvement) -> str:
    drafted = (f"sim ({imp.prompt_version}, {imp.provider}/{imp.model})"
               if imp.drafted else "não")
    evidence = json.dumps(imp.evidence, ensure_ascii=False, indent=2, sort_keys=True)
    return (f"# {imp.title}\n\n"
            f"- id: {imp.id}\n- tipo: {imp.kind}\n- estado: {imp.status}\n"
            f"- lacuna: {imp.gap_id if imp.gap_id is not None else '—'}\n"
            f"- livro: {imp.book_id if imp.book_id is not None else '—'}\n"
            f"- criada: {imp.created_at.astimezone():%Y-%m-%d %H:%M}\n"
            f"- redigida: {drafted}\n\n"
            f"## Diagnóstico\n\n{imp.diagnosis or '(ainda não redigido)'}\n\n"
            f"## Sugestão\n\n{imp.suggestion or '(ainda não redigida)'}\n\n"
            f"## Nota\n\n{imp.note or '—'}\n\n"
            f"## Evidência\n\n```json\n{evidence}\n```\n")
````

(`slug`: NFKD, descarta o não-ASCII, `casefold`, todo trecho não alfanumérico vira `-`, sem `-` nas pontas, cortado em 50 caracteres e de novo sem `-` final; vazio ⇒ `"melhoria"`.)

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_growth_diary_domain.py
def test_grouping_opens_and_reopens_gaps():
    assert stage_events("gaps", {"assigned": 1, "created": 1, "opened": [4], "reopened": [2]}) == [
        GrowthEvent("gap_opened", gap_id=4), GrowthEvent("gap_reopened", gap_id=2, data={"by": "question"})]

def test_a_measured_tune_is_accepted_or_rejected_with_its_measures():
    tune = {"measured": True, "accepted": False, "version": 3, "net_wins": 1, "covered_gaps": [4]}
    [event] = stage_events("tune", {"ran": True, "tune": tune, "closed": [], "stuck": []})
    assert event.kind == "tune_rejected" and event.data["version"] == 3 and event.data["net_wins"] == 1

def test_an_unmeasured_tune_writes_no_tune_event():
    assert stage_events("tune", {"ran": True, "tune": {"measured": False}, "closed": [], "stuck": []}) == []

def test_the_concept_route_and_the_tune_settle_are_events():
    out = stage_events("tune", {"tune": {}, "concepts": {"reached": [5], "resolve_job_id": "j3"},
                                "closed": [6], "stuck": [7]})
    assert [(e.kind, e.gap_id) for e in out] == [("concept_route", 5), ("gap_closed", 6), ("gap_stuck", 7)]

def test_any_stage_out_of_budget_says_so():
    assert stage_events("judge", {"judged": 3, "budget_exhausted": True}) == [
        GrowthEvent("budget_exhausted", data={"stage": "judge"})]

def test_a_skipped_stage_writes_nothing():
    assert stage_events("tune", {"ran": False, "reason": "no gap to tune"}) == []

def test_close_writes_closures_and_proposals():
    out = stage_events("close", {"closed": [4], "improvements": {
        "written": [{"id": 9, "gap_id": 5, "book_id": None, "kind": "retrieval", "drafted": False}],
        "drafted": [{"id": 8, "gap_id": None, "book_id": 77, "kind": "parsing", "drafted": True}]}})
    assert [(e.kind, e.gap_id, e.book_id) for e in out] == [
        ("gap_closed", 4, None), ("improvement_written", 5, None), ("improvement_drafted", None, 77)]

def test_a_completed_followup_finishes_the_ingest_and_may_close_or_stick():
    out = followup_events({"attempt": 3, "book_id": 11, "gap_id": 4, "ingest": "completed",
                           "skipped": False, "check": {"outcome": "open"}, "gap": "stuck"})
    assert [e.kind for e in out] == ["ingest_finished", "gap_stuck"] and out[0].book_id == 11

def test_a_waiting_followup_writes_nothing():
    assert followup_events({"waiting": True, "followup_job_id": "j2"}) == []

def test_mind_phases_are_one_event_per_book_and_phase():
    out = mind_events({"annotated": [11], "related": [11], "projected": []})
    assert [(e.kind, e.book_id, e.data["phase"]) for e in out] == [
        ("mind_phase", 11, "annotated"), ("mind_phase", 11, "related")]

def test_every_event_kind_is_in_the_vocabulary():
    assert {"gap_opened", "book_chosen", "tune_rejected", "improvement_written", "mind_phase"} <= set(EVENT_KINDS)

# tests/test_improvements_domain.py
def test_a_misranked_or_a_book_that_did_not_help_is_retrieval():
    assert gap_kind("misranked", []) == "retrieval"
    assert gap_kind("missing", [{"state": "completed"}]) == "retrieval"
    assert gap_kind("missing", [{"state": "no_candidate"}, {"state": "failed"}]) == "other"

def test_a_stuck_gap_becomes_an_improvement_with_code_built_evidence():
    imp = from_stuck_gap(GAP)          # GAP: dict shaped like GapRepository.get, ts as datetime
    assert imp.gap_id == 4 and imp.kind == "other" and imp.title.startswith("Lacuna 4 sem saída: ")
    assert imp.evidence["source"] == "stuck_gap" and json.dumps(imp.evidence)   # serialisable
    assert len(imp.evidence["questions"]) <= MAX_EVIDENCE_QUESTIONS

def test_a_coverage_refusal_is_a_parsing_improvement_without_a_gap_id():
    a = Attempt(4, 77, "demand", "failed", "fits the gap", (CANDIDATE_77,), ("q",), "j1", id=3,
                error="coverage 61.5% below 90%. Send ...")
    imp = from_coverage_refusal(a)
    assert (imp.kind, imp.gap_id, imp.book_id) == ("parsing", None, 77)
    assert imp.evidence["gap_id"] == 4 and imp.evidence["coverage"] == 61.5 and imp.evidence["min_coverage"] == 90.0
    assert imp.title == "Livro 77 recusado: cobertura 61.5% abaixo de 90%"

def test_any_other_failure_is_no_coverage_refusal():
    assert coverage_of("book 7 has no indexable fragments") is None

def test_the_mirror_name_is_dated_and_slugged():
    imp = Improvement("other", "Lacuna 4 sem saída: O que é a ética?", {}, id=12,
                      created_at=datetime(2026, 11, 28, 3, 5, tzinfo=timezone.utc))
    assert re.fullmatch(r"2026-11-2[78]-12-lacuna-4-sem-saida-o-que-e-a-etica\.md", mirror_name(imp))

def test_the_markdown_carries_every_section():
    text = render_markdown(Improvement("parsing", "T", {"b": 1}, id=1, created_at=NOW))
    for heading in ("## Diagnóstico", "## Sugestão", "## Nota", "## Evidência"):
        assert heading in text
    assert "(ainda não redigido)" in text and '"b": 1' in text

def test_a_suggestion_must_name_a_listed_file():
    assert cites_a_file("Mude src/application/retrieval/search_acervo.py para …")
    assert not cites_a_file("Melhore a busca.")

def test_every_listed_file_exists():
    assert all((ROOT / path).is_file() for path in ALL_FILES)

@pytest.mark.parametrize("status,note,errors", [
    (None, None, 1), ("merged", None, 1), ("done", "x" * 2001, 1), ("accepted", "ok", 0), (None, "só a nota", 0)])
def test_a_decision_is_validated(status, note, errors):
    assert len(validate_decision(status, note)) == errors

def test_the_writer_role_and_its_settings():
    assert "writer" in LLM_ROLES
    gs = GrowthSettings()
    assert (gs.writer_provider, gs.writer_model) == ("", "")
    assert GrowthSettings(writer_provider="nope").validate(("codex",)) == [
        "writer_provider 'nope' is not one of codex"]

# tests/test_growth_schema.py
def test_phase_four_schema():
    sql = SCHEMA.read_text(encoding="utf-8")
    for table, values in [("growth_event_kind", EVENT_KINDS), ("improvement_kind", IMPROVEMENT_KINDS),
                          ("improvement_status", IMPROVEMENT_STATUSES), ("llm_role", LLM_ROLES)]:
        insert = re.search(rf"INSERT INTO {table} .*?;", sql, re.S).group(0)
        assert all(f"'{v}'" in insert for v in values), table
    assert "REFERENCES growth_event_kind(kind)" in _table(sql, "growth_event")
    improvement = _table(sql, "improvement")
    assert "REFERENCES improvement_kind(kind)" in improvement and "REFERENCES improvement_status(status)" in improvement
    assert "improvement_one_per_gap" in sql and "improvement_one_per_book_kind" in sql
    assert "ALTER TABLE growth_book ALTER COLUMN completed_day DROP NOT NULL" in sql
    assert re.search(r"ALTER TABLE growth_book ADD COLUMN IF NOT EXISTS inherited_from TEXT", sql)
```

(`GAP`: `{"id": 4, "state": "stuck", "label": "O que é a ética?", "origin": "demand", "diagnosis": "missing", "book_attempts": 3, "tune_attempts": 1, "evidence": {"relevant": [], "questions": [10]}, "questions": [25 dicts with search_id, question, origin, ts (datetime), feedback, judgement], "attempts": [{"id": 1, "book_id": None, "state": "no_candidate", "reason": "no candidate", "outcome": "", "served": 0, "total": 0, "error": "", "created_at": datetime}]}`; `CANDIDATE_77 = Candidate(77, "A Treatise", ("Doe, Jane",), (), ("en",), "", 5)`; `ROOT = Path(__file__).resolve().parents[1]`.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_diary_domain.py tests/test_improvements_domain.py tests/test_growth_schema.py` — Expected: FAIL (`ModuleNotFoundError: domain.growth.diary`).
- [ ] **Step 3: Implement** the two modules, the records/settings/ports changes, the schema block and seed, and `GrowthSettingsOut.writer_provider: str = Field(description="Empty inherits RESEARCH_LLM_PROVIDER.")`, `writer_model: str`, `GrowthSettingsIn` with both optional. Regenerate `openapi.json`.
- [ ] **Step 4: Run** `python -m pytest -q tests/test_growth_diary_domain.py tests/test_improvements_domain.py tests/test_growth_schema.py tests/test_growth_domain.py tests/test_llm_budget.py tests/test_api_growth.py tests/test_openapi_contract.py tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/domain/growth src/infrastructure/persistence/postgres/schema.sql src/presentation/api/schemas/growth.py openapi.json tests/test_growth_diary_domain.py tests/test_improvements_domain.py tests/test_growth_schema.py tests/test_llm_budget.py
git commit -m "feat(growth): diary events, improvements and the writer role in the domain; Fase 4 schema" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Repositórios — diário, propostas, chamadas por papel, livros do ciclo, recusas de cobertura

**Files:**
- Create: `src/infrastructure/persistence/postgres/repositories/growth_event_repository.py`, `improvement_repository.py`, `tests/test_growth_event_repository_live.py`, `tests/test_improvement_repository_live.py`
- Modify: `gap_repository.py`, `growth_book_repository.py`, `growth_ledger_repository.py`, `tests/test_port_conformance.py`
- Test: os novos; `tests/test_growth_book_repository_live.py`, `tests/test_gap_repository_live.py`, `tests/test_growth_settings_repository_live.py` (acrescentar)

**Interfaces:**
- Consumes: as portas e o schema da Task 1.
- Produces:
  - `GrowthEventRepository` implementa `GrowthEventStore`: `add` = um `executemany` (`Jsonb(data)`), devolve `len(events)`; lista vazia não abre conexão; `for_cycle` ordenado por `id`; `counts(ids)` = `GROUP BY cycle_job_id` (id sem evento ausente do dict).
  - `ImprovementRepository` implementa `ImprovementStore`: `add` = `INSERT ... ON CONFLICT DO NOTHING RETURNING <colunas>` (sem linha ⇒ `None`); `set_draft` grava `drafted = true` e `updated_at = now()`; `decide` = `status = COALESCE(%s, status), note = COALESCE(%s, note), updated_at = now()`; `undrafted` = `WHERE NOT drafted ORDER BY created_at, id LIMIT`; `list` com `(%(status)s::text IS NULL OR status = %(status)s) ORDER BY created_at DESC, id DESC`.
  - `GapRepository.attach` devolve `bool` (o `rowcount` do `UPDATE ... WHERE state = 'stuck'` > 0).
  - `GrowthBookRepository.record_book(..., completed_day: date | None, mind_phase, inherited_from: str = "")` grava `inherited_from`; `of_cycle(cycle_id)` = `SELECT a.book_id, coalesce(b.origin, a.origin), a.gap_id, a.id, a.state, b.mind_phase FROM growth_attempt a LEFT JOIN growth_book b ON b.attempt_id = a.id WHERE a.cycle_id = %s AND a.book_id IS NOT NULL ORDER BY a.id`; `coverage_refusals()` = tentativas `state = 'failed' AND error LIKE 'coverage %'`, por `id`.
  - `GrowthLedgerRepository.llm_calls(cycle_id)` = `{role: calls}` de `growth_llm_call`.
  - `PAIRS` ganha `(GrowthEventStore, GrowthEventRepository)`, `(ImprovementStore, ImprovementRepository)`.

- [ ] **Step 1: Write the failing tests** (live; `isolated_instance`; cada arquivo limpa o que gravou):

```python
# tests/test_growth_event_repository_live.py
def test_events_round_trip_in_order(repo):
    repo.add("test-j1", [GrowthEvent("gap_opened", gap_id=4), GrowthEvent("book_chosen", 4, 11, {"reason": "r"})])
    rows = repo.for_cycle("test-j1")
    assert [(r["kind"], r["gap_id"], r["book_id"]) for r in rows] == [("gap_opened", 4, None), ("book_chosen", 4, 11)]
    assert rows[1]["data"] == {"reason": "r"} and repo.counts(["test-j1", "test-none"]) == {"test-j1": 2}

def test_an_unknown_kind_is_refused_by_the_vocabulary(repo):
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        repo.add("test-j2", [GrowthEvent("gap_exploded")])

# tests/test_improvement_repository_live.py
def test_one_improvement_per_gap(repo, gap_id):
    first = repo.add(Improvement("retrieval", "T", {"a": 1}, gap_id=gap_id))
    assert first.id and first.status == "open" and not first.drafted and first.created_at
    assert repo.add(Improvement("other", "T2", {}, gap_id=gap_id)) is None and gap_id in repo.gap_ids()

def test_one_improvement_per_book_and_kind(repo):
    assert repo.add(Improvement("parsing", "B", {}, book_id=990001)) is not None
    assert repo.add(Improvement("parsing", "B2", {}, book_id=990001)) is None
    assert repo.add(Improvement("chunking", "B3", {}, book_id=990001)) is not None
    assert (990001, "parsing") in repo.book_kinds()

def test_a_draft_marks_the_row_drafted_and_records_the_writer(repo):
    row = repo.add(Improvement("parsing", "D", {}, book_id=990002))
    assert [i.id for i in repo.undrafted(50)][-1] == row.id
    done = repo.set_draft(row.id, "diag", "sug src/x.py", "p1", "codex", "m")
    assert (done.drafted, done.diagnosis, done.prompt_version, done.provider) == (True, "diag", "p1", "codex")
    assert row.id not in {i.id for i in repo.undrafted(50)}

def test_a_decision_keeps_what_it_does_not_send(repo):
    row = repo.add(Improvement("parsing", "E", {}, book_id=990003))
    assert repo.decide(row.id, "accepted", None).status == "accepted"
    after = repo.decide(row.id, None, "vou aplicar")
    assert (after.status, after.note) == ("accepted", "vou aplicar") and after.updated_at >= row.updated_at
    assert repo.decide(10**12, "done", None) is None

# tests/test_gap_repository_live.py
def test_attach_says_whether_it_reopened_a_stuck_gap(...):
    # gap stuck → attach(...) is True and state "open"; attach again → False

# tests/test_growth_book_repository_live.py
def test_an_inherited_book_has_no_completed_day_and_never_counts(...):
    # record_book(990010, "demand", None, None, None, "pending", inherited_from="0.0.97")
    # → counted_on(today) unchanged; mind_pending() includes (990010, "pending")
def test_the_books_of_a_cycle_carry_their_mind_phase(...):
    # attempt with cycle_id "test-c1", book 990011, recorded book with phase "annotated";
    # a second attempt of that cycle not recorded → of_cycle("test-c1") has both, the second with mind_phase None
def test_coverage_refusals_are_the_failed_attempts_refused_by_coverage(...):
    # failed "coverage 61.5% below 90%. ..." and failed "book 7 has no indexable fragments"
    # → only the first in coverage_refusals()

# tests/test_growth_settings_repository_live.py
def test_phase_four_settings_round_trip(isolated_instance):
    # update(writer_provider="claude", writer_model="m") → get() carries both; restore afterwards
```

(A ledger: `test_llm_calls_by_role` em `tests/test_growth_book_repository_live.py` ou no arquivo do ledger que já existe — `add_llm_call("test-c2", "judge")` duas vezes e `"writer"` uma ⇒ `llm_calls("test-c2") == {"judge": 2, "writer": 1}`; confira onde os testes live do ledger moram e siga a forma deles. `gap_id` é uma fixture que cria uma lacuna `test-growth ` e a apaga no fim.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_port_conformance.py` — Expected: FAIL (import).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest -q tests/test_port_conformance.py`, then `$env:ACERVO_VERSION='0.0.98'; python tools/test_instance.py up; python -m pytest -q -m live tests/test_growth_event_repository_live.py tests/test_improvement_repository_live.py tests/test_gap_repository_live.py tests/test_growth_book_repository_live.py tests/test_growth_settings_repository_live.py` — Expected: PASS (`up` applies the Fase 4 block on an existing 0.0.98 without error).
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/persistence/postgres/repositories tests/test_port_conformance.py tests/test_growth_event_repository_live.py tests/test_improvement_repository_live.py tests/test_gap_repository_live.py tests/test_growth_book_repository_live.py tests/test_growth_settings_repository_live.py
git commit -m "feat(growth): diary and improvement repositories; calls by role, books of a cycle, coverage refusals" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `GrowthDiary`; os ids que o diário lê; o `LaunchIngest` grava a escolha

**Files:**
- Create: `src/application/growth/diary.py`, `tests/test_growth_diary.py`
- Modify: `src/application/growth/group_gaps.py`, `diagnose_gaps.py`, `launch_ingest.py`, `followup.py`
- Test: o novo; `tests/test_group_gaps.py`, `tests/test_diagnose_gaps.py`, `tests/test_launch_ingest.py`, `tests/test_growth_followup.py` (atualizar/acrescentar)

**Interfaces:**
- Consumes: `GrowthEventStore`, `GrowthEvent`, `launch_events` (Task 1); `attach -> bool` (Task 2).
- Produces:
  - `@dataclass GrowthDiary(store: GrowthEventStore)`, `write(cycle_id: str, events: list[GrowthEvent]) -> int` — lista vazia ⇒ 0 sem tocar a store; qualquer `Exception` da store ⇒ `log.warning("growth diary: %d events of %s not written: %s", …)` e 0.
  - `GroupGaps.__call__` devolve também `"opened": [ids criados]` e `"reopened": [ids cujo attach devolveu True]` (as duas chaves sempre presentes).
  - `DiagnoseGaps.__call__` devolve também `"diagnoses": [[gap_id, diagnosis], …]` (sempre presente; só as gravadas).
  - `LaunchIngest` ganha `diary: GrowthDiary | None = None` (último campo); depois do `attach_jobs`, `diary.write(cycle_id, launch_events(attempt_id, book_id, gap_id, origin, choice.reason, choice.candidate.title, ingest_id, followup_id))`.
  - `GrowthFollowup`: todo `out` que tem `"attempt"` (o `_completed`, o `_failed`, o cancelado, o "unfinished") ganha `"book_id": attempt.book_id, "gap_id": attempt.gap_id`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_growth_diary.py
def test_the_diary_writes_the_events_under_the_cycle():
    store = FakeEvents()
    assert GrowthDiary(store).write("j1", [GrowthEvent("gap_opened", gap_id=4)]) == 1
    assert store.added == [("j1", [GrowthEvent("gap_opened", gap_id=4)])]

def test_no_event_no_write():
    store = FakeEvents()
    assert GrowthDiary(store).write("j1", []) == 0 and store.added == []

def test_a_failing_store_never_fails_the_caller(caplog):
    assert GrowthDiary(FakeEvents(error=RuntimeError("down"))).write("j1", [GrowthEvent("gap_opened")]) == 0
    assert "not written" in caplog.text

# tests/test_group_gaps.py — the three `out == {...}` asserts gain "opened"/"reopened";
def test_grouping_reports_the_gaps_it_opened_and_reopened():
    # one record creates gap 1, one lands on stuck gap 9 whose attach returns True
    # → out["opened"] == [1] and out["reopened"] == [9]

# tests/test_diagnose_gaps.py — the three `result == {...}` asserts gain "diagnoses";
def test_the_diagnoses_are_listed_by_gap():
    # one misranked gap 4 → result["diagnoses"] == [[4, "misranked"]]

# LaunchIngest
def test_a_launch_writes_the_choice_and_the_ingest_to_the_diary():
    # diary over FakeEvents; launch(choice(book 11, reason "fits"), "demand", 4, "j7", ["q"])
    # → kinds ["book_chosen", "ingest_launched"] under "j7"; book_chosen.data["reason"] == "fits"
def test_a_launch_without_a_diary_still_launches():

# tests/test_growth_followup.py
def test_a_completed_followup_names_its_book_and_gap():
    # out["book_id"] == 11 and out["gap_id"] == 4
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_diary.py tests/test_group_gaps.py tests/test_diagnose_gaps.py tests/test_growth_followup.py tests/test_launch_ingest.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same plus `tests/test_grow_books.py tests/test_invent_questions.py tests/test_run_cycle.py tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/diary.py src/application/growth/group_gaps.py src/application/growth/diagnose_gaps.py src/application/growth/launch_ingest.py src/application/growth/followup.py tests/test_growth_diary.py tests/test_group_gaps.py tests/test_diagnose_gaps.py tests/test_growth_followup.py tests/test_launch_ingest.py
git commit -m "feat(growth): a diary that never fails its caller; stage results carry the ids it reads" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: O redator `p1` e o espelho em Markdown

**Files:**
- Create: `src/infrastructure/growth/llm_improvement_writer.py`, `src/infrastructure/growth/improvement_files.py`, `tests/test_llm_improvement_writer.py`, `tests/test_improvement_files.py`
- Modify: `src/infrastructure/config/settings.py`
- Test: os novos

**Interfaces:**
- Consumes: `Improvement`, `render_markdown`, `mirror_name`, `cites_a_file`, `MAX_DRAFT_CHARS` (Task 1).
- Produces (`settings.py`): campo `growth_improvements_dir_override: str` (env `GROWTH_IMPROVEMENTS_DIR`, padrão `""`) e propriedade `growth_improvements_dir -> Path` = o override ou `ROOT / "docs" / "melhorias"`.
- Produces (`llm_improvement_writer.py`): `PROMPT_VERSION = "p1"`, `SYSTEM_PROMPT` (texto abaixo), `DRAFT_SCHEMA = {"type": "object", "properties": {"diagnosis": {"type": "string"}, "suggestion": {"type": "string"}}}`; `class LLMImprovementWriter` com o mesmo construtor e o mesmo `_resolve` do `LLMQuestionInventor` (`chat=None, *, factory=None, provider="", model=""`; `LLMError` ao resolver ⇒ `AnnotatorUnavailable`), `draft(kind, title, evidence, files) -> tuple[str, str]`:
  - mensagem do usuário: `f"Kind: {kind}\nTitle: {title}\nFiles:\n" + "\n".join(files) + "\n\nEvidence:\n" + json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True)`;
  - `LLMUsageLimitError`/`LLMAuthError` ⇒ `AnnotatorUnavailable`;
  - resposta: JSON com as duas strings, `strip()`; vazia, não string, mais de `MAX_DRAFT_CHARS`, ou `suggestion` sem `cites_a_file` ⇒ `ValueError("improvement writer reply is malformed: …")`.
- Produces (`improvement_files.py`): `class ImprovementFiles(directory: Path)` implementa `ImprovementMirror`: `write(imp)` cria a pasta, escreve `render_markdown(imp)` em `<dir>/<mirror_name(imp)>.tmp` (`encoding="utf-8", newline="\n"`) e troca com `os.replace`; devolve o caminho; `OSError` sobe (P-i). Nunca apaga outro arquivo.

`SYSTEM_PROMPT` (o exemplo é inventado: nenhum livro, pergunta ou trecho do acervo ou do gabarito):

```python
SYSTEM_PROMPT = """\
You write improvement proposals for the code of a semantic library of
public-domain books (Python; layers domain -> application -> infrastructure ->
presentation under src/). Its growth loop met a problem it could not fix
without changing code. You receive the problem's kind, a title, a list of
files where that kind of change usually lives, and the evidence the loop
recorded (JSON: questions, verdicts, attempts, measures).

Write, in Portuguese:
- "diagnosis": what the evidence shows, in at most six sentences. Use only
  the evidence: never invent a measure, a passage, a book or a question.
- "suggestion": what to change and where, in at most eight sentences, naming
  at least one file of the list by its full path.

Example (invented): kind "parsing", evidence {"book_id": 99999, "coverage":
61.5, "min_coverage": 90.0}. A good suggestion names
src/infrastructure/parsing/strategies.py and says which step of the strategy
cascade to inspect for a book whose chapters sit inside tables; a bad one
says "improve the parser".

Return only the JSON object required by the schema.
"""
```

- [ ] **Step 1: Write the failing tests** (`FakeChat` como o de `tests/test_llm_librarian.py`):

```python
# tests/test_llm_improvement_writer.py
REPLY = {"diagnosis": "As três perguntas ficaram sem passagem relevante.",
         "suggestion": "Inspecionar src/application/retrieval/search_acervo.py (fusão)."}

def test_a_draft_is_the_two_fields_stripped():
    chat = FakeChat(reply={k: f"  {v} " for k, v in REPLY.items()})
    assert LLMImprovementWriter(chat).draft("retrieval", "T", {"a": 1}, KIND_FILES["retrieval"]) == (
        REPLY["diagnosis"], REPLY["suggestion"])

def test_the_evidence_and_the_files_reach_the_prompt():
    chat = FakeChat(reply=REPLY)
    LLMImprovementWriter(chat).draft("retrieval", "Lacuna 4", {"gap": {"id": 4}}, KIND_FILES["retrieval"])
    user = chat.messages[1].content
    assert "Lacuna 4" in user and '"id": 4' in user and "src/domain/retrieval/rrf.py" in user
    assert chat.schema == DRAFT_SCHEMA and LLMImprovementWriter.prompt_version == "p1"

@pytest.mark.parametrize("reply", [
    "not json", {"diagnosis": "x"}, {"diagnosis": "", "suggestion": REPLY["suggestion"]},
    {"diagnosis": "x", "suggestion": "Melhore a busca."}, {"diagnosis": "x" * 3001, "suggestion": REPLY["suggestion"]}])
def test_a_malformed_reply_is_an_error(reply):
    with pytest.raises(ValueError):
        LLMImprovementWriter(FakeChat(reply=reply)).draft("retrieval", "T", {}, ())

def test_quota_and_login_are_unavailable():
    for error in (LLMUsageLimitError("quota"), LLMAuthError("login")):
        with pytest.raises(AnnotatorUnavailable):
            LLMImprovementWriter(FakeChat(error=error)).draft("other", "T", {}, ())

def test_a_bad_provider_setting_is_unavailable():
    def broken(): raise LLMError("unknown provider")
    with pytest.raises(AnnotatorUnavailable):
        LLMImprovementWriter(factory=broken).draft("other", "T", {}, ())

def test_the_prompt_example_names_no_book_of_the_gold():
    # no 4-word sequence of SYSTEM_PROMPT appears in any anchor/question of tests/gold/books/*.json
    # nor of tests/gold/annotations/*.json (reuse the shingle helper of tests/test_evaluate_annotations.py)

# tests/test_improvement_files.py
def test_the_mirror_writes_one_markdown_file_per_improvement(tmp_path):
    path = ImprovementFiles(tmp_path / "melhorias").write(IMP)        # IMP has id 12 and created_at
    assert Path(path).name == mirror_name(IMP) and Path(path).read_text(encoding="utf-8") == render_markdown(IMP)
    assert not list((tmp_path / "melhorias").glob("*.tmp"))

def test_rewriting_replaces_the_file_in_place(tmp_path):
    files = ImprovementFiles(tmp_path)
    files.write(IMP); files.write(replace(IMP, status="accepted", note="ok"))
    [only] = list(tmp_path.glob("*.md"))
    assert "- estado: accepted" in only.read_text(encoding="utf-8")

def test_an_unwritable_directory_raises_oserror(tmp_path):
    blocker = tmp_path / "file"; blocker.write_text("x")
    with pytest.raises(OSError):
        ImprovementFiles(blocker / "sub").write(IMP)

def test_the_default_directory_is_docs_melhorias(monkeypatch):
    monkeypatch.delenv("GROWTH_IMPROVEMENTS_DIR", raising=False)
    assert Settings().growth_improvements_dir == ROOT / "docs" / "melhorias"
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_llm_improvement_writer.py tests/test_improvement_files.py` — Expected: FAIL (import).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same plus `tests/test_dependency_rule.py tests/test_acervo_version.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/growth/llm_improvement_writer.py src/infrastructure/growth/improvement_files.py src/infrastructure/config/settings.py tests/test_llm_improvement_writer.py tests/test_improvement_files.py
git commit -m "feat(growth): the p1 improvement writer and the docs/melhorias mirror" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: `ProposeImprovements` — as fontes, as linhas, a redação, a decisão

**Files:**
- Create: `src/application/growth/propose.py`, `tests/test_propose_improvements.py`

**Interfaces:**
- Consumes: Tasks 1–2 (`ImprovementStore`, `ImprovementWriter`, `ImprovementMirror`, `from_stuck_gap`, `from_coverage_refusal`, `KIND_FILES`, `GapStore.measured/get`, `GrowthBooks.coverage_refusals`), `LlmBudget`, `BudgetExhausted`.
- Produces: `MAX_DRAFTS_PER_CYCLE = 10`; `@dataclass ProposeImprovements(gaps: GapStore, books: GrowthBooks, store: ImprovementStore, mirror: ImprovementMirror, progress: ProgressReporter = NullProgress())`:
  - `collect() -> list[Improvement]` — sem LLM. Lacunas de `gaps.measured(("stuck",))` por `id`, menos `store.gap_ids()`; `detail = gaps.get(id)` (`None` ⇒ pula); `row = store.add(from_stuck_gap(detail))`; depois `books.coverage_refusals()` por `id`, `from_coverage_refusal` (`None` ⇒ pula), menos `store.book_kinds()`, `store.add`. Cada linha criada vai ao `_mirror`. Uma exceção ao ler ou gravar **uma** fonte ⇒ log e próxima (o Postgres que falhou numa não apaga as outras); `JobCancelled` sobe.
  - `draft(writer: ImprovementWriter, budget: LlmBudget, limit: int = MAX_DRAFTS_PER_CYCLE) -> dict` — `{"drafted": [Improvement], "failed": int}` (+ `"budget_exhausted": True`). Para cada `store.undrafted(limit)`: `budget.spend("writer")` (`BudgetExhausted` ⇒ para); `writer.draft(imp.kind, imp.title, imp.evidence, KIND_FILES[imp.kind])`; `AnnotatorUnavailable`/`JobCancelled` sobem (a linha fica `drafted=false`); outra exceção ⇒ log, `failed += 1`, 3 seguidas ⇒ `AnnotatorUnavailable`; sucesso ⇒ `store.set_draft(id, d, s, writer.prompt_version, writer.provider, writer.model)` e `_mirror`.
  - `decide(improvement_id: int, status: str | None, note: str | None) -> Improvement | None` — `store.decide`; achou ⇒ `_mirror`.
  - `_mirror(imp) -> None` — `mirror.write(imp)`; qualquer `Exception` ⇒ `log.warning("improvement %s: mirror not written: %s", …)` (P-i).

- [ ] **Step 1: Write the failing tests** (fakes: `FakeGaps` com `measured`/`get`; `FakeBooks.coverage_refusals`; `FakeStore` em memória que respeita a unicidade de `gap_id` e de `(book_id, kind)`; `FakeMirror` que grava ou levanta; `FakeWriter` roteirizado; `FakeLedger` para o `LlmBudget`):

```python
def test_every_stuck_gap_without_a_proposal_gets_one():
    # stuck gaps 4 and 5, store already has gap 5 → added == [gap 4]; mirror wrote it once
def test_collect_twice_writes_one_row_per_gap():
    # collect(); collect() → one row for gap 4
def test_a_coverage_refusal_gets_a_parsing_proposal_once_per_book():
    # two refused attempts of book 77 (gaps 4 and 6) → one row (77, "parsing"); none for book 78's
    # "has no indexable fragments" attempt
def test_a_gap_that_vanished_is_skipped():
    # measured lists 4, get(4) is None → nothing added
def test_a_failing_source_does_not_stop_the_others():
    # get(4) raises RuntimeError, gap 5 fine → one row (gap 5)
def test_drafting_writes_the_draft_and_mirrors_it():
    # one undrafted row → set_draft(id, "d", "s src/...", "p1", "fake", "m"); mirror wrote twice (create + draft)
    # ledger saw ("writer") once
def test_the_budget_running_out_leaves_the_rest_undrafted():
    # budget limit 1, three undrafted → one drafted, result["budget_exhausted"] is True, two stay undrafted
def test_quota_in_the_writer_keeps_the_row_undrafted():
    # writer raises AnnotatorUnavailable → raises; store row still drafted False
def test_three_malformed_drafts_in_a_row_stop_as_unavailable():
    # writer raises ValueError thrice → AnnotatorUnavailable; failed rows still undrafted
def test_one_malformed_draft_is_counted_and_the_next_is_written():
def test_at_most_ten_drafts_per_cycle():
    # 12 undrafted → writer called 10 times (store.undrafted got limit 10)
def test_a_mirror_failure_never_fails_the_proposal(caplog):
    # FakeMirror raises PermissionError → collect() and draft() complete; rows in the store; "mirror not written" logged
def test_a_decision_is_stored_and_mirrored():
    # decide(id, "accepted", "ok") → store row accepted; mirror rewrote it; unknown id → None, mirror untouched
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_propose_improvements.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest -q tests/test_propose_improvements.py tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/propose.py tests/test_propose_improvements.py
git commit -m "feat(growth): ProposeImprovements writes one proposal per stuck gap and coverage refusal, drafts with p1" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: `CloseAndPropose` — o rerun depois do ajuste aceito e as propostas

**Files:**
- Create: `src/application/growth/close_and_propose.py`, `tests/test_close_and_propose.py`

**Interfaces:**
- Consumes: `CheckGap.__call__(gap_id, judge, budget, None)` (Fase 3), `GapStore.measured`, `ProposeImprovements` (Task 5).
- Produces: `@dataclass CloseAndPropose(gaps: GapStore, check_gap: CheckGap, propose: ProposeImprovements, progress: ProgressReporter = NullProgress())`, `__call__(judge: RelevanceJudge, writer: ImprovementWriter, budget: LlmBudget, tune: dict | None) -> dict`:
  1. `accepted = bool(tune and tune.get("measured") and tune.get("accepted"))`. Com aceite: `targets = [g for g in gaps.measured(("open", "diagnosed")) if g.id in set(tune.get("covered_gaps", []))]` (P-c); `set_total(len(targets))`; para cada: `check = check_gap(g.id, judge, budget, None)` — `budget_exhausted` ⇒ para os reruns; `closed` ⇒ `out["closed"]`; `deferred` ⇒ `out["deferred"]` (rerun quebrado ou sem veredito: nada gravado na lacuna); `open` ⇒ nada. `AnnotatorUnavailable`/`JobCancelled` sobem; outra exceção ⇒ log, `out["failed"] += 1`, próxima.
  2. `written = propose.collect()` (sempre, mesmo sem orçamento).
  3. Sem orçamento esgotado no passo 1: `drafted = propose.draft(writer, budget)`; com ⇒ `{"drafted": [], "failed": 0}` e nenhuma chamada.
  4. Devolve `{"rechecked": n, "closed": [...], "deferred": [...], "failed": n, "improvements": {"written": [_summary(i)], "drafted": [_summary(i)], "failed": n}}` + `"budget_exhausted": True` quando o passo 1 ou 3 esgotou; `_summary(i) = {"id", "gap_id", "book_id", "kind", "drafted"}`.

- [ ] **Step 1: Write the failing tests** (`FakeCheck` roteirizado por lacuna; `FakePropose` com `collect`/`draft` gravando chamadas):

```python
def test_an_accepted_tune_reruns_the_covered_open_gaps():
    # tune {"measured": True, "accepted": True, "covered_gaps": [4, 5, 6]}; measured() → 4 open, 5 diagnosed
    # (6 already closed by the tune stage) → check_gap called for 4 and 5 with attempt None
def test_a_gap_whose_rerun_passes_is_closed():
    # check 4 → "closed" → out["closed"] == [4]
def test_a_broken_rerun_leaves_the_gap_untouched():
    # check 4 → "deferred" → out["deferred"] == [4]; gaps.states == []
def test_a_rejected_or_unmeasured_tune_reruns_nothing():
    # tune {"measured": True, "accepted": False, ...} and tune None → check_gap never called; collect still called
def test_the_judge_spends_before_the_writer():
    # order of calls: ["check 4", "collect", "draft"]
def test_an_exhausted_budget_in_the_reruns_still_writes_the_rows_undrafted():
    # check 4 → {"budget_exhausted": True, ...} → check 5 not called; collect called; draft NOT called;
    # out["budget_exhausted"] is True
def test_an_exhausted_budget_in_the_drafts_is_reported():
    # draft → {"drafted": [], "failed": 0, "budget_exhausted": True} → out["budget_exhausted"] is True
def test_quota_in_a_rerun_stops_the_job():
    # check raises AnnotatorUnavailable → raises; collect never called
def test_an_unexpected_rerun_error_moves_on():
    # check 4 raises RuntimeError, check 5 closed → failed == 1, closed == [5]
def test_the_result_summarises_the_proposals():
    # collect → [Improvement(id 9, gap 4, kind retrieval)] → out["improvements"]["written"] ==
    # [{"id": 9, "gap_id": 4, "book_id": None, "kind": "retrieval", "drafted": False}]
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_close_and_propose.py` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/close_and_propose.py tests/test_close_and_propose.py
git commit -m "feat(growth): close and propose reruns the gaps an accepted config covered, then writes proposals" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: O ciclo de sete etapas, o diário por etapa e a ligação

**Files:**
- Modify: `src/application/growth/run_cycle.py`, `src/presentation/api/handlers.py`, `src/presentation/container.py`
- Test: `tests/test_run_cycle.py`, `tests/test_growth_handlers.py`, `tests/test_job_handlers.py` (atualizar/acrescentar)

**Interfaces:**
- Consumes: Tasks 1–6; `TuneGaps` (Fase 3).
- Produces (`run_cycle.py`):
  - `STAGES = ("1/7 import backlog", "2/7 judge sample", "3/7 group gaps", "4/7 diagnose", "5/7 grow", "6/7 tune", "7/7 close and propose")`.
  - `RunGrowthCycle` ganha, depois de `tune_gaps`: `close_and_propose: CloseAndPropose`, `writer_factory: Callable[[GrowthSettings], ImprovementWriter]`, `diary: GrowthDiary`.
  - Depois de cada etapa das seis primeiras: `self.diary.write(budget.cycle_id, stage_events(key, result[key]))`; `budget_exhausted` ⇒ nota e `break` (como hoje). Depois do laço, **sempre** (P-b): etapa `STAGES[6]`, `result["close"] = replace(self.close_and_propose, progress=self.progress)(judge, self.writer_factory(gs), budget, (result.get("tune") or {}).get("tune"))`, o diário dela, e a nota `budget exhausted` se ela esgotou e a nota ainda não existe. O `budget` e o `growth_mind` no fim não mudam. A docstring do módulo diz que a sétima etapa roda sempre.
- Produces (`handlers.py`):
  - `growth_followup`: `result = …(job.params)`; `container.growth_diary.write(job.params.get("cycle_id", ""), followup_events(result))`; devolve `result`.
  - `growth_mind`: idem com `mind_events(result)` e o `cycle_id` dos `params`.
  - A docstring do `growth_cycle` diz "seven stages".
- Produces (`container.py`): `growth_diary = GrowthDiary(GrowthEventRepository())`; `improvements = ImprovementRepository()`; `propose_improvements = ProposeImprovements(gaps, growth_books, improvements, ImprovementFiles(s.growth_improvements_dir))`; `writer_factory(gs) -> LLMImprovementWriter(factory=role_chat(gs.writer_provider, gs.writer_model), provider=gs.writer_provider or s.llm_provider, model=gs.writer_model)`; `CloseAndPropose(gaps, check_gap, propose_improvements)`, `writer_factory` e `growth_diary` no `RunGrowthCycle`; `diary=growth_diary` no `LaunchIngest`; campos novos do `Container`: `growth_diary: GrowthDiary`, `improvements: ImprovementRepository`, `propose_improvements: ProposeImprovements`.

- [ ] **Step 1: Write/update the tests**

```python
# tests/test_run_cycle.py — replaces test_the_cycle_runs_six_stages_in_order;
# _cycle gains close_and_propose=FakeClose(), writer_factory=lambda s: ("writer", s), diary=GrowthDiary(FakeEvents())
def test_the_cycle_runs_seven_stages_in_order():
    # STAGES[6] == "7/7 close and propose"; begin/end for each of the seven;
    # FakeClose called with ("judge", ("writer", gs), budget, <FakeTuneGaps result>["tune"])
def test_each_stage_writes_its_diary_under_the_cycle_id():
    # FakeGroup returns {"assigned": 0, "created": 1, "opened": [4], "reopened": []}
    # → events store saw ("j9", [GrowthEvent("gap_opened", gap_id=4)]) right after stage 3 (before stage 4 began)
def test_an_exhausted_budget_still_runs_close_and_propose():
    # judge_exhausted → stages 3-6 skipped, FakeClose still called, result["note"] == "budget exhausted",
    # a budget_exhausted event for "judge"; growth_mind still enqueued
def test_close_and_propose_without_a_tune_gets_none():
    # FakeTuneGaps returns {"ran": False, "reason": "no gap to tune"} → FakeClose got tune None
def test_a_failing_diary_never_fails_the_cycle():
    # diary over FakeEvents(error=RuntimeError) → the cycle returns its result with all seven keys
def test_quota_in_close_and_propose_fails_the_job_after_the_diary_of_the_six():
    # FakeClose raises AnnotatorUnavailable → raises; events of the six earlier stages were written
# (the other tests naming "5/6 grow"/"6/6 tune" become "5/7 grow"/"6/7 tune")

# tests/test_growth_handlers.py
def test_the_followup_handler_writes_the_followup_diary():
    # container.growth_followup returns {"attempt": 3, "book_id": 11, "gap_id": 4, "ingest": "completed", ...}
    # → container.growth_diary saw ("j1", [ingest_finished ...]) with "j1" = params["cycle_id"]
def test_the_mind_handler_writes_the_mind_phases():
# tests/test_job_handlers.py — FakeContainer gains growth_diary (a recorder)
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_run_cycle.py tests/test_growth_handlers.py tests/test_job_handlers.py` — Expected: new and updated tests FAIL.
- [ ] **Step 3: Implement** the cycle, the handlers, the container.
- [ ] **Step 4: Run** the same plus `tests/test_tune_gaps.py tests/test_growth_rehearsal.py tests/test_dependency_rule.py` and `$env:PYTHONPATH='src'; python -c "import presentation.container"; Remove-Item Env:PYTHONPATH` — Expected: PASS, import ok.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/run_cycle.py src/presentation/api/handlers.py src/presentation/container.py tests/test_run_cycle.py tests/test_growth_handlers.py tests/test_job_handlers.py
git commit -m "feat(growth): seven-stage cycle; close and propose always runs; every stage writes its diary" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: As rotas das propostas

**Files:**
- Create: `src/presentation/api/routers/improvements.py`, `src/presentation/api/schemas/improvements.py`, `tests/test_api_improvements.py`
- Modify: `src/presentation/api/main.py` (`include_router`), `openapi.json`, `tests/test_openapi_contract.py`

**Interfaces:**
- Consumes: `container.improvements` (leitura), `container.propose_improvements.decide`, `validate_decision`, `mirror_name`, `IMPROVEMENT_STATUSES` (Tasks 1, 5, 7).
- Produces:
  - `ImprovementOut`: `id, gap_id, book_id, kind, title, evidence: dict, diagnosis, suggestion, status, note, drafted, prompt_version, provider, model, created_at, updated_at, file: str` (`mirror_name(imp)`, o nome do espelho, sem diretório). `ImprovementListOut(improvements: list[ImprovementOut])`. `ImprovementDecisionIn(status: str | None = None, note: str | None = None)`.
  - `GET /improvements?status=&limit=` (`limit` 1..500, padrão 50; `status` fora de `IMPROVEMENT_STATUSES` ⇒ 422 com a mensagem de `validate_decision`); `GET /improvements/{improvement_id}` (404 `f"improvement {id} not found"`); `PATCH /improvements/{improvement_id}` — `validate_decision` com erros ⇒ 422 (`detail` = a lista), `decide` `None` ⇒ 404; nunca chama LLM.

- [ ] **Step 1: Write the failing tests** (fake container: `improvements` com `list`/`get`; `propose_improvements.decide` que grava, atualiza um `FakeStore` e chama um `FakeMirror` opcionalmente quebrado através do `ProposeImprovements` real):

```python
def test_the_list_filters_by_status(client):
    # two rows open + one accepted → GET /improvements?status=open → 2, each with "file" ending ".md"
def test_an_unknown_status_filter_is_422(client):
def test_one_improvement_or_404(client):
def test_patch_changes_status_and_note(client):
    # PATCH {"status": "accepted", "note": "aplicar"} → 200, body status accepted, note "aplicar"
def test_patch_without_fields_or_with_a_bad_status_is_422(client):
    # {} → 422 "nothing to change: send status or note"; {"status": "merged"} → 422
def test_patch_of_an_unknown_id_is_404(client):
def test_patch_succeeds_when_the_mirror_fails(client):
    # FakeMirror raises PermissionError → 200, the store row accepted

# tests/test_openapi_contract.py
def test_growth_phase_four_improvements_contract() -> None:
    paths, schemas = app.openapi()["paths"], _schemas()
    assert {"/improvements", "/improvements/{improvement_id}"} <= set(paths)
    assert "patch" in paths["/improvements/{improvement_id}"]
    assert {"kind", "evidence", "diagnosis", "suggestion", "status", "note", "drafted", "file"} <= set(
        schemas["ImprovementOut"]["properties"])
    assert {"writer_provider", "writer_model"} <= set(schemas["GrowthSettingsOut"]["properties"])
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_api_improvements.py tests/test_openapi_contract.py` — Expected: FAIL.
- [ ] **Step 3: Implement** and regenerate `openapi.json`.
- [ ] **Step 4: Run** the same — Expected: PASS (contract green).
- [ ] **Step 5: Commit**

```powershell
git add src/presentation/api/routers/improvements.py src/presentation/api/schemas/improvements.py src/presentation/api/main.py openapi.json tests/test_api_improvements.py tests/test_openapi_contract.py
git commit -m "feat(growth): GET/PATCH /improvements; a decision rewrites the mirror" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: O diário de fora — `GET /growth/runs`, `GET /growth/runs/{job_id}`; o evento da reabertura

**Files:**
- Create: `src/application/growth/runs.py`, `tests/test_growth_runs.py`
- Modify: `src/presentation/api/routers/growth.py`, `src/presentation/api/schemas/growth.py`, `src/presentation/container.py` (campo `growth_runs`), `openapi.json`, `tests/test_api_growth.py`, `tests/test_openapi_contract.py`

**Interfaces:**
- Consumes: `JobStore.list_jobs/get`, `GrowthEventStore.for_cycle/counts`, `GrowthLedger.llm_calls`, `GrowthBooks.of_cycle` (Tasks 1–2).
- Produces (`runs.py`): `@dataclass GrowthRuns(jobs: JobStore, events: GrowthEventStore, ledger: GrowthLedger, books: GrowthBooks)`:
  - `list(limit: int) -> list[dict]` — `jobs.list_jobs(limit, kind=JobKind.GROWTH_CYCLE)`, mais novos primeiro; uma leitura de `events.counts(ids)`; cada um `_summary(job, count)` = `{"job_id", "state", "created_at", "started_at", "finished_at", "cycle": result.get("cycle"), "note": result.get("note"), "budget": result.get("budget"), "event_count": count, "error": job.error}`.
  - `get(job_id: str) -> dict | None` — job ausente ou de outro `kind` ⇒ `None`; senão o resumo + `"result": job.result`, `"events": events.for_cycle(job_id)`, `"llm_calls": ledger.llm_calls(job_id)`, `"books": books.of_cycle(job_id)`.
- Produces (schemas): `GrowthEventOut(id, ts, kind, gap_id, book_id, data)`, `GrowthRunBookOut(book_id, origin, gap_id, attempt_id, attempt_state, mind_phase: str | None)`, `GrowthRunOut(job_id, state, created_at, started_at, finished_at, cycle: int | None, note: str | None, budget: dict | None, event_count: int, error: str)`, `GrowthRunListOut(runs: list[GrowthRunOut])`, `GrowthRunDetailOut(GrowthRunOut)` + `result: dict | None`, `events: list[GrowthEventOut]`, `llm_calls: dict[str, int]`, `books: list[GrowthRunBookOut]`.
- Produces (rotas): `GET /growth/runs?limit=` (1..200, padrão 20); `GET /growth/runs/{job_id}` (404 `f"growth run {job_id!r} not found"`). `POST /growth/gaps/{gap_id}/reopen`, depois de reabrir: `container.growth_diary.write("", [GrowthEvent("gap_reopened", gap_id=gap_id, data={"by": "api"})])` (P-l).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_growth_runs.py
def test_runs_are_the_growth_cycle_jobs_newest_first_with_their_event_count():
    # FakeJobs with two growth_cycle jobs (results {"cycle": 2, "budget": {...}}) → list(20) ids in that order,
    # jobs.list_jobs got kind "growth_cycle"; counts {"j2": 5} → [5, 0]
def test_a_run_carries_its_events_calls_by_role_and_books():
    # get("j2") → events == for_cycle("j2"), llm_calls == {"judge": 9, "writer": 1}, books == of_cycle("j2")
def test_another_kind_of_job_is_not_a_run():
    # get("j3") where j3 is an ingest → None; get("nope") → None

# tests/test_api_growth.py
def test_get_runs_lists_them(client):
def test_get_one_run_or_404(client):
def test_reopening_a_gap_writes_the_diary(client):
    # POST /growth/gaps/4/reopen → container.growth_diary saw ("", [GrowthEvent("gap_reopened", gap_id=4, data={"by": "api"})])

# tests/test_openapi_contract.py
def test_growth_phase_four_runs_contract() -> None:
    # "/growth/runs" and "/growth/runs/{job_id}" in paths;
    # {"events", "llm_calls", "books", "result"} <= GrowthRunDetailOut properties;
    # "mind_phase" in GrowthRunBookOut properties
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_runs.py tests/test_api_growth.py tests/test_openapi_contract.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement**, wire `growth_runs = GrowthRuns(jobs, GrowthEventRepository(), ledger, growth_books)` in the container (reuse the diary's repository instance), regenerate `openapi.json`.
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/runs.py src/presentation/api/routers/growth.py src/presentation/api/schemas/growth.py src/presentation/container.py openapi.json tests/test_growth_runs.py tests/test_api_growth.py tests/test_openapi_contract.py
git commit -m "feat(growth): GET /growth/runs with events, LLM calls by role and the mind phase of each book" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: A fonte da herança — o database de outra versão, só leitura

**Files:**
- Create: `src/domain/growth/inheritance.py`, `src/infrastructure/persistence/postgres/repositories/inherit_source.py`, `tests/test_inheritance_domain.py`, `tests/test_inherit_source_live.py`
- Modify: `src/domain/growth/ports.py`, `tests/test_port_conformance.py`

**Interfaces:**
- Produces (`inheritance.py`): `GROWTH_ORIGINS = ("demand", "citation", "invented")`; `class UnknownVersion(Exception)`; `@dataclass(frozen=True) InheritedBook(book_id: int, origin: str | None)` (`None` = sem linha `growth_book` na fonte); `@dataclass(frozen=True) InheritancePlan(growth: list[InheritedBook], plain: list[int], skipped: list[int])`; `plan_inheritance(source: list[InheritedBook], present: set[int], queued: set[int]) -> InheritancePlan` — por `book_id`; em `present ∪ queued` ⇒ `skipped`; `origin in GROWTH_ORIGINS` ⇒ `growth`; resto (`user`, `None`) ⇒ `plain`.
- Produces (`ports.py`): `InheritSource(Protocol)`: `exists(version: str) -> bool` (versão malformada ⇒ `ValueError`); `books(version: str) -> list[InheritedBook]` (sem database ⇒ `UnknownVersion`).
- Produces (`inherit_source.py`): `class PostgresInheritSource` — `_settings(version) = dataclasses.replace(settings(), acervo_version=version)` (o `__post_init__` recusa a malformada); `exists` consulta `pg_database` pela `postgres_admin_dsn`, conexão própria `connect_timeout=5`; `read_only(version)` (contextmanager público, o teste o usa) = `psycopg.connect(dsn, connect_timeout=5)` com `connection.read_only = True` antes da primeira instrução, **nunca o pool**; `books` = `exists` falso ⇒ `UnknownVersion(f"no database for acervo {version}")`; senão, pelo `read_only`, `SELECT b.id FROM book b JOIN ingestion i ON i.book_id = b.id WHERE i.stage = 'completed' AND i.status = 'ok' ORDER BY b.id` e, se `to_regclass('growth_book')` não for nulo, `SELECT book_id, origin FROM growth_book`. A docstring diz: nunca escreve, nunca o pool, a fonte pode ser a produção.
- `PAIRS` ganha `(InheritSource, PostgresInheritSource)`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_inheritance_domain.py
def test_growth_books_keep_their_origin_and_the_rest_ingest_plainly():
    plan = plan_inheritance([InheritedBook(3, "citation"), InheritedBook(1, None), InheritedBook(2, "user")],
                            present=set(), queued=set())
    assert plan.growth == [InheritedBook(3, "citation")] and plan.plain == [1, 2] and plan.skipped == []

def test_books_present_or_queued_are_skipped():
    plan = plan_inheritance([InheritedBook(1, None), InheritedBook(2, "demand"), InheritedBook(3, None)],
                            present={1}, queued={2})
    assert plan.skipped == [1, 2] and plan.plain == [3] and plan.growth == []

def test_a_malformed_version_is_refused_before_any_connection(monkeypatch):
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: pytest.fail("connected"))
    with pytest.raises(ValueError):
        PostgresInheritSource().exists("1.0;drop")

# tests/test_inherit_source_live.py  (pytestmark live; isolated_instance; fixture `source`
# creates database acervo_v0_0_97 through the admin DSN, applies schema.sql into it, inserts
# books 1, 2, 3 with ingestion completed/ok, book 4 with ingestion stage 'vectors', and
# growth_book (1, 'demand'); drops it WITH (FORCE) afterwards)
def test_the_source_lists_its_completed_books_with_their_growth_origin(source):
    assert PostgresInheritSource().books("0.0.97") == [
        InheritedBook(1, "demand"), InheritedBook(2, None), InheritedBook(3, None)]

def test_the_source_connection_refuses_writes(source):
    with PostgresInheritSource().read_only("0.0.97") as connection:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            connection.execute("DELETE FROM growth_book")

def test_a_version_without_a_database_is_unknown(isolated_instance):
    assert PostgresInheritSource().exists("0.0.96") is False
    with pytest.raises(UnknownVersion):
        PostgresInheritSource().books("0.0.96")
```

(O `book` tem colunas `NOT NULL` — `work_key`, `title`, … —: o fixture insere o mínimo que o schema exige; confira `CREATE TABLE IF NOT EXISTS book` em `schema.sql`. A fixture só aceita `0.0.97` e se recusa a rodar se esse database já existir antes dela.)
- [ ] **Step 2: Run** `python -m pytest -q tests/test_inheritance_domain.py tests/test_port_conformance.py` — Expected: FAIL (import).
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same, then `$env:ACERVO_VERSION='0.0.98'; python -m pytest -q -m live tests/test_inherit_source_live.py` — Expected: PASS; afterwards `acervo_v0_0_97` no longer exists.
- [ ] **Step 5: Commit**

```powershell
git add src/domain/growth/inheritance.py src/domain/growth/ports.py src/infrastructure/persistence/postgres/repositories/inherit_source.py tests/test_inheritance_domain.py tests/test_inherit_source_live.py tests/test_port_conformance.py
git commit -m "feat(versions): read another version's books and growth origins through a read-only connection" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: `InheritBooks`, o job `inherit_books` e `POST /admin/inherit`

**Files:**
- Create: `src/application/growth/inherit_books.py`, `tests/test_inherit_books.py`, `tests/test_api_inherit.py`
- Modify: `src/domain/jobs/job.py`, `src/infrastructure/persistence/postgres/schema.sql` (seed de `job_kind` do bloco da Fase 1: `('inherit_books')`), `src/infrastructure/persistence/postgres/repositories/ingestion_repository.py` (`completed_ids`), `src/presentation/api/routers/ingestion.py`, `src/presentation/api/handlers.py`, `src/presentation/container.py`, `openapi.json`, `tests/test_job_handlers.py`, `tests/test_growth_schema.py`, `tests/test_openapi_contract.py`

**Interfaces:**
- Consumes: Task 10; `GrowthBooks.record_book(..., inherited_from=)` (Task 2); `JobStore.enqueue/list_jobs`.
- Produces (`job.py`): `JobKind.INHERIT_BOOKS = "inherit_books"`.
- Produces (`ingestion_repository.py`): `IngestionStateRepository.completed_ids() -> set[int]` (`stage = 'completed' AND status = 'ok'`).
- Produces (`inherit_books.py`): `STAGES = ("1/1 inherit books",)`; `@dataclass InheritBooks(source: InheritSource, jobs: JobStore, books: GrowthBooks, completed: Callable[[], Iterable[int]], current_version: str, progress: ProgressReporter = NullProgress())`, `__call__(from_version: str, job_id: str = "") -> dict` — abre e fecha a sua etapa:
  1. `from_version == current_version` ⇒ `ValueError("cannot inherit from the version this process serves")`.
  2. `source_books = source.books(from_version)` (`UnknownVersion` sobe: o job falha com a mensagem).
  3. `queued` = `book_id` dos `ingest` `queued` e `running` (`list_jobs(100_000, state=…, kind=JobKind.INGEST)`); `plan = plan_inheritance(source_books, set(completed()), queued)`; `set_total(len(plan.growth) + len(plan.plain))`.
  4. Cada `growth`: `books.record_book(b.book_id, b.origin, None, None, None, "pending", inherited_from=from_version)` **antes** de `jobs.enqueue(JobKind.INGEST, b.book_id, {"origin": "growth", "annotate": False, "inherited_from": from_version})` (P-n). Cada `plain`: `enqueue(JobKind.INGEST, id, {"inherited_from": from_version})`. `advance` por livro (o cancelamento para o laço; os já enfileirados ficam).
  5. Com `plan.growth` e nenhum `growth_mind` `queued`: `mind_job_id = enqueue(JobKind.GROWTH_MIND, None, {"cycle_id": job_id, "inherited_from": from_version})` (P-m).
  6. Devolve `{"from": v, "books": len(source_books), "growth": n, "plain": n, "skipped": n, "enqueued": n}` (+ `"mind_job_id"`).
- Produces (rota, em `ingestion.py`): `class InheritIn(BaseModel)`: `model_config = ConfigDict(populate_by_name=True)`, `from_: str = Field(alias="from", min_length=1, max_length=32)`. `POST /admin/inherit` → 202 `JobAccepted`, **depois** de: `from_ == settings().acervo_version` ⇒ 422 `"cannot inherit from the version this process serves"`; `container.inherit_source.exists(from_)` — `ValueError` ⇒ 422 com a mensagem; `False` ⇒ 404 `f"no database for acervo {from_}"`; qualquer outra `Exception` ⇒ 503 `f"cannot read acervo {from_}: {exc}"`. Só então `enqueue(JobKind.INHERIT_BOOKS, None, {"from": from_})`.
- Produces (handler): `inherit_books(job, progress)` → `_with_progress(container.inherit_books, progress)(job.params["from"], job_id=job.id)`, registrado em `JobKind.INHERIT_BOOKS`.
- Produces (container): `inherit_source = PostgresInheritSource()`; `inherit_books = InheritBooks(inherit_source, jobs, growth_books, state.completed_ids, s.acervo_version)`; campos `inherit_source`, `inherit_books`.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_inherit_books.py  (FakeSource, FakeJobs recording enqueue and answering list_jobs, FakeBooks.record_book)
def test_each_book_the_version_lacks_gets_one_ingest():
    # source [1 None, 2 "demand", 3 "user"], completed {1} → enqueued ingests for 2 and 3 only
def test_a_growth_book_keeps_its_origin_without_a_day_and_skips_stage_seven():
    # book 2 "demand" → record_book(2, "demand", None, None, None, "pending", inherited_from="0.0.97")
    # before its ingest; ingest params {"origin": "growth", "annotate": False, "inherited_from": "0.0.97"}
def test_a_user_book_ingests_with_stage_seven():
    # book 3 "user" → params {"inherited_from": "0.0.97"} and no record_book
def test_a_growth_mind_follows_the_growth_ingests():
    # last enqueue is ("growth_mind", None, {"cycle_id": "j5", "inherited_from": "0.0.97"}); result["mind_job_id"]
def test_no_growth_book_no_growth_mind():
def test_running_twice_enqueues_nothing_new():
    # second run with the first run's ingests still queued → enqueued 0, skipped 3, no second growth_mind
def test_inheriting_from_the_current_version_is_refused():
    # current "0.0.98", from "0.0.98" → ValueError; source never read
def test_an_unknown_version_fails_the_job():
    # FakeSource raises UnknownVersion → raises; nothing enqueued
def test_the_job_owns_one_stage():
    # progress.plan(("1/1 inherit books",)); set_total == number enqueued

# tests/test_api_inherit.py
def test_inherit_enqueues_one_job(client):
    # POST /admin/inherit {"from": "0.0.97"} (current 0.0.98, exists True) → 202; FakeJobs saw ("inherit_books", None, {"from": "0.0.97"})
def test_inherit_refuses_the_current_version(client):          # 422, nothing enqueued
def test_inherit_refuses_a_malformed_version(client):          # exists raises ValueError → 422, nothing enqueued
def test_inherit_404_for_a_version_without_a_database(client): # exists False → 404, nothing enqueued
def test_inherit_503_when_the_source_cannot_be_read(client):   # exists raises OperationalError → 503, nothing enqueued

# tests/test_job_handlers.py — the exact handler set gains JobKind.INHERIT_BOOKS
def test_the_inherit_handler_passes_the_version_and_its_job_id():
# tests/test_growth_schema.py
def test_inherit_books_is_a_job_kind():
    assert "'inherit_books'" in re.search(r"INSERT INTO job_kind .*?;", SCHEMA.read_text(encoding="utf-8"), re.S).group(0)
# tests/test_openapi_contract.py
def test_inherit_contract() -> None:
    # "/admin/inherit" with "post"; the request body schema has the property "from"
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_inherit_books.py tests/test_api_inherit.py tests/test_job_handlers.py tests/test_growth_schema.py tests/test_openapi_contract.py` — Expected: new tests FAIL.
- [ ] **Step 3: Implement**, regenerate `openapi.json`.
- [ ] **Step 4: Run** the same plus `tests/test_dependency_rule.py` — Expected: PASS.
- [ ] **Step 5: Commit**

```powershell
git add src/application/growth/inherit_books.py src/domain/jobs/job.py src/infrastructure/persistence/postgres/schema.sql src/infrastructure/persistence/postgres/repositories/ingestion_repository.py src/presentation/api/routers/ingestion.py src/presentation/api/handlers.py src/presentation/container.py openapi.json tests/test_inherit_books.py tests/test_api_inherit.py tests/test_job_handlers.py tests/test_growth_schema.py tests/test_openapi_contract.py
git commit -m "feat(versions): POST /admin/inherit queues one ingest per book another version holds" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: A troca de versão — o código desenvolve na 1.2.0

**Files:**
- Modify: `src/infrastructure/config/settings.py`, `tests/test_acervo_version.py`, `tests/test_test_instance.py`, `tests/test_growth_rehearsal.py`, `tools/test_instance.py` (docstring), `CLAUDE.md` (seção "Versões do acervo" e as menções a "a 1.1.0" como desenvolvimento nas seções de harness/testes)
- Test: a suíte offline inteira

**Interfaces:**
- Produces (`settings.py`): `ACERVO_VERSION = "1.2.0"`; no comentário de versões, `1.1.0` passa a "production since 2026-11-28: the forge reads it (port 8000) and the growth loop writes it; never write it from development", e uma linha nova `1.2.0 — development: inherits the 1.1.0 list (POST /admin/inherit); same shape as 1.1.0.` O `1.0.1` passa a "kept, no process".
- `tests/test_acervo_version.py::…:57` passa a esperar `"1.2.0"`; os parametrizados de versões reais recusadas em `tests/test_test_instance.py` e `tests/test_growth_rehearsal.py` ganham `"1.2.0"`.
- `CLAUDE.md` "Versões do acervo": tabela com `1.2.0 | acervo_v1_2_0 | fragments_v1_2_0, books_v1_2_0, concepts_v1_2_0`; os três papéis (1.1.0 produção/forge na 8000, `$env:ACERVO_VERSION='1.1.0'; $env:API_PORT='8000'; acervo-api`; 1.2.0 desenvolvimento, `acervo-api` sem variáveis na 8001 do `.env`; 1.0.1 guardada sem processo); provisionar a 1.2.0: `acervo infra start` e depois `curl -X POST http://127.0.0.1:8001/admin/inherit -H 'Content-Type: application/json' -d '{"from": "1.1.0"}'`; testes live, `tools/evaluate.py`, `tools/evaluate_annotations.py`, `tools/evaluate_themes.py` medem a 1.2.0 por padrão (para medir a produção, exporte `ACERVO_VERSION=1.1.0`, só leitura); `growth.enabled` é para ligar só na 1.1.0; a ordem da troca no dia (pare a 1.0.1 da 8000, suba a 1.1.0 na 8000 com `acervo infra start` antes, depois a 1.2.0 na 8001) é **do usuário**: nenhuma task para processos das portas 8000/8001.

- [ ] **Step 1: Update the tests** above (the version constant, the refused lists).
- [ ] **Step 2: Run** `python -m pytest -q tests/test_acervo_version.py tests/test_test_instance.py tests/test_growth_rehearsal.py` — Expected: FAIL on the constant.
- [ ] **Step 3: Implement** the constant and its comment; then `grep -rn "1\.1\.0" tests tools src --include=*.py` and, for every hit that reads the constant (not a fixed literal acervo of a fake, like `tests/test_painel_server.py` or `_api(version="1.1.0")` with an explicit `version=`), parametrize it on `config.ACERVO_VERSION`. Rewrite the `CLAUDE.md` section.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS (whole offline suite).
- [ ] **Step 5: Commit**

```powershell
git add src/infrastructure/config/settings.py tests/test_acervo_version.py tests/test_test_instance.py tests/test_growth_rehearsal.py tools/test_instance.py CLAUDE.md
git commit -m "chore(versions): 1.1.0 becomes production, development moves to 1.2.0" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

(Acrescente ao `git add` todo arquivo que o Step 3 parametrizou.)

---

### Task 13: Documentação e ensaio na 0.0.98 (com herança da 0.0.97)

**Files:**
- Modify: `tools/growth_rehearsal.py`, `tools/test_instance.py`, `tests/test_growth_rehearsal.py`, `tests/test_test_instance.py`, `CLAUDE.md`, `docs/COMANDOS.md`, `docs/COMO_USAR.md`
- Create: `docs/medicoes/2026-11-28-crescimento-fase-4.txt`

**Interfaces:**
- `tools/growth_rehearsal.py`:
  - no começo de `main`, antes de qualquer `settings()`: `os.environ.setdefault("GROWTH_IMPROVEMENTS_DIR", str(ROOT / "dados" / "melhorias" / <ACERVO_VERSION do ambiente>))` (P-j);
  - o `script(...)` troca também o `writer_factory` do ciclo por um `ScriptedWriter` (`prompt_version = "scripted"`, `draft` devolve `("Ensaio: a evidência foi gravada pelo ciclo.", "Ensaio: inspecionar src/application/retrieval/search_acervo.py.")`);
  - flags novas: `--max-book-attempts N` (grava em `growth_settings` antes do ciclo, como `--daily-limit`); `--unanswerable "<pergunta>"` (um pedido cujos termos o `CachedFinder` não acha: o bibliotecário roteirizado devolve como termo a própria pergunta e o finder responde `[]` para ela, então a lacuna gasta tentativas sem candidato); `--inherit <versão>` (só `0.0.*`, saída 2 para outra; enfileira `inherit_books`, drena a fila, sem ciclo);
  - o relatório acrescenta: as `improvement` (id, kind, status, drafted, `file`) e os arquivos de `settings().growth_improvements_dir`; `GrowthRuns.list(5)` e `GrowthRuns.get(<id do ciclo>)` (eventos por kind, `llm_calls`, `books`); as linhas `growth_book` com `inherited_from` e `completed_day`.
- `tools/test_instance.py down` também remove `settings().data_dir / "melhorias" / <versão>` (`shutil.rmtree(..., ignore_errors=True)`); nunca toca `docs/melhorias`.

- [ ] **Step 1: Tests**

```python
# tests/test_growth_rehearsal.py
def test_the_rehearsal_never_mirrors_into_docs(monkeypatch):
    # with GROWTH_IMPROVEMENTS_DIR unset and ACERVO_VERSION 0.0.98, the env default the rehearsal
    # sets points under dados/melhorias/0.0.98, never under docs/
def test_inherit_refuses_a_real_version(monkeypatch):
    # --inherit 1.1.0 → exit 2 before any connection
def test_the_scripted_writer_cites_a_listed_file():
    assert cites_a_file(ScriptedWriter().draft("retrieval", "T", {}, ())[1])
# tests/test_test_instance.py
def test_down_removes_the_versions_improvement_mirror(tmp_path, monkeypatch):
    # data_dir → tmp_path; tmp_path/melhorias/0.0.98/x.md and a fake docs dir with a file;
    # down → tmp_path/melhorias/0.0.98 gone, the docs file intact
```
- [ ] **Step 2: Run** `python -m pytest -q tests/test_growth_rehearsal.py tests/test_test_instance.py` — Expected: new tests FAIL; implement; run again — PASS.
- [ ] **Step 3: Ensaio.** Sem tocar 8000/8001 nem 1.0.1/1.1.0/1.2.0, sem cota:

```powershell
$env:API_PORT='8098'; $env:PYTHONPATH='src;tools'
$env:ACERVO_VERSION='0.0.97'; python tools/test_instance.py up
python tools/growth_rehearsal.py --daily-limit 1
$env:ACERVO_VERSION='0.0.98'; python tools/test_instance.py up
python tools/growth_rehearsal.py --inherit 0.0.97
python tools/growth_rehearsal.py --unanswerable "Tratado de astrolábios do século XVI" --max-book-attempts 1 --daily-limit 1
python tools/test_instance.py down
$env:ACERVO_VERSION='0.0.97'; python tools/test_instance.py down
```

  Esperado: na 0.0.97, o ciclo com as **sete** etapas e um livro de crescimento `completed` de origem `citation` ou `invented` (sem `--request` de propósito: um livro pedido sai `user` e é herdado como livro comum; se o ciclo não trouxer nenhum, rode-o de novo com `--request "Alice e a toca do coelho"` e registre que a herança então só exercita o caminho comum); na 0.0.98, `inherit_books` com `growth: 1`, `plain: 1` (a semente 1656) e `skipped: 0`, um `ingest` por livro sem a etapa 7 para o de crescimento, a linha `growth_book` com `inherited_from = '0.0.97'` e `completed_day` nulo, e o `growth_mind` no fim levando-o a `projected` (recorders); uma segunda execução de `--inherit 0.0.97` com `enqueued: 0`; o ciclo do `--unanswerable` com a lacuna `no_candidate` → esperando o ajuste → `6/7 tune` medindo e prendendo-a (`stuck`) → `7/7 close and propose` com uma `improvement` `other` redigida pelo `ScriptedWriter` e o arquivo `dados/melhorias/0.0.98/<data>-<id>-lacuna-….md`; `GrowthRuns.get` com eventos `gap_opened`, `gap_diagnosed`, `gap_stuck`, `tune_rejected`, `improvement_written`, `improvement_drafted`, e `llm_calls` com `judge` e `writer`; `docs/melhorias` sem arquivo novo (`git status --short docs/melhorias` vazio); os dois `down` apagam os databases e `dados/melhorias/<versão>`. Grave comandos, saídas e contagens em `docs/medicoes/2026-11-28-crescimento-fase-4.txt`, dizendo explicitamente que **o `p1` e o `j1` não foram exercitados** (papéis roteirizados, sem cota), que o ramo do rerun depois de um ajuste **aceito** não ocorreu no ensaio (coberto pelos testes da Task 6) e se houve ou não recusa de cobertura entre os livros em cache.
- [ ] **Step 4: Docs.** `CLAUDE.md`: "O crescimento (Fase 1: a medida)" (com o que as Fases 2–3 acrescentaram) vira "O crescimento (Fases 1 a 4)", com: as sete etapas e a regra de que a sétima roda sempre (P-b); o diário (`growth_event`, os kinds, gravado ao fim de cada etapa e pelo followup/mind, nunca falha o job; P-a, P-k, P-l), `GET /growth/runs`/`{job_id}`; as propostas (`improvement`, as duas fontes, P-d, P-e, P-f, o `p1` e P-g, P-h, `drafted=false` e a redação no ciclo seguinte), o espelho em `GROWTH_IMPROVEMENTS_DIR` (padrão `docs/melhorias`, sem commit, P-i, P-j), `GET`/`PATCH /improvements`; o papel `writer` em `growth_settings` e no orçamento; a herança (`POST /admin/inherit`, `inherit_books`, só-leitura, P-m, P-n, P-o; a CLI `--inherit` não existe). "Jobs": `inherit_books`. "Persisted data": as tabelas novas (`growth_event_kind`, `growth_event`, `improvement_kind`, `improvement_status`, `improvement`) e a contagem total corrigida. `docs/COMANDOS.md` e `docs/COMO_USAR.md`: um `curl` por rota nova (`/growth/runs`, `/growth/runs/{job_id}`, `/improvements`, `PATCH /improvements/{id}`, `/admin/inherit`) e os campos novos de `PATCH /growth/settings`.
- [ ] **Step 5: Run** `python -m pytest -q` — Expected: PASS.
- [ ] **Step 6: Commit**

```powershell
git add tools/growth_rehearsal.py tools/test_instance.py tests/test_growth_rehearsal.py tests/test_test_instance.py CLAUDE.md docs/COMANDOS.md docs/COMO_USAR.md docs/medicoes/2026-11-28-crescimento-fase-4.txt
git commit -m "docs(growth): Fase 4 — proposals, diary, inheritance; rehearsal 0.0.97 -> 0.0.98" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
