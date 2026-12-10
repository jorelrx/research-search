# Análise de lacunas, mente completa para todo livro e parada por cota

Data: 2026-12-10. Branch: `feat/mente-de-conhecimento`. Escrito a partir da
conversa de 2026-12-10 sobre o diário `docs/medicoes/crescimento-1.1.1.md`.

## 1. Intenção

O laço do crescimento roda há uma semana na 1.1.1 e o diário mostra três
coisas que o usuário quer entender e consertar:

- **As lacunas não fecham, e não se sabe por quê.** 31 lacunas, 3 fechadas,
  11 presas. A investigação manual de 2026-12-10 achou causas concretas — o
  `lexical` volta vazio em 16 das 17 lacunas `misranked` (o
  `websearch_to_tsquery` exige todos os termos de uma frase longa, e trata `or`
  como OR e ` -palavra` como NOT), a passagem certa fica no denso entre as
  posições 6 e 64, o rerank com 40 candidatos põe 6 de 17 no top-8, lacunas
  lixo ("Nenhuma", YouTube 2026), autores sem domínio público. Foi trabalho de
  scripts soltos. O usuário quer isso **como análise permanente**: para cada
  lacuna, ver o que cada caminho de busca acha e o que a melhoraria.
- **A mente só existe para os livros do crescimento.** O usuário quer que
  **todo livro ingerido passe pelo processo inteiro** (anotar, resolver
  conceitos, relacionar, projetar). Hoje 39 dos 84 livros indexáveis da 1.1.1
  não têm anotação nenhuma (8 247 fragmentos elegíveis, ~54 h de LLM a 23,6 s
  por fragmento).
- **A cota do Codex para os jobs sem dizer que foi a cota.** Um 429 vira
  `failed` com o resultado parcial jogado fora (o relatório imprime "Ciclo ?"
  e "?/?"), e um ciclo parado por cota nunca enfileira o `growth_mind`. O
  usuário quer: **parar, dizer que parou por cota, e poder retomar depois.**

E tudo isso tem de ser **acompanhável pelo painel do acervo** (`tools/painel`).

O teste de resposta em duas fases — uma vez com a ingestão padrão, outra
depois da mente completa — responde a uma pergunta só, nas palavras do
usuário: **a mente ajudou a responder a lacuna?**

## 2. Objetivos

1. Um job diário, `gap_analysis`, que roda as perguntas de cada lacuna por
   todos os caminhos de busca, inclusive dois caminhos novos pela mente, e
   grava, por caminho, se e onde a resposta apareceu.
2. Duas fases por lacuna com livro: **depois da ingestão** e **depois da
   mente**, gravadas lado a lado. Lacuna sem livro tem uma fase de base.
3. Os dois caminhos pela mente, como estratégias de busca medíveis:
   **B1, por conceito**, e **B2, por afirmação** (vetores do `text_pt` das
   afirmações). Medidos sozinhos e fundidos com a configuração ativa.
4. Mente completa para **todo** livro `completed` do acervo, não só os do
   crescimento.
5. Parada por cota explícita: estado próprio do job, resultado parcial
   guardado, retomável; o ciclo parado por cota ainda enfileira o que vem
   depois.
6. Painel: aba **Lacunas** (lista, detalhe com a análise das duas fases),
   aba **Processo** no livro (ingestão, mente, análises), coluna **Mente** no
   catálogo, e o job parado por cota visível como tal, com **Retomar**.

## 3. Não-objetivos

- **Mudar a busca de produção.** B1 e B2 entram como estratégias que a
  análise e o `tools/evaluate.py` usam; nenhuma entra em `search_config` por
  este trabalho. Ligar uma delas é decisão posterior do usuário, com números
  (`POST /search/config`).
- **Consertar as causas já vistas** (o `or`/`-` do `lexical`, o
  bibliotecário que não pode recusar, descartar lacuna lixo, atalho para
  `misranked` só-denso). A análise existe para medir e priorizar isso; cada
  conserto vem depois, com a análise antes e depois.
