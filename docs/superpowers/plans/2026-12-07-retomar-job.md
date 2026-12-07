# Retomar um job parado — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Um job `failed`/`cancelled` volta à fila com o mesmo id, por `POST /jobs/{id}/resume` e por um botão no painel, e continua de onde parou.

**Architecture:** Uma instrução SQL condicional em `JobRepository.resume` devolve a linha a `queued` (o mesmo caminho de `requeue_running`); a rota a expõe; o worker não muda. O `growth_cycle` passa a obter o número do ciclo por `cycle_id`, para que retomar não gaste um número novo. O painel ganha o botão no detalhe do job.

**Tech Stack:** Python 3 / FastAPI / psycopg (Postgres 18), JavaScript sem build no painel (`tools/painel/static`), pytest.

**Spec:** `docs/superpowers/specs/2026-12-07-retomar-job-design.md`

## Global Constraints

- Identificadores, docstrings e comentários em inglês; prosa de docs (`CLAUDE.md`, `docs/COMANDOS.md`) em português; textos do painel em português.
- Regra de camadas (`tests/test_dependency_rule.py`): `domain` só stdlib; `application` só `domain` + `shared`.
- Schema aditivo, sem migração: `CREATE TABLE IF NOT EXISTS` em `schema.sql`. A API nunca aplica o schema: **antes de reiniciar qualquer `acervo-api` neste código, `acervo infra start` com `ACERVO_VERSION`/`API_PORT` daquela versão.**
- Testes `live` só na instância descartável: `$env:ACERVO_VERSION='0.0.98'; python tools/test_instance.py up` antes, `python tools/test_instance.py down` e `Remove-Item Env:ACERVO_VERSION` depois. Nunca contra 1.0.1/1.1.0/1.1.1.
- A árvore tem mudanças não commitadas alheias a este plano: cada commit faz `git add` só dos arquivos da sua tarefa.
- Estados retomáveis: exatamente `failed` e `cancelled`.
- Nota gravada: `resumed after: <erro anterior>` (job `failed`; erro vazio vira `(no error recorded)`), `resumed after cancel` (job `cancelled`).

## Review Focus

1. Dois cliques / duas abas no mesmo job: o segundo recebe 409 e o job entra na fila uma vez só — `test_resume_twice_queues_once` (Task 1).
2. Retomar um job cancelado enquanto rodava (`cancel_requested = true`): a flag volta a `false`, senão `JobProgress.advance` o para no primeiro fragmento — `test_resume_clears_the_cancel_flag` (Task 1).
3. Retomar `queued`/`running`/`completed`: 409 com o estado no `detail`, nada muda — `test_resume_refuses_live_and_completed_jobs` (Task 2).
4. `growth_cycle` retomado: mesmo número de ciclo e mesmo orçamento (chave = id do job) — `test_resumed_cycle_keeps_its_number` (Task 3).
5. Processo com código anterior (sem a rota): o painel mostra o erro da API (404/405) em vez de fingir sucesso — verificação manual da Task 4, passo 3.

---

### Task 1: `JobRepository.resume`

**Files:**
- Modify: `src/domain/jobs/ports.py` (Protocol `JobStore`)
- Modify: `src/infrastructure/persistence/postgres/repositories/job_repository.py`
- Test: `tests/test_job_repository.py` (live)

**Interfaces:**
- Produces: `JobStore.resume(job_id: str) -> Job | None` — o job já `queued` se estava `failed`/`cancelled`; `None` se não existe ou está em outro estado.

- [ ] **Step 1: Write the failing tests** (mesmo estilo e fixture `repository` do arquivo)

