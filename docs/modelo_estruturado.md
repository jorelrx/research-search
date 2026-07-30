# Modelo estruturado v5 — análise do corpus e schema genérico

Análise dos 8 livros em `.cache_gutendex/` + 9 JSONs gerados na raiz, com inventário
das perdas de conteúdo do parser atual (v4) e proposta de um modelo genérico único,
pensado para consumo posterior como **base de conhecimento** (busca, RAG, citação,
navegação).

---

## 1. Famílias de estrutura HTML observadas no corpus

| id | Livro | Família estrutural |
|----|-------|--------------------|
| 11 | Alice in Wonderland | **A. Semântico moderno**: `div.chapter` + `h2`, `p.poem` com `<br>`, `<pre>` com poema concreto |
| 1656 | Apology (Platão) | **A** rasa: 6 `h2`, diálogo contínuo sem capítulos reais |
| 2680 | Meditations | **A**: 16 `div.chapter`, notas `div.footnote` |
| 15877 | Thoughts of M. Aurelius | **B. Legado com âncoras**: pares `<a id="FNanchor_X">`↔`<a id="Footnote_X">`, TOC em tabela, 166 notas |
| 52190 | Ecce Homo (Nietzsche) | **C. Aninhamento profundo**: hierarquia real `h2→h5`, 215 `pagenum` |
| 55752 | Dom Casmurro | **C invertido**: título em `h4`, capítulo em `h5` (151+154), índice guia |
| 55201 | República (Jowett) | **D. Aparato crítico**: 769 `span.sidenote` com conteúdo real, 2239 marcadores Stephanus (`pagenum`), 175 `smcap`, análise + tradução entrelaçadas, `<b>BOOK I.</b>` inline como pseudo-heading |
| 43098 | Voltairine de Cleyre | **E. Coletânea heterogênea**: ensaios + poesia em `div.poem > div.stanza > span.i0/.i2/.i5` (indentação métrica por classe), 476 `pagenum`, 107 `smcap` |

Tipos de conteúdo presentes no corpus: prosa, verso (3 codificações distintas:
`p.poem`+`<br>`, `div.stanza`+`span.iN`, `<pre>` concreto), citação, tabela, lista,
figura, nota de rodapé bidirecional, sidenote-conteúdo, sidenote-rótulo, número de
página impressa, paginação canônica (Stephanus), versalete/itálico/negrito semânticos.

## 2. Inventário de perdas do v4 (verificado nos JSONs gerados)

1. **Poesia span-based some inteira.** `caminhar()` só coleta `BLOCOS_CONTEUDO`;
   `div.poem > div.stanza > span` não é bloco → texto descartado. Voltairine: **1902
   linhas de poema ausentes** do JSON (`grep "love supreme"` = 0 ocorrências) — com
   `confianca: 0.98` reportada. República: 112 blocos poem; 15877: 12.
2. **Poesia `p.poem` achatada.** `_paragrafo_de` faz `.replace("\n", " ")`:
   alice.json:623 tem o "crocodile" em linha única. Verso sem versos; indentação
   métrica (espaços à esquerda) já morta pelo colapso de whitespace.
3. **Poema concreto em `<pre>` achatado** (cauda do rato em Alice, linha 883 do HTML).
   A forma visual É o significado.
4. **Notas órfãs.** O HTML tem pares navegáveis `FNanchor_X`↔`Footnote_X`; o parser
   apaga a chamada do texto e guarda a nota com o caminho de onde ela *estava*, não de
   quem a *referencia*. Impossível reinserir.
5. **Sidenotes com conteúdo real descartados.** Na República os 769 sidenotes carregam
   o resumo do argumento e o rótulo INTRODUCTION/ANALYSIS de cada trecho — conteúdo
   editorial valioso, removido por `RE_CLASSE_NOTA`.
6. **Paginação canônica descartada.** 2239 marcadores Stephanus removidos — citação
   acadêmica de Platão (ex. "327a") fica impossível a partir do JSON.
7. **Formatação inline perdida.** Itálico/negrito/versalete removidos; `<b>BOOK I.</b>`
   dentro de parágrafo (pseudo-estrutura da Analysis) vira texto indistinto.
8. **Tabela e lista viram texto corrido** (só o `tipo` sobrevive).
9. **Hierarquia colapsada/contaminada.** República: **1 capítulo** com 37
   subcapítulos. Apology: heading-lixo "by Plato" virou capítulo 1 com
   `papel=conteudo`, o que impediu o split — "INTRODUCTION" ficou no corpo.
10. **Ilustração sem legenda nem posição** (`src`+`alt` apenas, pendurada no nó).
11. **Confiança cega a perda de conteúdo** — nenhum balanço palavras-HTML × palavras-JSON.

