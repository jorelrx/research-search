# Mente de conhecimento: Neo4j + LLM a serviço do forge-videos — análise e plano

**Data:** 2026-11-20
**Estado:** aprovado em 2026-11-20 com as decisões da seção 9
**Escopo:** `research` (principal) e `forge-videos` (consumidor)

## 1. Por que este documento existe

O pedido: um terceiro banco, Neo4j, ao lado do Postgres e do Qdrant, que eleve o
*entendimento* dos livros ingeridos — uma "mente de conhecimento" —, e uma LLM
dentro do `research` ajudando essa mente a crescer. Quem se beneficia no fim é o
`forge-videos`, que transforma o acervo em roteiros do canal Conquistas Cósmicas.

Antes de desenhar, olhei como o forge usa o acervo de verdade e onde ele falha.
O desenho abaixo responde a essas falhas, não a uma ideia geral de "grafo".

## 2. Como o forge usa o acervo hoje

Pipeline LangGraph: `tema → research → plan → write → review`, com volta de
`review` e de `write` para `research`.

| etapa | chamada ao acervo | o que a LLM faz |
|---|---|---|
| `tema` | `GET /search` por candidato, `GET /books` | propõe temas pela dor do espectador; um 2º passo julga quais o acervo sustenta |
| `research` | `GET /books` (catálogo), `GET /search?top=8` por query (3–5 queries), `GET /discover` na lacuna | formula queries no idioma do livro; **juiz de relevância** filtra o pool; sintetiza o brief |
| `write` | — | redige 9 seções citando `path` das passagens |
| `review` | — | `fact_check`, `canal`, `retention`, `story`; pode mandar `verificar` de volta ao research |

Usado: só `/search`, `/books`, `/discover`, `/health`. **Não usado:** `rerank`,
`neighbours`, `/divisions/search`, `/books/search`, leitura de fragmento inteiro.
O `/search` devolve `path`, título, autores, breadcrumb, texto e score — **sem
`voice` nem `role`**, embora o Postgres guarde os dois.

## 3. Onde falha — evidência medida

Fontes: 7 runs em `forge-videos/output/runs/`, 56 registros em
`dados/respostas_ruins.jsonl`, 79 linhas em `dados/unanswered_questions.txt`.

**F1 — Abismo de vocabulário (a maior concentração de lacunas).** Os temas do
canal são dores modernas em português ("O que significa procrastinar?" 8,
"Como lidar com aquilo que não controlamos" 6, "O paradoxo da escolha" 6,
"Por que descansar dá culpa…" 3); o corpus é filosofia dos séculos XVIII–XIX em
inglês, alemão e chinês. A query "a procrastinação como mecanismo de regulação
emocional" não tem par no texto de William James, que fala de *the will*,
*obstructed will*, *explosive will*. A busca densa atravessa idiomas, mas não
atravessa **épocas de vocabulário**. "O que é a ética?" sozinho gerou 19
registros ruins: tema-disciplina, sem recorte.