- **Subir a API sozinha no logon.** O usuário quer rodar só com o computador
  ligado; o relógio já roda o ciclo no primeiro tick depois de `daily_at`.
  Tarefa agendada ou atalho de inicialização ficam fora.
- **Fechar lacuna pela mente.** A lacuna continua fechando só pela
  conferência da busca (`CheckGap`). O que a mente acha fica registrado na
  análise, não muda o estado da lacuna.

## 4. Anti-objetivos

- A análise **nunca** grava em `search_log` como tráfego, nunca vira lacuna
  nova e nunca muda `gap.state`.
- Nada roda contra a 1.1.1 (produção) a partir do desenvolvimento. Tudo é
  testado na instância descartável `0.0.98`; levar à 1.1.1 é do usuário
  (`acervo infra start` com as variáveis dela, depois reiniciar a API).
- Nenhuma chamada de LLM durante `GET /search` (D1). B1 e B2 só leem o que a
  anotação gravou com citação conferida.
- A mente completa não pode travar a fila por horas a ponto de um job do
  usuário esperar o dia inteiro (ver 6.4, a janela de tempo).

## 5. Restrições

- Camadas: `domain` só stdlib; `application` só `domain` + `shared`;
  adaptadores em `infrastructure`; ligação em `presentation/container.py`.
  `tests/test_dependency_rule.py` e `tests/test_stores.py` valem.
- Schema aditivo (`CREATE TABLE IF NOT EXISTS`, `ALTER TABLE ... ADD COLUMN
  IF NOT EXISTS`, vocabulário semeado por `INSERT ... ON CONFLICT DO
  NOTHING`); a API nunca aplica schema.
- Um worker por versão, serial. O BGE-M3 é compartilhado com a busca.
- Mesma disciplina de cota de sempre: sem retry que gaste cota, sem fallback
  para outro modelo.
- `openapi.json` regenerado e `tests/test_openapi_contract.py` verde depois
  das rotas novas.
- Nenhum teste chama Gutendex/Gutenberg; testes `live` só na `0.0.98`.

## 6. Desenho

### 6.1 Parada por cota

- **Estado novo de job: `quota_exhausted`** (vocabulário `job_state`,
  terminal, em `JobState.TERMINAL`). **Só cota de verdade** vira esse estado:
  uma subclasse nova, `QuotaExhausted(AnnotatorUnavailable)` em
  `shared/exceptions.py`, levantada **apenas** onde um `LLMUsageLimitError`
  é convertido. Login vencido (`LLMAuthError`), provider mal configurado e as
  paradas por "3 lotes/livros seguidos com falha" continuam
  `AnnotatorUnavailable` comum e terminam `failed`, com a mensagem de hoje.
  Como é subclasse, todo `except AnnotatorUnavailable` existente continua
  valendo. O worker (`presentation/api/worker.py`) trata `QuotaExhausted` à
  parte: `finish(job, QUOTA_EXHAUSTED, error=..., result=exc.partial)`.
  Qualquer outra exceção com `partial` também grava o `partial` como
  `result` (hoje é jogado fora).
- `AnnotatorUnavailable` passa a carregar **qual papel** bateu na cota
  (`annotate`, `judge`, `librarian`, …) quando o chamador sabe, para a
  mensagem dizer "parou por cota do Codex durante <etapa>".
- **Retomar** (`POST /jobs/{id}/resume`) aceita `failed`, `cancelled` e
  `quota_exhausted`, com o mesmo comportamento de hoje (mesmo id, mesma
  posição na FIFO, nota `resumed after quota`).
- **Ciclo parado por cota** (`RunGrowthCycle`): antes de relançar, enfileira
  o `gap_analysis` e o `growth_mind` (cada um só se não houver um igual na
  fila), grava o `budget` no resultado parcial. Hoje só a etapa 7 faz isso.
- **Hora da volta.** Se o 429 do Codex trouxer o momento em que a cota volta
  (cabeçalho ou campo do corpo — o construtor confere o que o endpoint manda
  de fato), ele vai na mensagem e numa chave `quota_resets_at` do resultado.
  Sem isso, a mensagem só diz que foi a cota. Nada é retomado sozinho: o
  ciclo do dia seguinte roda normalmente, e um job parado por cota é
  retomado pelo painel ou pela rota.
