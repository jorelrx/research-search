# Grafo de pensamentos: achados derivados do que o acervo já sabe

Data: 2026-09-02

## Problema

O acervo responde bem à pergunta que alguém faz. Ele não tem como dizer o que
há nele que valeria perguntar. Vinte livros ingeridos, e a única forma de
descobrir que dois deles tratam da mesma ideia por caminhos opostos é alguém
ler os dois e notar.

Isso é o gargalo do que vem depois: os textos que o acervo existe para
fundamentar — roteiro, ensaio, vídeo — começam sempre por uma escolha de tema,
e essa escolha hoje é inteiramente humana e inteiramente dependente de já
conhecer o corpus. O acervo cresce; a capacidade de escolher o que fazer com
ele não cresce junto.

O que falta é uma camada derivada: relações entre passagens que ninguém
escreveu à mão e que se recomputam quando o acervo muda. Chamamos essas
relações de **pensamentos**, com uma ressalva que a próxima seção torna
explícita — não são frases.

## Escopo

### Dentro

- Terceiro banco: Neo4j volta, como **derivado descartável** (ver "Por que
  desta vez não custa o que custou").
- Grafo estrutural — `Book`, `Division`, `Fragment` — reconstruído a partir do
  Postgres.
- Aresta `ECHOES` entre fragmentos de **livros diferentes**, derivada por
  consulta de vizinhança no Qdrant, sem nenhuma chamada ao modelo de embedding.
- Nó `Theme`, comunidade do grafo de ecos, rotulado por estatística de termos
  do Postgres.
- Job `link` (por livro) e `POST /admin/themes/rebuild` (global), no
  `JobWorker` que já existe.
- Endpoints de leitura: `GET /books/{id}/echoes`, `GET /themes`,
  `GET /themes/{id}`.
- `DELETE /books/{id}` passa a apagar também o que o livro tem no Neo4j.

### Fora

- **Qualquer LLM.** Nenhuma etapa deste spec chama modelo generativo. O ramo
  removido em 2026-07-30 — `domain/llm`, `infrastructure/llm`,
  `application/knowledge/enrich.py` — permanece morto.
- **Qualquer NLP de extração.** spaCy, GLiNER e GLiREL continuam fora do
  `requirements.txt`. Entidade nomeada e relação tipada ficam para um spec
  futuro, se a medição mostrar que o eco não basta.
- Mudança no Postgres. Nenhuma tabela nova, nenhuma coluna nova.
  `schema_version` fica em `'4.0'`; não há DDL, não há reset, não há reingest.
- Mudança em `GET /search`. A busca continua fundindo exatamente as
  estratégias que fundia; o grafo não entra no ranking.
- Produção de vídeo e sinal externo (analytics, temas em alta). São
  subsistemas irmãos, cada um com seu spec.

## Pensamento aqui não é frase

Sem modelo generativo, nada vai escrever *"conhecimento liberta em Platão e
aprisiona em Shelley"*. O que este spec entrega é a **estrutura que sustenta
essa frase**: dois fragmentos de livros diferentes ligados por proximidade
semântica medida, cada um com livro, divisão e caminho — e um tema que os
contém junto de outros.

Quem lê a estrutura e escreve a frase é outra pessoa, ou outro subsistema. A
troca é deliberada: em vez de prosa fluente que pode ser inventada, um achado
verificável por construção. O achado *é* feito de fragmentos; não há o que
alucinar, e por isso não há o que verificar depois.

## Por que o Neo4j volta, e por que desta vez não custa o que custou

A remoção de 2026-07-30 (`2026-07-30-remover-grafo-neo4j-design.md`) foi certa
pelo motivo declarado lá: o grafo custava um container, três modelos de NLP e
duas camadas de código, e guardava assertions extraídas por LLM — caras de
produzir e impossíveis de reproduzir byte a byte. Um terceiro estado que só se
recupera reexecutando um modelo é um passivo permanente.

O grafo deste spec inverte essa propriedade:

| Banco | Guarda | Se sumir |
|---|---|---|
| Postgres | texto, estrutura, ingestão | perda real |
| Qdrant | vetores denso + esparso | reindexa a partir do Postgres |
| Neo4j | estrutura, ecos, temas | **recomputa a partir dos outros dois** |

Nada no Neo4j é fonte da verdade. Ele é cache derivado, e o conserto de
qualquer inconsistência é dropar e reconstruir — minutos de consulta de
índice, sem GPU e sem rede. É a resposta direta à objeção que matou o grafo da
primeira vez: manter metade do sistema não deixa dado morto quando a outra
metade é regenerável.

O segundo custo — três modelos de NLP — não volta. O motor de extração está
fora do escopo. O único algoritmo novo usa o índice que já está no disco.

## Forma do grafo

```
(:Book {id, title, language, year})
  -[:HAS_DIVISION]->(:Division {path, title, role})
      -[:HAS_FRAGMENT]->(:Fragment {key, book_id, path, order, words})

(:Fragment)-[:ECHOES {score}]-(:Fragment)     // sempre entre livros diferentes
(:Fragment)-[:IN_THEME]->(:Theme {id, label, size, books})
```

`Fragment.key` é a mesma chave que o Qdrant usa para derivar o id do ponto
(`point_id(f"{key}#{window_index}")`), o que torna a ida e volta entre os dois
bancos direta e sem tabela de tradução.

O Neo4j não tem aresta sem direção, então `ECHOES` é gravada **uma única vez
por par**, com o fragmento do menor `book_id` como origem, e sempre lida sem
direção (`-[:ECHOES]-`). Isso evita o par duplicado A→B e B→A, que dobraria o
grafo e distorceria qualquer contagem de comunidade. A direção armazenada não
carrega significado algum e nenhuma consulta deve depender dela.

Constraints (`constraints.cypher`, restaurado e estendido): unicidade em
`Book.id`, `Fragment.key` e `Theme.id`; node key composto `(book_id, path)`
em `Division`, porque `path` só é único dentro de um livro.

## O eco

### Janela busca, fragmento liga

O Qdrant guarda **janelas de recuperação**, não fragmentos: um fragmento longo
vira vários pontos, cada um com `book_id`, `path` e `window_index` no payload.
A busca acontece na janela, porque é o que está indexado. A aresta é entre
fragmentos, porque é a unidade que o leitor cita.

Para cada janela de um livro, o vizinho vem do próprio índice, consultado
**pelo id do ponto** — o vetor já está armazenado, então não há nada a
codificar:

```python
client().query_points(
    collection_name=settings().fragments_collection,
    query=point_id(f"{key}#{window_index}"),
    query_filter=models.Filter(must_not=[
        models.FieldCondition(key="book_id",
                              match=models.MatchValue(value=book_id))
    ]),
    limit=ECHO_K,
    score_threshold=ECHO_MIN_SCORE,
)
```

Os resultados são agregados por par de fragmentos: `(src_fragment,
dst_fragment) -> max(score)` entre todas as combinações de janelas. Uma única
aresta por par, com o melhor score observado.

**O custo de GPU deste spec é zero.** Construir o grafo de ecos do acervo
inteiro é consulta de índice; o BGE-M3 não é chamado uma vez sequer. É a razão
de o eco ser o primeiro motor e não o terceiro.

### Três parâmetros, todos a medir

| Parâmetro | Papel | Ponto de partida |
|---|---|---|
| `ECHO_K` | vizinhos por janela | 5 |
| `ECHO_MIN_SCORE` | corte de similaridade | a calibrar |
| `ECHO_MIN_WORDS` | piso de tamanho do fragmento | a calibrar |

Os três vão em `settings()`, com env var, pelo mesmo motivo que
`sparse_min_top_score` está lá: são cortes que só a medição fecha. O piso de
tamanho existe porque fragmento curto ecoa com tudo — uma linha de diálogo
casa com qualquer diálogo — e polui o grafo com arestas que não significam
nada.

Nenhum dos três tem valor defensável antes da primeira construção. O plano de
implementação precisa de uma etapa de calibração que olhe a distribuição de
scores real do corpus antes de fixar `ECHO_MIN_SCORE`.

### O cross-lingual inverte de sinal

O BGE-M3 é multilíngue, e isso já custou caro a este projeto: em
`docs/medicoes/2026-07-31-ablacao-4-livros.txt` §3, a estratégia esparsa
somada a `dense,lexical` perdeu quatro acertos cross-lingual — pergunta em
português puxando com confiança o livro português errado. Foi o que manteve
`sparse` fora do default.

No eco, o mesmo comportamento é o resultado desejado. Um trecho em português e
um trecho em inglês dizendo a mesma coisa é exatamente o achado que se quer
gravar. O que na busca é um falso positivo confiante, aqui é a aresta mais
interessante do grafo. Nenhum filtro de idioma deve ser aplicado ao eco.

## Tema

`Theme` é comunidade no grafo `ECHOES`, detectada por Louvain através do
plugin Graph Data Science do Neo4j — variável de ambiente na imagem, não
serviço adicional.

O rótulo não vem de modelo. Sai dos termos mais frequentes nos fragmentos da
comunidade, pela mesma coluna `tsvector` que `GET /divisions/search` já usa no
Postgres, descontados os termos frequentes no acervo inteiro. É estatística, e
vai produzir rótulo tosco em parte dos casos — aceito: o rótulo é conveniência
de leitura, a comunidade é o dado.

`Theme` guarda `size` (fragmentos) e `books` (quantos livros distintos
participam). Comunidade de um livro só é ruído estrutural do próprio livro e
não interessa; o corte por `books >= 2` é o que separa tema de repetição
interna.

A reconstrução é **global e destrutiva**: apaga todos os `Theme` e recria. Não
é incremental, porque comunidade muda com o grafo inteiro, não com a borda que
entrou.

Consequência que precisa ficar dita, porque morde quem não a espera:
**`Theme.id` não é estável entre reconstruções.** O id da comunidade que o
Louvain devolve depende do grafo daquela rodada; um livro novo pode
redistribuir tudo. O id existe para endereçar o tema *agora*, em
`GET /themes/{id}`, e nada deve guardá-lo — nem outro banco, nem um arquivo de
produção, nem um marcador em roteiro. O que persiste através de uma
reconstrução é o par de fragmentos da aresta `ECHOES`, não o tema.

## Onde entra no sistema

### Infra

`docker-compose.yml` recebe de volta o serviço `neo4j`, com **versão fixada**
como os outros dois (`postgres:18.6`, `qdrant/qdrant:v1.19.0`) e bind-mount em
`dados/neo4j/`, seguindo a convenção que já existe — e pela mesma razão,
`lifecycle.wipe()` precisa remover esse diretório explicitamente. A tag exata
fica para a implementação, junto da verificação de que a versão do GDS
disponível casa com ela.

O driver `neo4j` entra em `requirements.txt` **e** em `pyproject.toml`, com
pin. Não é preferência de estilo: o `qdrant-client` já foi pinado só no
primeiro dos dois arquivos, e `pip install -e .` resolveu o outro, o que
produziu 1024 zeros silenciosos em 2026-08-24. Os dois arquivos, sempre.

`acervo infra {start|stop|status|reset}` volta a cuidar de três serviços.
`GET /health` reporta os três. Como `available()` do Postgres, o healthcheck
do Neo4j abre conexão curta própria, sem depender do driver de longa duração.

### Job `link`

`POST /books/{id}/link` devolve 202 e um job, no mesmo `JobWorker` de sempre —
uma thread, um job por vez, registro durável em `job` e `JobRegistry` vivo
para o SSE. Três etapas, cujos rótulos o caso de uso é dono, pela regra de
propriedade de etapa já estabelecida:

```
1/3 fragments from Postgres
2/3 echoes from Qdrant
3/3 graph write
```

O job é **idempotente e destrutivo no próprio escopo**: antes de escrever,
apaga toda aresta `ECHOES` que toque um fragmento do livro. Rodar duas vezes
dá o mesmo grafo.

Fica **fora do `ingest`** de propósito. O eco de um livro depende de todos os
outros; calculado dentro da ingestão, o resultado dependeria da ordem em que
os livros entraram — o primeiro livro do acervo não teria eco nenhum e nunca
ganharia um. Como job separado, reconstruir o acervo inteiro é um laço do lado
do cliente sobre os ids de `GET /books`, exatamente como o reindex já é.

### `POST /admin/themes/rebuild`

Job global, uma etapa de Louvain e uma de rotulagem. Não aceita `book_id` —
comunidade é propriedade do grafo inteiro.

### Leitura

- `GET /books/{id}/echoes` — ecos do livro, ordenados por score, com o
  fragmento dos dois lados hidratado do Postgres.
- `GET /themes` — temas com `size`, `books` e rótulo.
- `GET /themes/{id}` — o tema com seus fragmentos e os livros que participam.

Os três são leitura pura, como `GET /search`.

### Remoção de livro

`DELETE /books/{id}` ganha um terceiro alvo. `delete_for_book` já existe no
repositório restaurado; o que muda é o caso de uso passar a chamá-lo. Um livro
removido não pode deixar aresta órfã apontando para fragmento que não existe
mais.

## Camadas e inventário

`domain` continua stdlib puro; o driver `neo4j` é infraestrutura e entra na
lista de terceiros banidos em `domain/` no `tests/test_dependency_rule.py`,
ao lado de `psycopg` e `qdrant_client`. `tests/test_stores.py` guarda a mesma
linha para o resto de `src/`.

### Restaurado do git (`200ff4d^`, `e9f9dea^`)

```
src/domain/graph/{node,edge,ports}.py
src/application/graph/{store_graph,remove_graph}.py
src/infrastructure/persistence/neo4j/driver.py
src/infrastructure/persistence/neo4j/constraints.cypher
src/infrastructure/persistence/neo4j/repositories/structure_graph_repository.py
```

`GraphWriter` já se declarava *"Layer 1: deterministic, no LLM"* — é
literalmente o contrato deste spec. `GraphReader`, que expunha
`neighbours_by_entity` e `fragments_for_entity`, **não** volta na forma
antiga: entidade está fora de escopo, e as portas de leitura são as de eco e
tema.

### Novo

```
src/domain/thoughts/ports.py            EchoWriter, EchoReader, ThemeWriter
src/domain/thoughts/echo.py             Echo, Theme (dataclasses)
src/application/thoughts/link_echoes.py     o job por livro
src/application/thoughts/build_themes.py    o job global
src/infrastructure/persistence/neo4j/repositories/echo_repository.py
src/infrastructure/persistence/neo4j/repositories/theme_repository.py
src/presentation/api/routers/thoughts.py
```

A agregação janela→fragmento é função pura e mora em `domain/thoughts` — é a
única lógica deste spec que se testa sem banco nenhum.

### Permanece morto

`domain/llm`, `infrastructure/llm`, `domain/knowledge`,
`application/knowledge`, `infrastructure/nlp`, `graph_strategy.py`, e as
tabelas `assertion`, `enrichment` e `enrichment_batch` que já estavam órfãs.

## Testes

- **Unidade, sem banco:** agregação janela→fragmento (o maior score vence,
  pares simétricos colapsam num só, auto-livro nunca aparece).
- **Regra de dependência:** `neo4j` banido em `domain/`.
- **Vivo (`tests/test_graph_live.py`):** com dois livros ingeridos, o job
  `link` não produz nenhuma aresta dentro do mesmo livro; toda aresta aponta
  para fragmento que existe no Postgres; rodar o job duas vezes dá o mesmo
  conjunto de arestas.
- **Derivabilidade:** dropar o grafo e reconstruir produz grafo idêntico. É a
  propriedade que justifica o terceiro banco; se ela não se sustenta, o
  argumento deste spec cai.

## O que isto não resolve

- **Não gera texto.** Nenhum pensamento em prosa, nenhuma frase pronta.
- **Não detecta contradição.** Eco diz "estes dois trechos falam da mesma
  coisa", nunca "estes dois discordam". Polaridade exige um modelo que este
  spec não traz.
- **Não nomeia entidade.** Sem GLiNER/GLiREL, não há "Platão", "caverna" ou
  "Marco Aurélio" como nós — só fragmentos, temas e a estatística do rótulo.
- **Rótulo de tema vai sair tosco às vezes.** É estatística de termo; o dado é
  a comunidade.
- **Os cortes são chute até a primeira medição.** `ECHO_MIN_SCORE` sobretudo:
  alto demais o grafo fica vazio, baixo demais fica denso e sem sinal.
- **Não cobre os subsistemas irmãos** — produção de vídeo e sinal externo
  (analytics dos vídeos postados, temas em alta) ficam para seus próprios
  specs.
