# Realimentação do forge no currículo do agente — design

**Data:** 2026-11-20
**Estado:** rascunho, aguardando revisão
**Escopo:** `tools/agent/` (principal) e um ajuste pequeno no `forge-videos`.
Nada em `src/` muda — o acervo continua sem LLM.

## 1. O problema

O ciclo de aprimoramento contínuo está **aberto**. Três produtores escrevem
lacunas, nenhum consumidor as lê como trabalho a fazer:

| produtor | o que grava | onde |
|---|---|---|
| `forge` (`services/lacunas.py`) | rejeição do juiz de relevância: pergunta | `dados/unanswered_questions.txt` |
| `forge` | evidência completa de todo caso (busca vazia + rejeição) | `dados/respostas_ruins.jsonl` |
| API (`routers/search.py`) | busca sem nenhuma passagem | `dados/unanswered_questions.txt` |
| agente (`Toolbox._log_unanswered`) | pergunta desistida após `MAX_CYCLES` | `dados/unanswered_questions.txt` |

O agente lê `unanswered_questions.txt` só para não duplicar a própria escrita.
O currículo dele (`state.db`, tabela `question`) nasce exclusivamente de
perguntas que o modelo inventa. Medido em 2026-11-20:

- `unanswered_questions.txt`: 79 linhas, quase todas em francês, de uma rodada
  antiga do próprio agente.
- `respostas_ruins.jsonl`: 56 registros do forge. Concentração por tema:
  "O que é a ética?" 19, "O que significa procrastinar?" 8, "Como lidar com
  aquilo que não controlamos" 6, "O paradoxo da escolha" 6.
- `state.db`: 0 perguntas, 0 sondagens, 1 episódio.

A demanda real do canal está registrada e não move nada.

### 1.1 Defeito encontrado no caminho

Uma pergunta desistida (10 ciclos sem `answered`) é escrita em
`unanswered_questions.txt`, mas **continua aberta** em `state.db`:
`State.open_questions` só exclui quem tem um `probe` `answered`. Como
`run_episode` designa a aberta **mais antiga**, o próximo episódio pega a mesma
pergunta, o contador de ciclos (em memória no `Toolbox`) zera, e o agente gasta
mais 10 ciclos nela — para sempre. Precisa ser corrigido antes de qualquer
importação, senão uma pergunta difícil do forge trava a fila inteira.

## 2. Não-objetivos

- Não ler `unanswered_questions.txt` como fonte de currículo. Ele mistura três
  produtores sem marcar a origem, e inclui as desistências do próprio agente —
  importá-las de volta recria o laço infinito de 1.1 por outro caminho. O
  arquivo continua sendo o que é: registro para leitura humana.
- Não mudar o juiz de relevância do forge nem o formato de
  `respostas_ruins.jsonl` além do acréscimo de campos (seção 6).
- Não automatizar a escrita do gabarito. Um `contains` precisa ser literal
  verificado; o agente propõe, uma pessoa aceita.

## 3. Fase 1 — fechar o laço de desistência (pré-requisito)

`question` ganha `written_off_at TEXT NULL`. Quando `Toolbox._record` chega a
`MAX_CYCLES`, além de `_log_unanswered`, chama `State.write_off(question_id)`.
`open_questions` passa a excluir `written_off_at IS NOT NULL`.

Migração: `State.__init__` roda `PRAGMA table_info(question)` e faz
`ALTER TABLE ... ADD COLUMN` para cada coluna nova ausente. `CREATE TABLE IF
NOT EXISTS` sozinho não adiciona coluna a um `state.db` existente.

Uma pergunta desistida volta à fila só por reabertura explícita (seção 5.3):
um livro novo entrou e pode respondê-la.

Teste: roteirizar 11 `record`s não-`answered` na pergunta do episódio e
verificar que `open_questions()` não a devolve mais.

## 4. Fase 2 — importar a demanda do forge

### 4.1 Fonte

Só `respostas_ruins.jsonl`. É o único arquivo com origem inequívoca (só o forge
escreve nele), e já cobre os dois casos do forge: busca vazia e rejeição do
juiz.

### 4.2 Esquema

`question` ganha:

