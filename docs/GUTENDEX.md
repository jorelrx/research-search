# A API do Gutendex

O [Gutendex](https://gutendex.com) é uma API pública, sem autenticação e sem
chave, que serve os **metadados** do catálogo do Project Gutenberg em JSON.
Ela não serve o texto dos livros: o que devolve são os campos bibliográficos
mais um mapa de URLs por MIME type (`formats`), e é seguindo uma dessas URLs —
no gutenberg.org, não no gutendex.com — que se baixa o livro de fato.

É a única fonte externa deste acervo. Quem fala com ela é `GutendexSource`
(`src/infrastructure/gutendex/client.py`), que implementa a porta
`domain.parsing.ports.BookSource` e **não parseia nada** — busca bytes e JSON,
e entrega. Ver [Como este acervo usa a API](#como-este-acervo-usa-a-api) para o
que o cliente daqui faz por cima do que está documentado abaixo.

## Lista de livros — `GET /books`

`https://gutendex.com/books` devolve sempre este envelope:

```json
{
  "count": 76242,
  "next": "https://gutendex.com/books/?page=2",
  "previous": null,
  "results": [ { "id": 11, "title": "Alice's Adventures in Wonderland", "...": "..." } ]
}
```

- `results` — de 0 a **32** objetos `Book`. O tamanho da página é fixo; não há
  parâmetro para aumentá-lo. Mais que 32 resultados exige paginar.
- `next` / `previous` — URLs completas da próxima e da anterior, ou `null`. É
  assim que se pagina: siga `next` até ele ser `null`. **Os filtros já vêm
  embutidos na URL de `next`** — reenviar os parâmetros originais junto é
  redundante.
- `count` — total de livros da consulta somando todas as páginas, não o
  tamanho desta página.

A ordem padrão é por **popularidade** (número de downloads no Project
Gutenberg), decrescente.

### Parâmetros de consulta

Combináveis livremente na mesma URL, no formato normal de query string:
`/books?author_year_start=1900&languages=en,fr`.

| Parâmetro | Valor | O que filtra |
|---|---|---|
| `author_year_start`, `author_year_end` | inteiro, pode ser negativo | Livros com **ao menos um autor vivo** na faixa de anos. `author_year_end=-499` = autores vivos antes de 500 a.C.; `author_year_start=1800&author_year_end=1899` = autores vivos no século XIX. |
| `copyright` | `true`, `false`, `null`, separados por vírgula | `true` = com copyright vigente; `false` = domínio público nos EUA; `null` = sem informação de copyright. `copyright=true,false` = os que têm alguma informação. |
| `ids` | inteiros positivos separados por vírgula | Livros com esses ids do Project Gutenberg. `ids=11,12,13`. |
| `languages` | códigos ISO de duas letras, separados por vírgula | Livros em **qualquer** dos idiomas listados. `languages=fr,fi` = em francês ou finlandês (ou ambos). |
| `mime_type` | MIME type, URL-encoded | Casa por **prefixo**: `mime_type=text%2F` pega `text/html`, `text/plain; charset=us-ascii`, etc.; `mime_type=text%2Fhtml` pega `text/html`, `text/html; charset=utf-8`, etc. |
| `search` | palavras separadas por espaço (`%20`) | Busca em **nome de autor e título**, case-insensitive. `search=dickens%20great` traz *Great Expectations*. |
| `sort` | `popular` (padrão), `ascending`, `descending` | `popular` = mais baixados primeiro; `ascending`/`descending` = por id do Project Gutenberg, do menor ao maior e vice-versa. |
| `topic` | frase, case-insensitive | Busca em **bookshelves e subjects**. `topic=children` traz a estante "Children's Literature", o assunto "Sick children -- Fiction", e assim por diante. |

**`search` e `topic` não se sobrepõem** — e essa é a distinção que mais importa
na prática. `search` só olha autor e título; um termo temático como
`stoic philosophy` não casa com nada ali, só via `topic`. O inverso também
vale: nome de autor não está nas estantes. Por isso `GutendexSource.discover`
consulta os dois e funde os resultados por id (ver abaixo).

## Livro individual — `GET /books/<id>`

`<id>` é o número do livro no Project Gutenberg. Devolve um objeto `Book` cru,
sem envelope. Erros vêm assim:

```json
{ "detail": "Not found." }
```

## Objetos

### `Book`

```json
{
  "id": 11,
  "title": "Alice's Adventures in Wonderland",
  "subjects": ["Fantasy fiction", "..."],
  "authors": [ { "birth_year": 1832, "death_year": 1898, "name": "Carroll, Lewis" } ],
  "summaries": ["..."],
  "editors": [],
  "translators": [ { "birth_year": null, "death_year": null, "name": "..." } ],
  "bookshelves": ["Browsing: Fiction", "..."],
  "languages": ["en"],
  "copyright": false,
  "media_type": "Text",
  "formats": { "text/html": "https://www.gutenberg.org/ebooks/11.html.images" },
  "download_count": 108000
}
```

| Campo | Tipo | Nota |
|---|---|---|
| `id` | número | Id do Project Gutenberg. É a chave de tudo. |
| `title` | string | |
| `subjects` | array de strings | Cabeçalhos de assunto (estilo LCSH), com `--` separando subdivisões. |
| `authors` | array de `Person` | |
| `summaries` | array de strings | Pode vir vazio. Frequentemente terminam em "(This is an automatically generated summary.)". |
| `editors` | array de `Person` | **Não está na documentação oficial**, mas vem em toda resposta real. Quase sempre `[]`. |
| `translators` | array de `Person` | |
| `bookshelves` | array de strings | Estantes do Project Gutenberg. |
| `languages` | array de strings | Códigos ISO de duas letras. Um livro pode ter mais de um. |
| `copyright` | booleano ou `null` | `false` = domínio público nos EUA. |
| `media_type` | string | `Text`, `Sound`, etc. |
| `formats` | `Format` | Mapa MIME type → URL. |
| `download_count` | número | Base do ranking `popular`. |

### `Format`

Um objeto plano, não uma lista: as chaves são MIME types, os valores são URLs.

```json
{
  "text/html": "https://www.gutenberg.org/ebooks/11.html.images",
  "application/epub+zip": "https://www.gutenberg.org/ebooks/11.epub3.images",
  "text/plain; charset=us-ascii": "https://www.gutenberg.org/ebooks/11.txt.utf-8"
}
```

As chaves **não são um conjunto fixo** e carregam parâmetros (`; charset=…`),
então casar por igualdade exata contra `"text/html"` é frágil. Case por
prefixo, como o próprio Gutendex faz no filtro `mime_type`.

### `Person`

```json
{ "birth_year": 1832, "death_year": 1898, "name": "Carroll, Lewis" }
```

`name` vem invertido (`"Sobrenome, Nome"`). Os dois anos podem ser `null`.

## Como este acervo usa a API

`GutendexSource` (`src/infrastructure/gutendex/client.py`) é o único lugar do
código que fala com o gutendex.com. Além dos endpoints acima, ele resolve
quatro coisas que a API não resolve sozinha:

**Cache em disco (`.cache_gutendex/`).** `fetch_metadata(id)` grava
`{id}.json` e `fetch_html(id)` grava `{id}-h.html` na primeira busca, e lê de
lá em todas as seguintes. Metadado de livro em domínio público não muda, e o
Gutendex nem sempre está no ar — um reingest lê os dois do disco, sem rede.

**Cache das buscas (`.cache_gutendex/queries/`).** É o endpoint de lista que
custa caro: leva segundos para responder, e `discover` faz duas chamadas por
termo. `_get_json_cached` grava a resposta **inteira** — o envelope, não só os
`results` — num arquivo por requisição distinta, e a mesma busca depois disso
não toca a rede.

A chave é o `sha256` da URL mais os parâmetros ordenados, então `search=stoicism`
e `topic=stoicism` são entradas separadas, e **cada página** de um resultado
paginado é a sua própria: seguir `next` custa rede uma vez e disco depois. O
nome do arquivo é opaco, então o pedido é gravado dentro dele:

```json
{
  "url": "https://gutendex.com/books",
  "params": {"search": "Meditations"},
  "fetched_at": "2026-09-05T14:02:11+00:00",
  "response": { "count": 15, "next": null, "previous": null, "results": [ ... ] }
}
```

**Resposta vazia é gravada como qualquer outra.** O que a entrada guarda é a
resposta, não os resultados: um termo que o Gutendex não conhece devolve
`count: 0` e `results: []`, e isso vai para o disco igual. É justamente o caso
que mais compensa cachear — re-perguntar custa os mesmos segundos de uma busca
cheia, e a resposta não vai mudar. Vale também para o que volta sem `results`
nenhum (um erro do Gutendex vem como `{"detail": ...}`).

**Nada expira.** Ao contrário do metadado de um livro, uma busca *pode* mudar —
o catálogo do Gutendex cresce, o `count` sobe — mas expirar por relógio
sacrificaria a economia sem que ninguém tivesse pedido dados novos. Quem quer
dados novos diz isso: `search(..., refresh=True)`, `discover(..., refresh=True)`
ou `GET /discover?refresh=true` ignoram o arquivo, refazem a chamada e
reescrevem a entrada. `fetched_at` fica gravado para quem quiser julgar a idade
à mão.

Um arquivo corrompido (uma escrita interrompida no meio) é **re-buscado**, não
levantado como erro: um crash não pode envenenar toda consulta futura àquele
termo.

**Baixar o HTML, que a API não serve.** `fetch_html_with_source` monta uma
lista de tentativas: primeiro toda URL de `formats` cujo MIME comece com
`text/html`, depois dois fallbacks montados na mão a partir do id —
`https://www.gutenberg.org/cache/epub/{id}/pg{id}-h.zip` e
`https://www.gutenberg.org/files/{id}/{id}-h/{id}-h.htm`. As `.zip` são
descompactadas em memória (`extract_html_from_zip`). Só levanta `RuntimeError`
quando **todas** falham, e a mensagem lista cada erro.

**Busca em duas frentes.** `discover(term, language)` chama a API duas
vezes — uma com `search=<term>`, outra com `topic=<term>` — funde por id e
ordena por `download_count` decrescente. É a resposta direta ao fato de que
`search` só vê autor/título e `topic` só vê assunto/estante: sem as duas
chamadas, metade das perguntas plausíveis não acha nada. São duas entradas de
cache distintas, então o segundo `discover` do mesmo termo não faz nenhuma das
duas.

Devolve `{"results": [...], "fronts": {"search": {...}, "topic": {...}}}`, onde
cada frente carrega o `count` e o `next` que o Gutendex respondeu.

**Referência textual → id.** `resolve_id` aceita um id numérico e o devolve
como está, ou trata a entrada como termo de busca e devolve o `id` do primeiro
resultado.

**Uma requisição por consulta, e nenhum resultado descartado.** `search`
devolve o envelope inteiro (`count`, `next`, `previous`, `results`) de uma
única página. Não segue `next` e não corta a lista: como o tamanho da página é
fixo em 32 e não existe parâmetro para mudá-lo, qualquer teto seria uma
truncagem de uma página **já paga** — jogar fora 27 dos 32 resultados e
precisar de outra requisição para tê-los de volta. Havia um argumento `limit`
que fazia exatamente isso (e, quando pequeno, ainda mandava `search` seguir
`next` para juntar linhas que depois descartava); foi removido. Quem quer saber
o que ficou para trás lê `count` e `next` da resposta.

### Pela API HTTP daqui

Dois endpoints do `acervo-api` alcançam o Gutendex; todo o resto é local.

```bash
# busca no catálogo do Gutendex (as duas frentes), marcando o que já foi ingerido
curl "http://127.0.0.1:8000/discover?q=stoic%20philosophy"

# o mesmo, ignorando o cache em disco e re-consultando o Gutendex
curl "http://127.0.0.1:8000/discover?q=stoic%20philosophy&refresh=true"

# baixa e parseia sem escrever nada — serve para ver a coverage antes de ingerir
curl "http://127.0.0.1:8000/books/11/parse"
```

`GET /discover` (`src/presentation/api/routers/gutendex.py`) achata `authors`
de `Person` para uma lista de nomes e acrescenta um campo `ingested` — que é
decidido contra o catálogo **deste** acervo, nunca lido da resposta do
Gutendex, que não tem como saber o que foi ingerido aqui. Não aceita `limit`:
devolve todos os candidatos das duas frentes e, em `fronts`, o `count` e o
`next` de cada uma.

O payload cru do Gutendex é preservado na ingestão em
`book.source_metadata JSONB`: campo que o Gutendex vier a inventar já estará
gravado, e vira coluna com um `UPDATE`, sem rede e sem reingest.

### Detalhes operacionais

- **Sem autenticação, sem chave, sem rate limit documentado.** Ainda assim o
  cliente daqui manda um `User-Agent` próprio (`acervo/2.0 …`) — cortesia com
  um serviço público e gratuito, e o que permite ao operador distinguir
  tráfego.
- **`timeout` de 600s** (`TIMEOUT`), herdado do download de HTML: alguns
  arquivos do gutenberg.org são grandes e lentos.
- Uma `requests.Session` é reusada em todas as chamadas, então conexão TCP e
  handshake TLS são pagos uma vez.
