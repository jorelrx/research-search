# Recuperação small-to-big — design

**Data:** 2026-07-28
**Estado:** aprovado, pronto para plano de implementação
**Antecede:** `docs/superpowers/specs/2026-07-25-acervo-semantico-design.md` (spec da fundação)

## 1. Problema

A busca semântica não devolve as passagens certas. O sintoma relatado pelo usuário foi o
mais grave dos possíveis: **"não acha o trecho, ponto"** — passagens que sabidamente
existem no acervo não voltam em nenhuma posição, nem por busca densa nem por esparsa.

## 2. Diagnóstico medido

Toda a investigação rodou contra o acervo real (4 livros, 918 fragmentos indexáveis).

### 2.1 Auto-recuperação: a régua

O teste: extrair uma frase do **meio** de um fragmento e buscar por ela. O próprio
fragmento deveria voltar em primeiro lugar — a consulta é literalmente parte dele. Rodado
com busca **densa pura** (sem RRF, sem esparsa, sem grafo), 36 fragmentos amostrados,
estratificados por tamanho.

| métrica | resultado |
|---|---|
| rank 1 | 39% (14/36) |
| top-5 | 64% (23/36) |
| **fora do top-20** | **22% (8/36)** |

Num índice denso saudável, auto-recuperação de frase literal fica acima de 90% em rank 1.

Por faixa de tamanho do fragmento:

| faixa (palavras) | n | rank 1 | top-5 | fora do top-20 |
|---|---|---|---|---|
| 25–150 | 6 | 3 | 4 | 1 |
| 150–300 | 6 | **5** | **6** | **0** |
| 300–450 | 6 | 2 | 2 | 3 |
| 450–600 | 6 | 0 | 1 | 3 |
| 600–800 | 6 | 3 | 6 | 0 |
| 800+ | 6 | 1 | 4 | 1 |

A faixa 150–300 é a única sem nenhuma falha total. A faixa 300–600 concentra as falhas
(6 de 12 fora do top-20) — e é onde vivem **608 dos 918 fragmentos** do acervo.

A amostra é pequena (n=6 por faixa). O número exato do ponto ideal **não está estabelecido**
e precisa ser medido na implementação (§7). O que está estabelecido é a direção: fragmento
grande recupera pior.

### 2.2 A causa não é competição de quase-duplicata

Hipótese descartada: o acervo tem a República com a *ANALYSIS* do Jowett parafraseando o
diálogo, então fragmentos quase-duplicados poderiam estar roubando posição uns dos outros.

Não é isso. Inspecionando quem venceu nos 8 casos de falha, os vencedores não têm relação
com a consulta:

