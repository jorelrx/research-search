# Modelo estruturado — famílias de HTML e contrato de saída

O parser converte qualquer HTML do Project Gutenberg em uma `BookStructure`: uma
árvore recursiva única de `Division`, pensada para consumo como **base de
conhecimento** (busca, RAG, citação, navegação). Este documento descreve as famílias
de HTML que o corpus apresenta, os princípios do modelo, o contrato de saída e as
receitas de extração de cada família.

## 1. Famílias de estrutura HTML observadas no corpus

| id | Livro | Família estrutural |
|----|-------|--------------------|
| 11 | Alice in Wonderland | **A. Semântico moderno**: `div.chapter` + `h2`, `p.poem` com `<br>`, `<pre>` com poema concreto |
| 1656 | Apology (Platão) | **A** rasa: 6 `h2`, diálogo contínuo sem capítulos reais |
| 2680 | Meditations | **A**: 16 `div.chapter`, notas `div.footnote` |
| 15877 | Thoughts of M. Aurelius | **B. Legado com âncoras**: pares `<a id="FNanchor_X">`/`<a id="Footnote_X">`, TOC em tabela, 166 notas |
| 52190 | Ecce Homo (Nietzsche) | **C. Aninhamento profundo**: hierarquia real `h2`..`h5`, 215 `pagenum` |
| 55752 | Dom Casmurro | **C invertido**: título em `h4`, capítulo em `h5` (151+154), índice guia |
| 55201 | República (Jowett) | **D. Aparato crítico**: 769 `span.sidenote` com conteúdo real, 2239 marcadores Stephanus (`pagenum`), 175 `smcap`, análise + tradução entrelaçadas, `<b>BOOK I.</b>` inline como pseudo-heading |
| 43098 | Voltairine de Cleyre | **E. Coletânea heterogênea**: ensaios + poesia em `div.poem > div.stanza > span.i0/.i2/.i5` (indentação métrica por classe), 476 `pagenum`, 107 `smcap` |

Os 8 livros estão em `.cache_gutendex/` e cobrem as 5 famílias. `tools/snapshot.py`
congela a saída de cada um em `tests/snapshots/` — é a regressão que roda offline.
A mesma tabela vive em `tools/snapshot.py` (`FAMILIES`), como legenda das linhas.
O cache guarda um nono HTML (id 1497) sem baseline — o harness reporta isso como
`MISSING 1497`, uma divergência conhecida, fora do escopo desta tabela.

Tipos de conteúdo presentes no corpus: prosa, verso (3 codificações distintas:
`p.poem`+`<br>`, `div.stanza`+`span.iN`, `<pre>` concreto), citação, tabela, lista,
figura, nota de rodapé bidirecional, sidenote-conteúdo, sidenote-rótulo, número de
página impressa, paginação canônica (Stephanus), versalete/itálico/negrito semânticos.

## 2. Princípios do modelo

- **Zero perda**: todo texto visível do miolo existe em algum campo da saída.
- **Árvore recursiva única** (`Division`) — profundidade livre; capítulo e
  subcapítulo são apresentação, não tipos distintos. A profundidade vem da posição
  no HTML, nunca de palavra-chave detectada no título.
- **`text` plano sempre presente** em cada parágrafo (pronto para busca e
  embedding); a estrutura fina (versos, células, itens) vive em campos paralelos.
- **Eventos pontuais como `Mark`**: chamada de nota, página impressa, página
  canônica e sidenote são todos "algo ancorado a um offset do texto" — um mecanismo
  só, não três.
- **Endereçabilidade estável**: todo parágrafo tem `path` (`2.1.p4`) — chunk natural
  da base de conhecimento, com breadcrumb reconstruível pelos títulos ancestrais.
- **Nunca falha**: a cascata de estratégias termina em `document` (livro inteiro como
  uma divisão só). Toda inferência vira aviso em `diagnostics.warnings`.

## 3. Invariantes de captura

Cada item abaixo foi medido no corpus e é garantido pelo parser. São o motivo de
existirem as receitas da seção 6.

1. **Poesia span-based é capturada.** `div.poem > div.stanza > span.iN` vira
   parágrafo `type="verse"`; dentro de container de poema, `span` é linha, não
   inline. As 1902 linhas de poema da Voltairine estão na saída.
2. **Poesia `p.poem` preserva os versos.** Cada `<br>` é uma linha em
   `Paragraph.lines`; o texto plano continua disponível em `text`.