## 3. Modelo genérico v5

Princípios:

- **Zero perda**: todo texto visível do miolo existe em algum campo do JSON.
- **Árvore recursiva única** (`Divisao`) — profundidade livre; os nomes
  Capítulo/Subcapítulo viram apresentação, não tipos distintos.
- **`texto` plano sempre presente** em cada bloco (pronto para busca/embedding);
  estrutura fina (versos, células, spans) em campos paralelos opcionais.
- **Eventos pontuais como `Marca`**: chamada de nota, página impressa, página
  canônica e sidenote são todos "algo ancorado a um offset do texto" — um mecanismo só.
- **Endereçabilidade estável**: todo bloco tem `caminho` (`2.1.b4`) — chunk natural
  de base de conhecimento, com breadcrumb reconstruível pelos títulos ancestrais.

```jsonc
{
  "schema_versao": "5.0",
  "metadados": { /* como hoje: id, titulo, autores, idiomas, assuntos, ... */ },
  "indice_original": [ { "titulo": "...", "ancora": "...", "nivel": 1 } ],

  "divisoes": [                       // árvore única; pre/corpo/pos vêm de `papel`
    {
      "caminho": "2",                 // pre.1 / 2 / pos.1 — como hoje
      "tipo": "capitulo",             // volume|parte|livro|capitulo|secao|poema|ensaio|carta|ato|cena|divisao
      "papel": "conteudo",            // conteudo|rosto|prefacio|introducao|analise|apendice|notas|glossario|...
      "titulo": "A Caucus-Race and a Long Tale",
      "rotulo": "CHAPTER III",
      "numero_detectado": 3,
      "ancora": "chap03",
      "origem": "heading",            // heading|indice|container|pseudo|separador|sintetico
      "confianca": 0.95,              // POR DIVISÃO, não só global
      "blocos": [ /* Bloco[] */ ],
      "filhos": [ /* Divisao[] recursivo, profundidade livre */ ]
    }
  ],

  "notas": [
    {
      "id": "Footnote_A_2",
      "rotulo": "[A]",
      "texto": "Eusebius (v. 5) quotes Tertullian...",
      "referencias": [ { "bloco": "2.b14", "offset": 213 } ]   // reinserível
    }
  ],

  "diagnostico": {
    "estrategia": "indice",
    "confianca": 0.92,
    "cobertura_texto": 0.998,         // palavras capturadas / palavras visíveis no HTML
    "avisos": [ "..." ]
  },
  "estatisticas": { /* como hoje + n_versos, n_marcas_pagina */ }
}
```

### Bloco — unidade de conteúdo, ordem do fluxo preservada

```jsonc
{
  "caminho": "2.b4",
  "tipo": "paragrafo",     // paragrafo|verso|citacao|lista|tabela|figura|pre|separador
  "texto": "texto plano completo, sempre presente",
  "ancora": "",
  "spans":  [ { "inicio": 10, "fim": 24, "estilo": "italico" } ],   // italico|negrito|versalete
  "marcas": [                                   // eventos pontuais no texto
    { "offset": 213, "tipo": "nota",     "valor": "Footnote_A_2" },
    { "offset": 890, "tipo": "pagina",   "valor": "419" },          // Stephanus/folio → citação canônica
    { "offset": 0,   "tipo": "sidenote", "valor": "Republic I. ANALYSIS." }
  ]
}
```

Payload adicional por `tipo`:

| tipo | campo extra | conteúdo |
|------|-------------|----------|
| `verso` | `estrofes: [[{texto, indent}]]` | linhas agrupadas por estrofe; `indent` vem de `class="iN"`, de espaços à esquerda ou de css |
| `pre` | `texto_verbatim` | quebras e espaços intactos (poema concreto, cartas) |
| `lista` | `itens: [str]` | um item por `li`/`dt+dd` |
| `tabela` | `linhas: [[str]]` | células por linha |
| `figura` | `figura: {src, alt, legenda}` | legenda de `figcaption`/`p.caption`; figura é bloco no fluxo → posição preservada |
| `citacao` | — | `texto` + estrutura interna se aninhar verso |

### Regras de extração por família (receitas)

- `p.poem` + `<br>` → `verso`; linha por `<br>`, estrofe por linha vazia, `indent`
  pelos espaços à esquerda **antes** do colapso de whitespace.
- `div.poem > div.stanza > span.iN` → `verso`; estrofe por `div.stanza`, `indent=N`.
  (Correção estrutural: dentro de container de poema, `span` é linha, não inline.)
