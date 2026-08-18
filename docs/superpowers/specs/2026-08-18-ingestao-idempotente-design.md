# Ingestão idempotente e retomável — design

**Data:** 2026-08-18
**Branch sugerida:** `feat/ingestao-idempotente` (a partir de `main`)
**Sub-projeto:** D de 4 (ver §10)

---

## 1. Objetivo

`acervo ingest <id>` de um livro já ingerido deve custar uma query, não uma
reingestão inteira. `acervo ingest <id>` de um livro parcialmente vetorizado
deve encodar só o que falta.

Medido pelo usuário: rodar `acervo ingest 1656` duas vezes gerou os embeddings
duas vezes, custando o dobro do tempo.

### Diagnóstico

O Qdrant **não** ficou com pontos duplicados. Os point ids são `uuid5`
determinísticos sobre `key#window_index`
(`infrastructure/embeddings/bge_m3.py:135`), e `upsert_fragments` chama
`delete_for_book` antes de escrever
(`infrastructure/persistence/qdrant/repositories/fragment_vector_repository.py:30`):
a segunda rodada apagou e reescreveu exatamente os mesmos pontos.

O que dobrou foi só o trabalho. `IngestBook` nunca consulta o estado gravado
antes de começar (`application/ingestion/ingest_book.py:48` entra direto no
fetch). A tabela `ingestion` registra `stage`, `chunker_version` e
`model_version`, e nenhum caminho de código lê isso para decidir.

O bug é "não pula trabalho já feito", não "duplica dado".

### O que muda

- `IngestBook` lê o estado antes de executar e decide entre pular, retomar,
  reingerir ou executar do zero.
- O estágio 4 passa a ser retomável por fragmento: pergunta ao Qdrant o que já
  existe e encoda só o que falta.
- `upsert_fragments` deixa de apagar o livro como efeito colateral. Apagar vira
  decisão explícita de quem chama.
- A flag `--force` vira `--reingest`, com semântica nova.
- O port `VectorWriter` passa a descrever o adapter que existe, e ganha um
  teste de conformidade.

### O que não muda

- Os quatro estágios, seus rótulos e a numeração em `_STAGE_LABELS`.
- Estágios 1, 2 e 3. O estágio 3 já é idempotente por construção: `save_many`
  faz `DELETE FROM fragment WHERE book_id` e reinsere
  (`fragment_repository.py:23`), e `save_structure` faz o mesmo com `division`
  e `book_author`.
- Parsing, fragmentação, política de janelas, recuperação. Nada de retrieval é
  tocado aqui.
- O schema do Postgres. Nenhuma coluna nova, nenhuma migração — o projeto
  resolve schema com `acervo infra reset`.

### Fora de escopo

Detecção de livro alterado na origem (hash do HTML, ETag/Last-Modified). O
atalho confia no estado gravado; quem sabe que o Gutenberg mudou passa
`--reingest`.

---

## 2. Decisões tomadas

| # | Decisão | Escolha |
|---|---|---|
| 1 | Granularidade da retomada | Por fragmento, dentro do estágio 4. |
| 2 | Livro já completo | Atalho pelo estado gravado, antes do download. |
| 3 | Onde mora o checkpoint | No próprio Qdrant. Sem estado paralelo. |
| 4 | Flag de reprocessamento | `--reingest` substitui `--force`. |
| 5 | Porta de cobertura | `--reingest` também a abre. `--force` sai da CLI. |
| 6 | Versões divergentes | Reingestão automática, anunciada por `note`. |

### Por que o checkpoint fica no Qdrant

O destino é a única fonte que não pode mentir. Uma tabela de checkpoint no
Postgres divergiria sempre que o processo morresse entre o upsert e o commit —
e é justamente o processo morto no meio que a retomada existe para atender.
Como bônus, a mesma varredura que responde "o que já existe" responde "o que
sobrou" para a limpeza de órfãos.

Custo: um scroll paginado por livro, com `with_payload=["path"]` e
`with_vectors=False`.

### Por que versões divergentes forçam reingestão

`chunker_version` diferente muda os `path` dos fragmentos, e com eles todo o
conjunto de chaves gravado. `embedding_model` diferente coloca os vetores
antigos em outro espaço, incomparáveis com os novos. Nos dois casos retomar é
impossível e misturar seria pior que recomputar. A alternativa considerada —
recusar e exigir `--reingest` explícito — transformaria uma troca de modelo num
erro por livro do acervo.

---

## 3. Fluxo de decisão

```
acervo ingest <id> [--reingest]

--reingest?
  |- sim -> RemoveBook(id) -> ingestão completa, porta de cobertura ignorada
  |- não -> lê o estado em `ingestion`
      |- stage='completed' E chunker_version igual E model_version igual
      |     -> pula. Zero rede, zero parse, zero modelo. Uma query.
      |- versões diferentes das configuradas
      |     -> RemoveBook(id) automático + ingestão completa (note diz qual mudou)
      |- ausente / 'text' / 'vectors' com erro
            -> ingestão normal; estágio 4 retoma por fragmento
```