```python
def test_resume_puts_a_failed_job_back_in_the_queue(repository):
    job_id = repository.enqueue("annotate", 2680, {"force": False})
    repository.claim_next()
    repository.finish(job_id, JobState.FAILED, error="Codex quota unavailable; 429")
    job = repository.resume(job_id)
    assert job.id == job_id and job.state == JobState.QUEUED
    assert job.params == {"force": False} and job.book_id == 2680
    assert job.error == "" and job.result is None
    assert job.started_at is None and job.finished_at is None
    assert job.notes[-1] == "resumed after: Codex quota unavailable; 429"

def test_resume_clears_the_cancel_flag(repository):
    job_id = repository.enqueue("annotate", 2680, {})
    repository.claim_next()
    repository.request_cancel(job_id)
    repository.finish(job_id, JobState.CANCELLED, error="cancelled")
    job = repository.resume(job_id)
    assert job.cancel_requested is False
    assert job.notes[-1] == "resumed after cancel"

def test_resume_twice_queues_once(repository):
    job_id = repository.enqueue("annotate", 2680, {})
    repository.claim_next()
    repository.finish(job_id, JobState.FAILED, error="x")
    assert repository.resume(job_id) is not None
    assert repository.resume(job_id) is None
    assert sum(1 for n in repository.get(job_id).notes if n.startswith("resumed")) == 1

def test_resume_refuses_other_states(repository):
    queued = repository.enqueue("annotate", 2680, {})
    assert repository.resume(queued) is None
    assert repository.resume("no-such-job") is None
```

- [ ] **Step 2: Run to verify they fail**

Run (instância 0.0.98 de pé): `python -m pytest -q -m live tests/test_job_repository.py -k resume`
Expected: FAIL com `AttributeError: 'JobRepository' object has no attribute 'resume'`

- [ ] **Step 3: Implement `resume(self, job_id: str) -> Job | None`**

Um `UPDATE job SET state = 'queued', cancel_requested = false, error = '', result = NULL, started_at = NULL, finished_at = NULL, notes = notes || jsonb_build_array(<nota>) WHERE id = %s AND state IN ('failed', 'cancelled') RETURNING {_COLUMNS}`. A nota é um `CASE` sobre o `state`/`error` **antigos** (o `SET` lê a linha antes da troca). A condição no `WHERE` é o que torna dois cliques seguros. Acrescentar a mesma assinatura ao Protocol `JobStore`, com docstring de uma linha.

- [ ] **Step 4: Run to verify they pass**

Run: `python -m pytest -q -m live tests/test_job_repository.py`
Expected: PASS (os testes antigos inclusive)

- [ ] **Step 5: Commit**

```bash
git add src/domain/jobs/ports.py src/infrastructure/persistence/postgres/repositories/job_repository.py tests/test_job_repository.py
git commit -m "feat(jobs): resume a failed or cancelled job in place"
```

### Task 2: `POST /jobs/{job_id}/resume`

**Files:**
- Modify: `src/presentation/api/routers/jobs.py`
- Modify: `openapi.json` (regenerado)
- Modify: `CLAUDE.md` (seção "Jobs"), `docs/COMANDOS.md` (referência dos endpoints de jobs)
- Test: `tests/test_api_jobs.py`

**Interfaces:**
- Consumes: `JobStore.resume(job_id) -> Job | None` (Task 1).
- Produces: `POST /jobs/{job_id}/resume` → 202 `{"job_id": str, "state": "queued", "events": "/jobs/{job_id}/events"}`; 404 `no job '<id>'`; 409 `job <id> is <state>; only failed or cancelled jobs resume`.

- [ ] **Step 1: Write the failing tests** — `FakeStore` ganha `resume(job_id)` (retorna o job com `state = QUEUED` se estava `failed`/`cancelled`, senão `None`) e registra as chamadas em `self.resumed`.

```python
def test_resume_requeues_a_failed_job(client, monkeypatch):
    store = FakeStore([_job("j1", JobState.FAILED)])
    _install(monkeypatch, store)
    r = client.post("/jobs/j1/resume")
    assert r.status_code == 202
    assert r.json() == {"job_id": "j1", "state": "queued", "events": "/jobs/j1/events"}
    assert store.resumed == ["j1"]

def test_resume_accepts_a_cancelled_job(client, monkeypatch):  # 202

@pytest.mark.parametrize("state", [JobState.QUEUED, JobState.RUNNING, JobState.COMPLETED])
def test_resume_refuses_live_and_completed_jobs(client, monkeypatch, state):
    store = FakeStore([_job("j1", state)])
    _install(monkeypatch, store)
    r = client.post("/jobs/j1/resume")
    assert r.status_code == 409 and state in r.json()["detail"]
    assert store.resumed == []

def test_resume_unknown_job_is_404(client, monkeypatch):  # 404, store.resumed == []

def test_resume_lost_race_is_409(client, monkeypatch):
    # get() vê FAILED, mas resume() devolve None (outro clique ganhou): 409
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m pytest -q tests/test_api_jobs.py -k resume`
Expected: FAIL com 404/405 na rota

