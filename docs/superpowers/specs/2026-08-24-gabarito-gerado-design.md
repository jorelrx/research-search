# Gabarito gerado: perguntas literais a partir do livro ingerido

Data: 2026-08-24

## Problema

O gabarito cobre 5 dos 20 livros ingeridos. Os outros 15 entram na medição só
como distratores: nada mede se a busca os serve bem, e um livro quebrado entre
eles é indetectável. Foi exatamente essa cegueira que deixou o índice denso
morrer duas vezes em silêncio (`docs/medicoes/2026-08-24-bancos-atualizados-e-indice-reconstruido.txt`).

A razão de a cobertura andar devagar é o custo por pergunta: hoje todas são
`"source": "hand"`, com o literal copiado do corpus por uma pessoa, nunca
digitado. Escrever ~15 perguntas por livro é trabalho manual que não escala com
a ingestão.

Mas nem toda pergunta custa o mesmo. Três dos seis `kinds` são **puramente
literais** — a pergunta É uma string do livro:

| kind | `question` | julgamento humano necessário |
|---|---|---|
| `phrase` | uma sentença do texto | escolher uma sentença marcante |
| `phrase_stopword` | idem, densa em stopwords | idem |
| `rare_term` | um token de baixa frequência | reconhecer o termo |
| `spelling_drift` | ortografia moderna do que o livro grafa à antiga | conhecer as duas grafias |
| `thematic_native` | paráfrase do *sentido* de uma cena | compreensão do conteúdo |
| `thematic_cross` | idem, no outro idioma | compreensão + tradução |

Os três primeiros são mecanizáveis sem nenhum modelo generativo. Os três
últimos exigem julgamento semântico e continuam à mão — o projeto não usa LLM
em lugar nenhum e esta spec não introduz um.

## Escopo

Dentro:

- `tools/generate_gold.py <book_id>`, que lê o livro já ingerido do Postgres e
  **anexa** candidatos `phrase`, `phrase_stopword` e `rare_term` ao
  `tests/gold/books/<id>.json`;
- promover o divisor de sentenças de `SliceWindows` a função pura reutilizável.

Fora (decidido, não omitido):

- `spelling_drift`, `thematic_native`, `thematic_cross` — continuam à mão;
- qualquer uso de LLM;
- gatilho automático dentro de `acervo ingest` — a geração é ferramenta de
  desenvolvimento e mora em `tools/`, como `verify_gold.py` e `evaluate.py`.
  `acervo ingest` continua sem saber que gabarito existe;
- reescrever ou remover pergunta existente. O merge é só aditivo.

## A garantia central: o gerador valida pelo mesmo caminho que o verificador

`tools/verify_gold.py` já tem `PostgresCorpus.books_containing(text) -> set[int]`,
que responde em quais livros um literal ocorre, com a mesma normalização de
aspas tipográficas que `evaluate.py` usa para decidir um acerto.

Todo candidato passa por esse filtro antes de ser escrito, e o critério é
exatamente:

```python
books_containing(candidate) == {book_id}
```

Isso resolve os dois problemas de uma vez:

- **existe** — um conjunto vazio é o erro `literal not found in any indexable
  fragment` que o verificador levantaria. Nunca chega ao arquivo;
- **discrimina** — mais de um livro é o warning `literal occurs in N books`. Um
  literal ambíguo não mede recuperação, mede sorte.

Consequência: `python tools/verify_gold.py` **não pode** reprovar uma pergunta
gerada, porque a geração usa a implementação dele como porta de entrada. Isso é
verificado por teste, não afirmado por comentário.

## Seleção de candidatos

Universo: `FragmentReader.for_book(book_id)` (existe desde `acervo reindex`),
filtrado por `indexable` **e por `role == "content"`**.

`indexable` é o mesmo universo que a busca enxerga — um literal em fragmento
não-indexável seria impossível de recuperar. O filtro por `role` foi
descoberto prototipando: sem ele, os primeiros candidatos de `On Liberty`
(34901) eram `"The Walter Scott Publishing Co., Ltd."` e
`"With an Introduction by W."` — folha de rosto e introdução do editor, não o
livro. `Fragment.role` já distingue `content` de `preface`/`introduction`/
`title_page`.

