# Busca semântica no acervo — teoria, diagnóstico e melhorias

Este documento explica como a busca do `acervo search` funciona por dentro — os
conceitos de recuperação de informação que ela aplica, o caminho exato de uma query
pelo código —, registra o diagnóstico medido sobre o acervo real e cataloga as
melhorias possíveis em ordem de custo/benefício.

**Estado (2026-07-31):** M1, M2, M4 e a maior parte da M6 estão implementadas — as
duas falhas medidas na seção 3 foram corrigidas e verificadas. A M4 (rerank) ficou
atrás da flag `--rerank` e **fora do padrão**: medida sobre 48 perguntas, ela piora
o resultado. M3 e M5 seguem pendentes. Cada melhoria abaixo diz o próprio estado.

A seção 5 virou ferramenta (`tools/evaluate.py`) e a **seção 6 é o resultado dela**
— inclusive a decisão de tirar a estratégia `sparse` do padrão. Se você só vai ler
uma parte deste documento, leia a 6.

Convenção do projeto: prosa em português, identificadores, comandos e nomes de
arquivo em inglês.

---

## 1. Conceitos

### 1.1 Recuperação densa (bi-encoder)

A estratégia `dense` representa query e documento como vetores de 1024 dimensões
(`dense_dim` em `src/infrastructure/config/settings.py`) produzidos pelo BGE-M3
(`src/infrastructure/embeddings/bge_m3.py`) e mede a proximidade por **similaridade
de cosseno** no Qdrant. O modelo é um *bi-encoder*: query e documento são
codificados **separadamente** — o vetor do documento é calculado uma vez na
ingestão e congelado; na busca só a query é codificada. É isso que torna a busca
barata (uma passada de modelo + um k-NN aproximado), e é também a limitação: o
modelo precisa comprimir todo o significado do texto num único vetor **antes** de
saber qual pergunta será feita.

O ponto forte é paráfrase e semântica: "agir sem se abalar" encontra *apatheia*
sem compartilhar uma palavra sequer (docstring de
`src/infrastructure/persistence/qdrant/repositories/dense_strategy.py`). O ponto
fraco é o oposto: correspondência exata de superfície ("Off with her head") não
recebe nenhum bônus por ser literal — é só mais um vizinho no espaço vetorial.

### 1.2 Recuperação esparsa (lexical weights)

A estratégia `sparse` usa a segunda saída do BGE-M3: **lexical weights**, um vetor
esparso onde cada dimensão é um token do vocabulário e o valor é a importância
aprendida daquele token no texto — na prática, um BM25 aprendido pelo modelo, em
vez de calculado por frequência. O Qdrant indexa esses vetores com `modifier=IDF`
(configuração da coleção em `src/infrastructure/persistence/qdrant/collections.py`),
que rebaixa tokens comuns no corpus.

O ponto forte é o inverso do denso: termos raros, nomes próprios, grafia de época
("elle", "sciencia") — casos onde o vetor denso, treinado em língua moderna, erra
(docstring de `sparse_strategy.py`). Os pontos fracos, ambos **medidos** neste
acervo (seção 3):

- **Stopwords valem ~0.** Numa frase feita quase só de palavras funcionais
  ("off with her head"), o peso aprendido de `off`/`with`/`her` é ~0 e sobra só
  `head` — a frase exata perde a vantagem lexical que deveria ter.
- **Cross-lingual degenera.** Query em português contra corpus em inglês quase não
  compartilha tokens: os scores esparsos caem para ~0 (alguns negativos), mas a
  lista ainda é devolvida e entra na fusão como se fosse informativa.

### 1.3 Por que híbrido, e por que RRF

Denso e esparso erram em lugares diferentes, então a busca roda os dois e funde. O
problema: os scores não são comparáveis (cosseno ∈ [-1, 1] de um lado, soma de
pesos lexicais sem limite do outro), então somar scores brutos não funciona —
comentário de abertura de `src/domain/retrieval/rrf.py`.

**Reciprocal Rank Fusion** resolve ignorando os scores e usando só as **posições**.
Cada lista contribui, para o documento na posição `p`:

```
contribution = weight / (k + p)          # rrf.py:44
```

com `k = 60` (`rrf_k` em `settings.py`) e `weight` por estratégia
(`settings.py:92-94`). Papel de cada parâmetro:

- **`k` amortece o topo.** Sem ele, a posição 1 valeria 1.0 e a posição 2 valeria
  0.5 — o topo de uma lista dominaria tudo. Com `k=60`, posição 1 vale 1/61 e
  posição 10 vale 1/70: a diferença é suave, e um documento que aparece **bem em
  duas listas** supera um que aparece **excelente em uma só**. `k=60` é o valor do
  artigo original (Cormack et al., 2009) e o default da indústria.
- **`weight` expressa confiança na estratégia.** `dense` e `sparse` valem 1.0,
  `lexical` 0.8 e `structural` 0.5. Os dois primeiros e o `lexical` estão em uso;
  `structural` segue reservado até a M3 (seção 4). Note que o peso só pondera a
  contribuição de uma lista — ele **não** consegue anular uma lista ruim, que é
  por que os pisos da seção 6.2 existem.

Uma propriedade do RRF que importa no diagnóstico: **ele não sabe quando uma lista
é lixo**. Uma lista de scores ~0 contribui exatamente como uma lista de scores
altos — só as posições contam. É a raiz da falha cross-lingual medida.

### 1.4 Small-to-big (janela recupera, fragmento entrega)

Fragmentos de ~350 palavras (`fragment_target`) são bons para **ler**, mas ruins
para **vetorizar**: quanto mais texto num único vetor, mais diluído o significado.
A solução, implementada na spec
`docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`:

- **Indexar pequeno**: cada fragmento é fatiado em janelas de ~150 palavras com
  overlap de 1 sentença (`src/application/chunking/slice_windows.py`; valores em
  `settings.py:79-80`, `window_target` / `window_overlap_sentences`). Cada janela
  vira um ponto no Qdrant com vetores denso + esparso próprios.