- [ ] **Step 3: Implement `resume_job(request, job_id, response) -> dict`** em `routers/jobs.py`: `get` → 404; estado fora de `failed`/`cancelled` → 409; `store.resume(job_id)` `None` → 409 com o estado relido; senão `response.status_code = 202` e o corpo acima. Docstring: mesmo id, o trabalho é retomável como no `requeue_running`, e no `growth_cycle`/`tune_search` o id é a chave do orçamento, então o saldo continua.

- [ ] **Step 4: Regenerate `openapi.json` and run the API tests**

Run: `python -c "import json; from presentation.api.main import app; open('openapi.json','w',encoding='utf-8',newline='\n').write(json.dumps(app.openapi(), indent=2, ensure_ascii=False) + '\n')"` e depois `python -m pytest -q tests/test_api_jobs.py tests/test_openapi_contract.py`
Expected: PASS

- [ ] **Step 5: Docs** — em `CLAUDE.md`, "Jobs", depois do parágrafo do `DELETE`: um parágrafo sobre `POST /jobs/{id}/resume` (estados, mesmo id, flag zerada, nota, 409, posição na FIFO pela `created_at` original, `reindex`/`graph_rebuild` refazem do início). Em `docs/COMANDOS.md`, a linha da rota junto das outras de `/jobs`.

- [ ] **Step 6: Commit**

```bash
git add src/presentation/api/routers/jobs.py openapi.json tests/test_api_jobs.py CLAUDE.md docs/COMANDOS.md
git commit -m "feat(api): POST /jobs/{id}/resume"
```

### Task 3: o ciclo retomado mantém o número

**Files:**
- Modify: `src/infrastructure/persistence/postgres/schema.sql` (tabela nova, junto de `growth_state`)
- Modify: `src/domain/growth/ports.py` (Protocol do ledger)
- Modify: `src/infrastructure/persistence/postgres/repositories/growth_ledger_repository.py`
- Modify: `src/application/growth/run_cycle.py:83-86`
- Modify: `CLAUDE.md` ("Persisted data": 82 → 83 tabelas, 51 → 52 de dado, e a tabela nomeada)
- Test: `tests/test_run_cycle.py`, `tests/test_growth_ledger_live.py` (novo, live)

**Interfaces:**
- Produces: `GrowthLedger.cycle_number(cycle_id: str) -> int` — o número já dado a esse `cycle_id`; na primeira vez, `next_cycle()` e grava. Tabela `growth_cycle_number(cycle_id TEXT PRIMARY KEY, number INTEGER NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT now())`.
- `RunGrowthCycle.__call__`: `number = self.ledger.cycle_number(cycle_id) if cycle_id else self.ledger.next_cycle()`.

- [ ] **Step 1: Write the failing tests**

Em `tests/test_run_cycle.py`, os dois `FakeLedger` ganham `cycle_number` (dicionário `cycle_id → número`, chamando `next_cycle` na primeira vez):

```python
def test_resumed_cycle_keeps_its_number():
    # mesmo RunGrowthCycle montado como nos testes existentes, chamado duas vezes
    first = cycle(cycle_id="job-a")
    second = cycle(cycle_id="job-a")
    assert first["cycle"] == second["cycle"] == 7      # FakeLedger(cycles=6)
    assert cycle(cycle_id="job-b")["cycle"] == 8
```

Em `tests/test_growth_ledger_live.py` (`pytestmark = pytest.mark.live`, fixture `isolated_instance`):

```python
def test_cycle_number_is_stable_per_cycle_id(isolated_instance):
    ledger = GrowthLedgerRepository()
    a = ledger.cycle_number("resume-test-a")
    assert ledger.cycle_number("resume-test-a") == a
    assert ledger.cycle_number("resume-test-b") == a + 1
```

- [ ] **Step 2: Run to verify they fail**

