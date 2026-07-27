# Acervo semântico — Plano 2: grafo estrutural + conhecimento (Neo4j)

Sub-projeto derivado de `docs/superpowers/specs/2026-07-25-acervo-semantico-design.md`
("spec mestre"), que detalha o modelo de dados e os schemas deste sub-projeto em §6.3,
§7, §8 e §9. Este documento **não redefine** essas seções por completo — recorta a
fronteira do que este sub-projeto entrega e resolve as decisões que a spec mestre
deixou em aberto, mas **desvia deliberadamente** de uma premissa da spec mestre:
§7/§8 assumem que a Camada 2 (conhecimento) só existe via LLM. Este sub-projeto muda
isso — ver §2 e §8 abaixo.

## 1. Contexto

A "acervo-fundação" (`.superpowers/sdd/2026-07-25-acervo-fundacao/`) entregou
`infra`/`research`/`search` com Postgres + Qdrant (denso + esparso). O Neo4j já está
provisionado (containers no ar, constraints aplicadas, tabelas `enriquecimento` /
`enriquecimento_janela` / `assercao` e coleções Qdrant `divisoes` / `entidades` já
criadas, todas vazias) mas nada escreve nem lê nele.

Decisão original (spec mestre) era povoar a Camada 2 só via LLM. Decisão revisada
neste sub-projeto: **o pipeline de ingestão nunca chama LLM.** A Camada 2 nasce de
extração local, determinística e gratuita (spaCy + GLiNER + GLiREL), que roda como
parte fixa do `ingerir`. O enriquecimento por LLM (`comum/llm.py`, local via LM
Studio ou OpenAI real) continua existindo, mas como um **passe adicional e opcional**,
disparado manualmente via `research enriquecer <id>`, nunca pelo `ingerir`.

Os dois caminhos gravam na mesma tabela `assercao` e passam pelo mesmo `consolidar()`
noisy-OR — a extração grátis é só mais um "provedor" de baixa confiança na mesma
mecânica de livro-razão já desenhada para múltiplos modelos LLM concordando/discordando
(spec mestre §8).

## 2. Fronteira do sub-projeto

**Dentro do escopo:**

- Camada 1 — grafo estrutural (`Livro`/`Autor`/`Assunto`/`Divisao`/`Fragmento`/`Nota` +
  relações), escrito no ingest, sem LLM. (Sem mudança em relação à versão anterior
  deste documento.)
- Camada 2 — conhecimento consolidado (`Entidade` + `MENCIONA`/`RELACIONA`), povoada
  **obrigatoriamente no ingest** por extração local grátis (spaCy + GLiNER + GLiREL,
  sem LLM), e **opcionalmente** por enriquecimento via LLM (comando à parte).
- `search/estrategias/grafo.py` (E5) e `search/vizinhanca.py` (E7) — sem mudança,
  leem `Entidade`/`MENCIONA`/`RELACIONA` sem saber de onde vieram.
- Comparação de contagens entre os três bancos (`infra status`, `research listar`).

**Fora do escopo (adiado para sub-projetos seguintes):**

- E4 lexical (Postgres FTS) e E6 estrutural (Qdrant `divisoes`) — não tocam Neo4j.
- E3 rerank (`bge-reranker-v2-m3`).
- Subcomandos `research procedencia` / `lacunas` / `reindexar`.
- Calibração fina de `NIVEL_MODELO["local:gliner_glirel"]` — entra com valor inicial
  conservador, ajustar depois de ver resultado real em livros de referência.

## 3. Escrita — pipeline de ingestão

```
5. grafo          → Neo4j estrutural + :PROXIMO                [etapa='grafo']
6. conhecimento   spaCy+GLiNER+GLiREL → assercao[] → consolidar [etapa='conhecimento']  obrigatório, sem LLM
7. concluir                                                     [etapa='concluido']
```

`research enriquecer <id>` (LLM) **não é passo do `ingerir`**. É comando separado,
sob demanda, que soma mais um passe de asserções sobre um livro já ingerido
(estrutura + conhecimento grátis já existem) e re-roda `consolidar` ao final.

### 3.1 `research/gravar_grafo.py` (sem mudança)

Camada 1, determinística, sem LLM. Recebe `livro: LivroV5` + `fragmentos:
list[Fragmento]`, grava via Cypher `MERGE` (idempotente) os nós/relações de §6.3
Camada 1 da spec mestre. `remover(livro_id)` apaga por `livro_id`.

### 3.2 `research/extrair_entidades.py` (novo — substitui o papel do LLM no ingest)

Roda por **Fragmento indexável direto** — não por janela de tokens. A janela do LLM
existia só por causa de custo/limite de contexto por chamada de API; aqui não há
custo por chamada, então a unidade natural é o Fragmento (já cortado a ~700 palavras
por `fragmentar()`).

Por fragmento:

1. **spaCy** (`pt_core_news_sm`/`en_core_web_sm`, conforme `livro.idiomas`) separa o
   texto em sentenças e agrupa sentenças até o limite de contexto do GLiNER
   (~384 tokens) — só pré-processamento, não vota em entidade nem relação.