- **Entregar grande**: o payload do ponto carrega a chave do **fragmento pai**
  (`book_id` + `path` — ver `upsert_fragments` em
  `src/infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py`).
  O texto da janela **não é armazenado no Qdrant** — quem recupera é a janela,
  quem chega ao usuário é o fragmento inteiro, hidratado do Postgres.

Consequência estrutural: uma lista de resultados pode trazer o mesmo pai várias
vezes (uma por janela). `_best_per_key` (`rrf.py:12`) colapsa mantendo só a
primeira ocorrência — o pai vale o rank da sua **melhor** janela. Somar as
contribuições favoreceria fragmentos longos (mais janelas = mais bilhetes de
loteria), como explica o docstring da função. Essa mudança foi medida: rank-1
saltou de 39% para 69% na bateria de 36 consultas
(`docs/medicoes/2026-07-28-linha-base-busca.txt` →
`2026-07-28-resultado-busca.txt`).

### 1.5 Cross-encoder vs bi-encoder (rerank)

Um **cross-encoder** recebe query e documento **juntos**, no mesmo forward pass, e
devolve um score de relevância. Como o modelo vê os dois textos ao mesmo tempo,
cada palavra da query pode atender a cada palavra do documento (atenção cruzada) —
é ordens de grandeza mais preciso que comparar dois vetores pré-computados. O custo
é o espelho disso: **um forward pass por par** (query, candidato); não existe
índice possível. Por isso o padrão da indústria é o funil: recuperação barata
(bi-encoder + esparso + RRF) traz ~dezenas de candidatos, e o cross-encoder
reordena só esse topo.

O projeto já tem o modelo escolhido e configurado —
`reranker_model = "BAAI/bge-reranker-v2-m3"` em `settings.py:64-65` — **sem nenhum
uso no código**. É a melhoria M4.

**Nota — ColBERT/MaxSim:** o BGE-M3 tem uma terceira saída, hoje desligada
(`return_colbert_vecs=False` em `bge_m3.py:86`): um vetor **por token**. O scoring
MaxSim (para cada token da query, o melhor token do documento; soma-se os máximos)
fica entre os dois mundos — interação tardia token a token sem o custo do
cross-encoder — mas exige armazenar todos os vetores de token (storage muito
maior) e reindexar o acervo. Fica documentado como alternativa dentro da M4.

---

## 2. Anatomia da busca atual

O caminho de uma query, do terminal ao resultado:

```
acervo search "<question>" [--top N] [--json] [--explain]
        │
        ▼
prepare_query (application/retrieval/prepare_query.py)
  1 forward do BGE-M3 → Query{text, dense[1024], sparse{token: weight}, ngrams}
        │                                                        └── órfão (§4 M6)
        ▼
SearchAcervo.__call__ (application/retrieval/search_acervo.py)
        │
        ├─ fan-out paralelo (ThreadPoolExecutor, timeout 5s por estratégia,
        │  falha/timeout → lista vazia + warning, nunca crash)
        │     ├─ DenseStrategy  ──► Qdrant query_points using="dense"  ─┐
        │     └─ SparseStrategy ──► Qdrant query_points using="sparse" ─┤ 150 janelas cada
        │                                                               │ (strategy_limit)
        ▼                                                               │
fuse (domain/retrieval/rrf.py) ◄────────────────────────────────────────┘
  _best_per_key: colapsa janelas → fragmento pai (melhor posição vence)
  score = Σ weight/(60 + position);  cutoff = max(top*4, 40)
        │
        ▼
PassageHydrationRepository (Postgres) — texto integral, título, autores, URL
        │
        ▼
dedup por obra (work_key + text[:120]) → corta em top (default 8)
        │
        ▼
Neighborhood.expand — só top-3: vizinhos (global_order ± 1) + notas citadas
        │
        ▼
print_passages / as_json (presentation/formatters/)
```

Ponto a ponto, com as referências:

1. **Codificação da query** — `PrepareQuery`
   (`src/application/retrieval/prepare_query.py`) faz **um único** forward do
   BGE-M3 que produz denso e esparso de uma vez. Query e documento são codificados
   de forma idêntica (mesmo `encode`, `max_length=8192` — `bge_m3.py:85-86`).
   Também calcula `Query.ngrams`, que **ninguém consome** (seção 4, M6).

2. **Fan-out** — `SearchAcervo._run_strategies` (`search_acervo.py:71-90`) roda as
   estratégias em paralelo. Cada uma implementa o protocolo `RetrievalStrategy`
   (`src/domain/retrieval/strategy.py`): `execute(query, filters, limit) →
   list[Result]`, sem saber nada das outras nem da fusão. As duas registradas
   (wiring em `presentation/cli/commands/search.py:59` e
   `presentation/cli/container.py:87`) consultam o Qdrant via `query_points` sobre
   os *named vectors* `dense` (1024, cosseno) e `sparse` (modifier IDF), sem
   `score_threshold` e sem prefetch server-side — dois round-trips independentes.
   Cada `Result` traz `book_id`, `path` (do fragmento **pai**, não da janela),
   `score` bruto e o nome da estratégia; a chave de fusão é `book_id:path`
   (`src/domain/retrieval/result.py`).

3. **Fusão** — `fuse` (`rrf.py:34`) recebe as listas, colapsa janelas repetidas do
   mesmo pai (`_best_per_key`), acumula `weight/(k + position)` e corta em
   `max(top*4, 40)` candidatos (`search_acervo.py:43`). Além do score fundido,
   preserva os scores brutos por estratégia (`detail`) — é isso que o `--explain`
   mostra.

4. **Hidratação e dedup** — os candidatos viram `Passage`s com texto integral do
   Postgres; duplicatas da mesma obra com o mesmo início de texto são descartadas
   (`search_acervo.py:56`, assinatura `work_key|text[:120]`); corta em `top`
   (default 8).

5. **Vizinhança** — `Neighborhood.expand`
   (`src/application/retrieval/neighborhood.py`) preenche, **só para os 3
   primeiros** (`passages[:3]`, linha 25), os fragmentos vizinhos por
   `global_order` (`_RADIUS = 1`, linha 15) e as notas de rodapé citadas em
   `fragment.marks`.