3. **Poema concreto em `<pre>` fica verbatim** (`type="pre"`) — quebras e espaços
   intactos, porque a forma visual É o significado (a cauda do rato em Alice).
4. **Notas são reinseríveis.** O par navegável `FNanchor_X`/`Footnote_X` é resolvido:
   a chamada vira `Mark type="note"` no offset onde aparece e `Footnote.references[]`
   guarda o `path` de quem cita, não só de onde a nota estava.
5. **Sidenotes com conteúdo real são preservados.** Os 768 sidenotes da República
   carregam o resumo do argumento e o rótulo INTRODUCTION/ANALYSIS de cada trecho;
   viram `Mark type="sidenote"` com o texto completo.
6. **Paginação canônica é preservada.** Os 2209 marcadores Stephanus viram
   `Mark type="page"`, o que torna possível responder "onde Platão diz X" com
   "República 327a".
7. **Hierarquia não colapsa nem se contamina.** A profundidade vem da posição no
   HTML, nunca do rótulo; buraco ou duplicata na sequência de `detected_number`
   derruba a confiança daquela divisão e emite aviso.
8. **Confiança enxerga perda de conteúdo.** `diagnostics.text_coverage` é o balanço
   caracteres guardados / caracteres visíveis do miolo (sem espaços, para que uma
   escrita sem espaço entre palavras seja medida como as outras), calculado depois
   de separar as notas — nota sem id, que a gravação descarta, não conta; abaixo de ~0,9 o parser avisa, e
   abaixo de `MIN_COVERAGE` (padrão 0,90) o `acervo ingest` recusa o livro sem
   `--reingest`. Sem esse balanço, uma perda de bloco inteiro sai com confiança alta.

Pendências conhecidas estão na seção 8.

## 4. Contrato de saída

`BookStructure`, serializável direto em JSON (os nomes abaixo são os campos reais das
dataclasses em `src/domain/parsing/`). `schema_version` é fixo em `"5.0"` — o número
congelado do schema serializado; não há outro contrato a versionar contra:

```jsonc
{
  "schema_version": "5.0",
  "id": 11, "title": "...", "subtitle": "", "authors": [ /* Author[] */ ],
  "translators": [], "publisher": "", "publication_year": null,
  "languages": ["en"], "subjects": [], "shelves": [], "formats": {},
  // + publication_place, original_publication, gutenberg_release_date, credits,
  // rights, downloads, url_html, url_gutenberg (omitidos aqui por brevidade)

  "original_toc": [ { "title": "...", "anchor": "...", "level": 1,
                      "found_in_text": true } ],

  "divisions": [                      // árvore única; front/body/back vêm de `role`
    {
      "path": "2",                    // 1 / 2 / 2.1 — inteiros pontilhados
      "type": "chapter",              // volume|part|book|chapter|section|letter|…
      "role": "content",              // content|title_page|preface|introduction|appendix|notes|glossary|…
      "title": "A Caucus-Race and a Long Tale",
      "label": "CHAPTER III",         // quando detectado
      "detected_number": 3,
      "anchor": "chap03",
      "source_tag": "h2",
      "classes": [],
      "synthetic": false,             // título inventado pelo parser
      "confirmed_by_toc": true,       // título conferido contra o índice do livro
      "origin": "headings",           // synthetic|toc|headings|containers|pseudo|separators|document
      "confidence": 0.95,             // POR DIVISÃO, não só global
      "depth": 0,                     // informacional; a árvore é livre
      "paragraphs": [ /* Paragraph[] */ ],
      "illustrations": [ { "src": "...", "alt": "..." } ],
      "divisions": [ /* Division[] recursivo, profundidade livre */ ]
    }
  ],

  "footnotes": [
    {
      "id": "Footnote_A_2",
      "label": "[A]",
      "text": "Eusebius (v. 5) quotes Tertullian...",
      "references": ["2.p14"],        // paths dos parágrafos que a chamam
      "path": "2.p31",                // onde a nota mora
      "anchor": "Footnote_A_2"
    }
  ],

  "diagnostics": {
    "strategy": "toc",
    "confidence": 0.92,
    "html_levels": ["h2", "h3"],
    "toc_entries": 12, "toc_entries_found": 12,
    "synthetic_nodes": 0,
    "body_words": 26543,              // palavras visíveis do miolo
    "captured_words": 26490,          // palavras que o acervo guarda
    "body_chars": 131870,             // caracteres visíveis do miolo, sem espaços
    "captured_chars": 131620,         // caracteres que o acervo guarda
    "text_coverage": 0.998,           // captured_chars / body_chars
    "warnings": [ "..." ]
  },

  "statistics": {
    "front_matter_count": 1, "chapter_count": 12, "subchapter_count": 0,
    "section_count": 0, "back_matter_count": 1, "paragraph_count": 830,
    "illustration_count": 42, "footnote_count": 0,
    "word_count": 26490, "character_count": 144302
  }
}
```

