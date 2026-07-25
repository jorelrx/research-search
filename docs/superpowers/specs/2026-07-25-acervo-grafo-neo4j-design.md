# Acervo semântico — Plano 2: grafo estrutural + conhecimento (Neo4j)

Sub-projeto derivado de `docs/superpowers/specs/2026-07-25-acervo-semantico-design.md`
("spec mestre"), que já detalha o modelo de dados, os schemas e as regras deste
sub-projeto em §6.3, §7, §8 e §9. Este documento **não redefine** essas seções — ele
recorta a fronteira exata do que este sub-projeto entrega, resolve as decisões que a
spec mestre deixou em aberto para "Plano 2"/"Plano 3", e serve de entrada para o
`writing-plans`.

## 1. Contexto

A "acervo-fundação" (`.superpowers/sdd/2026-07-25-acervo-fundacao/`) entregou
`infra`/`research`/`search` com Postgres + Qdrant (denso + esparso). O Neo4j já está
provisionado (containers no ar, constraints aplicadas, tabelas `enriquecimento` /
`enriquecimento_janela` / `assercao` e coleções Qdrant `divisoes` / `entidades` já
criadas, todas vazias) mas nada escreve nem lê nele. `CLAUDE.md` registra:

> "Neo4j... graph store for structural/entity relationships (constraints are created
> by infra; the graph itself stays empty in this plan — populated starting Plano 2)."
> "openai — generic LLM client, reserved for comum/llm.py (enrichment, Plano 3)."

Este sub-projeto funde as duas frentes: decisão do usuário foi implementar o grafo
estrutural (Camada 1) **e** o enriquecimento por LLM que povoa a camada de
conhecimento (Camada 2), porque E5 (grafo de entidades) não tem o que buscar sem
entidades — e entidades só existem via LLM.

## 2. Fronteira do sub-projeto

**Dentro do escopo:**

- Camada 1 — grafo estrutural (`Livro`/`Autor`/`Assunto`/`Divisao`/`Fragmento`/`Nota` +
  relações), escrito no ingest, sem LLM.
- Camada 2 — conhecimento consolidado (`Entidade` + `MENCIONA`/`RELACIONA`), via
  enriquecimento por LLM (local LM Studio **e** OpenAI real, alternável).
- `search/estrategias/grafo.py` (E5) e `search/vizinhanca.py` (E7).
- Comparação de contagens entre os três bancos (`infra status`, `research listar`).

**Fora do escopo (adiado para sub-projetos seguintes):**

- E4 lexical (Postgres FTS) e E6 estrutural (Qdrant `divisoes`) — não tocam Neo4j.
- E3 rerank (`bge-reranker-v2-m3`).
- Subcomandos `research procedencia` / `lacunas` / `reindexar`.

## 3. Escrita — pipeline de ingestão

Adiciona os passos 6 e 7 da spec mestre (§7) ao `research/ingerir.py`, entre
`etapa='vetores'` (já existe) e `etapa='concluido'`:

```
5. grafo         → Neo4j estrutural + :PROXIMO       [etapa='grafo']
6. enriquecer    LLM → assercao[] → consolidar        [etapa='conhecimento']  padrão ON
7. concluir                                            [etapa='concluido']
```

### 3.1 `research/gravar_grafo.py` (novo)

Camada 1, determinística, sem LLM. Assinatura análoga a `gravar_vetores.gravar`:
recebe `livro: LivroV5` + `fragmentos: list[Fragmento]`, grava via Cypher `MERGE`
(idempotente — reingestão não duplica) os nós e relações de §6.3 Camada 1:

```
(:Livro) (:Autor) (:Assunto) (:Divisao) (:Fragmento) (:Nota)
(:Autor)-[:ESCREVEU|TRADUZIU]->(:Livro)
(:Livro)-[:TRATA_DE]->(:Assunto)
(:Livro)-[:TEM_DIVISAO]->(:Divisao)
(:Divisao)-[:TEM_FILHA]->(:Divisao)
(:Divisao)-[:CONTEM]->(:Fragmento)
(:Fragmento)-[:PROXIMO]->(:Fragmento)     -- por ordem_global, dentro do livro inteiro
(:Fragmento)-[:CITA]->(:Nota)
```

`Autor`/`Assunto` vêm de `livro.autores`/`livro.tradutores`/`livro.assuntos`, já
gravados em Postgres por `gravar_texto.py` — mesma fonte, sem re-derivar nada.