6. **Saída** — `--explain` imprime, por passagem, o score bruto de cada estratégia
   que a encontrou (`src/presentation/formatters/console.py:41-44`); `--json`
   inclui `scores_by_strategy` no payload
   (`src/presentation/formatters/json_output.py:21`). É a ferramenta de
   diagnóstico usada na seção 3.

O único efeito colateral de escrita em todo o `search` é registrar pergunta sem
resposta em `dados/unanswered_questions.txt` — nunca no acervo.

---

## 3. Diagnóstico medido

Bateria de 8 queries (2026-07-31) sobre o acervo com dois livros ingeridos —
**11** (*Alice's Adventures in Wonderland*, Carroll) e **1656** (*Apology*,
Platão) — via `acervo search "<q>" --json`, avaliada manualmente contra o
fragmento/capítulo que um leitor consideraria a resposta certa:

| # | Query | Tipo | Alvo | Resultado |
|---|-------|------|------|-----------|
| 1 | "the unexamined life is not worth living" | frase exata EN | Apology, a frase | ✅ top-1 |
| 2 | "Curiouser and curiouser" | frase exata EN | Alice, cap. II | ✅ top-1 |
| 3 | "Off with her head" | frase exata EN | Alice, caps. VIII–IX | ❌ posições 4–6 |
| 4 | oráculo de Delfos / "wisest of men" | temática EN | Apology | ✅ top-1 |
| 5 | corrupção da juventude | temática EN | Apology | ✅ top-1 |
| 6 | crescer e encolher | temática EN | Alice | ✅ top-1 |
| 7 | tortas roubadas / julgamento | temática EN | Alice, caps. XI–XII | ✅ top-1 |
| 8 | "festa do chá maluca" | temática **PT** | Alice, cap. VII | ❌ posições 4–8 |

**Placar: 6/8 top-1; recall@8 = 100%** (o alvo sempre aparece na primeira página
de 8 — as falhas são de precisão, não de cobertura).

### Falha 1 — frase-stopword ("Off with her head")

Quatro fragmentos contêm a frase exata (`9.f2`, `9.f4`, `10.f3`, `13.f6`), mas
ficaram nas posições 4–6. Causa raiz: o vetor esparso do BGE-M3 dá peso ~0 às
stopwords `off`, `with`, `her` — a query esparsa degenera para ≈ `head`, e a
vantagem lexical da correspondência literal evapora. O denso, por natureza, não
premia literalidade (§1.1). Nenhuma das duas estratégias registradas consegue
expressar "contém exatamente esta sequência".

Evidência de que o dado está lá e é alcançável: no Postgres,
`SELECT … WHERE text ILIKE '%off with her head%'` devolve **exatamente os 4
fragmentos certos**. Já o full-text nativo não serve para este caso:
`phraseto_tsquery('english', 'off with her head')` degenera para `head` (a
configuração `english` descarta stopwords antes do operador de frase) — 32
matches, mesmo problema do esparso. A melhoria M2 nasce desta medição.

### Falha 2 — ruído esparso cross-lingual ("festa do chá maluca")

Query em português, corpus em inglês. O denso **sozinho acertaria**: o fragmento
certo (`8.f1`, o *mad tea-party*) tem dense = 0.477, acima do primeiro colocado
errado (a recapitulação em `13.f7`, dense = 0.437). Mas o esparso cross-lingual
quase não compartilha tokens com o corpus e devolve uma lista de scores ~0 (alguns
negativos) — que entra na fusão RRF com peso 1.0. Como o RRF só vê posições
(§1.3), essa lista sem informação vota com a mesma força de uma lista boa, e o
ruído rebaixa o capítulo certo para as posições 4–8. A melhoria M1 nasce desta
medição.

**Nota de integridade**: durante o diagnóstico, caracteres `�` no terminal
levantaram suspeita de corrupção; verificado no Postgres, os bytes estão íntegros
(`æ` = `0xe6`, `“` = `0x201c`) — era encoding do console do Windows, não dos
dados.

### Histórico

O resultado desta bateria depois da M1 e da M2 está registrado em
`docs/medicoes/2026-07-31-lexical-e-piso-esparso.txt`: **top-1 de 6/8 para 8/8**,
recall@8 mantido em 100%.

A bateria formal anterior (36 consultas, 2026-07-28) está em `docs/medicoes/`:
39% rank-1 na linha de base (`2026-07-28-linha-base-busca.txt`), 69% após
small-to-big (`2026-07-28-resultado-busca.txt`), com a calibração de janelas em
`2026-07-28-calibracao-trechos.txt`. Os números não são comparáveis aos desta
bateria (perguntas e critérios diferentes), mas o protocolo da seção 5 serve para
os dois formatos.

---

## 4. Melhorias priorizadas

Ordenadas por custo/benefício. Cada uma: problema que resolve → esboço → risco.

### M1 — piso de score na `SparseStrategy` — **implementada**

**Problema:** a falha 2. Uma lista esparsa cujo melhor score é ~0 não carrega
informação, mas vota na fusão com peso cheio.

**Esboço:** em `sparse_strategy.py`, após o `query_points`, descartar a lista
inteira quando o score máximo ficar abaixo de um piso ε (~0.05):

```python
if not found or found[0].score < _MIN_TOP_SCORE:
    return []
```

Devolver lista vazia já é o contrato de degradação graciosa do `SearchAcervo`
(estratégia sem resultados simplesmente não vota); nada mais muda. A fusão passa a
ser dense-only nessas queries — que, pela medição, acertaria.

**Risco:** baixo. ε mal calibrado poderia silenciar o esparso em queries válidas
de score naturalmente baixo; calibrar rodando a bateria da seção 5 antes/depois
(na bateria atual, as queries EN legítimas têm scores esparsos bem acima de 0.05).