Duas outras regras vieram do mesmo protótipo:

**Rejeitar sentença truncada por abreviatura.** O divisor quebra em `.` seguido
de espaço, então `"...at a dinner-party at Mr."` vira uma sentença. Regra: se a
última palavra (sem a pontuação final) tiver 3 caracteres ou menos e começar com
maiúscula, descarta. Mata `Mr.`, `W.`, `St.`, `Co.` sem lista de abreviaturas.

**Amostrar espalhado pelo livro, não do começo.** Os candidatos são coletados em
ordem de leitura; a seleção pega os pontos médios de `n` faixas iguais —
`cands[(2*i+1)*len(cands)//(2*n)]` — em vez dos primeiros `n`. Pegar do começo
concentra tudo no material introdutório mesmo depois do filtro por `role`.
Medido em 34901, essas três regras juntas mudam o primeiro candidato de
`"The Walter Scott Publishing Co., Ltd."` para `"The individual has no chance,
because he has no rights, against the social organism"`.

A sentença entra no gabarito **sem a pontuação final** (`.rstrip(".!?")`),
seguindo o estilo das perguntas escritas à mão — e continua sendo substring
literal do corpus, que é o que `books_containing` exige.

### `phrase` e `phrase_stopword` — separados pelo dicionário do próprio Postgres

Sentenças de 5 a 16 palavras, faixa medida nos exemplos reais (a mais curta em
uso é `"the unexamined life is not worth living"`, 7 palavras).

A distinção entre os dois kinds **não usa lista de stopwords embutida**. Usa
`to_tsvector(fts_config, unaccent(frase))`: quantos lexemas sobrevivem ao
dicionário, contra quantas palavras a frase tem. Medido contra os exemplos que
já estão no gabarito:

```
frase                                        palavras  lexemas  razão
If it be not fitting, do it not                     8        1   0.13   <- phrase_stopword real
o que e que voce tem                                6        1   0.17   <- phrase_stopword real
There is nothing that is new                        6        2   0.33   <- phrase_stopword real
Our life is a warfare, and a mere pilgrimage        9        4   0.44   <- phrase real
the unexamined life is not worth living             7        4   0.57   <- phrase real
```

Corte em `razão <= 0.35`: abaixo ou igual é `phrase_stopword`, acima é
`phrase`. A separação é larga (0.33 contra 0.44), não é uma constante afiada.

Duas consequências de usar o dicionário em vez de uma lista:

- é o **mesmo** dicionário que `LexicalStrategy` usa (`fts_config` por
  fragmento), então "densa em stopwords" significa literalmente "o que o
  filtro da busca vai destruir" — que é a definição do kind em `tools/gold.py`;
- funciona nos quatro idiomas do corpus (en, pt, es, fr) sem lista a manter.
  Uma lista embutida deixaria os livros em espanhol e francês sem este kind.

### `rare_term`

Tokens da forma de superfície do texto (preserva maiúscula: `Gryphon`, não
`gryphon`), com 6+ caracteres, ordenados por frequência crescente dentro do
livro, filtrados por `books_containing == {book_id}`.

A unicidade por livro é o que produz o perfil dos exemplos reais — `Carnuntum`,
`Matacavallos`, `Palhalvo`, `Aeantodorus` são todos nomes próprios que só
existem num livro. Não é preciso detectar nome próprio: a raridade no corpus
inteiro já seleciona por isso.

Descartado: `ts_stat` sobre a coluna `tsv`. Devolve lexemas *stemizados*
(`achill`, `accompani`), e recuperar a forma de superfície a partir do radical
é trabalho a mais para um resultado pior.

## Formato de saída

`question == expect.contains` sempre — verificado nas 49 perguntas desses três
kinds que já existem no gabarito: zero divergências.