- **`growth_followup` parado por cota** não é "followup perdido": o passo 0
  do ciclo seguinte (`GrowthBooks.orphans`) o **retoma** pelo mesmo id
  (`JobStore.resume`), sem enfileirar outro e sem contar em `sweeps`. Assim
  nunca há dois followups para uma tentativa, mesmo que o usuário também
  clique em Retomar (o segundo resume é 409). `followup.py`, que hoje só olha
  `JobState.FAILED` do ingest, trata `quota_exhausted` como falha
  transitória (`error`, sem cadeia). É a única retomada automática: o ciclo
  diário é o dono das tentativas dele.
- Jobs de LLM que estão na fila depois de uma parada por cota rodam como
  sempre: se a cota continua fora, param também com `quota_exhausted` na
  primeira chamada, sem custo. *(Escolha minha: segurar a fila por um tempo
  exigiria saber quando a cota volta, o que não é garantido.)*
- `tools/growth_report.py` diz "parado por cota" em vez de tratar como falha.

### 6.2 Mente para todo livro

- **Tabela `book_mind(book_id PK → book ON DELETE CASCADE, phase → mind_phase,
  updated_at)`** passa a ser a única fonte da fase da mente, para todo livro.
  `growth_book.mind_phase` deixa de ser lida e escrita (a coluna fica, sem
  migração). Quem lia (`GrowMind`, diário, `GET /growth/runs/{id}`,
  `growth_rehearsal.py`, o relatório) passa a ler `book_mind`.
- **Semeadura:** `acervo infra start` insere em `book_mind` todo livro com
  ingestão `completed` que não está lá: com a fase de `growth_book` quando
  existe, senão `pending`. `pending` para um livro já anotado é barato: a
  anotação pula o que já tem pela identidade `(book, path, text_sha,
  prompt_version)`, a relação pula pares pela impressão, a projeção é global.
  Conferido na 1.1.1 em 2026-12-10: toda anotação `ok` é do prompt `a3`
  (44 livros, 9 504 fragmentos), então nenhum livro é reanotado por versão
  antiga. Se um dia o prompt subir, reanotar é decisão à parte, não efeito
  da semeadura.
- **Livro novo:** `IngestBook`, ao marcar `completed`, grava `book_mind`
  `pending` (`ON CONFLICT DO NOTHING`); o ingest com etapa 7 que anotou sem
  falha grava `annotated`. Reingest que muda texto volta o livro a `pending`.
- **`GrowMind` lê `book_mind`**, não `growth_book`. Ordem de cada execução,
  para que uma parada por cota no meio da anotação não deixe livros parados
  em `annotated` para sempre:
  1. **Terminar o que está perto:** livros `annotated` e `related` — resolver
     conceitos (uma vez), relacionar, projetar (uma vez).
  2. **Anotar os `pending`:** livros do crescimento primeiro (a lacuna
     espera por eles), depois os outros por número de fragmentos elegíveis,
     do menor para o maior (mais livros completos mais cedo). *(Escolha
     minha.)*
  Os livros anotados no passo 2 de hoje são terminados no passo 1 de amanhã.
- **Janela de tempo** (ver 4): ajuste novo `mind_max_minutes` em
  `growth_settings` (padrão 240, 0 = sem limite). Passado o tempo, o
  `GrowMind` termina o livro/lote corrente, para e o job termina `completed`
  com `"time_box": true`. O ciclo do dia seguinte enfileira outro. *(Escolha
  minha; o padrão é do usuário revisar.)*
- O ciclo continua enfileirando **um** `growth_mind` por dia; a herança e o
  followup continuam como estão.

### 6.3 Os caminhos pela mente (B1, B2)

Duas implementações novas de `RetrievalStrategy`
(`domain/retrieval/strategy.py`), em `infrastructure`, montadas por nome em
`presentation/strategies.py` mas **fora de `KNOWN_STRATEGIES`** (não podem
entrar em `search_config` por este trabalho). Nenhuma chama LLM.

