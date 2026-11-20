# Mente de conhecimento — Fase 0: ganhos sem grafo — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduzir as falhas F2, F4 e F5 do forge com o que o acervo já tem — sem Neo4j e sem LLM nova — e fixar a medição de antes/depois que as fases seguintes vão usar.

**Architecture:** Duas mudanças no `research` (o `/search` passa a dizer quem fala e em que idioma; o princípio D1 entra no CLAUDE.md) e três no `forge-videos` (lê os campos novos, busca com rerank e texto inteiro, limpa queries degeneradas). Uma ferramenta de medição roda só a etapa `research` do forge sobre temas de controle.

**Tech Stack:** Python 3.12, FastAPI/pydantic (research), LangGraph/pydantic/httpx (forge), pytest nos dois.

**Spec:** `docs/superpowers/specs/2026-11-20-mente-de-conhecimento-design.md` (seções 3, 7 "Fase 0" e 9)

## Global Constraints

- `research`: nenhuma LLM durante a busca, e nada gravado sem trecho literal conferido (D1).
- `research`: identificadores, docstrings e comentários em inglês; prosa de docs em português.
- `forge-videos` (`C:\dev\forge-videos`): código e comentários em português, como já é; `uv run pytest` verde ao fim de cada tarefa.
- O forge continua tratando só a passagem como evidência; nenhum campo novo vira fonte.
- Nenhum teste chama gutendex.com/gutenberg.org (research) nem rede (forge, `MockTransport`).

## Review Focus

- Acervo antigo (porta 8000, código anterior) sem os campos novos: o forge não pode quebrar — `voice`/`role`/`language` opcionais com default.
- Query que vira vazia depois da limpeza: some da lista, nunca vai como `q=""` ao acervo (422).
- Handoff `verificar` cuja alegação é só a citação entre colchetes: a limpeza não pode devolver string vazia — cai na alegação original.
- `excerpt=0` em passagens enormes (fragmento-índice de 38 mil palavras, livro 36520): o prompt do juiz continua cortando em 200 caracteres; só a síntese recebe o texto inteiro.
- Rerank ligado e o primeiro request pagando ~20 s de carga do cross-encoder: o timeout do cliente do forge (30 s) não pode estourar.

---

### Task 1: `/search` diz quem fala, o papel e o idioma

**Files:**
- Modify: `src/presentation/api/schemas/search.py` (`PassageOut`)
- Modify: `src/presentation/api/routers/search.py` (`_to_out`)
- Modify: `openapi.json`
- Modify: `CLAUDE.md` (princípio D1)
- Test: `tests/test_api_search.py`

**Interfaces:**
- Produces: `PassageOut.voice: str`, `PassageOut.role: str`, `PassageOut.language: str` — sempre presentes, copiados de `passage.fragment.voice/role/language` (já hidratados por `PassageHydrationRepository`).

- [ ] **Step 1: Write the failing test** — `test_a_passage_says_who_speaks_its_role_and_language` em `tests/test_api_search.py`: com o `_passage()` existente (ajustar o `Fragment` para `voice="editor"`, `role="preface"`, `language="de"`), `GET /search?q=x` devolve `passages[0]["voice"] == "editor"`, `["role"] == "preface"`, `["language"] == "de"`.
- [ ] **Step 2: Run** `python -m pytest tests/test_api_search.py -q` — Expected: FAIL com `KeyError: 'voice'`.
- [ ] **Step 3: Implement** os três campos em `PassageOut` (com `Field(description=...)`: `voice` explica que é por divisão, não por frase) e em `_to_out`.
- [ ] **Step 4: Run** `python -m pytest -q` — Expected: PASS, suíte inteira.
- [ ] **Step 5: Regenerate** `openapi.json`:
  `python -c "import json,sys; sys.path.insert(0,'src'); from presentation.api.main import app; open('openapi.json','w',encoding='utf-8').write(json.dumps(app.openapi(), ensure_ascii=False, indent=2)+'\n')"`