`remover(livro_id: int) -> None` apaga por `livro_id` (`DETACH DELETE` nos nós que
carregam `livro_id`; `Autor`/`Assunto` sobrevivem se referenciados por outro livro).

`research/ingerir.py` chama isso como passo 5 (`etapa='grafo'`), no mesmo padrão
try/`marcar_etapa` já usado para vetores.

### 3.2 `comum/llm.py` (novo)

```python
class Provedor(Protocol):
    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict: ...
```

Duas implementações, escolhidas por `LLM_PROVEDOR` (`.env`, default `local`):

- `ProvedorLocal` — cliente `openai` apontado para `LLM_BASE_URL` (LM Studio,
  `http://localhost:1234/v1`), modelo `LLM_MODELO` (default `qwen/qwen3.5-9b`).
- `ProvedorOpenAI` — cliente `openai` real, `LLM_API_KEY` obrigatória, modelo
  `LLM_MODELO` apontado pelo usuário (ex. `gpt-4o-mini`).

O usuário troca de provedor só editando `.env` (`LLM_PROVEDOR=openai` +
`LLM_MODELO`/`LLM_API_KEY`); nenhum código muda. `NIVEL_MODELO` (§8, em
`comum/config.py`) mapeia `"{provedor}:{modelo}"` → `(nivel, rotulo)`; modelo não
catalogado cai em `NIVEL_PADRAO`.

`response_format={"type": "json_schema", "strict": true}` sempre. Erro de rede/timeout/
JSON inválido é exceção capturada pelo chamador — `estruturar` não engole erro.

### 3.3 `research/enriquecer.py` (novo)

Implementa §8 literalmente:

- Planeja as janelas (contíguas, ~`JANELA_EXTRACAO` tokens de entrada, corte em
  fronteira de fragmento) e grava `enriquecimento` + `enriquecimento_janela` (estado
  `pendente`) **antes** da primeira chamada.
- Cada janela é uma chamada isolada (sem histórico acumulado entre janelas).
  Entidades já canonizadas do livro (dos passes/janelas anteriores) entram no prompt
  para o modelo reaproveitar nomes.
- `erro → estado='erro', PRÓXIMA JANELA` — sem retry, sem backoff, sem recarga de
  modelo. `research enriquecer <id>` reprocessa só o que não ficou `ok`.
- Asserção sem `origem_caminho` é descartada antes de gravar (trava contra
  grafo-lixo). Resolução de entidade em 3 passos: normalização → similaridade densa
  >0,92 na coleção Qdrant `entidades` **e mesmo tipo** → reuso via prompt.
- Grava em `assercao` (append-only, nunca UPDATE/DELETE).
- Ao final do passe, chama `consolidar` automaticamente (mesma regra da spec mestre).

CLI: `research enriquecer <ids...> [--forcar]` roda a etapa isoladamente sobre um
livro já ingerido (não repete texto/vetores/grafo). `research ingerir` roda por padrão;
`--sem-enriquecer` pula (chamadas de LLM custam tempo e, no caso OpenAI, dinheiro).

### 3.4 `research/consolidar.py` (novo)

`assercao[]` (todas, de todos os passes/modelos já gravados) → nós `Entidade` +
arestas `MENCIONA`/`RELACIONA` no Neo4j, fórmula noisy-OR de §8
(`peso_final = 1 − Π(1 − pesoᵢ)`). Puramente derivado do que já está em Postgres —
roda sem chamar LLM, pode ser re-executado a qualquer momento (ex. depois de mudar
`NIVEL_MODELO` ou a fórmula) sem gastar token. CLI: `research consolidar <ids...>`.

### 3.5 Remoção

`research/ingerir.py:remover()` passa a ordem inversa completa da spec mestre §6.4:
Neo4j → Qdrant → Postgres (hoje só faz Qdrant → Postgres).

## 4. Leitura — pipeline de busca

### 4.1 `search/estrategias/grafo.py` (E5, novo)

Mesma assinatura das estratégias existentes: `executar(consulta, filtros, limite) ->
list[Resultado]`. Entrada determinística (sem LLM, §9): n-gramas 1–3 da pergunta
(já extraídos em `preparar.py`) casados contra `Entidade.nome_canonico`/`aliases`
(exato/normalizado); se não achar, similaridade do vetor denso do nome na coleção
`entidades` (>0,92). A partir da entidade: Cypher busca fragmentos que `MENCIONA`,
mais um salto de `RELACIONA` para entidades vizinhas. Registrada em
`search/buscar.py:ESTRATEGIAS` junto com `densa`/`esparsa`. `PESOS["grafo"]` já existe
em `comum/config.py` (0.7) — nada muda ali.