**Como ficou:** o piso é `sparse_min_top_score` (`settings.py`, env
`SPARSE_MIN_TOP_SCORE`, default `0.05`) em vez de constante de módulo — assim a
calibração da seção 5 se faz por variável de ambiente, sem editar código. Testes em
`tests/test_sparse_strategy.py`. Na bateria de 2026-07-31 a query cross-lingual
passou das posições 4-8 para **top-1**, e o `--explain` mostra só `dense` nela,
confirmando que a lista esparsa foi descartada.

### M2 — estratégia `lexical` (Postgres) — **implementada**

**Problema:** a falha 1. Nenhuma estratégia expressa correspondência literal, e o
peso `lexical: 0.8` está reservado em `settings.py:93` desde o design original.

**Esboço:** novo adaptador implementando `RetrievalStrategy`
(`domain/retrieval/strategy.py`) em
`src/infrastructure/persistence/postgres/repositories/` — por exemplo
`lexical_strategy.py` com `name = "lexical"`:

- **Frase exata**: quando a query vem entre aspas (ou como heurística sempre, para
  queries curtas), `ILIKE '%<frase>%'` sobre `fragment.text` — foi o que achou os
  4 fragmentos certos na medição. Normalizar aspas curvas ↔ retas antes de
  comparar (o corpus usa `“”`/`’`); para acentos, o `schema.sql` já instala a
  extensão `unaccent`. Um índice trigram (GIN em `gin_trgm_ops`) mantém o `ILIKE`
  rápido quando o acervo crescer.
- **Termos**: `websearch_to_tsquery` sobre a coluna `fragment.tsv` já existente
  (GIN `fragment_tsv`, `schema.sql` — populada na ingestão com o `fts_config` do
  idioma do livro), com `ts_rank` como score.
- `Query.ngrams`, hoje órfão (M6), é matéria-prima natural para os candidatos a
  frase.
- Wiring: acrescentar à lista de estratégias em
  `presentation/cli/commands/search.py:59` e `presentation/cli/container.py:87`. O
  peso 0.8 já é aplicado automaticamente pelo `fuse` (`weights.get(strategy)`).

**Risco:** médio-baixo. `ILIKE` sem trigram fica lento em acervo grande (hoje é
irrelevante: ~2 livros); FTS multilíngue exige respeitar o `fts_config` por
livro. A estratégia roda dentro do mesmo fan-out com timeout de 5s — se falhar,
degrada graciosamente como as outras.

**Como ficou:** `infrastructure/persistence/postgres/repositories/lexical_strategy.py`,
com testes em `tests/test_lexical_strategy.py`. Decisões que valem registrar:

- **Frase sem precisar de aspas.** Exigir aspas resolveria o caso do usuário
  avançado, mas a falha medida (`Off with her head`) foi digitada sem elas. A
  heurística é: até 8 palavras a pergunta é tratada como sequência literal
  candidata; acima disso, só com aspas explícitas — prosa longa descreve o que se
  quer, não o que está impresso.
- **Aspas tipográficas.** `phrase_patterns()` gera as duas grafias (`I'm` e `I’m`),
  em vez de normalizar a coluna com `translate()`, que inviabilizaria o índice
  trigram.
- **`ts_rank` sob o `fts_config` de cada linha**, então cada livro é consultado no
  próprio idioma; o acerto literal entra antes de qualquer acerto por termo.
- **`pg_trgm` chega sem `reset`.** `apply_postgres_schema()` reaplica o
  `schema.sql` inteiro a cada `acervo infra start`, e `CREATE EXTENSION/INDEX IF NOT
  EXISTS` são idempotentes — verificado no banco existente. O aviso sobre
  `acervo infra reset` vale para mudança de tabela, não para adição idempotente.
- **`unaccent` ficou de fora** do `ILIKE`: nenhuma das falhas medidas precisa dele e
  ele derrubaria o uso do índice trigram. Reavaliar quando houver acervo em
  português com acentuação divergente.

Na bateria de 2026-07-31 a query de frase-stopword passou das posições 4-6 para
**top-1**.

### M3 — estratégia `structural` (títulos de divisão)

