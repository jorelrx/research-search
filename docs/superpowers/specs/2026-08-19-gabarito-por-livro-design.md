# Gabarito por livro + relatório de qualidade por livro — design

**Data:** 2026-08-19
**Estado atual:** `tests/gold/queries.json`, arquivo único, 85 perguntas sobre 4
livros. `tools/evaluate.py` reporta OVERALL, TOP-1 BY QUERY KIND e DEGRADATION —
nenhum recorte por livro. Nada diz quais livros ingeridos o gabarito não cobre.

---

## 1. Objetivo

Responder, para o acervo que existe agora: **qual livro o sistema atende mal, e
que tipo de busca falha nele.**

O propósito é **diagnóstico**, não portão. O relatório aponta o livro para eu ir
consertar a ingestão, o parsing ou a fragmentação dele. Não há limiar, não há
histórico entre execuções, não há integração com `acervo ingest`.

### O que muda

- `tests/gold/queries.json` vira a pasta `tests/gold/books/<id>.json`, um arquivo
  por livro.
- Módulo novo `tools/gold.py` — o único lugar que sabe ler a pasta.
- Módulo novo `tools/by_book.py` — três seções novas de relatório, chamadas por
  `tools/evaluate.py`.
- `tools/verify_gold.py` deixa de comparar o Postgres com uma lista declarada e
  passa a compará-lo com os arquivos que existem.
- A flag `production: True` sai de `"all"` em `CONFIGS`; a configuração de
  produção passa a ser resolvida a partir de `settings().strategies`.

### O que não muda

- **As 85 perguntas, textualmente.** `id`, `kind`, `question`, `expect`,
  `anchor_books`, `source` e `baseline` ficam byte a byte como estão. É o que
  preserva comparabilidade com todas as medições já feitas e o que impede a
  migração de invalidar o cache de `tools/evaluate.py`, cuja chave de reuso é
  `id` + texto da pergunta.
- A taxonomia de `kind`. Os seis tipos continuam sendo os seis tipos.
- Os tipos de expectativa: `contains`, `division`, `paths`, mesma semântica.
- **Qualquer coisa em `src/`.** Este subprojeto não toca código de produção. Tudo
  que muda está em `tools/` e `tests/`.

### Fora de escopo

- Gate de regressão em CI e limiar de reprovação por livro.
- Aceite de qualidade acoplado a `acervo ingest`.
- Geração automática de perguntas. As perguntas são escritas à mão, lendo o
  livro (§4).
- Chegar às 200 perguntas de uma vez. Este desenho é o caminho incremental,
  um livro por vez.

---

## 2. Estrutura de dados

### 2.1 Um arquivo por livro

`tests/gold/books/<book_id>.json`:

```json
{
  "book": 11,
  "title": "Alice's Adventures in Wonderland (Carroll)",
  "language": "en",
  "note": "opcional; contexto para quem escrever as próximas perguntas",
  "queries": [
    {
      "id": "ph-curiouser",
      "kind": "phrase",
      "question": "Curiouser and curiouser",
      "expect": { "contains": "Curiouser and curiouser" },
      "anchor_books": [11],
      "source": "hand",
      "baseline": true
    }
  ]
}
```

### 2.2 `anchor_books` continua existindo

O arquivo diz **de quem é a pergunta**; `anchor_books` diz **onde a resposta
vale**. Não são a mesma coisa: com as duas Apologias no acervo (1656 em inglês,
55752 em português) uma pergunta pode legitimamente aceitar resposta em mais de
um livro. Colapsar os dois conceitos destruiria essa distinção.

Para o relatório, o dono da pergunta é sempre o arquivo em que ela está — nunca
`anchor_books`. Isso mantém a soma das contagens por livro igual ao total, o que
não seria verdade se uma pergunta com dois âncoras contasse duas vezes.

### 2.3 Migração das 85

