# Crescimento autônomo do acervo — design

**Data:** 2026-11-28
**Estado:** rascunho, aguardando revisão
**Escopo:** `research` (principal) e um ajuste pequeno no `forge-videos`
(seção 8). Acervo alvo: **1.1.0**.

## 1. Intenção

O acervo deve **crescer e se aprimorar sozinho**, para que `GET /search`
responda da melhor forma possível à pergunta feita — por qualquer cliente,
sobre qualquer tema. Hoje o ciclo está aberto: lacunas são registradas
(`dados/unanswered_questions.txt`, 139 linhas; `dados/respostas_ruins.jsonl`,
78 registros em ~12 temas) e nada as consome como trabalho. E os parâmetros da
busca são "uma propriedade do corpus, não uma constante" (comentário de
`weights` em `settings.py`), mas só mudam quando alguém re-mede à mão.

Dois movimentos, um laço só:

1. **Crescer:** perceber que a busca respondeu mal e trazer o livro que falta;
   sem demanda, trazer um livro novo mesmo assim, para a base nunca parar.
2. **Ajustar:** quando o livro não resolveu, procurar outra forma de melhorar a
   resposta — parâmetros da busca, gabarito, anotação, conceitos — e, quando a
   melhoria exige código, registrá-la para o usuário decidir.

## 2. Decisões do usuário (como foram tomadas)

- **Autonomia total.** Nenhuma aprovação humana por livro.
- **Acervo 1.1.0.** O crescimento acontece nele, e o forge passa a ler o 1.1.0
  (onde vivem conceitos, afirmações e relações). O 1.0.1 fica como está.
- **Livro nunca é apagado.** "Não existe livro ruim." Se um livro não melhorou
  a resposta, ou piorou o gabarito, ele fica e o sistema busca outra forma de
  melhorar.
- **Limite: 1 livro por dia** por iniciativa própria, **alterável** pelo
  usuário. Livro pedido pelo usuário **não conta** no limite.
- **Tema não importa.** O critério é a qualidade da resposta de `/search`.
- **Demanda vem das requisições à API.** Detecção: **(A) o cliente avisa**
  que a busca não serviu, **com (B) um juiz LLM numa amostra** das demais
  buscas como complemento.
- **Sem demanda, escolha do livro por (1) citações** — autores que o acervo
  cita e não tem — **e (3) perguntas inventadas.**
- **Melhoria que exige código vira registro** que o usuário vê e decide se
  aplica. O sistema nunca altera código.
- **Abordagem 1:** sequência fixa de passos, em jobs, dentro da API.
- **O 1.1.0 vira produção** (como foi o 1.0.1); o desenvolvimento passa para
  uma versão nova, e uma versão nova reingere automaticamente a lista de
  livros da anterior (6.13).
- **Cota: o juiz primeiro.** A anotação, os conceitos e as relações de um livro
  novo usam o que sobrar e terminam nos dias seguintes (6.11).
- **LLM selecionável:** LM Studio, Claude ou Codex.

## 3. Objetivos, não-objetivos, anti-objetivos

**Objetivos**
- Toda busca fica registrada; toda busca avisada ou julgada ruim vira lacuna.
- Um ciclo diário que, sem ninguém, fecha lacunas ou deixa registrado por que
  não conseguiu.
- O acervo cresce pelo menos um livro por dia útil de ciclo (dentro do limite).
- Os parâmetros da busca acompanham o corpus, com cada troca medida, registrada
  e reversível.

**Não-objetivos**
- Não altera código, nem abre PR. Propõe.
- Não remove livro (decisão do usuário). `DELETE /books/{id}` continua
  existindo para uso manual.
- Não muda a regra D1: a busca nunca chama modelo, e nada que um LLM produziu
  vira conhecimento gravado sem citação literal conferida. O veredito do juiz é
  **medida**, não conhecimento: pode ser gravado.