| coluna | tipo | significado |
|---|---|---|
| `source` | `TEXT NOT NULL DEFAULT 'agent'` | `agent` ou `forge` |
| `theme` | `TEXT NOT NULL DEFAULT ''` | `tema` do registro do forge |
| `demand` | `INTEGER NOT NULL DEFAULT 0` | quantas vezes o forge bateu nessa lacuna |
| `evidence_json` | `TEXT NOT NULL DEFAULT ''` | último `motivo` + paths/títulos das passagens rejeitadas |

Tabela nova `import_cursor (source TEXT PRIMARY KEY, offset INTEGER, mtime TEXT)`:
a importação é incremental por byte offset. Se o arquivo encolher (truncado ou
rotacionado), o offset volta a zero — a deduplicação por texto torna a
releitura inofensiva.

### 4.3 Comando

`python -m tools.agent import-forge [--file dados/respostas_ruins.jsonl]`

Para cada registro novo:

1. Normaliza `query` como `_normalised` já faz (espaços colapsados, caixa).
2. Pergunta já existe (`find_question`, comparação normalizada): `demand += 1`,
   atualiza `evidence_json`. Se estava `written_off`, **não** reabre — só a
   seção 5.3 reabre.
3. Não existe: `add_question(text, language, kind)` com `source='forge'`,
   `theme=tema`, `demand=1`. `language` vem de detecção simples (as queries do
   forge são em inglês ou alemão, a língua dos livros; o tema é português).
   `kind='forge_gap'`.
4. Linha que não parseia como JSON: conta e pula, nunca aborta.

Também roda automaticamente no início de cada episódio (`run_forever`, antes
de `start_episode`), para o daemon não depender de alguém lembrar do comando.

### 4.4 Prioridade

`open_questions` troca `ORDER BY q.id ASC` por:

```sql
ORDER BY (q.source = 'forge') DESC, q.demand DESC, q.id ASC
```

Demanda real do canal primeiro, a mais frequente na frente; as perguntas que o
agente inventa só correm quando a fila do forge esvazia. O digest mostra
`source`, `theme` e `demand` da pergunta designada, e o `evidence_json` —
saber quais livros já voltaram e foram rejeitados poupa ao modelo um `discover`
que traria os mesmos.

### 4.5 Agrupar por tema, não por query

19 registros de "O que é a ética?" são queries diferentes do mesmo tema. Se
cada uma vira um episódio de até 10 ciclos, o agente ingere para a mesma
lacuna 19 vezes. Regra: ao designar uma pergunta `forge`, o digest lista as
outras abertas do **mesmo `theme`** como uma frente só; um `answered` em
qualquer uma delas dispara uma re-sondagem barata (só `search` + `record`, sem
ciclo) das irmãs no episódio seguinte.

## 5. Fase 3 — diagnóstico antes de ingerir, e lacuna que fecha

### 5.1 Dois tipos de lacuna

Para o forge, "o juiz rejeitou" tem duas causas com consertos opostos:

- **Falta de livro:** nenhum livro do acervo trata do assunto. Conserto:
  `discover` → `ingest`.
- **Falta de ranking:** o livro certo já está lá, a passagem certa não subiu.
  Conserto: gabarito + `tools/evaluate.py`. Ingerir mais livros piora, porque
  dilui o ranking.

### 5.2 Novo veredito `misranked`

`_VERDICTS` ganha `misranked`: o agente achou a resposta no acervo por um
caminho que a busca padrão não devolveu (`search_books` → `search(book=id)`,
ou `get_fragment` vizinho). Exige `top1_path` apontando para a passagem que
responde.

Efeitos:

- Conta como resolvida para o currículo (sai de `open_questions`): ingerir
  não é o conserto.
- Anexa `{query, path, book_id, theme, at}` a `dados/agent/gold_candidates.jsonl`.
  Uma pessoa revisa e transforma em entrada `thematic_cross` /
  `thematic_native` em `tests/gold/books/<id>.json`, com `paths` como
  expectativa. O agente nunca escreve no gabarito.

O `SYSTEM_PROMPT` ganha um passo antes do 4 atual: com veredito `weak`, tentar
`search_books` pelo assunto antes de `discover`.

### 5.3 Lacuna que fecha