### 4.2 `search/vizinhanca.py` (E7, novo)

Como E3 (rerank) está fora do escopo, a expansão de vizinhança se aplica direto sobre
o **top-3 pós-fusão RRF** (em vez de pós-rerank, como a spec mestre descreve — desvio
documentado, revisitar quando E3 entrar). Para cada uma das 3 passagens: vizinhos
`ordem_global ±1` (consulta Postgres, já tem o índice), notas citadas + sidenotes
(já vêm em `Fragmento.marcas`, sem consulta extra), título da divisão-pai (Postgres
`divisao.caminho_pai`, mesma informação que `CONTEM`/`TEM_FILHA` no Neo4j —
usa Postgres por ser mais simples e já disponível). Chamado em `search/buscar.py`
depois de `fundir`, antes de `_hidratar`.

### 4.3 Degradação graciosa

Já é o comportamento padrão de `_rodar_estrategias` (timeout/exceção → lista vazia +
aviso). Neo4j fora do ar não derruba a busca — E5 some, E1/E2 seguem.

## 5. Consistência entre os três bancos

Por §6.4: Postgres é o árbitro. `infra status` e `research listar` passam a comparar,
por livro: `count(fragmento)` (Postgres) × `points_count` filtrado por `livro_id`
(Qdrant) × `count(:Fragmento {livro_id})` (Neo4j). Divergência aparece como `parcial`
na coluna de etapa, com uma linha sugerindo o comando de correção (reingerir ou
`consolidar`). Isto não é opcional: é o que torna o grafo confiável em vez de "mais um
banco que pode estar desatualizado sem ninguém notar".

## 6. Configuração nova (`.env` / `comum/config.py`)

Já existe em `.env.example` (criado na fundação, "só o enriquecimento usa — Plano 3"):
`LLM_PROVEDOR`, `LLM_MODELO`, `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_TIMEOUT`. Falta em
`comum/config.py`: ler essas variáveis, mais `NIVEL_MODELO` (dict) e `NIVEL_PADRAO`
(§8), `JANELA_EXTRACAO`, `TOKENS_SAIDA_MAX`.

## 7. Verificação (sem testes automatizados)

Segue a convenção da fundação (`restricoes-globais.md`): cada tarefa termina com
comando real, sem `tests/`/`pytest`. Roteiro de verificação deste sub-projeto:

1. `python -m research ingerir 1656` (livro pequeno, já no acervo) — confirma etapa
   `grafo` grava e `cypher-shell` mostra contagem de nós/relações batendo com os
   fragmentos/divisões do Postgres.
2. `python -m research enriquecer 1656` contra LM Studio local rodando — confirma
   `enriquecimento`/`enriquecimento_janela`/`assercao` populados, balanço final
   (`N janelas · M ok · K erro`) impresso.
3. `python -m research consolidar 1656` — confirma `Entidade`/`MENCIONA`/`RELACIONA`
   no Neo4j, e que rodar de novo sem reenriquecer não muda o resultado (idempotente,
   zero chamadas de LLM).
4. `python -m search "<pergunta que bate com entidade conhecida do 1656>" --explicar`
   — confirma E5 aparece na composição do score de pelo menos uma passagem.
5. `python -m infra status` / `python -m research listar` — confirma as três
   contagens batendo (sem `parcial`).
6. Repetir 2–3 com `LLM_PROVEDOR=openai` + chave real, sobre o mesmo livro — confirma
   o segundo modelo consolidando por cima do primeiro (peso final sobe conforme §8).

## 8. Riscos e decisões assumidas

- **Custo do LLM em todo `ingerir`.** Como o enriquecimento é "padrão ON" (spec
  mestre), cada ingestão nova passa a chamar o modelo. Mitigado por `--sem-enriquecer`
  e pelo fato de local (LM Studio) ser o default — custo real só com
  `LLM_PROVEDOR=openai` explícito.
- **E7 usa top-3 pós-RRF, não pós-rerank** (E3 fora do escopo) — desvio documentado
  em §4.2, revisitar quando o rerank entrar.
- **`Assunto` como nó separado** depende de `livro.assuntos` (Gutendex bookshelves)
  ser uma lista utilizável — se vier vazia ou ruidosa para muitos livros, o nó fica
  raro; não é bloqueante, apenas menos útil no início.