Mecânica, sem julgamento: cada uma das 85 tem exatamente um livro em
`anchor_books` (30 + 18 + 25 + 12 = 85). O split é determinado pelo dado.

O bloco `corpus` do arquivo atual se dissolve:

| campo | destino |
|---|---|
| `books` | **deixa de existir.** Os livros do gabarito passam a ser os arquivos que existem |
| `titles` | campos `title` e `language` de cada arquivo |
| `kinds` | constante `KINDS` em `tools/gold.py` |
| `note` | docstring de `tools/gold.py` |
| `history` | docstring de `tools/gold.py` |

Matar `corpus.books` é o que torna "livro ingerido sem gabarito" **detectável**
em vez de declarado, e é o que o objetivo de §1 exige.

### 2.4 Convenção de `id`

Perguntas novas usam `<kind-abrev>-<book_id>-<slug>`, por exemplo
`ph-2680-nature-of-things`. As 85 antigas mantêm o `id` que têm — é chave do
cache de avaliação e renomear custaria uma recaptura inteira sem ganho.

---

## 3. `tools/gold.py` — o carregador

Vive em `tools/` e não em `tests/` porque os testes já importam de `tools/`
(`import evaluate`, `from verify_gold import …`), e o caminho contrário não está
configurado.

```python
KINDS: dict[str, str]                      # a taxonomia que estava em corpus.kinds

def load_all() -> list[dict]: ...          # todas as perguntas, ordem estável
def load_by_book() -> dict[int, Book]: ... # metadados + perguntas, por livro
def covered_books() -> set[int]: ...       # os arquivos que existem
```

- `load_all()` concatena na ordem crescente de `book_id` e, dentro do livro, na
  ordem do arquivo. Ordem estável importa: `evaluate.py` imprime progresso por
  índice.
- **Falha alto** se dois arquivos declararem o mesmo `id` de pergunta, se um
  arquivo declarar `book` diferente do nome do arquivo, ou se um `kind` estiver
  fora de `KINDS`.

**Consumidores que migram.** Três leem o arquivo diretamente —
`tools/evaluate.py:43`, `tools/verify_gold.py:22` e `tests/test_gold_set.py:20`,
cada um com sua própria constante `GOLD` e seu próprio `json.loads`. Um quarto lê
por tabela: `tools/experiment_windows.py:250` faz
`json.loads(evaluate.GOLD.read_text(...))["queries"]`, e passa a chamar
`gold.load_all()` como os outros. `tests/test_evaluation_cache.py` importa
`evaluate` mas não toca o gabarito; não muda.

Que três módulos tenham hoje a mesma constante e o mesmo `json.loads` duplicados é
justamente o motivo de o carregador existir: a pasta tem regras de validação
(§3) que não podem morar em três cópias.

---

## 4. Como nasce a base de perguntas de um livro

À mão, lendo o livro ingerido. Nenhuma geração automática: um gerador por
template mede "acha a frase que copiei de você", que é mais fácil que a pergunta
real — o placar subiria sem o sistema melhorar.

### 4.1 Quantas, e o que isso permite concluir

**~15 perguntas por livro.** O número sai do que o relatório precisa decidir: com
n = 15 o erro padrão de uma proporção em torno de 0,8 é ±12pp. Isso separa um
livro quebrado (queda de 25pp ou mais) de um livro bom, e **não** separa 80% de
85%.

Esse é o teto do que um recorte por livro pode prometer, e o relatório não deve
sugerir mais. Ajuste fino de recuperação continua sendo trabalho do conjunto
inteiro, onde o n é a soma de todos os livros.

### 4.2 Distribuição por `kind`

| kind | quantas | condição |
|---|---|---|
| `phrase` | 3 | sempre |
| `phrase_stopword` | 2 | sempre |
| `rare_term` | 2 | sempre |
| `thematic_native` | 5 | sempre |
| `thematic_cross` | 3 | só se o acervo tiver livro em outro idioma |
| `spelling_drift` | 2 | só livro de grafia de época |

