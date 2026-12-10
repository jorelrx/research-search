# Retomar um job parado — design curto

Aprovado pelo usuário em 2026-12-07.

## Intenção

Um job que parou — cota do Codex esgotada (HTTP 429 → `LLMUsageLimitError`
→ `AnnotatorUnavailable`), cancelamento, outra falha — precisa poder ser
iniciado de novo **pelo painel do acervo** (`tools/painel`) e continuar de
onde parou, sem refazer o trabalho já gravado. Hoje não há como: o job fica
`failed`, e relançar exige montar à mão o `POST` da rota de origem (e o
`growth_mind` nem tem rota).

## Metas, não-metas, anti-metas

- **Meta:** um botão **Retomar** no detalhe do job, que devolve o próprio
  job à fila.
- **Não-meta:** retomar sozinho quando a cota voltar; retentativa
  automática; retomar job `completed`.
- **Anti-meta:** retomar que refaz trabalho pago (reanotar, rejulgar), ou
  que dá ao ciclo de crescimento um orçamento de LLM novo — isso seria
  "rodar de novo", não "continuar".

## Abordagens

1. **Devolver o mesmo job à fila (escolhida).** `failed`/`cancelled` →
   `queued`, mesmo id, mesmos `kind`/`book_id`/`params`. É o que
   `JobRepository.requeue_running` já faz num restart, e pelo mesmo motivo:
   o trabalho é retomável (`IngestBook._decide`, a identidade da anotação,
   a impressão dos pares da relação, `mind_phase`, `StoreBookVector.missing`).
   O id é a chave do orçamento e do diário do `growth_cycle` e do
   `tune_search` (`LlmBudget(..., cycle_id)`), então o ciclo retomado gasta
   só o saldo que sobrou e o diário continua no mesmo ciclo.
2. **Clonar num job novo** com os mesmos parâmetros. Guarda a linha da falha
   intacta, mas o ciclo ganharia `max_llm_calls` inteiro de novo e o diário
   ficaria partido em dois ids — contra a anti-meta. Descartada.
3. **Só no painel, re-POST da rota de origem por kind.** Sem mudança na API,
   mas não cobre `growth_mind`/`growth_followup`/`growth_cycle` com o mesmo
   id e duplica no JavaScript o mapa kind → rota. Descartada.

## O que se constrói

- **API:** `POST /jobs/{job_id}/resume` (`presentation/api/routers/jobs.py`).
  - 404 sem o job; **409** se o estado não for `failed` nem `cancelled`.
  - Na mesma instrução SQL (`JobRepository.resume`, condicionada ao estado,
    para dois cliques não retomarem duas vezes): `state = queued`,
    `cancel_requested = false` (senão `JobProgress.advance` para de novo no
    primeiro fragmento), `error`, `result`, `started_at`, `finished_at`
    limpos; a nota `resumed after: <erro anterior>` (ou `resumed after
    cancel`) acrescentada a `notes`.
  - Resposta 202 no formato do enqueue: `{"job_id", "state": "queued",
    "events"}`.
  - O worker não muda: `claim_next` pega o job pela FIFO de `created_at`, ou
    seja, **o retomado roda antes dos que entraram depois dele**. Aceito:
    é a mesma ordem de um `requeue_running`.
- **Ciclo retomado mantém o número.** Hoje `RunGrowthCycle` chama
  `ledger.next_cycle()` a cada execução, e um ciclo retomado viraria o
  "ciclo 6" e adiantaria a cadência do inventor (`invent_every`). O número
  é lido do que já foi gravado para aquele `cycle_id` quando existir. *Como
  guardar o número por `cycle_id` fica para o plano* (decisão do
  construtor; aditivo, sem migração).
- **Painel** (`tools/painel/static/jobs.js`): botão **Retomar** ao lado de
  Cancelar, só em `failed`/`cancelled` e fora de `readOnly()` (o proxy já
  recusa mutação numa versão somente leitura). Em `reindex` e
  `graph_rebuild`, que apagam antes de reconstruir, o botão diz **Refazer** e
  avisa "refaz do início". Depois do clique, o detalhe volta a seguir o job
  pelo SSE.
- **Testes:** a rota (estados, 409, 404, flag de cancelamento zerada, nota,
  corrida de dois cliques), o repositório (live, na instância descartável), o
  número do ciclo retomado, e o painel (`tests/test_painel_server.py`, se
  couber). `openapi.json` regenerado. `CLAUDE.md` ganha um parágrafo em
  "Jobs".

## Deixado ao construtor

- Onde guardar o número do ciclo por `cycle_id`.
- O texto exato das notas e dos rótulos do painel.