Quando um job de ingest do agente completa, o `Toolbox` enfileira (em
`state.db`, tabela `resweep (question_id, after_book_id)`) todas as perguntas
`written_off` e as abertas do mesmo `theme`. O episódio seguinte começa por
uma varredura sem LLM: `search` em cada uma, e o modelo só decide `record`.
Uma `written_off` que agora sai `answered` é reaberta e fechada no mesmo
passo.

Isso é o que transforma o arquivo que só cresce numa fila que esvazia.

## 6. Ajuste no forge (`forge-videos`)

`services/lacunas.py`, `_anexar_evidencia`: acrescentar ao registro

- `run_id` — para o relatório ligar lacuna a roteiro;
- `eixo` — já está no estado (`plan` classifica); permite priorizar o eixo do
  canal com menos cobertura;
- `tipo`: `"busca_vazia"` ou `"juiz_rejeitou"` — hoje só o `motivo` em prosa
  diferencia, e o importador precisaria adivinhar.

Campos novos só; o importador trata os ausentes (registros antigos) como `''`.

### 6.1 Semeadura proativa pelos eixos

`forge temas` já relata eixos sem candidato sustentado. Um subcomando
`forge temas --exportar-lacunas` grava esses eixos, mais as obras citadas em
`skills/conquistas-cosmicas/references/<eixo>.md`, como registros
`tipo: "eixo_descoberto"` no mesmo `respostas_ruins.jsonl`. O importador os
trata como perguntas `forge` de `demand` 1: o agente busca o livro **antes**
de um roteiro precisar dele.

## 7. Fase 4 — proteção de qualidade e GPU

### 7.1 Por livro ingerido pelo agente

Ao `completed` de um ingest, fora do LLM:

1. `GET /books/{id}` — `dense` tem que ser `ok`; `DEAD`/`corrupt` habilita
   `delete_book` (regra que já existe).
2. `python tools/generate_gold.py <id>` — o livro não fica sem cobertura de
   gabarito (`no gold coverage`).
3. Periodicamente (a cada N livros, não a cada um — minutos de BGE-M3):
   `python tools/evaluate.py`. A tabela de degradação não pode piorar; se
   piorar, o daemon para (escreve `dados/agent/STOP`) e deixa a decisão a uma
   pessoa.

### 7.2 GPU compartilhada

A RX 580 não comporta o modelo do agente e o do forge juntos, e o
`output/.gpu.lock` do forge é o árbitro. Recomendação: o agente toma esse
mesmo lock (`filelock`, caminho em `AGENT_GPU_LOCK`) **por episódio**, não
pelo daemon inteiro, com timeout zero — ocupado, dorme e tenta de novo. Assim
um `forge roteiro` nunca espera mais que um episódio.

Questão aberta: o broker grava um `GPUState` (`recurso`, `pid`) e descarrega
o residente ao trocar. Se o agente só tomar o lock sem gravar o estado, o
forge pode achar que o LLM dele ainda está carregado quando o LM Studio tem o
modelo do agente. Decidir entre (a) o agente gravar `GPUState` com
`recurso: "llm"` e o forge sempre recarregar o próprio modelo, ou (b) o
broker ganhar um recurso `agente`. (b) é mais honesto e custa uma mudança no
forge.

## 8. Métricas — `python -m tools.agent report`

Acrescentar ao relatório:

- perguntas `forge` abertas / respondidas / `misranked` / desistidas, por
  `theme` e por `eixo`;
- lacunas fechadas por semana (primeiro `answered` de pergunta `forge`);
- livros ingeridos por lacuna fechada (eficiência);
- candidatos de gabarito pendentes de revisão.

E do lado do forge, por run: taxa de rejeição do juiz (`juiz_rejeitou` /
queries). Se a taxa não cai ao longo das semanas, o agente está girando em
falso — que é a pergunta que a spec de 2026-09-01 deixou em aberto.

## 9. Ordem de entrega

1. Fase 1 (desistência fecha) — pequena, destrava o resto.
2. Fase 2 (importação + prioridade) e o ajuste do forge da seção 6.
3. Fase 3 (`misranked`, resweep).
4. Fase 4 e seção 6.1, depois de uma semana de métricas mostrando que 1–3
   convergem.

Cada fase com testes do `llm` roteirizado, como os de `tools/agent` já fazem;
nenhuma chama LM Studio nem a API real.