- [ ] **Step 6: CLAUDE.md** — no Overview, troque "No LLM is involved anywhere in the acervo itself…" pelo princípio D1 (inglês, uma frase: *no LLM during search, and nothing an LLM produced is stored unless a literal quote from the fragment was verified by code*), apontando para o spec.
- [ ] **Step 7: Commit** — `feat: search exposes voice, role and language per passage`

### Task 2: forge lê os campos novos e busca com contexto

Repositório: `C:\dev\forge-videos`.

**Files:**
- Modify: `src/forge/services/acervo.py` (`Passagem`, `Acervo.buscar`)
- Modify: `src/forge/agents/research.py` (`colher_por_query`, `_fmt_passagens`, `_fmt_passagens_curtas`)
- Modify: `src/forge/infrastructure/config.py`
- Test: `tests/agents/test_research.py`, `tests/services/` (onde estiverem os testes do cliente)

**Interfaces:**
- Consumes: `voice`, `role`, `language` da Task 1.
- Produces: `Passagem.voice: str = ""`, `Passagem.role: str = ""`, `Passagem.language: str = ""`; settings `acervo_rerank: bool = True`, `acervo_excerpt: int = 0`; `colher_por_query(acervo, queries, *, top=8, rerank=True, excerpt=0)`.

- [ ] **Step 1: Write the failing tests**
  - `test_passagem_aceita_resposta_sem_os_campos_novos`: `Passagem(**{path, book_id, book_title, text})` tem `voice == ""`.
  - `test_colher_pede_rerank_e_texto_inteiro`: um `MockTransport` registra os params; `colher_por_query(acervo, ["q"])` envia `rerank=true` e `excerpt=0`.
  - `test_sintese_mostra_quem_fala`: `_fmt_passagens([p])` com `voice="editor"` contém `voz: editor`; com `voice=""` não contém `voz:`.
- [ ] **Step 2: Run** `uv run pytest tests/agents/test_research.py -q` — Expected: FAIL.
- [ ] **Step 3: Implement.** `Acervo.buscar` já aceita `excerpt` e `rerank`; `colher_por_query` passa os dois a partir dos settings (`acervo_rerank`, `acervo_excerpt`, env `FORGE_ACERVO_RERANK`, `FORGE_ACERVO_EXCERPT`). `_fmt_passagens` acrescenta ` — voz: <voice>` na linha do título quando `voice` não é vazio e não é `author`. `_fmt_passagens_curtas` (juiz) continua cortando em 200 caracteres.
- [ ] **Step 4: Timeout** — o cliente `Acervo` passa a usar `timeout=90.0` por padrão: a primeira busca com rerank carrega o cross-encoder (~20 s) e cada query paga ~3x a latência.
- [ ] **Step 5: Run** `uv run pytest -q` — Expected: PASS.
- [ ] **Step 6: Commit** — `feat(research): buscar com rerank e texto inteiro, e mostrar a voz da passagem`

### Task 3: forge descarta queries degeneradas e limpa a alegação do handoff

Repositório: `C:\dev\forge-videos`.

**Files:**
- Modify: `src/forge/agents/research.py` (`_parse_queries`, `formular_queries`)
- Test: `tests/agents/test_research.py`

**Interfaces:**
- Produces: `_query_util(q: str) -> bool` (≥ 3 palavras e não está em `{"nenhuma", "nenhum", "none", "n/a"}`, comparação sem acento e minúscula); `_alegacao_para_query(pedido: str) -> str`.