O atalho vale de verdade: o BGE-M3 carrega sob demanda em `_load_model`
(`infrastructure/embeddings/bge_m3.py:63`) e `container.build()` apenas
instancia o objeto, então pular não paga os 15-25 s de carregamento — apesar do
estágio "loading models" que a CLI desenha em
`presentation/cli/commands/ingest.py:25`.

---

## 4. Portas

`domain/vector_store/ports.py` hoje descreve uma interface que ninguém
implementa: declara `upsert_points(collection, points)` e
`delete_for_book(collection, book_id)`, enquanto o adapter tem
`upsert_fragments(fragments)` e `delete_for_book(book_id)`. Alinhar com o real
e separar leitura de escrita, seguindo a convenção do projeto
(`FragmentReader` / `FragmentWriter`):

```python
class VectorInventory(Protocol):
    """O que já está gravado para um livro: path -> número de janelas."""

    def existing_windows(self, book_id: int) -> dict[str, int]: ...


class VectorWriter(Protocol):
    def upsert_fragments(self, fragments: list[dict]) -> int: ...
    def delete_windows(self, book_id: int, windows: dict[str, int]) -> None: ...
    def delete_for_book(self, book_id: int) -> None: ...
```

O port de leitura do estado de ingestão fica ao lado do `IngestionStateWriter`
que já existe, em `domain/documents/ports.py:40` — não em um
`domain/ingestion/ports.py` novo, que hoje não existe:

```python
class IngestionStateReader(Protocol):
    def state_of(self, book_id: int) -> IngestionState | None: ...
```

`IngestionState` é uma dataclass em `domain/ingestion/` com `stage`, `status`,
`chunker_version` e `model_version`.

---

## 5. Adapters

### `FragmentVectorRepository`

- **`existing_windows(book_id)`** — scroll paginado por `next_page_offset`,
  filtrando `book_id`, trazendo só `path` no payload e nenhum vetor. Conta
  janelas por path.
- **`delete_windows(book_id, windows)`** — deleta por id, sem filtro de
  payload. `Fragment.key` é `f"{book_id}:{path}"`
  (`domain/chunking/fragment.py:41`) e o point id é `uuid5` sobre
  `key#window_index`, então os ids exatos são calculáveis a partir do
  `path -> contagem` que o scroll devolveu. Isso evita criar um índice de
  payload `path` numa coleção que já existe — coisa que `create_collections`
  não faria, porque só cria coleção ausente
  (`infrastructure/persistence/qdrant/collections.py:15`).
- **`upsert_fragments`** — perde a chamada a `delete_for_book` do início.

### `IngestionStateRepository`

`get_state` hoje devolve `{stage: (status, error)}` e descarta as colunas de
versão que a tabela já grava (`ingestion_repository.py:38`). Ganha `state_of`,
devolvendo o `IngestionState` completo.

---

## 6. Use cases

### `StoreVectors`

Recebe `inventory: VectorInventory | None`. Todos os fragmentos de uma chamada
pertencem ao mesmo livro — o `book_id` vem do primeiro.

Sem inventário (default, para os testes e scripts que não passam nada), o
comportamento de hoje precisa ser preservado explicitamente: `StoreVectors`
chama `delete_for_book(book_id)` antes de gravar. Como o `upsert_fragments`
deixa de apagar por conta própria (§5), sem essa chamada o caminho sem
inventário deixaria órfãos — a garantia muda de lugar, não de existência.

Com inventário:

1. Fatia todos os fragmentos indexáveis. Slicing é operação de texto pura, sem
   modelo — barato o bastante para rodar sempre.
2. Lê `existing_windows(book_id)` uma vez.
3. Pula o fragmento cuja contagem de janelas bate com a gravada, avançando a
   barra e reportando por `detail` que foi reaproveitado.
4. Apaga as janelas de todo `path` **obsoleto** (existe no Qdrant, não no parse
   atual) ou com **contagem divergente**. Divergência importa: cinco janelas
   que viram três deixariam as janelas 3 e 4 vivas, porque nenhum id novo as
   sobrescreve.
5. Encoda e grava só o restante.

**Invariante ao fim do estágio 4:** o conjunto de pontos do livro no Qdrant é
exatamente o das janelas dos fragmentos indexáveis do parse atual. Sem órfão,
sem faltante. Vale nos dois caminhos — é o que hoje o `delete_for_book`
garante à força bruta.

### `IngestBook`

- Ganha `state_reader: IngestionStateReader` e `remove_book: RemoveBook`
  (application -> application, dentro da regra de dependência).