```json
{
  "id": "ph-2680-warfare-pilgrimage",
  "kind": "phrase",
  "question": "Our life is a warfare, and a mere pilgrimage",
  "expect": { "contains": "Our life is a warfare, and a mere pilgrimage" },
  "anchor_books": [2680],
  "source": "generated"
}
```

- `id`: `<prefixo>-<book_id>-<slug>`, com `ph-`/`st-`/`rt-`, seguindo a
  convenção dos arquivos mais recentes (2680, 22622, 55752). `slug` reusa
  `shared.utils.text.slug`;
- `"source": "generated"`, nunca `"hand"` — o `git log` e um `grep` continuam
  sabendo o que foi máquina e o que foi pessoa;
- sem `"baseline": true`. Essa marca pertence às 48 perguntas originais que
  fixam ranks comparáveis entre ingestões; uma pergunta nova não é linha de
  base de nada.

## Merge aditivo e idempotência

O arquivo existente é lido, os candidatos novos são anexados a `queries`, e o
arquivo é reescrito. Nunca edita nem remove entrada existente.

Um candidato é descartado se o `id` **ou** o texto de `expect.contains` já
existir no arquivo. Rodar duas vezes no mesmo livro não duplica nada.

Livro sem arquivo ainda: cria, com `book`, `title` e `language` lidos da tabela
`book`, e `queries` só com o que foi gerado.

## Interface

```bash
python tools/generate_gold.py <book_id> [--phrase N] [--phrase-stopword N]
                                        [--rare-term N] [--dry-run]
```

Padrões: 4 / 3 / 3 — proporção próxima da que os arquivos escritos à mão têm
para esses três kinds.

`--dry-run` imprime sem escrever. Escrever direto é o modo normal (a revisão
acontece no `git diff`), mas a válvula existe para a primeira vez em cada livro
novo, e para depuração.

Ao fim, imprime o que foi adicionado — id, kind e texto — porque uma escrita
silenciosa em `tests/` é a única coisa aqui que ninguém veria acontecer.

## Refactor pontual: o divisor de sentenças

`SliceWindows._sentences` é uma função pura de texto presa como método privado
de um caso de uso em `application/`. O gerador precisa da mesma divisão, e
alcançá-la por `SliceWindows(WindowPolicy(...))._sentences(t)` seria acesso a
privado a partir de `tools/`.

Vira `domain/chunking/sentences.py::split_sentences(text) -> list[str]`, no
molde de `domain/chunking/embedding_input.py` (já existe: função pura, stdlib
só, no mesmo sub-pacote). `SliceWindows._sentences` passa a delegar.

Sem mudança de comportamento — a heurística e seu comentário sobre abreviaturas
vão junto, intactos.

## Testes

- **unitário, sem banco**: seleção de sentença por faixa de tamanho, separação
  `phrase`/`phrase_stopword` pela razão de lexemas, ordenação de `rare_term`,
  formato de `id`, merge aditivo e idempotência. Corpus falso no molde de
  `FakeFragments` em `tests/test_reindex_book.py`;
- **unitário**: `split_sentences` produz exatamente o que `SliceWindows`
  produzia — o refactor não pode mover uma fronteira;
- **ao vivo (pula sem Postgres)**: gera contra um livro real, roda a saída por
  `verify_gold.anchor_problems` e exige **zero problemas, incluindo warnings**.
  É a prova executável da garantia central: o gerador não consegue produzir
  âncora que o verificador rejeite.

## O que isto não resolve

A cobertura que este gerador produz é **rasa por natureza**. Um livro com 4+3+3
perguntas literais tem gabarito suficiente para detectar um índice morto ou um
livro que não responde nada — que é o alarme que faltou duas vezes — mas não
para medir compreensão.

`thematic_native` e `thematic_cross` são 46 das 100 perguntas atuais e são as
que discriminam configurações de busca. Um livro coberto só por geração aparece
nos relatórios com número, e esse número mede recuperação literal, não a busca
inteira. O `source: "generated"` no arquivo é o que permite, depois, contar essa
diferença em vez de esquecê-la.