**F2 — Fidelidade interpretativa.** 17 notas `fact_check` nas 7 runs; a run
`20261116-091350` precisou de 9 rodadas de revisão. As notas não acusam citação
inexistente — acusam **leitura errada do que a passagem faz**:
- tese vs. redução ao absurdo ("apresenta como tese de Bergson algo que, na
  passagem, é um passo de redução ao absurdo");
- causa vs. paralelo ("atribui a Bergson uma ligação causal que as passagens
  não fazem");
- acréscimo vs. consequência; deriva na tradução livre ("not unperceived, but
  rather unnoticed").

O revisor pega o erro depois que o redator o comete. Cada volta custa uma
rodada de escrita inteira.

**F3 — Convergência inventada entre autores.** "Os dois condenam a mesma linha
[...] Porque ela foi emprestada" — o critério valia para Steiner, não para
Bergson. O roteiro do canal vive de pôr autores em diálogo; o acervo não sabe
nada sobre relação entre autores, então a LLM do forge inventa.

**F4 — Voz errada na fonte.** No livro 60333 (*Selections from the Writings of
Kierkegaard*), 175 fragmentos de conteúdo estão como `voice=author`, inclusive o
comentário do organizador ("In previous works Kierkegaard had already
intimated…"). O forge não recebe `voice`, e mesmo que recebesse, a voz é por
divisão, não por frase.

**F5 — Queries degeneradas.** Uma query literal "Nenhuma"; alegações inteiras
usadas como query na verificação ("Confirmado: Kierkegaard afirma que…
[Kierkegaard, The Concept of Anxiety, 1844]").

## 4. O que o projeto já tentou (não repetir)

| quando | o quê | desfecho |
|---|---|---|
| 2026-07-25 | Neo4j com grafo estrutural + entidades/relações (spaCy, GLiNER, GLiREL) + enriquecimento por LLM | **removido** em 07-30 por custo de complexidade: um container, três modelos de NLP e duas camadas de código, sem medição que o justificasse |
| 2026-09-02 | "Grafo de pensamentos": Neo4j **derivado e descartável**, arestas `ECHOES` entre livros via Qdrant, temas por Louvain, sem LLM | implementado no branch `worktree-grafo-de-pensamentos` (17 commits, nunca mesclado, anterior ao schema 5.0); spec seguinte "grafo navegável" (09-04) não construído |
| sempre | "nenhuma LLM no acervo" | a LLM vive como consumidora (`tools/agent`, LM Studio) |

Lições: (a) entidade nomeada genérica (pessoa, lugar) não resolve nenhuma das
falhas F1–F4; (b) o grafo só se paga se for **derivado** — reconstruível, nunca
fonte de verdade; (c) toda saída de LLM no acervo precisa de verificação por
código, ou o acervo passa a fabricar o mesmo erro de atribuição que o revisor do
forge caça.

## 5. Abordagens consideradas

**A. Retomar só o grafo de pensamentos (sem LLM).** Porta o branch para o
schema 5.0: grafo estrutural + `ECHOES` + temas. Barato, já medido e calibrado.
Resolve parte de F3 (aponta pares de passagens próximas entre livros), mas não
diz *como* se relacionam, não cruza vocabulário moderno (F1), não sabe o que uma
passagem afirma (F2) nem quem fala (F4).

**B. Mente anotada: LLM extrai, código verifica, Neo4j projeta.** *(recomendada)*
A LLM lê cada fragmento uma vez, fora do caminho de busca, e produz anotações
estruturadas — conceitos, afirmações com postura e falante, relações entre
afirmações de autores diferentes. Toda anotação carrega um **trecho literal**
que o código confere contra o texto no Postgres; o que não confere é descartado.
As anotações moram no Postgres (verdade); o Neo4j é a projeção navegável,
reconstruível a qualquer momento. Ataca F1–F4 diretamente.

**C. Mesma mente, sem Neo4j.** As anotações de B em tabelas do Postgres e uma
coleção de afirmações no Qdrant; travessias por SQL recursivo. Menos um
container, mas as perguntas que o forge mais precisa — "quem mais fala deste
conceito, concordando ou discordando, a dois saltos" — ficam caras de escrever e
de manter em SQL, e o usuário pediu Neo4j explicitamente.

Recomendo **B**, construída sobre o que A já tem (o `ECHOES` vira o gerador de
pares candidatos para a LLM classificar — sem ele, comparar todo par de
afirmações é quadrático).

## 6. Desenho proposto (abordagem B)

### 6.1 O que a mente sabe

```
(:Book)-[:HAS_DIVISION]->(:Division)-[:HAS_FRAGMENT]->(:Fragment)      estrutural, do Postgres
(:Author)-[:WROTE]->(:Book)
(:Fragment)-[:ECHOES {score}]->(:Fragment)                                vetorial, sem LLM

(:Concept {id, label_pt, label_en, aliases[]})                            LLM + código
(:Fragment)-[:DISCUSSES {weight, quote}]->(:Concept)
(:Concept)-[:BROADER|RELATED]->(:Concept)

(:Claim {id, text_pt, stance, quote, speaker})                            LLM + código
(:Fragment)-[:STATES]->(:Claim)-[:ABOUT]->(:Concept)
(:Claim)-[:SPOKEN_BY]->(:Author)          // falante real: autor, organizador, autor citado
(:Claim)-[:AGREES|OPPOSES|REFINES|ANSWERS {quote_a, quote_b}]->(:Claim)   LLM sobre pares ECHOES
```

- **`Concept.aliases`** inclui o vocabulário moderno em português ("procrastinação",
  "culpa por descansar") ligado ao vocabulário da obra (*akrasia*, *obstructed
  will*, *Müßiggang*). É o que fecha F1: o forge pergunta pelo conceito, não
  por palavras.
- **`Claim.stance`** ∈ `asserts | rejects | reports | hypothesis | reductio |
  example` — exatamente as distinções que o revisor cobra em F2.
- **`Claim.speaker`** separa autor de organizador, tradutor e autor citado — F4.
- **Relações entre afirmações** só entre livros diferentes, só sobre pares que o
  `ECHOES` já aproximou, cada uma com os dois trechos — F3.

### 6.2 Regras que não se negociam

1. **Âncora literal.** Toda anotação tem `quote` que precisa ser substring
   (normalizada de espaço) do `fragment.text`. Verificado por código antes de
   gravar. Falhou → descartada e contada. É a mesma disciplina do gabarito
   (`contains` copiado do corpus, nunca digitado).
2. **LLM fora do caminho de leitura.** `/search` e os novos endpoints de leitura
   nunca chamam modelo. A LLM só roda dentro de jobs no `JobWorker`.
3. **Postgres é a verdade; Neo4j é derivado.** Anotações em tabelas próprias,
   com `model`, `prompt_version` e `acervo_version`. `POST /admin/graph/rebuild`
   recria o Neo4j inteiro a partir do Postgres. Perder o Neo4j custa minutos,
   nunca uma reanotação.
4. **Versionado com o acervo.** As anotações vivem no database da
   `ACERVO_VERSION` (ver CLAUDE.md, "Versões do acervo"). Neo4j Community tem
   um único database de usuário: o grafo projeta a versão que o processo serve,
   e trocar de versão é um rebuild.
5. **Anotação faz parte da ingestão (D3).** Todo livro ingerido é anotado; os
   já ingeridos entram por backfill sequencial no worker. A etapa é retomável
   por fragmento e nunca derruba a ingestão: provider fora do ar deixa o livro
   pesquisável e a anotação pendente.

### 6.3 Onde a LLM entra no código

Seguindo as camadas do projeto:

- `domain/annotation/` — dataclasses `Concept`, `Claim`, `ClaimRelation`,
  `Annotation` (com `quote`), a função pura `anchored(quote, text) -> bool`, e
  `ports.py` com `Annotator` (fragmento → anotações) e `RelationJudge`
  (par de afirmações → relação). Stdlib only.
- `application/annotation/` — `AnnotateFragments` (lote de fragmentos →
  verifica âncora → grava), `RelateClaims` (pares de `ECHOES` → relação),
  `ProjectGraph` (Postgres → Neo4j). Mesmo `ProgressReporter` dos outros jobs.
- `infrastructure/llm/` — adaptador do `Annotator` sobre um endpoint
  `infrastructure/llm.factory.chat_model` (provider por configuração; ver
  decisão D2), saída estruturada por JSON Schema, sem retry que gaste cota.
- `infrastructure/persistence/neo4j/` — driver e repositórios; `postgres/` ganha
  as tabelas de anotação.
- `presentation/` — jobs `annotate` e `relate` no `JobWorker`; endpoints de
  leitura (6.4).

`tests/test_stores.py` e os bans de `test_dependency_rule.py` mudam
deliberadamente: `neo4j` e `openai` passam a ser permitidos **só** em
`infrastructure/`; `domain/` continua stdlib.

### 6.4 O que o forge passa a perguntar

| endpoint | responde | falha que ataca |
|---|---|---|
| `GET /concepts/search?q=procrastinação` | conceitos cujo rótulo ou alias casa, com contagem de livros | F1 |
| `GET /concepts/{id}/positions` | por autor: afirmações com `stance`, `speaker`, `quote`, `path` | F2, F4 |
| `GET /concepts/{id}/debate` | pares de afirmações de autores diferentes e a relação entre elas, com os dois trechos | F3 |
| `GET /search` (existente) | + `voice`, `role` e, quando houver, as afirmações do fragmento | F2, F4 |

O forge troca, no `research`, "formular 5 queries no idioma do livro" por
"resolver o tema em conceitos → pedir posições e debate → completar com
`/search`". O juiz de relevância recebe afirmações já tipadas em vez de 200
caracteres crus. O revisor confere a redação contra `stance` e `quote`.

## 7. Plano de implementação, por fases

Cada fase termina com uma medição; a seguinte só começa se a anterior mover o
número. Medidas-base (2026-11-20): **17** notas `fact_check` em 7 runs (máx. 9
rodadas de revisão numa run), **56** respostas ruins concentradas em 10 temas.
A Fase 0 começa fixando 5 temas de controle (entre eles "procrastinar" e "o que
não controlamos") para medir antes/depois no mesmo conjunto.

### Fase 0 — Ganhos sem grafo (dias)
Ataca F4/F5 e parte de F2 com o que já existe.
1. `research`: expor `voice`, `role` e `language` em `PassageOut`.
2. `forge`: usar `rerank=true` nas buscas que vão ao juiz (medido: top-3 89→92%,
   e é o único que recupera ortografia antiga) e pedir o **texto inteiro**
   (`excerpt=0`) para a síntese — hoje o forge pede `excerpt=160` e corta
   fragmentos de ~350 palavras pela metade; redução ao absurdo e acréscimo só
   se distinguem com o resto do parágrafo.
3. `forge`: descartar queries degeneradas ("Nenhuma", < 3 palavras); no handoff
   `verificar`, transformar a alegação em query afirmativa curta.
4. A voz do 60333 (organizador ≠ autor) **não** se corrige por regra de divisão:
   a mistura acontece dentro da mesma divisão. Fica para `Claim.speaker`
   (Fase 2).

**Pronto quando:** uma run de controle repetida tem menos notas `fact_check` de
atribuição de voz e nenhuma query degenerada.

### Fase 1 — Fundação do grafo (sem LLM)
1. Neo4j de volta no `docker-compose.yml`, versão fixa, bind mount em
   `dados/neo4j/`; `acervo infra` provisiona constraints; `/health` reporta.
2. Portar do branch `worktree-grafo-de-pensamentos`: grafo estrutural,
   `ECHOES` e o job `link`, adaptados ao schema 5.0 e à API atual.
3. `POST /admin/graph/rebuild` e teste que prova que o grafo é derivável.

**Pronto quando:** rebuild do zero reproduz o grafo; `GET /books/{id}/echoes`
responde para os livros da 1.0.1.

### Fase 2 — Anotação por LLM (conceitos e afirmações)
1. Tabelas `concept`, `concept_alias`, `fragment_concept`, `claim`,
   `annotation_run` (modelo, prompt, versão, contadores de âncora rejeitada).
2. Porta `Annotator`, adaptador LLM, `AnnotateFragments` com verificação de
   âncora; job `annotate` por livro ou por lista de fragmentos.
3. Resolução de conceito: o mesmo conceito vindo de livros diferentes vira um
   nó só (rótulo normalizado + vizinhança densa do rótulo; a LLM só desempata).
4. Gabarito de anotação: 30 fragmentos anotados à mão (stance, speaker,
   conceito) para medir precisão — inclui o f19 de Bergson (reductio) e o 60333.

**Pronto quando:** ≥ 95% das âncoras conferem; stance e speaker com precisão
≥ 85% no gabarito de anotação.

### Fase 3 — Relações entre autores
1. `RelateClaims` sobre pares `ECHOES` cujas afirmações compartilham conceito.
2. Projeção no Neo4j; endpoints `/concepts/*` (6.4).

**Pronto quando:** amostra auditada de 40 relações com ≥ 80% concordando com a
leitura humana.

### Fase 4 — Integração no forge
1. Novo caminho no agente `research`: tema → conceitos → posições + debate →
   `/search` complementar. Feature flag, para comparar com o caminho atual.
2. `write` e `review` recebem `stance`/`speaker`/relação junto de cada fonte.

**Pronto quando:** em 5 temas repetidos nos dois caminhos, notas `fact_check`
caem ≥ 50% e rodadas de revisão caem.

### Fase 5 — Crescimento guiado pela demanda
1. Lacunas do forge (`respostas_ruins.jsonl`) viram **conceitos procurados**:
   conceito sem posições suficientes → `/discover` → ingestão → anotação dos
   livros novos e dos fragmentos que o `ECHOES` liga ao conceito.
2. O `tools/agent` (que já faz currículo, descoberta e ingestão) ganha esse
   circuito — e a realimentação do forge (spec de hoje) passa a alimentar
   conceitos, não só perguntas.

## 8. Riscos

- **Custo da LLM.** ~9 mil fragmentos indexáveis na 1.0. Anotar tudo com um 9B
  local a 20–60 s por fragmento são 50–150 h de GPU, disputando com BGE-M3 e com
  o broker de GPU do forge. Mitigação: demanda primeiro (7.3), lotes de
  fragmentos por chamada, e a decisão D2.
- **A LLM do acervo repetir o erro que o revisor caça.** Mitigação: âncora
  literal obrigatória, `stance` com gabarito próprio, e o forge continua
  tratando só passagem como evidência — a anotação orienta, o trecho prova.
- **Voltar ao cenário de 07-30.** Mitigação: Neo4j derivado, fases com corte por
  medição, e um único caminho de LLM (sem spaCy/GLiNER/GLiREL).

## 9. Decisões do usuário (2026-11-20)

- **D1 — Princípio novo:** "nenhuma LLM durante a busca, e nada gravado sem
  trecho literal conferido". Substitui "nenhuma LLM no acervo" no CLAUDE.md.
- **D2 — Provider selecionável.** A anotação roda por `lm-studio`, `codex` ou
  `claude`, escolhido pelo usuário em configuração (`RESEARCH_LLM_PROVIDER`,
  `RESEARCH_LLM_MODEL`). Modelo ativo pedido: **`gpt-6.2-sol`** via `codex`.
  Constatado em 2026-11-20: o `codex` CLI recusa `gpt-6.2-sol` e
  `gpt-6.1-sol` (`model_not_found`) mesmo depois de um `codex login` novo,
  enquanto o endpoint Codex chamado por HTTP com o mesmo login serve os dois.
  **Decisão revista no mesmo dia, a pedido do usuário: o `codex` usa o
  transporte do forge-videos** (`FORGE_CODEX_TRANSPORT=native`) — HTTP direto
  em `chatgpt.com/backend-api/codex/responses`, lendo e renovando o login
  oficial em `~/.codex/auth.json` no lugar (sem copiar, com o mesmo lock do
  forge), `store=false`, sem ferramentas, resposta de outro modelo é erro.
  Implementado em `infrastructure/llm/` (`codex.py`, `codex_auth.py`),
  conferido com `python tools/check_llm.py`. `claude` continua só pelo CLI
  oficial (`claude -p`): o login da assinatura Anthropic só pode ser usado
  pelas ferramentas da Anthropic. `lm-studio` é o endpoint OpenAI-compatible
  local.
- **D3 — A anotação é uma etapa da ingestão.** `POST /books/{id}/ingest` ganha
  uma etapa de anotação depois dos vetores. Os livros já ingeridos são
  anotados por um job de backfill que o worker processa **em sequência**, um
  livro por vez, como já faz com ingest e reindex. Isso substitui o "guiado pela
  demanda" de 6.2.5 e da Fase 5 como *gatilho*; a demanda continua decidindo
  quais livros novos entram. Consequência aceita: o custo de 8 vira tempo de
  ingestão — a etapa precisa ser retomável e não pode travar o resto da
  ingestão quando o provider estiver fora (a falha fica registrada e o livro
  segue pesquisável sem anotação).
- **D4 — Começar pela Fase 0 e seguir as fases em ordem.**

## 10. Deixado para quem implementar

Versão exata do Neo4j e do driver; formato do JSON Schema da anotação; tamanho
do lote por chamada; algoritmo exato de resolução de conceito; nome final dos
endpoints. Cada fase vira um plano próprio em `docs/superpowers/plans/`.