**Problema:** query que **nomeia** um capítulo/cena ("the mad tea-party", "a
sentença da Rainha") depende de o título aparecer no corpo do fragmento. O peso
`structural: 0.5` está reservado em `settings.py:93`.

**Esboço:** duas rotas possíveis, a primeira mais simples:

1. Postgres: `division.title_tsv` + GIN `division_tsv` já existem no
   `schema.sql` (linhas 58-61) — casar a query contra títulos e devolver os
   fragmentos da divisão (via `path`/`global_order`).
2. Qdrant: a coleção `divisions` (dense-only) é criada em
   `infrastructure/persistence/qdrant/collections.py:39-45` e está **totalmente
   morta** — `divisions_collection` não aparece em nenhum outro lugar do `src/`,
   ou seja, ninguém escreve nela nem a consulta: ela é criada vazia a cada
   provisionamento. Esta rota casaria títulos por semântica (não só por lexo), mas
   custa escrever também o lado da ingestão. A rota 1 entrega o mesmo valor sem
   isso.

O peso baixo (0.5) reflete o papel: desempate/ reforço, não protagonista.

**Risco:** baixo. Mapear divisão → fragmentos precisa de uma decisão de rank
interno (todos os fragmentos da divisão empatados? só o primeiro?); começar
simples (primeiro fragmento da divisão) e medir.

### M4 — rerank cross-encoder (`bge-reranker-v2-m3`) — **implementada, opt-in**

**Problema:** o RRF ordena por consenso de posições, sem nunca ler query e texto
juntos. As duas falhas medidas são, no fundo, erros de ordenação com o alvo já
presente no top-8 (recall@8 = 100%) — exatamente o cenário onde rerank brilha.

**Esboço:** o modelo já está escolhido em `settings.py:64-65`. Novo adaptador em
`infrastructure/` (espelhando `bge_m3.py`: mesmo `models_dir`, mesmo tratamento de
`device`, FlagEmbedding `FlagReranker`), aplicado em `SearchAcervo.__call__`
**depois** da hidratação e **antes** do corte em `top` (`search_acervo.py:48-67`):
reordenar os N≈16 primeiros candidatos hidratados pelo score do cross-encoder
sobre `(query.text, fragment.text)`.

- **Opt-in por flag** (`acervo search --rerank`): o custo é um forward por
  candidato — em CPU, segundos a mais por busca; não deve ser o default até ser
  medido.
- O `--explain` ganharia uma linha `rerank raw score …` ao lado dos scores por
  estratégia.
- **Alternativa documentada — ColBERT nativo do BGE-M3**: ligar
  `return_colbert_vecs=True` (`bge_m3.py:86,122`) e rescorar por MaxSim usando os
  multivetores do próprio modelo de embedding, sem segundo modelo. Trade-offs:
  exige **reindexar** o acervo, multiplica o storage no Qdrant (um vetor por
  token) e o suporte a multivetores no Qdrant fixo do projeto (`v1.12.4`)
  precisaria ser verificado. O cross-encoder é o caminho de menor atrito.

**Risco:** médio. Download do modelo (~2 GB) na primeira execução; latência; e o
reranker precisa entrar no painel de progresso (`begin_stage` próprio, como o
carregamento do BGE-M3 em `search.py:run`).

**Como ficou:** porta `Reranker` em `domain/retrieval/ports.py`, adaptador
`infrastructure/embeddings/bge_reranker.py`, estágio em `SearchAcervo._rerank`,
flag `--rerank`, testes em `tests/test_rerank.py`. Três coisas merecem registro:

- **FlagEmbedding não serve aqui.** `FlagReranker.compute_score` chama
  `tokenizer.prepare_for_model`, que o transformers 5.x removeu — a primeira
  execução falhou com `XLMRobertaTokenizer has no attribute prepare_for_model`. Em
  vez de rebaixar o transformers (o BGE-M3 vai bem nele), o adaptador usa
  `AutoModelForSequenceClassification` direto, que é o uso documentado no cartão do
  modelo. `transformers` virou dependência explícita.
- **A degradação graciosa provou-se em campo.** Foi exatamente esse erro que
  apareceu como `warnings` no JSON, com a ordem da fusão preservada e sem crash.
- **O reranker também precisou de piso** (`rerank_min_top_score`, default 0.05).
  Na query cross-lingual **todos** os candidatos pontuaram ~0.0004 enquanto toda
  query respondível passou de 0.71: o cross-encoder não sabia avaliar PT contra
  corpus EN, e a ordem entre valores nulos é ruído — a mesma armadilha da M1, em
  outra camada. Abaixo do piso a ordem fundida é mantida e um `warning` explica.
  Os scores continuam anexados às passagens: suprimir a reordenação é um juízo,
  esconder a evidência seria outra coisa.

**Resultado medido — não é ganho uniforme.** Na bateria de 8 queries, com o piso
ativo: q3 (frase exata) melhorou, passando a trazer os **quatro** fragmentos com a
frase no top-4, sem intruso; q6 voltou ao acerto via piso; q8 perdeu o top-1 (o
cross-encoder prefere, com confiança de 0.81 contra 0.33, um momento posterior do
julgamento à cena de abertura — discutível, não ruído); as demais não mudaram.
Placar: **8/8 sem rerank, 7/8 com**, a ~3x da latência (11 s para 31-42 s em CPU).
Por isso ficou atrás de uma flag e **fora do default**. O caso em que compensa é a
busca por frase, onde ele adensa o topo.

Uma bateria de 8 queries é pequena demais para decidir isso em definitivo — a
recomendação honesta é medir de novo com um conjunto maior antes de considerar
ligá-lo por padrão.

> **Medido depois, com 48 perguntas (seção 6.4): a conclusão acima era otimista
> demais.** Com o gabarito grande o rerank perde três perguntas e não ganha
> nenhuma — nem o ganho em frase exata se confirma. Segue atrás da flag, agora com
> evidência bem mais forte.

### M5 — fusão server-side no Qdrant (documentada, não recomendada agora)

A Query API do Qdrant aceita `prefetch` com `Fusion.RRF`: os dois ramos (denso e
esparso) rodam **num único request**, fundidos no servidor. Ganho: 1 round-trip em
vez de 2, e menos código nosso. Perdas concretas para este projeto:

- some o **peso por estratégia**, do qual M1/M2/M3 dependem. O Qdrant ganhou *Weighted
  RRF* (peso por prefetch) na **v1.17.0**, mas o projeto fixa `qdrant/qdrant:v1.12.4`
  (`docker-compose.yml:18`) — usar pesos server-side seria, antes de tudo, uma decisão
  de subir a versão fixada;
- somem os **scores brutos por estratégia** que alimentam o `--explain` e todo o
  diagnóstico da seção 3;
- estratégias fora do Qdrant (a `lexical` da M2 vive no Postgres) não entram na
  fusão server-side de jeito nenhum.

Fica registrada como opção para um futuro em que latência de round-trip importe;
hoje a fusão client-side (`rrf.py`, pura e testada em `tests/test_fusion.py`) é o
que viabiliza o resto do roadmap.

### M6 — higiene — **parcialmente implementada**

- **Código morto**: `search_dense`/`search_sparse` em
  `fragment_vector_repository.py` (linhas 102 e 147) não têm nenhum chamador — as
  estratégias consultam o Qdrant diretamente. Remover **dos dois lados**: esses métodos
  implementam o Protocol `VectorReader` (`domain/vector_store/ports.py:17-35`), que
  também não é importado em lugar nenhum (só `VectorWriter`, em `remove_book.py` e
  `store_vectors.py`, tem consumidores). Apagar só o adaptador deixaria a interface
  declarada sem implementação nem consumidor.
- **`Query.ngrams` órfão** — *removido*: a decisão prometida à M2 foi tomada contra o
  reaproveitamento. A M2 precisa da pergunta **inteira e na ordem** para casar uma
  sequência literal; n-gramas sem stopword ("Off her head") são exatamente o que
  destrói a frase. Saíram o campo, a função e o docstring que ainda citava a
  `GraphStrategy`.
- **`score_threshold` no Qdrant** — *pendente, adiado de propósito*:
  `query_points` aceita um piso server-side; complementa (não substitui) a M1 — a
  M1 decide sobre a **lista**, o threshold filtra ponto a ponto. Fica para depois
  porque um piso por ponto mal calibrado descarta recall silenciosamente, e a M1 já
  resolveu a falha medida; entra junto com uma bateria maior que consiga calibrá-lo.
- **Documentar cross-lingual** — *desnecessário*: a M1 corrigiu a falha 2, a query
  em português agora acerta em top-1, e não há mais o que avisar em
  `docs/COMO_USAR.md`.
- **Lacuna de testes** — *parcialmente fechada*: `tests/test_sparse_strategy.py` e
  `tests/test_lexical_strategy.py` cobrem as duas estratégias que a M1/M2 tocaram,
  com dublês para Qdrant e Postgres. Continua sem teste o `SearchAcervo` em si
  (fan-out, timeout, degradação, dedup) e a `DenseStrategy`.

---

## 5. Como medir

> **Isto agora é código, não protocolo manual.** `tools/evaluate.py` implementa o
> que esta seção descrevia à mão. O texto abaixo explica o desenho; o comando
> executa. Ver também a seção 6, que é o que a primeira execução revelou.

```bash
python tools/evaluate.py             # ablação sobre as combinações de estratégias
python tools/evaluate.py --rerank    # inclui as configurações com cross-encoder
python tools/evaluate.py --refresh   # re-consulta os bancos em vez do cache
python tools/evaluate.py --book 11 --book 1656   # restringe as seções por livro a estes ids
```

**Conjunto-ouro:** `tests/gold/books/<id>.json` — um arquivo por livro, 100
perguntas sobre cinco livros ingeridos (11 → 30 perguntas, 1656 → 18, 2680 →
15, 22622 → 12, 55752 → 25), marcadas por tipo (`phrase`, `phrase_stopword`, `rare_term`,
`spelling_drift`, `thematic_native`, `thematic_cross`). Três formas de gabarito,
escolhidas por robustez:

- `contains` — uma string literal **verificada no corpus** antes de entrar no
  arquivo. A comparação normaliza aspas tipográficas, então `We're` casa com o
  `We’re` do corpus.
- `division` — o capítulo esperado. Sobrevive a re-fragmentação, ao contrário de
  um `path` fixo, e é o gabarito natural para *Alice* (12 capítulos).
- `paths` — usado no *Apology*, cujas duas divisões são grossas demais para
  discriminar.

**Como não fica lento nem mente:** cada estratégia é consultada **uma vez** por
pergunta e a ranking inteira vai para `.cache_evaluation/`. Cada configuração
then reproduz essas rankings dentro do `SearchAcervo` **real** — mesma fusão,
mesmos pisos, mesmo dedup, mesmo rerank. O que se mede é o caminho de produção,
não uma reimplementação dele que poderia divergir em silêncio.

**Métricas:** top-1, top-3, recall@8 e MRR, no total e por tipo de pergunta.

**O relatório que importa é o último:** a tabela de **degradação** lista, para
cada par de configurações onde uma é subconjunto da outra, as perguntas em que a
maior *perdeu* um acerto que a menor tinha. É a resposta direta à pergunta "algum
método está estragando o resultado de outro?". Qualquer mudança em recuperação
deve deixar essa tabela não-pior.

### Protocolo manual (histórico)

Protocolo repetível, derivado das duas baterias já feitas. Rodar **antes e
depois** de qualquer mudança de recuperação (M1–M5):

1. **Corpus fixo**: os livros ingeridos no momento da medição, registrados no
   cabeçalho do resultado (`acervo list`). As baterias históricas usaram 11 +
   1656.
2. **Queries fixas**: as 8 da seção 3 (ou o conjunto de 36 de
   `docs/medicoes/2026-07-28-*`), cobrindo os tipos: frase exata, frase-stopword,
   temática no idioma do corpus, temática cross-lingual.
3. **Execução**:

   ```bash
   acervo search "<query>" --json > resultado_NN.json
   # ou, para inspeção manual dos scores por estratégia:
   acervo search "<query>" --explain
   ```

4. **Critérios**, por query, contra um gabarito fixo (fragmento(s) ou capítulo
   esperado):
   - **top-1**: o alvo é a primeira passagem;
   - **top-3**: o alvo está entre as 3 primeiras;
   - **recall@8**: o alvo aparece nas 8 devolvidas (default_top).
5. **Registro**: gravar o placar e as observações em
   `docs/medicoes/AAAA-MM-DD-<nome>.txt`, como as medições de 2026-07-28 — é o
   histórico que permite dizer "a M1 subiu top-1 de 6/8 para X/8" em vez de "parece
   melhor".

O `--explain` é a ferramenta de causa raiz: quando uma query erra, os scores
brutos por estratégia dizem **qual** estratégia trouxe o ruído ou deixou de trazer
o alvo — foi assim que as duas falhas da seção 3 foram diagnosticadas.

---

## 6. O que a ablação revelou (2026-07-31, acervo só em inglês)

Primeira execução de `tools/evaluate.py` sobre as 48 perguntas. Números completos
em `docs/medicoes/2026-07-31-ablacao.txt`; o que muda o desenho está aqui.

> **Duas conclusões desta seção não sobreviveram ao acervo bilíngue.** A 6.2
> (o piso resgata o cross-lingual) valia enquanto o corpus fosse monolíngue; a
> 6.4 (o rerank piora) media o rerank sobre uma configuração que deixou de ser o
> padrão. Ver a seção 7. A 6.1 e a 6.3 continuam válidas — e a 6.1 saiu
> reforçada.

### 6.1 O esparso virou redundante quando o `lexical` nasceu

| configuração | top-1 | top-3 | recall@8 | MRR |
|---|---|---|---|---|
| `dense` | 77% | 92% | 96% | 0.846 |
| `sparse` | 79% | 85% | 88% | 0.826 |
| `lexical` | 56% | 56% | 56% | 0.562 |
| `dense+sparse` | 83% | 92% | 96% | 0.881 |
| **`dense+lexical`** | **88%** | **94%** | **96%** | **0.909** |
| `dense+sparse+lexical` | 88% | 92% | 96% | 0.901 |

O confronto direto entre as duas últimas linhas é o resultado do dia. Acrescentar
`sparse` a `dense+lexical` **ganha exatamente uma pergunta e perde exatamente
outra** — ambas cross-lingual:

- ganha `pt-unexamined` (#8 → #1): "a vida sem exame…" contra "the unexamined
  life…" compartilha subtokens (`exame`/`examined`) que o esparso capta.
- perde `pt-trial` (#1 → #7): "o julgamento do Valete de Copas…" faz o esparso
  devolver, em primeiro lugar, um fragmento do *Apology* — livro errado — e o RRF
  conta essa posição como se valesse algo.

Cara-ou-coroa no top-1, e prejuízo em top-3 e MRR. **O esparso saiu do default**
(`STRATEGIES=dense,lexical`); o adaptador continua lá, para um acervo cujos livros
compartilhem o idioma das perguntas.

Vale ser explícito sobre o limite desta conclusão: dois livros, ambos em inglês.
O nicho de projeto do esparso — grafia de época, termo raro em corpus não-inglês —
não é exercitado por este gabarito. Por isso a decisão virou **configuração e não
deleção**, e o harness fica para refazê-la quando houver livro em português.

### 6.2 O piso do esparso funciona, mas não é o instrumento certo

Sem piso, o cross-lingual perde três perguntas (`pt-tea-party`, `pt-death`,
`pt-trial`); com piso, só `pt-trial`. Ou seja, a M1 resgata duas de três.

A que sobra explica por que um piso absoluto não basta: o topo esparso das
perguntas em português vai de 0.011 a **0.177**, e o das perguntas em inglês
começa em **0.107**. As faixas se sobrepõem — nenhum limiar único separa "ranking
cross-lingual inútil" de "ranking magro mas honesto". Reduzir o peso do esparso
(0.5 e 0.3) foi medido também: melhora `pt-trial` (#7 → #6 → #3) mas derruba o
top-1 geral para 85%. Nenhuma calibração salva o esparso neste corpus, o que
reforça 7.1.

### 6.3 Consequência de desenho

O conjunto de estratégias deixou de ser lista fixa em duas cópias
(`container.py` e `commands/search.py`) e virou configuração resolvida em
`presentation/cli/strategies.py`. De quebra, `search.py` passou a usar o
`container`, que agora é de fato o único ponto de composição — como o `CLAUDE.md`
já afirmava e o código ainda não cumpria.

### 6.4 O rerank piora — e só a bateria grande mostrou isso

| configuração | top-1 | top-3 | MRR |
|---|---|---|---|
| `all` | 88% | 92% | 0.901 |
| `all+rerank` | 83% | 92% | 0.877 |
| `all+rerank` sem piso | 77% | 94% | 0.851 |

O cross-encoder perde três perguntas (`ph-queen-tarts` #1→#3, `th-trial-knave`
#1→#2, `th-own-penalty` #1→#2) e **não ganha nenhuma**; `thematic_en` cai de 13/16
para 11/16.

Vale registrar o erro de método que isso expõe: com 8 perguntas o rerank parecia
empate com leve ganho em frase exata, e essa leitura foi escrita no documento. Com
48, ele perde até uma frase exata. **Oito perguntas não decidiam nada.** O piso do
rerank, esse, se confirma — sem ele o cross-lingual perde mais três e o top-1 cai
para 77%.

---

## 7. O que o acervo bilíngue revelou (2026-07-31, 4 livros)

Segunda execução, depois da ingestão de *Aves Migradoras* (22622) e *Dom Casmurro*
(55752), ambos em português e em grafia pré-reforma. Corpus 3,5x maior, 85
perguntas. Números completos em `docs/medicoes/2026-07-31-ablacao-4-livros.txt`.

### 7.1 O piso do esparso deixou de funcionar — e não por calibração

`all` e `all (sem piso)` passaram a dar **idêntico** nas quatro métricas. O piso
não dispara mais em nenhuma pergunta. O topo do score esparso nas perguntas
cross-lingual mudou de faixa:

| corpus | topo esparso cross-lingual | piso 0.05 |
|---|---|---|
| só em inglês | 0.011 – 0.177 | pegava cerca de metade |
| bilíngue | 0.097 – 0.868 | não pega nenhuma |

A causa é uma **mudança de modo de falha**, não de escala. Num acervo só em
inglês, uma pergunta em português não casava com nada: o esparso devolvia ruído
de score ~0, fraco e portanto detectável por um piso. Com livros em português no
acervo, a mesma pergunta casa com alta confiança — no **livro errado**, porque o
que ela compartilha com *Dom Casmurro* é o idioma, não o assunto:

```
pt-cheshire    (pergunta sobre ALICE)    -> 55752 Dom Casmurro    0.443
pt-trial       (pergunta sobre ALICE)    -> 22622 Aves Migradoras 0.240
pt-death       (pergunta sobre APOLOGY)  -> 55752 Dom Casmurro    0.302
xn-bell-ringer (pergunta sobre 22622)    -> 1656  Apology         0.097
```

Um piso mede **força** de sinal. Aqui o sinal está forte e errado, e nenhum
limiar separa os dois casos porque a diferença não está na escala. A M1 continua
correta como defesa contra ranking vazio ou genuinamente ruidoso; ela apenas
deixou de ser a defesa contra deriva cross-lingual.

**O que seria o instrumento certo** — não implementado, registrado: filtrar ou
penalizar por idioma. A coluna `fragment.language` já existe e já tem índice; o
`--language` da CLI já filtra por ela. O que falta é a busca **inferir** o idioma
da pergunta e usar isso como sinal, em vez de exigir que o usuário o declare.
Fica como candidata a M7, com a ressalva de que uma pergunta em português sobre
um livro em inglês é um caso legítimo e não pode ser simplesmente bloqueada.

### 7.2 O esparso piorou, ao contrário do previsto

A medição anterior registrou a previsão de que livros em português exercitariam
o nicho do esparso e talvez o justificassem. O medido foi o oposto: adicionar
`sparse` ao padrão custa quatro acertos cross-lingual, **dois deles saindo
inteiramente das oito devolvidas** — pior que antes, quando a queda máxima era
para #7. `thematic_cross` desaba de 8/14 para 5/14, e os pesos 0.5 e 0.3
amenizam sem resolver.

A decisão de manter `sparse` fora do padrão fica reforçada. Vale registrar que a
razão mudou: antes era redundância com o `lexical`; agora é dano ativo num acervo
multilíngue.

### 7.3 Bug: `unaccent` aplicado de um lado só

O índice era construído com `to_tsvector(config, unaccent(text))` e consultado
com `websearch_to_tsquery(config, question)` — sem `unaccent`. Os dois lados
falavam alfabetos diferentes. Medido direto no Postgres:

```
'coração'  -> lexema 'coraçã'   0 acertos  |  unaccent -> 'coraca'   62
'história' -> lexema 'histór'   0 acertos  |  unaccent -> 'histor'   46
'ópera'    -> lexema 'óper'     0 acertos  |  unaccent -> 'oper'      9
```

Toda palavra acentuada em português falhava na metade FTS do `lexical`.
Invisível num acervo só em inglês. Corrigido, com teste de regressão que ancora
a simetria índice/consulta.

Honestidade sobre o efeito: `lexical` sozinho subiu 53%→54% top-1 e stopword
10/11→11/11; `dense+lexical` **não mudou**. O gabarito não tem pergunta em que o
termo acentuado seja o único caminho até a resposta — lacuna do gabarito tanto
quanto efeito pequeno. A correção vale pela simetria, não pelo número.

### 7.4 O rerank: a ablação estava medindo a configuração errada

A seção 6.4 mediu `all+rerank` — rerank sobre `dense+sparse+lexical`. Mas o
padrão virou `dense+lexical`, e a configuração que o usuário obtém de
`acervo search --rerank` nunca tinha sido medida. Corrigido:

| configuração | top-1 | top-3 | recall@8 | MRR |
|---|---|---|---|---|
| `dense+lexical` | 81% | 89% | 93% | 0.854 |
| `default+rerank` | 81% | **92%** | **95%** | **0.864** |
| `all+rerank` | 80% | 89% | 91% | 0.845 |

Ganha cinco, perde seis, e o saldo não é o que a contagem sugere: quatro das seis
perdas continuam em top-3, enquanto **dois dos cinco ganhos vinham de não
aparecer nas oito** (`sd-agregado` e `th-no-begging`). Daí top-3 e recall subirem
com top-1 empatado.

Continua opcional — empate em top-1 a ~3x da latência não se paga para quem lê só
o primeiro resultado. Mas o texto anterior, que o dava como prejudicial, está
superado.

### 7.5 A fraqueza nova: grafia de época

Categoria nova `spelling_drift`. As formas modernas têm **zero** ocorrências no
acervo: `agregado`/`aggregado`, `teoria`/`theoria`, `seminário`/`seminario`,
`ópera`/`opera`, `filósofos`/`philosophos`. Melhor resultado 3/5, e só com
rerank; o padrão faz 1/5; o `lexical` faz 0/5 por construção.

São duas classes, e só uma foi resolvida:

- **só o acento** (`ópera`/`opera`): alcançável via FTS depois da correção 7.3;
- **consoante** (`agregado`/`aggregado`, `teoria`/`theoria`): fora do alcance de
  `unaccent`. Só o dense (subtokens do BGE-M3) e o rerank pegam, parcialmente.

Opção **não** tomada: tornar o caminho literal (`ILIKE`) insensível a acento.
Custaria o índice trigrama `fragment_text_trgm`, porque `unaccent` não é
`IMMUTABLE` e exigiria função-invólucro mais um índice de expressão. É decisão de
projeto, não conserto de bug.

### 7.6 Lição de método

Duas conclusões caíram, por motivos diferentes e ambos instrutivos:

- *"o piso resgata o cross-lingual"* caiu porque o **corpus** mudou. Estava certa
  para o corpus em que foi medida, e era silenciosamente dependente dele.
- *"o rerank piora"* caiu porque a **configuração de referência** mudou e a
  ablação não acompanhou — continuei medindo o rerank sobre `all` depois que o
  padrão virou `dense+lexical`.

O segundo é o mais transferível: todo estágio opcional precisa ser medido em cima
do padrão **vigente**, não do padrão de quando ele foi escrito.

Foi também por isso que o cache do harness passou a carregar a impressão digital
do corpus (fragmentos indexáveis por livro). Sem ela, esta medição teria
reproduzido em silêncio rankings capturadas contra 434 pontos num índice de 1536,
e nada na tela indicaria o problema. O cache **não** detecta mudança no código de
recuperação — para isso existe o `--refresh`.

---

## 8. Fontes

- **BGE-M3** — modelo: <https://huggingface.co/BAAI/bge-m3>; paper: Chen et al.,
  *BGE M3-Embedding: Multi-Lingual, Multi-Functionality, Multi-Granularity Text
  Embeddings Through Self-Knowledge Distillation* (2024),
  <https://arxiv.org/abs/2402.03216>. Cobre as três saídas (dense, lexical
  weights, ColBERT) usadas ou mencionadas neste documento.
- **Reranker** — <https://huggingface.co/BAAI/bge-reranker-v2-m3>.
- **Qdrant, busca híbrida e Query API** —
  <https://qdrant.tech/articles/hybrid-search/> e
  <https://qdrant.tech/documentation/concepts/hybrid-queries/> (prefetch,
  `Fusion.RRF`, sparse vectors com modifier IDF).
- **RRF** — Cormack, Clarke & Buettcher, *Reciprocal Rank Fusion outperforms
  Condorcet and individual Rank Learning Methods* (SIGIR 2009),
  <https://dl.acm.org/doi/10.1145/1571941.1572114>. Origem do `k=60`.
- **Histórico interno** — `docs/medicoes/2026-07-28-*.txt` e
  `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`.