- **B1 `concept`.** `SearchConcepts(pergunta, 3)` → para cada conceito,
  `ConceptReader.positions(id, 500)` → fragmentos com afirmação daquele
  conceito. Score do fragmento: soma, sobre os conceitos achados, de
  `score do conceito × afirmações daquele conceito no fragmento`; desempate
  pela ordem de leitura. *(Fórmula escolha minha; o construtor pode trocar se
  medir melhor, registrando o porquê.)* Respeita `filters` (livro).
- **B2 `claim`.** Coleção nova no Qdrant, `claims_<versão>` (só denso,
  BGE-M3), um ponto por afirmação: vetor de `claim.text_pt`, payload
  `claim_id`, `book_id`, `path`. A pergunta (o denso que `Query` já carrega)
  acha as 64 afirmações mais próximas; score do fragmento = maior cosseno das
  suas afirmações. Respeita `filters`.
  - **Sincronização:** um passo do `gap_analysis` (6.4, etapa 1) codifica as
    afirmações sem ponto e apaga pontos de afirmações que não existem mais
    (reanotação). Não há escrita no caminho da anotação. A primeira passada
    codifica ~56 669 afirmações (estimado 30–60 min de CPU, **não medido** —
    medir na 0.0.98 e anotar).
  - Mesma guarda de vetor denso zerado que `StoreVectors` aplica.
- `tools/evaluate.py` ganha os dois nomes como configurações da ablação
  (sozinhos e somados à de produção), para medir no gabarito também.

### 6.4 O job `gap_analysis`

Kind novo `gap_analysis` em `job_kind`. Uma execução por dia.

**Quem enfileira:** o fim do `growth_cycle` (e a parada por cota, 6.1),
**antes** do `growth_mind`: a análise tem orçamento limitado e a mente não, e
na FIFO a análise roda primeiro. A fase "depois da mente" de um livro aparece
na análise do dia seguinte ao que a mente terminou. Também
`POST /growth/analysis/run` (202) para rodar à mão.

**Etapas:** `1/3 sync claim vectors`, `2/3 analyse gaps`, `3/3 summarise`.

**Quais lacunas:** toda lacuna fora de `closed`. Cada uma tem uma **marca**
(fingerprint): versão ativa de `search_config`, as perguntas distintas, e os
livros das tentativas `completed` com a fase da mente de cada um em
`book_mind`. **Não** entra o número de afirmações do acervo inteiro: com a
mente andando sobre ~40 livros por semanas, ele mudaria todo dia e toda
lacuna seria reanalisada sempre, e as de prioridade baixa nunca chegariam a
vez. Para B1/B2 enxergarem a mente que cresceu em outros livros, a marca
também caduca depois de **7 dias**. Lacuna cuja marca é igual à da última
análise (e com menos de 7 dias) é pulada, sem custo. Ordem: primeiro as que
nunca foram analisadas, depois a prioridade da fila (`gap_priority`).
*(Escolha minha.)*

**A fase de cada análise** (`stage`):
- `baseline` — a lacuna não tem tentativa `completed`;
- `after_ingest` — o livro mais recente dela está no acervo e a mente dele
  está em `pending` ou `annotated`;
- `after_mind` — o livro mais recente está em `related` ou `projected`.

O corte é `related`, não `projected`, de propósito: nenhum caminho da análise
lê o grafo do Neo4j (B1 e B2 leem Postgres e Qdrant), e com o Neo4j fora os
livros param em `related` e a fase 2 nunca apareceria. Em `related` o livro
já está anotado, com os conceitos resolvidos e as relações julgadas, que é
tudo o que a medição usa. *(Escolha minha.)*

Uma lacuna ganha uma linha por (fase, marca). O detalhe mostra a última de
cada fase, lado a lado.