### `Paragraph` — unidade de conteúdo, ordem do fluxo preservada

```jsonc
{
  "number": 4,
  "path": "2.p4",
  "type": "text",            // text|verse|quote|list|table|pre|note
  "text": "texto plano completo, sempre presente",
  "lines": [],               // verse/pre: uma entrada por linha
  "items": [],               // list: um item por li/dt+dd
  "cells": [],               // table: células por linha
  "page": null,              // página impressa vigente, quando conhecida
  "anchor": "",
  "marks": [                                            // eventos pontuais no texto
    { "word_offset": 213, "type": "note",     "value": "Footnote_A_2" },
    { "word_offset": 890, "type": "page",     "value": "419" },
    { "word_offset": 0,   "type": "sidenote", "value": "Republic I. ANALYSIS." }
  ],
  "word_count": 84,
  "character_count": 470
}
```

`word_count` alimenta `Statistics.word_count` e também a heurística de segmentação
que trata parágrafo de até 5 palavras como candidato a pseudo-heading. Parágrafos
`type="note"` não sobrevivem até aqui: são extraídos para `footnotes[]` e removidos
da árvore antes da saída final, então nunca aparecem dentro de `divisions`.

## 5. Cascata de estratégias

Primeira que funciona vence; a última nunca falha:

`toc` -> `headings` -> `containers` (`div.chapter` e similares, sintetiza headings)
-> `pseudo` (parágrafos em negrito/centralizados promovidos) -> `separators` (`<hr>`)
-> `document` (livro inteiro = uma divisão).

O índice publicado guia a segmentação apenas quando os headings crus são pouco
confiáveis (esparsos ou invertidos). Quando os headings são coerentes, eles vencem e
o índice só confirma ou corrige títulos, por casamento de âncora.

## 6. Receitas de extração por família

- `p.poem` + `<br>` -> `verse`; uma linha por `<br>`, estrofe por linha vazia,
  indentação pelos espaços à esquerda **antes** do colapso de whitespace.
- `div.poem > div.stanza > span.iN` -> `verse`; estrofe por `div.stanza`, indentação
  pelo `N` da classe. Dentro de container de poema, `span` é linha, não inline.
- `<pre>` -> `pre` verbatim.
- `div.footnote` e classes de nota -> `Footnote`; resolver o par chamada/corpo por
  `href`/`id` (`FNanchor_X` / `Footnote_X`) e registrar `Mark type="note"` no offset
  da chamada.
- `span.sidenote|margin` -> `Mark type="sidenote"` com o texto completo preservado.
- `span`/`a` com classe de página ou `id^=page` -> `Mark type="page"`.
- `role` por dicionário multilíngue de títulos (pt/en/fr/… na mesma tabela `ROLES`).

## 7. Consumo como base de conhecimento

- **Chunk natural** = `Paragraph` (path estável) ou `Division` folha; o breadcrumb
  `Livro > Parte > Capítulo` é reconstruível pelos ancestrais e dá contexto ao chunk.
- **Embedding** usa `text` plano direto; renderização e citação usam `lines`/`cells`.
- **Citação canônica**: `marks` de `type="page"` permitem responder "onde Platão diz
  X" com "República 327a", padrão acadêmico.
- **Notas reinseríveis** viram contexto opcional do chunk que as referencia.
- **`confidence` por divisão** permite filtrar ou priorizar trechos confiáveis na
  indexação.

## 8. Pendências

Não bloqueiam nada; precisam de corpus ou decisão.

- **`spans` inline** (itálico, negrito, versalete) — não é perda de texto, adiado.
- **`role` multilíngue de/es/it/la** — sem livro nesses idiomas no cache para validar.
- **Figura como bloco no fluxo, com legenda** — hoje a ilustração fica pendurada na
  divisão (`Division.illustrations`), sem posição no meio do texto nem `figcaption`.
- **Heading de topo sem papel** — um heading curto tipo "by X" ainda entra como
  capítulo com `role="content"` em vez de virar `title_page` (visível na Apology,
  id 1656). Precisa de regra própria; hoje só o preâmbulo solto vira `title_page`.
