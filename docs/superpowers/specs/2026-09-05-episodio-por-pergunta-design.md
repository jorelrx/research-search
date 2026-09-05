# Episódio por pergunta — design

**Data:** 2026-09-05
**Estado:** aguardando revisão
**Escopo:** `tools/agent/` apenas. Nada em `src/` muda.

## 1. O problema

Hoje um episódio termina quando o modelo decide que terminou. `end_episode` é
uma ferramenta livre: o agente escreve uma pergunta, busca, grava `empty`,
descobre livros, ingere um, e fecha o episódio com uma nota — sem nunca
verificar se a ingestão fechou a lacuna. O passo 5 do `SYSTEM_PROMPT` pede
exatamente essa verificação ("An ingestion you did not verify did not close
anything"), mas pedir não é impor, e um modelo de 9B fecha o episódio antes.

O resultado observado em 2026-09-05: 8 livros ingeridos, e o currículo com
perguntas abertas que nenhuma dessas ingestões foi conferida contra.

Dois defeitos menores no mesmo caminho:

- **`ingest` aceita livro que o acervo já tem.** `discover` marca `ingested`
  em cada candidato, mas nada usa esse campo: o modelo pode enfileirar um job
  para reingerir o que já está lá. A API pula o trabalho (`IngestBook._decide`
  reconhece um livro `completed`), mas o agente gastou uma chamada, um job e
  uma espera de polling para descobrir isso.
- **O cache em disco é invisível.** `.cache_gutendex/` tem 61 HTMLs baixados;
  51 deles nunca apareceram numa chamada de `discover` do agente. Ingerir um
  livro cacheado não custa download nenhum, e o agente não tem como saber
  quais são.

## 2. O que muda

Um episódio passa a ser **uma pergunta levada até o fim**: respondida, ou
esgotada em 10 ciclos de ingestão.

### 2.1 A pergunta do episódio

`run_episode` lê `state.open_questions(limit=1)` — a aberta mais antiga —
antes de montar o digest. É a designação do episódio, e o digest a nomeia como
tal; as outras abertas continuam listadas, como contexto.

Se o currículo não tem nenhuma pergunta aberta (estado novo, acervo vazio), a
**primeira** pergunta que o modelo gravar neste episódio vira a designação. Sem
isso o bootstrap não fecharia: um estado zerado não tem o que designar, e o
episódio nasceria sem obrigação nenhuma.

### 2.2 O ciclo

Um ciclo é `discover` → `ingest` de um ou mais livros → `job_status` até
terminar → `search` → `record`.

No `record` da pergunta do episódio:

- **Primeiro veredito:** livre. É a sondagem que descobre a lacuna.
- **Re-veredito:** exige duas coisas. Que nenhum job esteja correndo — a guarda
  que já existe, de 2026-09-05, `Toolbox._blocking_job` — e que ao menos uma
  ingestão tenha **completado desde o veredito anterior**. Sem a segunda, o
  modelo pode gravar dez vereditos seguidos sobre a mesma busca e esgotar os
  ciclos sem ter trazido um livro. Recusado, o erro aponta para
  `discover`/`ingest`.
- Um re-veredito diferente de `answered` incrementa o contador de ciclos.

"Ingestão completada" é literal: o `Toolbox` conta um job de `ingest` que ele
mesmo enfileirou e que foi **observado em `completed`**, seja pelo
`job_status` que o modelo chamou, seja pelo poll que `_blocking_job` faz por
conta própria. `failed` e `cancelled` não contam — um job que morreu não
trouxe texto nenhum, e deixá-lo valer como ciclo faria o agente desistir de
uma pergunta por causa de uma falha de rede.

A contagem: o primeiro veredito é a sondagem que acha a lacuna e não é ciclo.
Cada re-veredito não-`answered` depois dele é um ciclo. A desistência é no
décimo, ou seja **11 `record`s no total e 10 rodadas de ingestão** — que é o
que "10 ciclos de ingestões e perguntas" descreve.

O contador vive na memória do `Toolbox`, não no `state.db`: uma queda no meio
do episódio (Ctrl+C, LM Studio fora do ar) zera a contagem e o próximo
episódio recomeça a pergunta do zero. É uma escolha deliberada por
simplicidade — a alternativa, uma tabela `question_attempt`, guardaria
progresso que o episódio seguinte não teria como interpretar sem também saber
*quais* livros já foram tentados.

### 2.3 `end_episode`

Recusado enquanto a pergunta do episódio não for `answered` nem tiver
esgotado os 10 ciclos. O erro nomeia a pergunta e o ciclo atual, para o modelo
saber quanto falta em vez de tentar de novo às cegas.

Sem pergunta designada — currículo vazio e nada gravado ainda neste episódio —
`end_episode` é livre. É o único jeito de um episódio contra um LM Studio que
não coopera terminar sem bater no teto.

### 2.4 Desistência

No 10º veredito não-`answered`, o toolbox anexa a pergunta a
`dados/unanswered_questions.txt` e libera `end_episode`. A pergunta **continua
aberta** no currículo: o acervo cresce, e o que hoje não tem resposta pode ter
daqui a vinte livros.

O formato do arquivo é o que `FileUnansweredLog`
(`src/infrastructure/logging/unanswered_log.py`) já estabeleceu: **uma linha
por pergunta, texto cru, sem timestamp, deduplicado**. O agente escreve pelo
mesmo contrato, com uma implementação própria — `tools/agent/` não importa de
`src/`, e não vai passar a importar por causa de nove linhas.

Consequência que vale registrar: a API já escreve nesse arquivo sozinha,
quando `GET /search` volta 200 vazia. Uma pergunta que o agente gravou `empty`
provavelmente já está lá, e a escrita do agente vira no-op pela
deduplicação. O caso em que ela é o **único** registro é o veredito `weak` —
passagens vieram, nenhuma responde. Esse a API nunca registra.

### 2.5 Não reingerir

`ingest` recusa um livro que o acervo já tem. A informação vem do próprio
`discover`: cada candidato traz `ingested`, e `_discover` já chama
`state.mark_preexisting` para os marcados. A recusa lê esse registro e nomeia
o que fazer — pegar outro candidato da mesma resposta.

Isso não substitui o portão da API. `IngestBook` continua decidindo o que
fazer com um livro já `completed`; a recusa aqui é sobre não gastar o ciclo do
agente para chegar à mesma conclusão.

### 2.6 O cache em disco, visível

`_discover` anota cada candidato com `cached: true` quando existe
`.cache_gutendex/{id}-h.html`, e reordena a lista: **não-ingerido e cacheado
primeiro**, depois não-ingerido por `download_count`, ingeridos por último. O
`SYSTEM_PROMPT` ganha uma frase dizendo que um candidato `cached` já está no
disco e ingere sem download.

A leitura é do disco, direto, no processo do agente — **não** um campo novo no
`GET /discover`. O spec de 2026-09-01 declara "não muda nada em `src/`" como
não-objetivo do agente, e essa é a razão de não pôr o campo na API. O preço:
o agente assume que roda na mesma máquina que a `acervo-api`, o que já é
verdade para todo o resto do desenho (`http://127.0.0.1:8000`, LM Studio em
`localhost`). Se um dia a API rodar noutro host, essa anotação passa a mentir
e o campo tem que migrar para o `/discover`.

### 2.7 O teto de chamadas

`max_calls` sobe de 40 para 200. Dez ciclos — cada um com `discover`, um ou
mais `ingest`, vários `job_status`, `search` e `record` — não cabem em 40, e
o teto cortaria o episódio antes da regra nova ter qualquer efeito.

O teto continua sendo o fim de linha absoluto: um modelo que entra em laço
fecha o episódio ali, com `"episode closed at the call ceiling"`.

## 3. O que isso custa

Um episódio deixa de ser "uma boa quantidade de trabalho" e passa a ser "uma
pergunta até o fim". Uma pergunta que o acervo não pode responder gasta 10
ingestões inteiras antes do agente seguir adiante — minutos por livro. É o
comportamento pedido, e o número 10 é o botão para ajustá-lo.

## 4. Arquivos

- `tools/agent/state.py` — uma leitura nova, `already_in_acervo`. Método, não
  coluna: o esquema não muda.
- `tools/agent/episode.py` — designação da pergunta, digest, `SYSTEM_PROMPT`.
- `tools/agent/toolbox.py` — guarda de `end_episode`, contador de ciclos,
  guarda de re-`record`, recusa de reingestão, anotação `cached`, escrita em
  `unanswered_questions.txt`.
- `tools/agent/__main__.py` — `--max-calls` de 40 para 200.
- `docs/superpowers/specs/2026-09-01-agente-autonomo-acervo-design.md` — a
  tabela de ferramentas e as regras que mudaram.

Nada em `src/`. Nenhuma migração: o `state.db` não ganha coluna nenhuma.

## 5. Testes

Em `tests/test_agent_toolbox.py` e `tests/test_agent_episode.py`, seguindo a
convenção do arquivo — cada teste nomeia o dano que previne.

- `end_episode` recusado com a pergunta do episódio aberta.
- `end_episode` liberado quando ela vira `answered`.
- `end_episode` liberado no 10º ciclo, e a pergunta aparece no arquivo.
- `end_episode` livre quando não há pergunta designada.
- A primeira pergunta gravada num currículo vazio vira a designação.
- Re-`record` sem ingestão completada desde o veredito anterior é recusado.
- Um `record` `answered` não incrementa o contador.
- `ingest` de um livro já ingerido é recusado, e a mensagem manda pegar outro.
- `_discover` marca `cached` pelo que existe no disco e ordena cacheados na
  frente dos não cacheados.
- A escrita em `unanswered_questions.txt` deduplica e não escreve timestamp.