- `<pre>` → `pre` verbatim.
- `div.footnote` / classes `RE_CLASSE_NOTA` → `Nota`; resolver o par
  chamada↔corpo por `href`/`id` (`FNanchor_X`↔`Footnote_X`) e registrar `Marca`
  `tipo=nota` no offset da chamada.
- `span.sidenote|margin` → `Marca tipo=sidenote` com o texto completo preservado.
- `span/a` com `RE_CLASSE_PAGINA` ou `id^=page` → `Marca tipo=pagina`.
- `i/em`, `b/strong`, `span.smcap` → `spans` (offsets sobre o texto plano).
- Hierarquia: cascata atual + duas correções — (a) quando rótulos detectados alternam
  PARTE/LIVRO/BOOK × CAPÍTULO/CHAPTER com numeração própria consistente no mesmo nível
  de heading, promover hierarquia (com aviso); (b) validar sequência de
  `numero_detectado` (buraco/duplicata = aviso + queda de confiança da divisão).
- `papel` por dicionário do idioma dos `metadados.idiomas` (pt/en/fr/de/es/it/la…).
- Heading de topo sem papel e com ≤3 palavras tipo "by X" → candidato a rosto, não a
  capítulo (corrige Apology).

### Verificação de cobertura (mata a classe inteira de bug nº 1)

Após o parse: `cobertura_texto = palavras_capturadas / palavras_visíveis_do_miolo`
(miolo = body sem boilerplate e sem TOC). Abaixo de 0,99 → aviso apontando os maiores
elementos não capturados + penalidade forte na confiança. Teria denunciado na hora as
1902 linhas da Voltairine que hoje somem com confiança 0.98.

## 4. Consumo como base de conhecimento

- **Chunk natural** = `Bloco` (caminho estável) ou `Divisao` folha; breadcrumb
  `Livro > Parte > Capítulo` reconstruível pelos ancestrais para dar contexto ao chunk.
- **Embedding** usa `texto` plano direto; renderização/citações usam `spans`/`estrofes`.
- **Citação canônica**: `marcas tipo=pagina` permitem responder "onde Platão diz X" com
  "República 327a", padrão acadêmico.
- **Notas reinseríveis** viram contexto opcional do chunk que as referencia.
- `confianca` por divisão permite filtrar/priorizar trechos confiáveis na indexação.

## 5. Ordem de implementação sugerida

1. **Corpus de snapshot primeiro**: os 8 HTMLs do cache já cobrem as 5 famílias —
   congelar JSONs esperados e diffar a cada mudança.
2. Cobertura de texto (denúncia de perda) — pequeno e independente do schema.
3. Blocos ricos (verso/pre/lista/tabela/figura) + spans + marcas.
4. Notas ancoradas (pares FNanchor↔Footnote).
5. Árvore recursiva única + correções de hierarquia (rótulo consistente, heading-lixo).
6. Papel multilíngue; confiança por divisão.

O v4 permanece gerável a partir do v5 por adaptador (achatar blocos em `Paragrafo`,
recortar árvore nos 4 níveis) se algum consumidor ainda depender do contrato antigo.

## 6. Status de implementação

Entregue (V4 e V5 coexistem, chamáveis separadamente):

- ✅ **Harness de snapshot** — `tools/snapshot.py`, congela `tests/snapshots/{v4,v5}/`.
- ✅ **Cobertura de texto** — `diagnostico.cobertura_texto` + aviso < 0,9.
- ✅ **Blocos ricos** — `Paragrafo.linhas/itens/celulas` (verso/pre/lista/tabela).
  Voltairine 88% → 99%.
- ✅ **Marcas** — `Marca(offset_palavra, tipo, valor)` para nota/página/sidenote
  (República: 768 sidenotes + 2209 marcadores Stephanus preservados).
- ✅ **Notas ancoradas** — `NotaRodape.referencias[]` (reinseríveis; 163/182 em M.
  Aurelius, 93/131 na República).
- ✅ **Árvore recursiva única (V5)** — `Divisao` de profundidade livre, `divisoes[]`,
  pre/corpo/pós por `papel`; `tipo` do rótulo (República expõe `BOOK I/II…` como
  `tipo=livro` aninhado); `origem` e **`confianca` por nó**; `_validar_sequencia`
  penaliza buraco de numeração.
- ✅ **Exposição** — `parsear_html`/`parsear_html_v5`, `GutendexClient.obter`/`obter_v5`,
  CLI `--v5`.

Pendente (não bloqueia; precisa de corpus/decisão):

- ⏳ **`spans` inline** (itálico/negrito/versalete) — não é perda de texto, adiado.
- ⏳ **`papel` multilíngue de/es/it/la** — sem livro não-en/pt no cache para validar.
- ⏳ **`figura` como bloco no fluxo com legenda** — hoje ilustração fica pendurada no nó.