2. **GLiNER** (zero-shot NER, `GLINER_MODELO`) roda em cada grupo de sentenças com os
   mesmos 5 tipos do schema original: `pessoa|conceito|lugar|obra|escola`.
3. **GLiREL** (zero-shot relation extraction, `GLIREL_MODELO`) roda no mesmo grupo de
   sentenças, classificando pares de entidade encontrados pelo GLiNER contra os
   mesmos 6 verbos: `DEFINE|CRITICA|CITA|INFLUENCIA|OPOE|EXEMPLIFICA`.
4. Cada menção/relação vira linha em `assercao`, sob **um único `enriquecimento`**
   por chamada de `ingerir` (`provedor='local'`, `modelo='gliner_glirel'`,
   `nivel=NIVEL_MODELO["local:gliner_glirel"]`). `origem_caminho` é sempre o próprio
   `fragmento.caminho` — não precisa validação contra "caminhos válidos da janela"
   como no LLM, já que a granularidade é 1:1.
5. Resolução de entidade via `research/resolver_entidade.py` (3.3).
6. Erro num grupo de sentenças = pular, sem retry — mesma política do LLM. Usa
   `enriquecimento_janela` pra resumabilidade (granularidade = grupo de sentenças
   dentro do fragmento, não o fragmento inteiro).

**Limite aceito:** relação só é detectada entre entidades que caem no mesmo grupo de
sentenças (janela do GLiNER/GLiREL), não no fragmento inteiro. Mesma classe de
limitação que o LLM já tinha com `origem_caminho` — documentado, não bloqueante.

`research/ingerir.py` chama isso como passo 6 (`etapa='conhecimento'`), sempre,
sem flag pra pular — seguido de `consolidar()` automático.

### 3.3 `research/resolver_entidade.py` (novo — extraído/compartilhado)

Os 3 passos de resolução de entidade (spec mestre §8): normalização (`sem_acento`,
minúsculo) → similaridade do vetor denso do nome na coleção Qdrant `entidades`
(>0,92, mesmo tipo) → cache de entidades já canonizadas no livro. Usado tanto por
`extrair_entidades.py` (grátis) quanto por `enriquecer.py` (LLM) — evita duplicar a
mesma lógica de resolução em dois módulos.

### 3.4 `comum/llm.py` (sem mudança de conteúdo — muda o papel: opcional, não ingest)

```python
class Provedor(Protocol):
    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict: ...
```

`ProvedorLocal` (LM Studio) / `ProvedorOpenAI`, escolhido por `LLM_PROVEDOR`. Usado
exclusivamente por `research enriquecer` — nunca importado por `ingerir.py` nem por
`extrair_entidades.py`.

### 3.5 `research/enriquecer.py` (sem mudança de mecânica — muda o gatilho)

Continua com janelas de ~`JANELA_EXTRACAO` tokens, chamada isolada por janela, saída
`json_schema` estrita, trava de `origem_caminho`, resolução de entidade (agora via
`resolver_entidade.py` compartilhado). Único comando que o dispara: `research
enriquecer <ids...>`, rodado manualmente sobre um livro já ingerido (estrutura +
conhecimento grátis já existem). Ao final, chama `consolidar()` — soma peso em cima
do que a extração grátis já gravou (noisy-OR).

### 3.6 `research/consolidar.py` (sem mudança)

`assercao[]` (de qualquer provedor — grátis ou LLM) → `Entidade`/`MENCIONA`/
`RELACIONA` no Neo4j, fórmula noisy-OR de §8 da spec mestre. Puramente derivado do
Postgres, sem chamar nada externo, reexecutável a qualquer momento.

### 3.7 Remoção

`research/ingerir.py:remover()` — ordem inversa completa: Neo4j → Qdrant → Postgres
(sem mudança em relação à versão anterior).

## 4. Leitura — pipeline de busca

Sem mudança em relação à versão anterior deste documento: `search/estrategias/
grafo.py` (E5) e `search/vizinhanca.py` (E7) leem `Entidade`/`MENCIONA`/`RELACIONA`
sem saber se vieram da extração grátis ou do LLM — o grafo consolidado é a única
interface que importa pra busca.

### 4.1 `search/estrategias/grafo.py` (E5)

Mesma assinatura das estratégias existentes. N-gramas da pergunta casados contra
`Entidade.nome_canonico`/`aliases`; se não achar, similaridade do vetor denso do nome
(>0,92). A partir da entidade: Cypher busca fragmentos que `MENCIONA`, mais um salto
de `RELACIONA`.

### 4.2 `search/vizinhanca.py` (E7)

Sem mudança: vizinhos por `ordem_global ±1`, notas citadas, título da divisão-pai —
tudo via Postgres, aplicado ao top-3 pós-fusão RRF (E3 rerank fora de escopo).

### 4.3 Degradação graciosa

Sem mudança: timeout/exceção em qualquer estratégia → lista vazia + aviso, resto da
busca segue.

## 5. Consistência entre os três bancos