Run: `python -m pytest -q tests/test_run_cycle.py -k resumed` e `python -m pytest -q -m live tests/test_growth_ledger_live.py`
Expected: FAIL (`cycle` 8 na segunda chamada; `AttributeError: cycle_number`)

- [ ] **Step 3: Implement** — tabela em `schema.sql`; `cycle_number` numa transação só: `SELECT number ... WHERE cycle_id = %s`, achou devolve; senão `UPDATE growth_state SET cycles = cycles + 1 ... RETURNING cycles` e `INSERT ... ON CONFLICT (cycle_id) DO NOTHING`, relendo o número gravado se o insert não entrou. Protocol e `run_cycle.py` como no bloco Interfaces. Ciclos antigos não ganham linha (não precisam).

- [ ] **Step 4: Provision and run**

Run: `acervo infra start` (com `ACERVO_VERSION=0.0.98`), depois `python -m pytest -q tests/test_run_cycle.py tests/test_dependency_rule.py` e `python -m pytest -q -m live tests/test_growth_ledger_live.py`
Expected: PASS

- [ ] **Step 5: Docs** — `CLAUDE.md`, "Persisted data": a contagem e `growth_cycle_number` na lista das tabelas do crescimento; uma linha em "Fase 2" (orçamento por ciclo): o número do ciclo é fixado por `cycle_id`, então um ciclo retomado continua com o seu número e o seu saldo.

- [ ] **Step 6: Commit**

```bash
git add src/infrastructure/persistence/postgres/schema.sql src/domain/growth/ports.py src/infrastructure/persistence/postgres/repositories/growth_ledger_repository.py src/application/growth/run_cycle.py tests/test_run_cycle.py tests/test_growth_ledger_live.py CLAUDE.md
git commit -m "feat(growth): a resumed cycle keeps its number"
```

### Task 4: botão Retomar no painel

**Files:**
- Modify: `tools/painel/static/jobs.js` (`renderJob`)

**Interfaces:**
- Consumes: `POST /jobs/{id}/resume` (Task 2); `confirmedMutation`, `toast`, `readOnly` (`lib.js`, já importados em `jobs.js`).

- [ ] **Step 1: Implement `resumeButton()`** ao lado de `cancelButton()` no cabeçalho: só com `job.state` em `failed`/`cancelled` e `!readOnly()`. Rótulo `Retomar job…`; em `reindex`/`graph_rebuild`, `Refazer job…` com a mensagem "Este job apaga antes de reconstruir: refaz do início." Mensagem padrão do diálogo: "Volta à fila com o mesmo id e continua de onde parou: o que já foi gravado não é refeito." Com `result?.ok`: `toast("Job de volta à fila.", "bom")`, `mode = "conectando"`, `lastFrame = null`, `poll()` e `connect()` — o `stop()` do estado terminal fechou o SSE, e o detalhe precisa voltar a segui-lo. Sem `ok`, o `confirmedMutation` já mostra o erro da API.

- [ ] **Step 2: Syntax check**

Run: `node --check tools/painel/static/jobs.js`
Expected: sem saída, código 0

- [ ] **Step 3: Manual verification** — numa API da 0.0.98 com o código deste branch (`$env:ACERVO_VERSION='0.0.98'; $env:API_PORT='8002'; acervo-api`) e o painel (`.venv/Scripts/python.exe tools/painel/serve.py --upstream http://127.0.0.1:8002`): enfileirar um `POST /admin/book-vectors/backfill` e cancelá-lo na fila; no detalhe dele, **Retomar job…** → o job volta `queued`, depois `completed`, com a nota `resumed after cancel`; o botão some num job `completed`. Apontar o painel para a 8001 (código anterior, sem a rota) e conferir que o clique mostra o erro, não sucesso.

- [ ] **Step 4: Commit**

```bash
git add tools/painel/static/jobs.js
git commit -m "feat(painel): Retomar job no detalhe de um job parado"
```

## Depois do plano (decisão do usuário)

Para a 1.1.1 (8001) e a 1.1.0 (8000) ganharem a rota: fila vazia, parar o processo pelo PID da porta, `acervo infra start` com as variáveis daquela versão (cria `growth_cycle_number`), subir de novo. Nenhuma task faz isso.