- [ ] **Step 1: Write the failing tests**
  - `test_parse_queries_descarta_degeneradas`: `_parse_queries("Nenhuma\nok\na vontade obstruída diante do esforço")` → `["a vontade obstruída diante do esforço"]`.
  - `test_alegacao_vira_query_curta`: `_alegacao_para_query("Confirmado: Kierkegaard afirma que a angústia não precisa destruir a ação. [Kierkegaard, The Concept of Anxiety, 1844]")` → `"Kierkegaard afirma que a angústia não precisa destruir a ação"`.
  - `test_alegacao_so_com_citacao_cai_no_original`: `_alegacao_para_query("[Kierkegaard, 1844]")` → `"[Kierkegaard, 1844]"`.
  - `test_formular_queries_sem_nenhuma_util_usa_o_pedido`: modelo falso devolve `"Nenhuma"`; com `pedido` dado, `formular_queries` devolve `[_alegacao_para_query(pedido)]`; sem `pedido`, devolve `[tema]`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.** `_alegacao_para_query` remove prefixo `^(Confirmado|Refutado|Verificar|Conferir)\s*:\s*`, colchetes finais `\[[^\]]*\]\s*$` e pontuação final; vazio → original. `_parse_queries` filtra por `_query_util`. `formular_queries` aplica o fallback quando a lista sai vazia.
- [ ] **Step 4: Run** `uv run pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** — `fix(research): descartar queries degeneradas e limpar a alegação do handoff`

### Task 4: medição de controle da etapa de pesquisa

Repositório: `C:\dev\forge-videos`. **Ordem de execução: Task 1 → Task 4 (até
o Step 5 "antes") → Tasks 2 e 3 → Task 4 Step 5 "depois".** A linha de base só
existe se for medida antes das mudanças do forge.

**Files:**
- Create: `scripts/medir_pesquisa.py`
- Create: `docs/medicoes/temas-controle.txt` (os 5 temas, um por linha)
- Test: `tests/scripts/test_medir_pesquisa.py`

**Interfaces:**
- Consumes: `forge.agents.research.pesquisar`, `Settings`, `build_model`/equivalente já usado pelo CLI.
- Produces: `medir(temas: list[str], *, model, acervo, settings) -> list[dict]`, cada dict com `tema`, `queries`, `degeneradas`, `pool`, `aprovadas`, `lacunas`, `vozes` (contagem por `voice` entre as aprovadas); CLI `uv run python scripts/medir_pesquisa.py --saida <arquivo.jsonl> [--acervo-url URL]`.

Temas de controle (dos 56 registros ruins): "O que significa procrastinar?", "Como lidar com aquilo que não controlamos", "O paradoxo da escolha", "Por que descansar dá culpa quando você não está sendo útil?", "O medo de errar paralisa a criatividade".

- [ ] **Step 1: Write the failing test** — `test_medir_conta_por_tema`: com modelo falso (queries fixas, juiz aprova o índice 0) e acervo falso (2 passagens por query, uma com `voice="editor"`), `medir(["t"], ...)` devolve um dict com `pool == 2`, `aprovadas == 1`, `degeneradas == 0`, `vozes == {"author": 1}`.
- [ ] **Step 2: Run** — Expected: FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement** `medir` chamando `pesquisar` com `run_dir=None`; o CLI grava uma linha JSONL por tema e imprime um resumo.
- [ ] **Step 4: Run** `uv run pytest tests/scripts -q` — Expected: PASS.
- [ ] **Step 5: Medir** — rodar contra o acervo 1.0 (porta 8000) agora, gravando `docs/medicoes/fase0-antes.jsonl`; depois das Tasks 2–3, de novo em `docs/medicoes/fase0-depois.jsonl`. O resumo compara `degeneradas`, `aprovadas/pool` e `lacunas` por tema.
- [ ] **Step 6: Commit** — `feat(scripts): medição de controle da etapa de pesquisa`

---

**Fora desta fase (decidido):** corrigir a voz do 60333 por regra de divisão — a mistura autor/organizador acontece dentro da mesma divisão, e quem resolve é `Claim.speaker` na Fase 2. As fases 1–5 terão cada uma o seu plano em `docs/superpowers/plans/`.