Um livro que não satisfaz as condições fica com menos de 15; o relatório mostra o
`n` real, então isso é visível em vez de silencioso.

### 4.3 Regras de higiene

Herdadas de §6.3 de `2026-08-03-gabarito-ampliado-design.md`:

- Todo `contains` é **copiado** do corpus ingerido, nunca digitado. Digitar
  reintroduz a grafia de hoje e a pergunta vira impossível em silêncio.
- `spelling_drift` exige o contrário: a forma moderna **não** pode ocorrer em
  nenhum fragmento, senão `lexical` responde e o tipo não mede nada.
- `division` nomeia um capítulo, que sobrevive a re-fragmentação; `paths` só
  quando as divisões forem grosseiras demais para discriminar.
- Toda pergunta nova é validada por `tools/verify_gold.py` antes do commit.

---

## 5. `tools/by_book.py` — o relatório

Módulo separado de `evaluate.py` porque `report()` já tem três seções e a mecânica
da ablação não tem relação com o recorte por livro.

### 5.1 Os três conjuntos

O módulo lê `select id, title from book` no Postgres e cruza com
`gold.covered_books()`:

| conjunto | significado | saída |
|---|---|---|
| ingerido ∩ gabarito | medível | linha com números |
| ingerido − gabarito | **sem cobertura** | linha com `—`; é a fila de trabalho |
| gabarito − ingerido | **gabarito órfão** | aviso; perguntas que não têm como acertar |

O segundo conjunto é o que motiva tudo: medido em 2026-08-19, o acervo tem **20
livros ingeridos e 4 cobertos** pelo gabarito. Dezesseis livros — entre eles
Meditations, Don Quijote, The Republic e Memorias Posthumas de Braz Cubas — são
buscáveis hoje sem que nada meça se a busca os atende. Nenhum relatório existente
diz isso.

O terceiro conjunto está vazio agora (os quatro livros do gabarito estão todos
ingeridos), mas é um modo de falha real: se um livro sair do acervo, suas
perguntas passam a contar como falha de recuperação para sempre e o placar geral
cai sem explicação. `verify_gold.py` detecta isso por âncora; a seção o nomeia por
livro.

### 5.2 Seção BY BOOK

Configuração de produção apenas. Contagem bruta **ao lado** do percentual: um
livro com 12 perguntas tem ±14pp, e um percentual sozinho convida a ler ruído
como sinal.

```
BY BOOK  (config: dense+lexical · 4 books measured, 2 uncovered)
book                        n     top-1      top-3     rec@8     MRR
11    Alice in Wonderland  30  26 (87%)   28 (93%)  29 (97%)   0.892
1656  Apology              18  15 (83%)   17 (94%)  17 (94%)   0.870
55752 Dom Casmurro         25  20 (80%)   22 (88%)  23 (92%)   0.831
22622 Aves Migradoras      12   7 (58%)    9 (75%)  10 (83%)   0.664
2680  Meditations           —          sem cobertura
1600  Symposium             —          sem cobertura
```

### 5.3 Seção BY BOOK × KIND

Top-1, configuração de produção, contagens absolutas. Diz não só qual livro
falha, mas que tipo de busca falha nele.

```
BY BOOK x KIND  (top-1, config: dense+lexical)
book              phrase  stopword  rare  drift  native  cross
11 Alice             6/6       3/3   4/4      —     8/9    5/8
22622 Aves           3/4       1/2   2/2    0/2     2/2    1/2
```

Um `—` significa que o livro não tem perguntas daquele tipo (§4.2); `0/2`
significa que tem e erra todas. A distinção é o ponto da seção.

### 5.4 Seção ABLATION BY BOOK

Todas as configurações, uma tabela por livro coberto. É o que responde se uma
estratégia ajuda num livro e atrapalha noutro — a pergunta que o corpus bilíngue
levantou e que a média geral esconde por construção.