**Os caminhos**, por pergunta (até `diagnose_questions` perguntas distintas,
na ordem de `GapStore`): `dense`, `lexical`, `sparse` sozinhos; `active` (a
configuração ativa, pelo `SearchAcervo` real); `active+rerank12`;
`active+rerank40`; `concept`; `claim`; `active+concept`; `active+claim` (a
ativa com a estratégia somada, peso 1,0). Cada um devolve o top-8. Grava
por caminho: as chaves `(book_id, path)` do top-8, se voltou vazio, o tempo, e
a posição da primeira passagem relevante (ou nula).

**Relevante** = o mesmo critério do ajuste (E-d): juiz `relevant` em qualquer
busca da mesma `question_norm`, passagem de aviso `useful`/`partial` do
cliente, ou chave em `gap.evidence["relevant"]`. Para as passagens ainda sem
veredito: o juiz `j1` julga a união do top-8 de todos os caminhos, as de
melhor posição primeiro, até 24 passagens por chamada e **duas chamadas por
pergunta**; o que sobrar fica "não julgado" e o caminho que só tem não
julgadas no top-8 conta como `unknown`, não como erro. O juízo é gravado como
busca de origem nova `analysis` em `search_origin` (como o ajuste faz com
`tune`), fora de `TRAFFIC_ORIGINS`, e o veredito vale para a `norm` daí em
diante (não se paga de novo).

**Orçamento:** ajuste novo `analysis_llm_calls` em `growth_settings` (padrão
40, 0–1000), chaveado pelo id do job em `growth_llm_call` (papel `judge`).
Esgotado: as lacunas que faltam ficam para o dia seguinte (a marca delas não
foi gravada), resultado `budget_exhausted: true`, job `completed`. Cota:
`quota_exhausted` (6.1) com o parcial.

**Rerank com 40 candidatos** custa ~35 s por pergunta na CPU desta máquina;
com ~90 perguntas na primeira passada, perto de 1 h. Aceito: é diário e as
seguintes só reanalisam o que mudou.

**Resumo (`3/3`)** por execução e acumulado, por lacuna e no geral:
- por caminho, quantas lacunas ele serve (alguma pergunta com relevante no
  top-8), e a posição mediana;
- **a pergunta do usuário:** lacunas com `after_mind` servida por algum
  caminho da mente (`concept`, `claim`, `active+concept`, `active+claim`) e
  **não** servida por nenhum caminho sem a mente na mesma análise — "a mente
  ajudou";
- lacunas que **nenhum** caminho serve (falta livro, ou o livro não tem a
  resposta);
- causas que se repetem, por regra de código, sem LLM: `lexical` vazio,
  pergunta com ` or ` ou ` -` solto (o bug do `websearch_to_tsquery`),
  relevante só abaixo do top-8 no denso (posição registrada), rerank que
  resgata. *(Lista inicial; o construtor acrescenta regras que os dados
  pedirem.)*

**Tabelas novas** (nomes do construtor, forma esta): uma linha por análise de
lacuna (`job_id`, `gap_id`, `stage`, marca, `config_version`, criado em,
resumo JSON) e uma linha por (análise, pergunta, caminho) com o que foi
gravado acima. Vocabulário `analysis_stage`. Sem FK para `gap`: a análise
sobrevive à lacuna, como o diário.

**Diário:** evento novo `gap_analysed` (`gap_id`, `stage`, caminhos que
servem) em `growth_event_kind`.

### 6.5 Rotas novas

- `GET /growth/gaps/{id}/analysis` — as análises da lacuna (a última de cada
  fase primeiro, depois o histórico), com a tabela pergunta × caminho.
- `GET /growth/analysis` — o resumo da última execução e o acumulado.
- `POST /growth/analysis/run` — 202, job `gap_analysis`.
- `GET /books/{id}/process` — o processo do livro: o job de ingestão mais
  recente (etapas e estado), a fase em `book_mind`, contagem de fragmentos
  elegíveis / anotados `ok` / com erro, pares relacionados, e as análises de
  lacunas cujos livros incluem este.
- `GET /books` e `GET /books/{id}` ganham `mind_phase`.

### 6.6 Painel (`tools/painel/static`)