- Frase sobre Epicteto (*"of Phrygia, at first a slave, then freedman, lame, poor, and
  contented"*) perde para um trecho sobre tirania na República — score 0,5693.
- Frase sobre templos egípcios (*"not a corner without its shrine, or fane, or temple"*)
  perde para *"Let not things future trouble thee"*, de Marco Aurélio.

E os scores dos vencedores empilham todos em **0,54–0,59**. Para uma consulta que é frase
literal do documento, o pai deveria pontuar 0,75+. O platô achatado é o achado: **em blocos
de 350–600 palavras, toda prosa filosófica arcaica converge para a mesma região do espaço
vetorial**. O vetor médio de 500 palavras de Platão é quase o vetor médio de 500 palavras
de Marco Aurélio. É saturação semântica, não competição.

### 2.3 O índice léxico está saudável; o semântico está degradado

Os mesmos 8 casos, medidos separadamente contra cada vetor:

| | densa | esparsa |
|---|---|---|
| 8 casos de falha | fora do top-20 (8/8) | rank 1 (7/8), rank 11 (1/8) |

Consequência prática, e é exatamente o sintoma relatado: consulta com **palavra literal**
funciona, porque a esparsa resgata. Consulta por **paráfrase** — o propósito da busca
semântica — depende só da densa, e a densa não discrimina.

### 2.4 Truncamento silencioso

`comum/bge.py` chama `encode(..., max_length=1024)`. Treze fragmentos do acervo excedem
1024 tokens; o pior (`55201/3.f78`, 1261 palavras, 1688 tokens) perde 664 tokens.

O texto cortado do pior caso é a **Analogia do Sol** — *"the idea of good, the cause of
knowledge and truth… like the sun, is also the cause of growth"*. Confirmado por busca:
consultar com as palavras exatas da cauda não traz `3.f78` no top-10. A passagem está no
Postgres e é invisível ao índice.

Causa: `research/fragmentar.py:113` só corta **entre** parágrafos. Um parágrafo que sozinho
excede `FRAGMENTO_TETO` (700) entra inteiro, sem divisão interna.

Este é um defeito real, mas de alcance estreito (13 de 918). Não é a causa principal do
sintoma — §2.1 a §2.3 são.

## 3. Ideia central

**O fragmento continua sendo a unidade de identidade do sistema. Só o índice vetorial fica
mais fino.**

- Hoje: 1 fragmento = 1 ponto no Qdrant.
- Proposto: 1 fragmento = N pontos no Qdrant, um por **trecho**, todos carregando no
  payload a chave do fragmento pai (`livro_id` + `caminho`), inalterada.

A recuperação acontece em trechos; o que sai do Qdrant já é a chave do pai. Da fusão em
diante, nada no sistema sabe que trecho existe.

O que torna isso barato: `Resultado.chave` é `f"{livro_id}:{caminho}"`
(`comum/modelos.py:67`). Com o payload apontando para o pai, a fusão RRF, a hidratação no
Postgres, a expansão de vizinhança e a apresentação não mudam.

### 3.1 Vocabulário

| termo | o que é | onde vive |
|---|---|---|
| **divisão** | capítulo, livro, seção — estrutura da obra | `divisao` (Postgres) |
| **fragmento** | unidade de armazenamento, exibição, citação e ancoragem de asserção | `fragmento` (Postgres) |
| **trecho** | unidade de recuperação; janela sobre o texto de um fragmento | só no Qdrant, efêmero |

Trecho nunca cruza fronteira de fragmento — mesma regra que fragmento nunca cruza fronteira
de divisão.

### 3.2 Como o trecho é recortado

`trechos_de(texto: str) -> list[str]`, função pura em `research/fragmentar.py`:

1. Segmenta o texto em sentenças (fronteira `.`/`!`/`?` seguida de espaço — mesma heurística
   já usada no script de diagnóstico).
2. Acumula sentenças até atingir `TRECHO_ALVO` palavras; fecha o trecho na fronteira de
   sentença, nunca no meio.
3. Abre o trecho seguinte repetindo as últimas `TRECHO_SOBREPOSICAO_FRASES` sentenças do
   anterior.
4. Uma sentença que sozinha excede `TRECHO_ALVO` vira um trecho próprio, inteira. Não é
   cortada — cortar no meio de sentença destrói justamente o que o trecho existe para
   preservar.
5. Texto que cabe inteiro em `TRECHO_ALVO` devolve um trecho só, sem sobreposição.

### 3.3 O que é embeddado

Cada trecho é embeddado como `f"{trilha}\n\n{trecho}"` — o mesmo prefixo de trilha que
`Fragmento.texto_indexado` já usa hoje (`research/fragmentar.py:184`). A trilha (`"The
Republic of Plato › THE REPUBLIC › BOOK VII"`) custa 10–20 palavras e ancora o trecho na
obra e na divisão, o que importa mais num trecho curto do que num fragmento longo.

`Fragmento.texto_indexado` continua existindo e sendo gravado no Postgres inalterado; ele
simplesmente deixa de ser o que vai ao modelo de embedding.

## 4. Raio de alcance

### Não muda

- Tabela `fragmento` — mesmos `caminho`s, mesmo texto, mesma `ordem_global`, mesmo schema.
- **Asserções e grafo.** `assercao.origem_caminho` ancora no `caminho` do fragmento. Como o
  fragmento não muda de identidade, nenhuma asserção fica órfã. Este era o risco real: a
  spec da fundação avisa que refragmentar orfana asserções — este desenho **não refragmenta**.
- `search/buscar.py`, `search/fusao.py` (salvo §5), `search/vizinhanca.py`,
  `search/apresentar.py`, `search/serializar.py`.
- `search/estrategias/densa.py`, `esparsa.py`, `grafo.py` — leem `payload["caminho"]`, que
  segue sendo o do pai.
- `gutendex_pro/` — intocado, como sempre.

### Muda

| arquivo | mudança |
|---|---|
| `research/fragmentar.py` | ganha `trechos_de(fragmento) -> list[str]`, função pura. `fragmentar()` não é alterada. |
| `research/gravar_vetores.py` | emite N pontos por fragmento; `ponto_id` recebe `f"{chave}#{indice}"`; apaga os pontos do livro antes de inserir. |
| `comum/bge.py` | `max_length` de 1024 para 8192 (nativo do modelo). |
| `search/fusao.py` | colapso por chave antes do RRF (§5). |
| `search/buscar.py` | `limite` das estratégias de 60 para 150 (§5.1). |
| `comum/config.py` | novas constantes `TRECHO_ALVO`, `TRECHO_SOBREPOSICAO_FRASES`. |

`VERSAO_FRAGMENTADOR` **não** é incrementada. Ela alimenta `ingestao.versao_fragmentador`
(`research/gravar_texto.py:168`), que registra qual versão produziu os fragmentos
*armazenados*. Como `fragmentar()` não é alterada e os fragmentos saem idênticos,
incrementá-la afirmaria falsamente que o conteúdo do Postgres mudou. O que muda é o índice,
e a migração é wipe-and-rebuild (§9) — não existe estado de versão mista para detectar.

## 5. Pooling: máximo, não soma

Se cinco trechos do mesmo pai aparecem nas posições 1, 3, 7, 12 e 20 de uma lista, o RRF
atual (`search/fusao.py:23`) somaria as cinco contribuições — fragmento longo ganharia por
ter mais bilhetes de loteria.

**Regra:** colapsar cada lista de resultados **antes** do RRF, preservando apenas a primeira
(melhor) ocorrência de cada chave de pai. O pai passa a valer o rank do seu melhor trecho.
É o comportamento padrão de parent-document retrieval, e mantém `fundir()` idêntico da linha
seguinte em diante.

O colapso pertence a `search/fusao.py`, não às estratégias: estratégia não conhece as irmãs
nem a política de fusão (regra da spec da fundação).

Somar com bônus por múltiplos trechos foi considerado e **rejeitado** — reintroduz o viés de
comprimento que o máximo elimina. Se a medição indicar que faz falta, é mudança de uma linha,
depois.

### 5.1 Profundidade de candidatos

Consequência que precisa de ajuste no mesmo passo: hoje cada estratégia devolve `limite=60`
(`search/buscar.py:25`). Com múltiplos trechos por fragmento, 60 trechos colapsam para bem
menos pais distintos — a profundidade de candidatos cai.

`limite` sobe para **150**. Sem isso, o design conserta a precisão e estraga o recall.

## 6. Sobreposição entre trechos

**Adotada: 1 frase de sobreposição.** A última frase de cada trecho reaparece abrindo o
trecho seguinte.

### 6.1 Por quê

Sem sobreposição, o sistema aposta que os cortes vão cair nos lugares certos. Quando uma
ideia se completa ao longo de frases que o corte separa, nenhum dos dois trechos contém a
ideia inteira, e ambos ficam com o sinal diluído no resto do seu conteúdo.

Exemplo do próprio acervo (`55201/3.f78`): a definição da ideia do bem aparece em duas
afirmações separadas por várias frases — *"the cause of knowledge and truth"* e, adiante,
*"is also the cause of growth, and the author not of knowledge only, but of being"*. Um
corte entre elas deixa cada metade num vetor diferente.

Com sobreposição de uma frase, qualquer par de frases vizinhas está junto em pelo menos um
trecho, sempre. A aposta deixa de existir.

### 6.2 Relação com a regra "sem sobreposição" da spec da fundação

A spec da fundação, §5, diz:

> *"Sem sobreposição — a sobreposição é o E7 em tempo de consulta, que não duplica índice."*

**Essa regra continua valendo, e não está sendo violada.** Ela governa o **fragmento**, que é
unidade de armazenamento e de exibição. O receio concreto por trás dela é duplo: texto
duplicado no Postgres, e o mesmo parágrafo aparecendo duas vezes na lista de resultados.

O trecho não é nenhuma das duas coisas:

- **Não é armazenamento.** O texto continua guardado uma única vez, em `fragmento.texto`. A
  repetição existe só no vetor, dentro do Qdrant.
- **Não é exibição.** O pooling por máximo (§5) colapsa todos os trechos de um pai numa
  entrada única **antes** de a lista de passagens ser montada. Passagem duplicada na tela é
  estruturalmente impossível neste desenho.

Esta seção existe para que quem ler o código daqui a seis meses não conclua que a regra foi
violada por descuido.

### 6.3 Custo

Cerca de 15% mais pontos no Qdrant e 15% mais tempo de embedding na ingestão. O ganho é
teórico — não medido. A varredura de calibração (§7) mede com e sem, e o resultado fica
registrado no relatório da tarefa.

## 7. Parâmetros em aberto e como calibrar

Dois números não estão estabelecidos:

| constante | valor inicial | como decidir |
|---|---|---|
| `TRECHO_ALVO` | 200 palavras | varredura (§7.1) |
| `TRECHO_SOBREPOSICAO_FRASES` | 1 | varredura confirma o ganho ou o refuta |

### 7.1 O avaliador

`tools/avaliar_busca.py`, versionado no repo, é a régua de todo o trabalho. Ele generaliza o
script de auto-recuperação usado no diagnóstico (§2.1):

1. Lê os fragmentos indexáveis do Postgres.
2. Amostra estratificada por tamanho, semente fixa (reprodutível).
3. Para cada fragmento amostrado, extrai a frase do meio (≥12 palavras).
4. Aplica um recorte candidato **em memória**, grava numa coleção Qdrant descartável,
   consulta, mede a posição do pai, e apaga a coleção.
5. Imprime a tabela de §2.1 — rank 1, top-5, fora do top-20 — por configuração.

**A calibração não toca o acervo.** Não usa `ingerir`, não escreve em `fragmento`, não
escreve no Neo4j, não gera asserção. Postgres e Neo4j ficam intactos durante toda a
varredura; a única escrita é a coleção temporária no Qdrant, apagada ao fim.

Isso torna a varredura barata de repetir e elimina o risco de sujar o livro-razão de
asserções (que é append-only) a cada ajuste de parâmetro.

## 8. Critério de sucesso

Mesma medição de §2.1, mesmo corpus, densa pura:

| métrica | linha de base (hoje) | alvo |
|---|---|---|
| rank 1 | 39% | reportada, sem meta |
| top-5 | 64% | **≥ 85%** |
| fora do top-20 | 22% | **≤ 5%** |

Rank 1 é reportado mas não vira meta: com pooling por máximo (§5), a posição exata do pai
depende de quantos *outros* pais têm um trecho bom, o que é ruído para o que estamos
medindo. "Fora do top-20" é a métrica que corresponde ao sintoma relatado — o trecho que
não aparece de jeito nenhum.

Se a implementação não alcançar, o design falhou — e isso fica sabido pelo dado, não pela
sensação. A linha de base tem que ser medida **antes** de qualquer alteração de código, com
o acervo no estado atual.

Verificação secundária, qualitativa: buscar pelas palavras da Analogia do Sol (§2.4) deve
trazer `55201/3.f78`.

## 9. Migração

A ingestão do zero é a estratégia de migração, decidida pelo usuário: apagar tudo e
reconstruir, para não sobrar vestígio do índice antigo.

Ela também resolve, de graça, um risco que o desenho N:1 introduziria: com upsert
incremental, reduzir o número de trechos entre duas ingestões deixaria pontos de índice alto
órfãos — vetores de texto inexistente ainda competindo no ranking. Com o banco zerado, não
há estado antigo para sobrar.

Ordem:

1. Medir a linha de base contra o acervo atual, **intacto** (§8).
2. Implementar (§4) e calibrar em coleção descartável (§7.1) — acervo segue intacto.
3. `python -m infra reset` — **destrutivo**, exige digitar `APAGAR`. Apaga Postgres, Qdrant
   e Neo4j inteiros, incluindo as asserções já extraídas dos 4 livros.
4. Reingerir os 4 livros (11, 1656, 2680, 55201) do zero. As asserções são reextraídas pelo
   Passo 6 do pipeline de ingestão.
5. Rodar o avaliador e comparar com a linha de base do passo 1.

O passo 3 só roda com confirmação explícita do usuário no momento da execução.

Como a migração é wipe-and-rebuild, **não é preciso** adicionar uma opção em `ingerir` para
pular os passos 5 e 6 — não há asserção preexistente para duplicar.

## 10. Fora de escopo

Cada item abaixo é uma melhoria real identificada durante a investigação. Nenhum é necessário
para consertar o recall, e misturá-los tornaria impossível atribuir o resultado.

- **Rerank (E3).** `MODELO_RERANKER=BAAI/bge-reranker-v2-m3` está no `.env` e em
  `comum/config.py` e nunca foi implementado — a única menção no código é um docstring em
  `search/vizinhanca.py` dizendo que ficou fora do escopo. Rerank reordena o que já foi
  recuperado; não cria recall. É o próximo sub-projeto natural, **depois** deste.
- **Peso por voz.** 27% do índice é aparato editorial (213 fragmentos da *INTRODUCTION AND
  ANALYSIS* do Jowett, mais 36 de apêndice/glossário/notas). Em testes reais, 5 das 8
  passagens de uma consulta sobre a alegoria da caverna eram comentário do tradutor, não
  Platão. O filtro `--voz autor` existe e é opt-in; falta peso no default.
- **Índice remissivo no ranking.** `55201/4.30.f4` (*"Soul. [The psychology of the
  Republic…"*) apareceu no top-6 de duas consultas distintas. Texto de palavras-chave densas
  casa com qualquer coisa.
- **Comando `reindexar`.** Descrito na spec da fundação, nunca implementado (grep não acha).
- **Teto duro de fragmento.** Continua sendo violado por 13 fragmentos, mas deixa de causar
  truncamento de embedding: o que vai ao modelo é o trecho, sempre bem abaixo do limite.
- **Incompatibilidade de versão do cliente Qdrant.** `qdrant-client` 1.18.0 contra servidor
  1.12.4 emite aviso a cada execução. Pré-existente, sem efeito observado.

## 11. Testes

O repositório não tem suíte automatizada — decisão explícita registrada na spec da fundação
(D10). Este design não a introduz, mas colabora com ela:

- `trechos_de()` é **função pura**: entra `str`, sai `list[str]`. Testável sem banco, sem
  rede, sem modelo.
- O colapso por chave em `fusao.py` é função pura sobre listas de `Resultado`.
- `tools/avaliar_busca.py` **é** o teste de regressão desta funcionalidade: mede antes,
  mede depois, e a tabela é o veredito.

Casos que `trechos_de()` precisa cobrir, e que o plano deve exercitar explicitamente:

| caso | comportamento esperado |
|---|---|
| fragmento menor que `TRECHO_ALVO` | um trecho só, idêntico ao texto |
| fragmento sem pontuação final | não entra em laço infinito; devolve o texto inteiro |
| parágrafo único maior que o alvo | divide por fronteira de sentença |
| sentença única maior que o alvo | devolve a sentença inteira, sem cortar no meio de palavra |
| texto vazio | lista vazia |
| sobreposição com um trecho só | sem duplicação |