```
BOOK 22622 Aves Migradoras      n=12
config           top-1  top-3  rec@8    MRR
dense              58%    75%    83%   0.664
dense+lexical      58%    75%    83%   0.664
dense+sparse       67%    83%    83%   0.729
all                67%    83%    83%   0.729
```

### 5.5 A configuração de produção

`CONFIGS` marca hoje `{"name": "all", "production": True}`, mas o que embarca é
`dense,lexical` (`src/infrastructure/config/settings.py`, campo `strategies`) — o
próprio comentário de `RERANK_CONFIGS` já diz que `dense+lexical` é o que ships.
A flag está velha.

As seções 5.2 e 5.3 resolvem a configuração de produção lendo
`settings().strategies` e casando com o `strategies` de cada entrada de `CONFIGS`;
a flag `production` é removida. Sem isso a seção nova nasceria medindo a
configuração errada.

Se `settings().strategies` não casar com nenhuma entrada de `CONFIGS` (alguém
exportou `STRATEGIES` com um conjunto que a ablação não enumera), o relatório
**avisa e cai para a maior configuração disponível** em vez de falhar: o valor da
seção não justifica derrubar uma execução de avaliação inteira.

### 5.6 Flag

`--book <id>` restringe as três seções a um livro. Repetível.

---

## 6. `tools/verify_gold.py`

O check 9 hoje compara o Postgres com `corpus.books` e trata qualquer divergência
como erro. Passa a comparar com `gold.covered_books()`, e os dois lados deixam de
ser simétricos:

| divergência | severidade | por quê |
|---|---|---|
| ingerido sem gabarito | **warning** | é fila de trabalho normal, não defeito |
| gabarito sem livro ingerido | **error** | a pergunta não tem como acertar; o placar mente |

Os outros oito checks não mudam de regra, só de fonte de dados.

---

## 7. Testes

TDD, e nenhum deles precisa de banco.

1. **Fidelidade da migração.** `gold.load_all()` devolve exatamente os 85 dicts do
   `queries.json` de hoje, comparados contra uma cópia congelada em
   `tests/gold/_frozen_85.json`. É o teste que prova que nenhuma medição passada
   perde comparabilidade e que o cache de avaliação não invalida.
2. **Loader rejeita `id` duplicado** entre dois arquivos.
3. **Loader rejeita `book` divergente do nome do arquivo** e `kind` fora de
   `KINDS`.
4. **Aritmética dos três conjuntos** em `by_book.py`, com um corpus falso.
5. **Dono da pergunta é o arquivo, não `anchor_books`** — uma pergunta com dois
   âncoras conta uma vez, no livro do arquivo dela.
6. **Configuração de produção sai de `settings().strategies`** — mudar a variável
   de ambiente muda a configuração que a seção mede; um valor não enumerado gera
   aviso e fallback, não exceção.

Os testes existentes que leem `queries.json` migram para o loader sem mudar o que
afirmam.

**Não rodar** `tools/snapshot.py --update` (parsing intocado) nem
`tools/evaluate.py --refresh` (nenhuma heurística de recuperação muda; a migração
preserva `id` e texto, então o cache continua válido).

---

## 8. Relação com `2026-08-03-gabarito-ampliado-design.md`

Aquela spec fica **parcialmente superseded**:

| seção | estado |
|---|---|
| §4 (schema num arquivo só) | **substituída** por §2 desta |
| §6.2 (cobertura por livro) | **substituída** por §4.2 e §5 desta |
| §5 (`tools/verify_gold.py`) | implementada; alterada por §6 desta |
| §6.1 (alvo por `kind`) | **continua válida** |
| §1 (200 perguntas, ±2,8pp) | **continua válido como objetivo**, agora incremental |

A diferença de método é deliberada. Aquela spec tratava a ampliação como uma
empreitada única de 115 perguntas, e ela não aconteceu em dezesseis dias. Esta
troca por um livro de cada vez, com o relatório mostrando o que falta — o
trabalho vira incremental e o progresso vira visível.