- **Navegação nova: Lacunas** (`#/lacunas`, `#/lacunas/:id`).
  - Lista: id, rótulo, estado, origem, diagnóstico, tentativas, fase da
    última análise, caminhos que servem. Filtro por estado.
  - Detalhe: perguntas (origem, aviso, veredito), tentativas de livro (livro,
    estado, fase da mente), e a **análise**: para cada fase disponível, uma
    tabela pergunta × caminho com a posição do relevante (`—` sem relevante
    no top-8, `?` não julgado). As fases lado a lado. Linha de destaque
    quando "a mente ajudou". Eventos do diário da lacuna.
  - Topo da lista: o resumo de `GET /growth/analysis` e um botão **Rodar
    análise agora**.
- **Livro → aba Processo:** as etapas da ingestão (`1/7`…`7/7`), as fases da
  mente (`pending → annotated → related → projected`) com as contagens, e as
  análises que tocam o livro.
- **Catálogo:** coluna **Mente** (a fase).
- **Jobs:** `quota_exhausted` aparece como "parado por cota" (cor própria),
  com a mensagem e, se houver, a hora da volta; **Retomar job…** já existente
  passa a valer para ele.

Mesma linguagem visual do painel atual (`app.css`), em português.

## 7. Abordagens consideradas

**Para medir a fase 2** (a mente ajudou?):
- *A — rota por conceito pela leitura do forge* (`/concepts/search` →
  `/positions`) julgada. Mede a mente como ela é usada hoje.
- *B — a mente como estratégia de busca* (B1 por conceito, B2 por
  afirmação). Mede se a mente melhoraria a própria `/search`.
- *Só repetir a `/search`* — descartada: a `/search` não lê a mente, a fase 2
  daria o mesmo da fase 1.

**Escolha do usuário: A + B, como análise** ("tudo de análise para verificar
as lacunas e formas de melhorar"). A fica coberta por `concept` sozinho (é o
mesmo caminho do forge); B por `claim` e pelas fusões. Nada disso muda a
produção agora.

**Quando rodar:** automático a cada evento (gasta cota sozinho, sem teto
claro) ou só à mão. **Escolha do usuário: uma vez por dia.**

**Fase da mente por livro:** estender `growth_book` a todos os livros
(quebraria o `daily_limit`, que conta `growth_book`) ou derivar a fase dos
dados da anotação a cada leitura (caro e frágil). Escolhida uma tabela
`book_mind` própria. *(Escolha minha.)*

## 8. Medição e testes

- Unitários para: a classificação da fase (`baseline`/`after_ingest`/
  `after_mind`), a marca, o critério de relevante, a escolha das passagens a
  julgar, o resumo e as regras de causa (domínio puro); o worker com
  `quota_exhausted` e `partial`; o resume de `quota_exhausted`; o ciclo
  parado por cota enfileirando análise e mente; a ordem do `GrowMind` e a
  janela de tempo; as estratégias B1/B2 com fakes.
- `live` na `0.0.98` (`tools/test_instance.py up`), com o ensaio
  (`tools/growth_rehearsal.py`) estendido: um ciclo com um livro de
  crescimento, a análise `after_ingest`, o `growth_mind` até `projected`, a
  análise `after_mind` no dia seguinte (o ensaio força), e uma parada por cota
  roteirizada no juiz e na anotação.
- `tools/evaluate.py` com `concept` e `claim` no gabarito: números anotados
  em `docs/medicoes/`.
- Painel conferido no navegador contra a 0.0.98 (lista e detalhe de lacuna,
  aba Processo, job parado por cota).
- Atualizar `CLAUDE.md` (seções do crescimento, jobs, painel) e
  `docs/COMANDOS.md` com as rotas novas.

## 9. Deixado ao construtor

Nomes das tabelas e colunas, forma exata do JSON das rotas, como o painel
desenha a tabela pergunta × caminho, o tamanho dos lotes na sincronização dos
vetores de afirmação, onde exatamente o `IngestBook` grava `book_mind`, e as
regras de causa além das listadas — registrando no plano o que escolheu.