Sem mudança: Postgres é o árbitro. `infra status` e `research listar` comparam
`count(fragmento)` × pontos Qdrant × nós `:Fragmento` no Neo4j. Divergência aparece
como `parcial`.

## 6. Configuração nova (`.env` / `comum/config.py`)

```python
# ---- extração grátis (Camada 2, obrigatória no ingest) ---------------------
# IDs de checkpoint abaixo são placeholder — confirmar nome exato no Hugging Face
# Hub (busca "GLiNER"/"GLiREL") na Tarefa de implementação, antes de codificar.
GLINER_MODELO = "urchade/gliner_multi-v2.1"     # zero-shot NER, multi-idioma
GLIREL_MODELO = "jackboyla/glirel_base"          # zero-shot relation extraction
SPACY_MODELO_PT = "pt_core_news_sm"
SPACY_MODELO_EN = "en_core_web_sm"

NIVEL_MODELO: dict[str, tuple[float, str]] = {
    "local:gliner_glirel": (0.35, "baixo"),      # chute inicial — calibrar depois
    "local:qwen/qwen3.5-9b": (0.40, "baixo"),
    "openai:gpt-4o-mini":    (0.60, "medio"),
    "openai:gpt-4o":         (0.85, "alto"),
}
```

`LLM_PROVEDOR`/`LLM_MODELO`/`LLM_BASE_URL`/`LLM_API_KEY`/`LLM_TIMEOUT`/
`JANELA_EXTRACAO`/`TOKENS_SAIDA_MAX` — sem mudança, só usados por `research
enriquecer`, nunca por `ingerir`.

## 7. Dependências novas

`requirements.txt` ganha `spacy`, `gliner`, `glirel` — além dos modelos de idioma do
spaCy (`python -m spacy download pt_core_news_sm en_core_web_sm`) e dos pesos do
GLiNER/GLiREL (baixados do Hugging Face na primeira execução, cache local — mesmo
padrão do `comum/bge.py` com `BAAI/bge-m3`: carrega uma vez, reusa entre livros).

## 8. Verificação (sem testes automatizados)

Cada tarefa termina com comando real, sem `tests/`/`pytest`. Roteiro deste
sub-projeto (LM Studio **desligado** — confirma que o ingest não depende de LLM):

1. `python -m research ingerir 1656` — chega em `concluído` sem nenhuma tentativa de
   rede pra LLM (LM Studio fora do ar não quebra o ingest).
2. `docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT provedor, modelo, count(*) FROM enriquecimento e JOIN assercao a ON a.enriquecimento_id=e.id WHERE e.livro_id=1656 GROUP BY provedor, modelo;"`
   — confirma `provedor='local' modelo='gliner_glirel'` com contagem > 0.
3. `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (e:Entidade) RETURN e.nome_canonico, e.tipo, e.peso ORDER BY e.peso DESC LIMIT 5"`
   — até 5 entidades, peso baixo (~0,3, condizente com nível "baixo" de um único
   provedor grátis).
4. Ligar LM Studio, rodar `python -m research enriquecer 1656` — passe adicional.
5. Reconsolidar (`research consolidar 1656` já roda automático no fim do
   `enriquecer`) e reconferir passo 3 — peso das entidades que os dois caminhos
   concordam **sobe** (noisy-OR acumulando grátis + LLM).
6. `python -m infra status` / `python -m research listar` — três contagens batendo,
   sem `parcial`.

## 9. Riscos e decisões assumidas

- **IDs de modelo GLiNER/GLiREL em §6 são placeholder.** Não verificados contra o
  Hugging Face Hub nesta sessão de design — primeira tarefa de implementação deve
  confirmar o checkpoint exato (nome, licença, idioma suportado) antes de codificar.
- **Nível do provedor grátis é chute inicial.** `NIVEL_MODELO["local:gliner_glirel"]
  = 0.35` não tem calibração empírica ainda — ajustar depois de rodar em alguns
  livros de referência e olhar a taxa de acerto manualmente.
- **GLiNER/GLiREL majoritariamente treinados em inglês.** Qualidade em livros em
  português pode ser sensivelmente pior que em inglês — não bloqueante (nível baixo
  já reflete isso), mas fica registrado como expectativa, não bug.
- **Janela de contexto do GLiNER (~384 tokens) < Fragmento (~700 palavras).**
  Relação só é detectada dentro do mesmo grupo de sentenças, não do fragmento
  inteiro — desvio aceito, mesma classe do limite que o LLM já tinha.
- **Custo de CPU/GPU no ingest.** Toda ingestão agora sempre roda 3 modelos locais
  (spaCy + GLiNER + GLiREL) — mais lento que antes (quando Camada 2 era opcional),
  mas sem custo monetário e sem dependência de serviço externo no caminho padrão.
- **`Assunto` como nó separado** depende de `livro.assuntos` (Gutendex bookshelves)
  ser utilizável — sem mudança em relação à versão anterior deste documento.
- **E7 usa top-3 pós-RRF, não pós-rerank** (E3 fora do escopo) — desvio já
  documentado, revisitar quando o rerank entrar.