- O parâmetro `force` vira `reingest`, e passa a governar as duas coisas:
  apagar o livro antes de começar e suprimir `InsufficientCoverage`.
- Quando o atalho dispara, nenhum estágio é aberto — só uma `note` dizendo que
  o livro foi pulado e por quê.

---

## 7. CLI e documentação

`--force` vira `--reingest` em `presentation/cli/commands/ingest.py:23` **e**
em `presentation/cli/commands/discover.py:17`, que repassa a flag no
`--ingest-all`.

```
acervo ingest 1656              # pula se completo; recusa se cobertura < 0.90
acervo ingest 1656 --reingest   # apaga, refaz do zero, aceita cobertura baixa
```

Textos a corrigir: `docs/COMANDOS.md:65,67,109`, `docs/COMO_USAR.md:117,170`,
`docs/modelo_estruturado.md:76`, `CLAUDE.md:69,177`.

---

## 8. Testes

### Unitários, sem infra

**`tests/test_store_vectors.py`** estendido, com fake `VectorInventory` e um
writer que acumula pontos:

- inventário vazio -> encoda todas as janelas;
- metade já gravada -> o embedder só vê a outra metade;
- `path` obsoleto no inventário -> `delete_windows` o recebe;
- contagem divergente (cinco gravadas, três atuais) -> apaga o path antes de
  reescrever;
- invariante final: pontos do livro == janelas dos fragmentos indexáveis
  atuais.

**`tests/test_ingest_resume.py`** (novo) — a tabela de decisão da §3, com fakes
de state/fetch/chunk/store:

- completed + versões iguais -> `fetch_book` e `store_vectors` nunca chamados;
- `chunker_version` diferente -> `RemoveBook` chamado, pipeline completo;
- `embedding_model` diferente -> idem;
- `stage='text'` -> pipeline roda, estágio 4 retomando;
- `--reingest` -> `RemoveBook` + pipeline, cobertura baixa não levanta;
- cobertura baixa sem `--reingest` -> `InsufficientCoverage`.

**`tests/test_port_conformance.py`** (novo) — nada hoje verifica que o adapter
satisfaz o `Protocol`, e foi exatamente assim que `VectorWriter` divergiu sem
ninguém notar. Compara `inspect.signature` de cada método do Protocol com o do
adapter concreto.

### Integração, pulada sem infra

Padrão já usado em `tests/test_verify_gold.py:26`
(`pytest.skip(f"no Postgres: {error}")`).

- `existing_windows` contra um Qdrant real. A paginação por `next_page_offset`
  é a única parte que fake nenhum exercita.

### Aceite ponta a ponta

- `acervo ingest 1656` duas vezes; a segunda em ~0 s, sem carregar o modelo.
- Matar o processo no meio do estágio 4 e rodar de novo: só os fragmentos
  faltantes são encodados.

### Ordem

Os dois primeiros grupos de teste vêm antes do código (TDD).

---

## 9. Riscos

**O teste de conformidade pode acusar outros ports.** `VectorWriter` divergiu;
outros podem ter divergido também. Plano: rodar o teste primeiro. Se acusar só
o `vector_store`, corrigir e manter a cobertura geral. Se acusar vários, cobrir
o `vector_store` agora e registrar os demais como task separada — não vira
scope creep no meio deste trabalho.

**O atalho confia na tabela `ingestion`.** Se alguém apagar a coleção do Qdrant
sem apagar o Postgres, o livro continua marcado `completed` e passa a ser
pulado enquanto seus vetores não existem. `acervo infra reset` limpa os dois
juntos, então o caso exige uma intervenção manual assimétrica; a saída é
`--reingest`. Vale a mesma observação da §1: detectar isso automaticamente
custaria verificar o Qdrant antes do atalho, o que anularia o ganho de não
tocar em rede nenhuma.

**O scroll cresce com o livro.** Um livro longo tem milhares de pontos. Como o
scroll traz só um campo de payload e nenhum vetor, o custo é de rede e
paginação, não de I/O de vetor. Se algum dia doer, a saída é o checkpoint em
Postgres — descartado aqui por criar um estado que pode mentir.

---

## 10. Contexto: os outros sub-projetos

Este é o primeiro de quatro pedaços acordados, na ordem D -> A+B -> C:

- **D (este):** ingestão idempotente e retomável.
- **A+B:** modos de busca desacoplados, com um orquestrador consumindo-os, e
  cada modo testável isoladamente.
- **C:** gabarito de perguntas por livro, alimentado na ingestão. Depende de D,
  porque o hook pendura no fluxo de ingestão. Tem uma questão de desenho em
  aberto: o projeto não usa LLM em lugar nenhum, e perguntas `thematic_*` e
  `spelling_drift` não são deriváveis deterministicamente do texto — só
  `phrase` e `rare_term` são.