- Não substitui os harnesses (`tools/evaluate.py` etc.) nem o gabarito escrito
  à mão; reutiliza a lógica deles.
- Não grava pontes de vocabulário geradas por LLM ("procrastinar ≈ *obstructed
  will*") — fere a D1. O abismo de vocabulário é atacado pela rota por
  conceito, que já é ancorada.

**Anti-objetivos** (funcionaria tecnicamente e ainda assim seria fracasso)
- Gastar a cota da assinatura inteira numa noite.
- Repetir para sempre a mesma lacuna impossível (o defeito 1.1 do spec de
  realimentação: a pergunta desistida que volta a ser a mais antiga).
- "Melhorar" a busca em cima do ruído do gabarito — trocar parâmetros a cada
  dia por diferenças dentro da margem (±4,3 pp com 109 perguntas).
- Uma troca de configuração que melhora a lacuna do dia e piora o resto sem
  ninguém ver.

## 4. Restrições

- **D1** (acima). LLM só em jobs, via `chat_model()`.
- **Worker serial.** `JobWorker` roda um job por vez; os jobs novos entram na
  mesma fila e competem com ingestão e anotação.
- **Worker lock.** Só o processo que segura o advisory lock da versão roda o
  relógio do ciclo (seção 6.1); um standby não agenda nada.
- **Camadas.** `domain/growth` só stdlib; `application/growth` sem
  `infrastructure`; adaptadores em `infrastructure`; ligação em
  `presentation/container.py`. `tests/test_dependency_rule.py` vale.
- **Nenhum teste chama gutendex.com/gutenberg.org** (fixture
  `no_external_calls`).
- **Testes live que escrevem** rodam na instância `0.0.98`
  (`tools/test_instance.py`), nunca na 1.1.0.
- **Sem migração.** Tabelas novas são aditivas no `schema.sql`;
  `schema_version` fica `'5.0'` a menos que o construtor ache necessário subir.
- **`openapi.json`** é versionado: regenerar e atualizar
  `tests/test_openapi_contract.py`.
- **Cota.** Falha de LLM é tipada, sem retry que gaste cota
  (`LLMAuthError`, `LLMUsageLimitError` param o job com progresso gravado —
  mesma semântica da anotação).

## 5. Abordagens consideradas

1. **Sequência fixa de passos dentro da API** *(escolhida)*. Jobs novos no
   `JobWorker`, relógio no lifespan, LLM só em pontos fixos. A favor: cada
   passo é testável e medível, retoma pela tabela `job`, usa modelo forte, e o
   ajuste roda dentro do processo contra o `SearchAcervo` real (como
   `tools/evaluate.py` mede). Contra: worker serial; `src/` cresce.
2. **Evoluir `tools/agent`** (agente livre, LM Studio, por HTTP). Já tem
   currículo e desistência. Contra: modelo de 9B fraco para julgar; laço livre
   é onde o próprio spec do agente teme girar em falso; o ajuste da busca não
   se faz por HTTP; estado num sqlite à parte; mais um processo sempre de pé.
3. **Híbrido** (medida na API, decisão no agente). Dois estados, dois
   processos, e o ponto fraco da 2 justo na decisão que mais importa.

Escolhida a 1 porque é a única em que "melhorou?" se responde com medida,
retomada e testes — como o resto do projeto.

`tools/agent/` não é removido nem migrado por este trabalho.

## 6. Desenho

### 6.1 O relógio e o ciclo diário

`GrowthClock` (thread do lifespan, `presentation/api`), ligado **só** quando o
processo pegou o worker lock. A cada minuto: se não existe `growth_run` do dia
(fuso local) e já passou `growth.daily_at` (padrão `03:00`), enfileira um job
`growth_cycle`. Restart no meio do dia não duplica: a existência do
`growth_run` do dia é a trava. `growth.enabled=false` desliga o relógio.

O job `growth_cycle` (`application/growth/run_cycle.py`, `RunGrowthCycle`)
executa, em ordem, com etapas reportadas pelo `ProgressReporter`:

1. `1/6 judge sample` — julga a amostra do dia (6.3).
2. `2/6 group gaps` — agrupa lacunas novas (6.4).
3. `3/6 diagnose` — classifica cada lacuna aberta em `missing` ou `misranked`
   (6.5).
4. `4/6 grow` — escolhe e ingere no máximo `growth.daily_limit` livros (6.6,
   6.7).
5. `5/6 tune` — tenta ajustes sem código para as lacunas que continuam
   abertas (6.8).
6. `6/6 close and propose` — rejulga as lacunas tocadas, fecha as que
   passaram, escreve propostas de código (6.9) e o diário (6.11).

A ingestão do livro **não roda dentro** do `growth_cycle`: o ciclo enfileira um
job `ingest` normal (com `params.origin = 'growth'`) e um job
`growth_followup` dependente, que roda depois do ingest terminar e executa os
passos 5–6 para as lacunas daquele livro. Assim a ingestão continua sendo o
mesmo caminho de 7 etapas, com cancelamento e retomada que já existem.
*Como o `growth_followup` espera o ingest* (encadeamento na tabela `job`, ou o
próprio `growth_cycle` do dia seguinte fazer o passo 5–6) **fica ao
construtor**; a regra é: nenhum passo roda contra um livro cuja ingestão não
terminou `completed`.

### 6.2 Registro de buscas e aviso do cliente

**Registro.** `GET /search` passa a gravar toda busca em `search_log`
(Postgres): `id`, `ts`, `q`, parâmetros (strategy, filtros, top, rerank),
`config_version` da busca (6.8), os `(book_id, path, rank, score)` devolvidos,
`took_ms`, `status` (200/503). A escrita **não pode** atrasar nem derrubar a
busca: falha de escrita vira log, nunca erro (mesma postura de
`log_unanswered`). A resposta de `/search` ganha `search_id`.
`dados/unanswered_questions.txt` continua sendo escrito como hoje.

**Aviso.** `POST /search/{search_id}/feedback` com
`{"verdict": "useless" | "partial" | "useful", "reason": str?, "paths":
[str]?}` — `paths` diz quais passagens o cliente aproveitou, se alguma. Grava
em `search_feedback`. `useless` e `partial` viram candidatos a lacuna; `useful`
é sinal positivo, usado no fechamento (6.5) e como pergunta de regressão
(6.8). 404 se o `search_id` não existe. Sem autenticação, como o resto da API.

### 6.3 Juiz por amostra

Por ciclo, sorteia até `growth.judge_sample` (padrão 20) buscas das últimas
24 h **sem aviso do cliente**, uma por pergunta normalizada, e manda ao
`RelevanceJudge` (porta em `domain/growth/ports.py`; adaptador
`LLMRelevanceJudge` em `infrastructure/growth`, prompt versionado `j1`):
pergunta + texto integral das passagens devolvidas, resposta por passagem
`relevant | partial | irrelevant` + veredito da busca `served | partial |
unserved`. Grava em `search_judgement` (`search_id`, `prompt_version`,
`provider`, `model`, veredito, vereditos por passagem). Nunca julga a mesma
busca duas vezes na mesma versão do prompt.

`unserved` e `partial` viram candidatos a lacuna, como o aviso do cliente.
Quando os dois existem para uma busca, **o aviso do cliente vence**.

**Critério do juiz** *(decisão do Claude, a partir de "responder da melhor
forma possível a pergunta feita")*: uma passagem é `relevant` quando ajuda a
responder **o que foi perguntado**, não só quando trata do tema. Para uma
pergunta aberta ("O que é a ética?"), é a que discute o assunto. Para uma
verificação de afirmação, como as do forge ("Confirmado: Kierkegaard afirma
que … [Kierkegaard, The Concept of Anxiety, 1844]"), é a que **sustenta ou
refuta a afirmação**; passagem do mesmo tema que não decide nada é `partial`.
Consequência para 6.6: quando a pergunta nomeia uma obra, o `Librarian`
procura essa obra primeiro.

**Fila herdada** *(decisão do Claude)*: na primeira execução, um job único
`growth_import_backlog` lê o **texto** das perguntas de
`dados/unanswered_questions.txt` e de `dados/respostas_ruins.jsonl` (campo
`query`, agrupado por `tema`), deduplica, roda cada uma no `SearchAcervo` do
1.1.0 e grava em `search_log` com `origin='backlog'`. Os `paths` antigos não
servem (vêm do 1.0.1) e são ignorados. Essas buscas entram na amostra do juiz
dos primeiros ciclos com prioridade sobre as de tráfego normal, dentro do
mesmo orçamento. Sem isso, nada acontece até o forge mandar avisos, porque o
1.1.0 hoje recebe pouco tráfego. Os dois arquivos continuam sendo escritos e
não são lidos de novo depois da importação.

### 6.4 Lacunas

`gap` (tabela) agrupa perguntas ruins por tema. Agrupamento sem LLM: o BGE-M3
codifica a pergunta (`encode_query`); uma pergunta entra na lacuna aberta de
centróide mais próximo se o cosseno ≥ `growth.gap_merge_score` (padrão
proposto 0,80, **a calibrar** pelo construtor com os 78 registros de
`respostas_ruins.jsonl` — os 19 de "O que é a ética?" devem cair numa lacuna
só), senão abre uma nova. `gap_question` liga `gap` às buscas.

Estados de `gap`: `open` → `diagnosed` (`missing` | `misranked`) → `closed`
ou `stuck`. Contadores: tentativas de livro, tentativas de ajuste, última
tentativa.

**Fechamento:** depois de uma mudança (livro ingerido, configuração trocada,
anotação), as perguntas da lacuna são **re-executadas** pelo `SearchAcervo`
real e rejulgadas. A lacuna fecha quando a maioria das perguntas dela sai
`served`. Uma pergunta que o cliente depois marca `useful` conta como `served`.

**Sem laço infinito:** uma lacuna que esgotou `growth.max_book_attempts`
(padrão 3) livros **e** os ajustes sem código vira `stuck`, ganha uma proposta
de melhoria (6.9) e sai da fila do ciclo. Só volta se receber pergunta nova
(aviso ou juiz) depois de `stuck` ou se o usuário a reabrir pela API.

**Prioridade** entre lacunas abertas: número de perguntas distintas, depois
avisos de cliente antes de juiz, depois mais antiga.

### 6.5 Diagnóstico: falta livro ou falta achar

Para cada lacuna aberta, o ciclo roda as perguntas dela com um **pool mais
largo** (top-50 fundido, e top-8 por livro do acervo) e manda ao juiz. Se
alguma passagem fora do top-8 original é `relevant`, a lacuna é `misranked`:
o acervo tem a resposta e a busca não a acha — vai para o ajuste (6.8), não
para livro. Senão, `missing` — vai para livro (6.6).

O pool largo custa uma chamada do juiz por pergunta (com mais texto); o
construtor pode limitar a N perguntas por lacuna (proposta: 3).

### 6.6 Achar um livro para uma lacuna `missing`

O `Librarian` (porta; adaptador LLM, prompt `l1`) recebe as perguntas da
lacuna e devolve **termos de busca para o Gutendex** (autores, títulos,
assuntos, em inglês e no idioma provável do livro). Cada termo vai ao
`GET /discover` que já existe (cache em disco incluído). Candidatos:

- excluídos os já ingeridos e os já tentados para esta lacuna;
- com formato HTML disponível;
- ordenados por: quantos termos o acharam, `download_count`.

O `Librarian` escolhe entre os 10 primeiros com os metadados (título, autores,
assuntos, resumo do Gutendex) e justifica em uma linha — a justificativa vai
para o diário. Ingestão normal; se o portão de `MIN_COVERAGE` recusar, o
candidato é marcado tentado e o próximo é escolhido **no mesmo ciclo**, sem
contar no limite (só conta livro que terminou `completed`).

### 6.7 Crescer sem demanda

Se nenhuma lacuna `missing` tem candidato no ciclo, o livro do dia vem de:

1. **Citações** (prioridade). Agregado de `claim.speaker_name` com
   `speaker='quoted'`, unificado por `NameAliases`/`unify_names`, menos os
   autores que já estão em `book_author`. Medido em 2026-11-28 no 1.1.0 (29
   livros): Jonathan Edwards 236, Helmholtz 87, Wundt 86, Locke 36, Hartmann
   36, Hume 35, Spencer 32, Janet 27, Berkeley 25. O autor mais citado que
   tenha livro no Gutendex vira busca por autor no `/discover`; o `Librarian`
   escolhe a obra (a mais citada pelo título, se o título aparecer nas
   afirmações; senão a de maior `download_count`). Autor sem nenhum livro no
   Gutendex é marcado e pulado nos ciclos seguintes.
2. **Perguntas inventadas.** Quando as citações não rendem candidato, ou a
   cada `growth.invent_every` ciclos (padrão 3), o `QuestionInventor` (porta;
   LLM, prompt `q1`) recebe o catálogo atual (títulos, autores, assuntos) e
   inventa `growth.invent_count` (padrão 5) perguntas que um leitor faria e que
   o catálogo provavelmente não cobre. Cada pergunta roda no `SearchAcervo` e
   vai ao juiz: **só as `unserved` viram lacuna** (origem `invented`) e seguem
   o caminho normal. Pergunta bem respondida é descartada — nenhum livro entra
   por pura aposta.

A origem do livro (`demand`, `citation`, `invented`, `user`) fica registrada
(6.11).

### 6.8 Ajustes sem código

Tentados em ordem de custo, para lacunas `misranked` e para `missing` que o
livro não fechou:

1. **Gabarito do livro novo.** Depois de toda ingestão de origem `growth`, o
   ciclo gera as perguntas literais do livro (a lógica de
   `tools/generate_gold.py`, movida para um caso de uso — ver 9) e as escreve
   em `tests/gold/books/<id>.json` com `"source": "generated"`. Sem isso a
   régua não enxerga o livro novo. *Escrever no repositório a partir da API é
   uma decisão:* ver 9.
2. **Configuração da busca** (`TuneSearch`, job `tune_search`). A
   configuração ativa sai das variáveis de ambiente e passa a morar em
   `search_config` (Postgres, versionada: `version`, `params` JSONB,
   `created_at`, `origin` `env|growth|user`, `active`, medidas). `params`:
   `strategies`, `weights`, `rrf_k`, `sparse_min_top_score`,
   `rerank_candidates`. Na primeira subida sem linha, a configuração das
   settings é gravada como versão 1. `SearchAcervo` lê a ativa (cacheada,
   invalidada quando muda); `?strategy=` continua sobrepondo por requisição.

   **Busca:** grade pequena em torno da ativa (cada peso ±0,2, `rrf_k` ∈
   {30, 60, 90}, subconjuntos de estratégia), replay pela lógica do
   `tools/evaluate.py` (rankings capturados uma vez por pergunta, replay pelo
   `SearchAcervo` real), sobre o **conjunto de medida**: gabarito
   (`tools/gold.py`) + perguntas das lacunas + perguntas marcadas `useful`
   pelo cliente ou `served` pelo juiz (com os `paths` que serviram como
   expectativa).

   **O que conta como acerto** *(decisão do Claude)*. Pergunta do gabarito:
   a expectativa dela (`contains`/`division`/`paths`). Pergunta sem
   gabarito (lacuna, `useful`, `served`): acerto é ter no top-8 um `path`
   que o juiz ou o cliente já marcou como relevante para ela. Isso puxa a
   favor da configuração ativa, porque uma passagem que ninguém julgou conta
   como erro. Para não descartar uma candidata boa só por isso, depois da
   grade **só a melhor candidata** tem as passagens novas das perguntas sem
   gabarito julgadas (no máximo `growth.tune_judge_calls`, padrão 15, dentro
   do orçamento do ciclo). O aceite é recalculado com esses vereditos. A
   grade em si não chama LLM.

   **Aceite** (os três):
   - **ganho além do ruído:** no conjunto de medida, perguntas que a candidata
     acerta e a ativa não, menos o contrário, ≥ `growth.tune_min_net_wins`
     (padrão 3) — par a par, não diferença de percentuais;
   - **tabela de degradação não piora** no gabarito;
   - **nenhuma lacuna `closed` reabre** (as perguntas delas continuam
     acertando).

   Aceita: nova versão `active`, a anterior fica guardada.
   `POST /search/config/{version}/activate` volta para qualquer versão.
   `rerank` não entra na grade (é opcional por requisição, ~11 s).
3. **Conceitos.** Se a lacuna é `misranked` e a rota por conceito
   (`/concepts/search` → `/positions`) acha a passagem certa, enfileira
   `resolve_concepts` (uma vez por ciclo, no máximo). Não muda `/search`, mas
   fecha a lacuna para clientes que usam a rota por conceito — registrado
   assim no diário.

Nenhum ajuste aplicado sem as três condições. Ajuste rejeitado também é
registrado (o que foi tentado, a medida).

### 6.9 Propostas de melhoria (código)

Quando uma lacuna vira `stuck`, ou o diagnóstico aponta algo que só código
resolve (cobertura de parse baixa num livro desejado, divisão com `voice`
errada, estratégia que falta), o ciclo grava um `improvement`:

- `gap_id` (se houver), `kind` (`parsing`, `chunking`, `retrieval`,
  `annotation`, `other`), `title`, `evidence` (perguntas, passagens, vereditos,
  medidas — JSONB), `diagnosis`, `suggestion` (o que mudar e onde, citando
  arquivos), `status` `open | accepted | dismissed | done`, `note` do usuário.
- `diagnosis` e `suggestion` são redigidos pelo `ImprovementWriter` (LLM,
  prompt `p1`) **a partir da evidência gravada**; a evidência é a parte
  conferível.
- Leitura: `GET /improvements?status=`, `GET /improvements/{id}`.
  Decisão: `PATCH /improvements/{id}` com `status` e `note`.
- Espelho legível: `docs/melhorias/<data>-<id>-<slug>.md`, um arquivo por
  proposta, reescrito quando o estado muda. *Escrita no repositório:* ver 9.

### 6.10 Escolha da LLM

O usuário escolhe o provider entre `codex`, `lm-studio` e `claude` (os três
adaptadores de `infrastructure/llm/` que já existem). Proposta: **por papel**
— `judge`, `librarian`, `inventor`, `writer` — porque o juiz é o que mais
chama e o que mais precisa de qualidade. Cada papel tem `provider` e `model`
opcionais em `growth_settings`; vazio herda `RESEARCH_LLM_PROVIDER` /
`RESEARCH_LLM_MODEL`. `chat_model()` ganha parâmetros opcionais
`provider`/`model` que sobrepõem as settings — continua sendo o único lugar que
mapeia nome para adaptador. Provider inválido vira falha do job, nunca erro de
startup (mesma postura da anotação). Todo veredito gravado leva `provider` e
`model`.

### 6.11 Diário e orçamento

`growth_run` (um por ciclo) e `growth_event` (uma linha por ação: livro
escolhido e por quê, ingestão, lacuna aberta/fechada/stuck, ajuste
aplicado/rejeitado com medidas, proposta escrita, chamadas de LLM por papel).
`GET /growth/runs?limit=`, `GET /growth/runs/{id}` (com eventos),
`GET /growth/gaps?state=`, `GET /growth/gaps/{id}` (perguntas, tentativas),
`POST /growth/gaps/{id}/reopen`.

**Orçamento de LLM:** `growth.max_llm_calls` por ciclo (padrão proposto 80),
contado por papel. Esgotado, o ciclo fecha a etapa atual, grava o progresso e
termina `completed` com nota `budget exhausted` — o ciclo de amanhã continua.
**Prioridade da cota (decisão do usuário): o juiz primeiro.** O livro ingerido
pelo crescimento entra **sem** a etapa 7 no mesmo job (`params.annotate =
false` no `ingest` de origem `growth`): ele já pode ser encontrado pela busca
assim que termina a etapa 6. Depois do ciclo, um job `growth_mind` processa,
na ordem, os livros de crescimento com a mente incompleta: `annotate`, depois
`resolve_concepts` (uma vez para o lote) e `relate`, depois `project_mind`.
Reusa os casos de uso que já existem, com a mesma regra de cota:
`AnnotatorUnavailable` (uso esgotado, autenticação) para o job com o progresso
gravado, e o `growth_mind` do dia seguinte retoma de onde parou — a retomada
por `(book_id, path, text_sha, prompt_version)` da anotação e pela impressão
dos pares das relações já garante que nada é chamado duas vezes. O
`growth_mind` não tem teto próprio: ele usa o que a assinatura deixar, e só
roda **depois** do `growth_cycle` do dia ter terminado. `GET /growth/runs/{id}`
mostra, por livro de crescimento, a fase da mente (`pending`, `annotated`,
`related`, `projected`). Livro pedido pelo usuário (`origin='user'`) segue o
ingest normal, com etapa 7.

### 6.12 Configuração e pedidos do usuário

`growth_settings` (Postgres, uma linha): `enabled`, `daily_at`,
`daily_limit`, `judge_sample`, `gap_merge_score`, `max_book_attempts`,
`invent_every`, `invent_count`, `tune_min_net_wins`, `max_llm_calls`, e os
providers por papel. `GET /growth/settings`, `PATCH /growth/settings`
(validado; vale a partir do próximo ciclo, sem reiniciar).
`POST /growth/run` enfileira um ciclo agora (não cria segundo ciclo no mesmo
dia contado no limite: o limite é por dia de calendário, contando livros
`origin='growth'` que terminaram `completed` no dia).

**Pedidos do usuário, fora do limite:**
- por id: `POST /books/{id}/ingest`, como hoje (`origin='user'`);
- por descrição: `POST /growth/requests` com `{"description": str}` — vira uma
  lacuna `missing` de origem `user`, com prioridade máxima, resolvida no
  próximo ciclo (ou num `growth_cycle` enfileirado na hora) pelo caminho 6.6;
  o livro ingerido sai com `origin='user'` e não conta.

### 6.13 Versões: o 1.1.0 vira produção

**Decisão do usuário.** O 1.1.0 passa a ser o acervo de produção: o forge lê
ele e o crescimento escreve nele. Consequências:

- **Desenvolvimento muda de versão.** A constante `ACERVO_VERSION` do código
  sobe para uma versão de desenvolvimento nova (proposta: `1.2.0`, numa porta
  própria). O 1.1.0 sobe com a versão e a porta explícitas, como o 1.0.1 subia
  (`$env:ACERVO_VERSION='1.1.0'; $env:API_PORT='8000'; acervo-api`), e passa a
  ocupar a porta **8000**, onde o forge procura. O 1.0.1 sai da 8000 e fica
  guardado, sem processo.
- **O crescimento só roda em produção.** `growth.enabled` vem `false` por
  padrão; liga-se no 1.1.0. Uma versão de desenvolvimento não agenda ciclo
  sozinha, então testes e medições nela não são afetados pelo relógio.
- **Harnesses.** `tools/evaluate.py`, `tools/evaluate_annotations.py` e os
  testes live leem a versão do código, portanto passam a medir a de
  desenvolvimento. Para medir a produção, o usuário exporta `ACERVO_VERSION`.
  O `TuneSearch` mede a versão em que roda, que é o 1.1.0.
- **Herança de livros numa versão nova.** `POST /admin/inherit` com
  `{"from": "<versão>"}` (job `inherit_books`) lê a lista de `book.id` do
  database da versão de origem (com a `origin` de cada um, para o limite
  diário continuar honesto) e enfileira um `ingest` por livro na versão atual,
  um por vez, com a etapa 7 seguindo a regra de 6.11. Não copia texto, vetores
  nem anotações: a versão nova reingere, porque uma versão nova existe
  justamente para mudar a forma do que é gravado. O lifespan de uma versão
  nova **não** dispara isso sozinho na primeira subida; o usuário chama a rota
  (ou `acervo infra start --inherit <versão>`, se o construtor achar útil). O
  estado do crescimento (`gap`, `search_log`, `search_config`, `improvement`)
  **não** é herdado: a configuração da busca é propriedade do corpus e se
  re-mede, e as lacunas são reavaliadas pelo juiz.

## 7. Medida de sucesso

- Em 30 dias de ciclo: lacunas abertas vs fechadas vs `stuck`, por origem; a
  fração das buscas julgadas `served` na amostra diária, por semana.
- `tools/evaluate.py` e `tools/evaluate_themes.py` na configuração ativa não
  pioram em relação a 2026-11-28 além do ruído.
- Cota gasta por dia dentro do orçamento.
- Nenhuma lacuna processada mais de `max_book_attempts` vezes sem virar
  `stuck`.

## 8. Ajuste no forge (`forge-videos`)

- Apontar `acervo_url` para a API do 1.1.0.
- Depois do juiz de relevância, chamar `POST /search/{search_id}/feedback`
  com o veredito: rejeição ⇒ `useless` (ou `partial` se aproveitou alguma
  passagem, com os `paths`), aceite ⇒ `useful` com os `paths` usados.
- `respostas_ruins.jsonl` pode continuar sendo escrito; o research o lê uma
  única vez, na importação da fila herdada (6.3), e não depois.

Feito no repositório do forge, separado deste trabalho.

## 9. Deixado ao construtor

- Nomes exatos de tabelas, rotas e módulos (os daqui são propostas coerentes
  com o projeto).
- Mover a lógica reutilizável de `tools/evaluate.py` (`satisfies`,
  `rank_of_hit`, captura, replay, métricas, degradação) e de
  `tools/generate_gold.py` para `application` (ex.: `application/evaluation`),
  deixando os scripts como fachadas finas — sem mudar o que eles imprimem.
- Como o `growth_followup` espera o ingest (6.1).
- **Escrita no repositório pela API** (`tests/gold/books/<id>.json`,
  `docs/melhorias/`): proposta de que a API escreva nos caminhos configurados
  (`GROWTH_GOLD_DIR`, `GROWTH_IMPROVEMENTS_DIR`), sem commit; o usuário vê no
  `git status`. Alternativa: gabarito gerado num diretório fora do repositório
  lido pelo `tools/gold.py`. Escolher e documentar.
- Calibração de `gap_merge_score` e o tamanho do pool largo do diagnóstico.
- Os textos dos prompts `j1`, `l1`, `q1`, `p1` — com exemplos inventados, nunca
  copiados do gabarito (mesma regra do anotador).
- Atualizar `CLAUDE.md` (a seção "Versões do acervo" passa a dizer que o
  1.1.0 é o do forge, na 8000, e qual é a de desenvolvimento) e
  `docs/COMANDOS.md`/`docs/COMO_USAR.md` com as rotas e a seção do crescimento.
- A ordem de entrega. Proposta: (1) registro de buscas + aviso + juiz +
  lacunas + fila herdada, que já dão a medida; (2) crescimento por livro;
  (3) ajuste da busca; (4) propostas, diário e herança de versões.
