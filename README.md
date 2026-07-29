## Começando (4 comandos)

Pré-requisitos: Docker Desktop rodando, Python 3.11+.

```bash
pip install -r requirements.txt
python -m spacy download pt_core_news_sm en_core_web_sm   # modelos de idioma
copy .env.example .env          # Linux/macOS: cp .env.example .env

python -m infra start                        # 1. sobe os bancos
python -m research descobrir "plato"         # 2. procura livros
python -m research ingerir 1656              # 3. ingere um deles
python -m search "what is justice?"          # 4. pergunta
```

Todos os comandos rodam a partir da raiz do repositório.

Os dois modelos do spaCy são **obrigatórios**: a última etapa de `research ingerir`
extrai entidades e relações (spaCy + GLiNER + GLiREL) para povoar o grafo, e sem eles
essa etapa falha para todos os fragmentos e a ingestão do livro é abortada com erro.

`python -m research listar` mostra o estado do acervo por livro (`pg`/`idx`/`qd`/`neo`).

> A coluna `qd` (pontos no Qdrant) é maior que `idx` (fragmentos indexáveis) por
> construção: o índice guarda um ponto por **trecho** de ~150 palavras, e um
> fragmento tem vários. Ver `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`.

Detalhes: [docs/COMO_USAR.md](docs/COMO_USAR.md) · [docs/COMANDOS.md](docs/COMANDOS.md)

Isto é o **acervo semântico** — a camada que descobre, ingere e busca livros
(pacotes `infra`/`research`/`search`, na raiz do repositório). Ele é construído
**sobre** o `gutendex_pro/` documentado abaixo, que continua existindo como biblioteca
independente de parsing. O restante deste README documenta o `gutendex_pro/`.

---

<div align="center">

# 📚 gutendex_pro

### Baixa qualquer livro grátis do Project Gutenberg e o entrega **organizado e pronto para o computador usar**

<br>

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white)
![Dependências](https://img.shields.io/badge/deps-requests%20·%20beautifulsoup4%20·%20lxml-informational?style=flat-square)
![Contratos](https://img.shields.io/badge/saída-V4%20+%20V5-success?style=flat-square)
![Idioma](https://img.shields.io/badge/código-português-009c3b?style=flat-square)
![Testes](https://img.shields.io/badge/regressão-snapshot%20offline-blueviolet?style=flat-square)

</div>

---

## 🤔 O que é isso, em palavras simples?

O **[Project Gutenberg](https://www.gutenberg.org)** é uma biblioteca gratuita com mais
de 70 mil livros de domínio público (Machado de Assis, Platão, Alice no País das
Maravilhas…). Você pode ler cada um no navegador.

O problema: **cada livro foi montado por um voluntário diferente**, então, por baixo, a
página de cada livro é organizada de um jeito. É como se a mesma história fosse digitada
por mil pessoas — cada uma usando seu próprio layout, títulos e espaçamento. Para um
**ser humano** ler, tudo bem. Para um **programa** processar (buscar, analisar, alimentar
uma IA), é um caos: nada segue o mesmo padrão.

**Este projeto resolve isso.** Você diz qual livro quer, e ele:

1. 📥 **baixa** o livro do Project Gutenberg;
2. 🧩 **entende** a bagunça do HTML (capítulos, poemas, notas de rodapé, tabelas…);
3. 📦 **devolve tudo organizado** sempre no mesmo formato — um arquivo **JSON** (um texto
   estruturado que qualquer programa lê fácil), com capítulos, seções, parágrafos e notas
   arrumados, **sem perder nada** do conteúdo original.

> 💡 **Analogia:** é um bibliotecário que pega livros escritos em mil formatos diferentes
> e recataloga todos no mesmo sistema de fichas — para você (ou seu programa) sempre
> encontrar "capítulo 3, parágrafo 5" no mesmo lugar.

## 👥 Para quem serve

- 🧑‍💻 **Desenvolvedores** que querem os livros num formato limpo e previsível.
- 🤖 Quem constrói **IA / chatbots / buscas** e precisa alimentar textos organizados.
- 📊 **Pesquisadores e estudantes** de literatura fazendo análise de texto em escala.
- 📚 Qualquer pessoa que queira **extrair capítulos, notas ou trechos** de um livro clássico.

> [!IMPORTANT]
> Código, comentários e a ajuda da ferramenta são todos em **português** — decisão do
> projeto.

<br>

## ✨ Destaques

| | |
|---|---|
| 🌲 **Uma estrutura para todos** | 5 famílias distintas de HTML → o mesmo contrato de saída |
| 🎭 **Dois contratos** | **V4** (árvore fixa, estável) e **V5** (árvore recursiva) — chamáveis separadamente |
| 🔍 **Zero perda** | verso, tabela, lista, notas, sidenotes e números de página preservados |
| 📐 **Auto-diagnóstico** | cobertura de texto + trilha de avisos de toda inferência |
| 🔗 **Notas reinseríveis** | cada nota liga de volta ao ponto exato onde é chamada |
| 🧪 **Regressão por snapshot** | rede de segurança 100% offline sobre 8 livros reais |

<br>

## 🧭 Sumário

**Começando (para todos):**
- [⚙️ Instalação](#️-instalação)
- [▶️ Primeiros passos](#️-primeiros-passos)
- [🚀 Uso rápido](#-uso-rápido)

**Aprofundando (mais técnico):**
- [🎭 Os dois contratos: V4 e V5](#-os-dois-contratos-v4-e-v5)
- [📦 Contrato de saída](#-contrato-de-saída)
- [🔬 Como funciona (pipeline)](#-como-funciona-pipeline)
- [🧪 Testar: harness de snapshot](#-testar-harness-de-snapshot)
- [🗂️ Layout do pacote](#️-layout-do-pacote)
- [🧬 Famílias de HTML cobertas](#-famílias-de-html-cobertas)

---

## ⚙️ Instalação

> [!NOTE]
> **Nunca usou Python?** Instale-o primeiro em **[python.org/downloads](https://www.python.org/downloads/)**
> (no Windows, marque *"Add Python to PATH"* durante a instalação). Depois abra o
> Terminal / Prompt de Comando e siga os passos abaixo.

Baixe o projeto e instale as três dependências (o pacote é propositalmente leve):

```bash
# 1. baixe o projeto (ou clone com git)
cd gutendex_pro

# 2. instale o que ele precisa
pip install -r requirements.txt
# ou, sem o arquivo:
pip install requests beautifulsoup4 lxml
```

Pronto — não há mais nada para compilar ou configurar. Requer **Python 3.10 ou mais novo**.

Isto basta para o `gutendex_pro/` sozinho. Para usar também o **acervo semântico**
(`infra`/`research`/`search`), instale por `requirements.txt` — que traz as
dependências pesadas — e baixe os modelos de idioma do spaCy, exigidos pela etapa de
extração de conhecimento de `research ingerir`:

```bash
python -m spacy download pt_core_news_sm en_core_web_sm
```

---

## ▶️ Primeiros passos

Rode este comando (baixa *Alice no País das Maravilhas* e mostra sua estrutura):

```bash
python -m gutendex_pro --id 11 --arvore
```

Você verá no terminal a "planta" do livro — capítulos, quantos parágrafos cada um tem, e
um resumo no fim. Quer o livro inteiro num arquivo para usar em outro programa?

```bash
python -m gutendex_pro --id 11 --json alice.json
```

Isso cria `alice.json` com **todo o livro organizado**. É só isso. 🎉

> 💡 **Como descobrir o `id` de um livro?** Procure o livro em
> **[gutenberg.org](https://www.gutenberg.org)** — o número na URL da página é o id
> (ex.: `.../ebooks/11` → id **11**). Ou busque por nome (veja abaixo).

---

## 🚀 Uso rápido

### 🍳 Receitas prontas (copie e cole)

Cada receita mostra **o comando**, **para que serve** e **o que você recebe**.

<table>
<tr>
<th>Quero…</th><th>Comando</th><th>O que recebo</th>
</tr>
<tr>
<td>👀 <b>Ver a estrutura</b> de um livro</td>
<td><code>python -m gutendex_pro --id 11 --arvore</code></td>
<td>A "planta" do livro impressa no terminal (capítulos, seções, contagens).</td>
</tr>
<tr>
<td>💾 <b>Salvar o livro</b> organizado</td>
<td><code>python -m gutendex_pro --id 11 --json alice.json</code></td>
<td>Um arquivo <code>alice.json</code> com o livro inteiro estruturado.</td>
</tr>
<tr>
<td>🔎 <b>Buscar por nome</b> (não sei o id)</td>
<td><code>python -m gutendex_pro "dom casmurro" --idioma pt --json saida.json</code></td>
<td>Encontra o livro pelo nome e salva o resultado.</td>
</tr>
<tr>
<td>📖 <b>Espiar o texto</b> de cada parte</td>
<td><code>python -m gutendex_pro --id 11 --trechos 2</code></td>
<td>A árvore com 2 parágrafos de amostra sob cada divisão.</td>
</tr>
<tr>
<td>🌳 <b>Estrutura detalhada</b> (livros complexos)</td>
<td><code>python -m gutendex_pro --id 55201 --v5 --arvore</code></td>
<td>A árvore no formato <b>V5</b>, que preserva hierarquias profundas.</td>
</tr>
</table>

> [!TIP]
> Trocou `--id 11` por outro número, e pronto — funciona com qualquer livro do Gutenberg.
> O primeiro download fica guardado em `.cache_gutendex/`, então rodar de novo é instantâneo.

### 🖥️ Referência completa da linha de comando

Forma geral: `python -m gutendex_pro <referencia> [opções]`, onde `<referencia>` é um
**id** do Gutenberg (só dígitos) ou um **termo de busca**.

#### 🎛️ Flags

| Flag | O que faz | Efeito na saída |
|------|-----------|-----------------|
| `referencia` (posicional) | Id (só dígitos) ou termo de busca. | Escolhe o livro. Busca usa o 1º resultado da API. |
| `--id N` | Força o modo id, mesmo que passado como texto. | Busca o ebook `N` diretamente. |
| `--idioma XX` | Filtro de idioma na **busca** (ex.: `pt`, `en`, `fr`). | Restringe o resultado da busca; ignorado no modo id. |
| `--arvore` | Pede a impressão da árvore. | Imprime a árvore no terminal (veja anatomia abaixo). |
| `--trechos N` | Mostra `N` parágrafos de amostra por nó na árvore. | Adiciona linhas `· <texto…>` sob cada divisão. |
| `--json ARQ` | Grava o resultado completo em `ARQ`. | Escreve o JSON e imprime `JSON salvo em: ARQ`. |
| `--v5` | Troca o contrato V4 pelo **V5** (`divisoes[]` recursivo). | Muda a forma da árvore impressa **e** do JSON gravado. |
| `--sem-cache` | Ignora `.cache_gutendex/` e baixa de novo da rede. | Não altera a forma da saída, só a origem do HTML. |

> [!TIP]
> A `referencia` posicional é tratada como **id** se for toda dígitos, senão como
> **termo de busca**. Downloads ficam em `.cache_gutendex/` (`{id}-h.html`);
> `--sem-cache` ignora o cache.

#### 📟 O que a CLI sempre imprime

Independentemente das flags, cada execução imprime **três coisas**:

1. **A árvore** — se `--arvore` for passado **ou** se **não** houver `--json` (isto é: sem
   salvar arquivo, a árvore é a saída padrão).
2. **A linha de estatísticas** — sempre.
3. **Os avisos** (`diagnostico.avisos`) — sempre; a trilha de toda inferência do parser.

Com `--json`, além disso, o resultado completo é serializado no arquivo.

#### 📤 Anatomia da árvore V4 (`--id 11 --arvore`)

```text
Alice’s Adventures in Wonderland                         ← título do livro
  [estratégia: indice | confiança: 1.00 | índice: 12/12] ← como foi segmentado
  == pré-textual ==                                      ← bloco (pré / corpo / pós)
  pre.1 ▣ Preâmbulo  (4p)  [rosto, sintético]            ← caminho, título, (Np), tags
  == corpo ==
  1 ▣ Down the Rabbit-Hole  (26p)  [✓índice]  #chap01
  2 ▣ The Pool of Tears  (25p)  [✓índice]  #chap02
  3 ▣ A Caucus-Race and a Long Tale  (48p)  [✓índice]  #chap03
  ...
pré: 1 | corpo: 12 cap, 0 subcap, 0 seç | pós: 0 | 778 parágrafos | 0 notas | confiança 1.00
```

**Legenda:**

| Símbolo | Significado |
|---------|-------------|
| `▣` `●` `○` `·` | profundidade do nó: Capítulo · Subcapítulo · Seção · Subseção |
| `(26p)` | número de parágrafos naquele nó |
| `✓índice` | título confirmado contra o sumário do livro (por âncora) |
| `sintético` | título inventado pelo parser (o nó não tinha título real) |
| `rosto`, `prefacio`, … | o `papel` semântico, quando ≠ `conteudo` |
| `#chap01` | âncora HTML da divisão (endereçável) |

A **linha final** é a estatística: nº de divisões em cada bloco, total de parágrafos,
notas e a confiança global (0–1).

#### 📤 Anatomia da árvore V5 (`--id 55201 --v5 --arvore`)

A mesma *República*, agora recursiva: `THE REPUBLIC` contém `BOOK I…X` (`tipo=livro`),
com `papel` e **`conf` (confiança) por nó** — o V4 achatava isso em 1 capítulo:

```text
The Republic of Plato
  [estratégia: headings | confiança: 0.81 | cobertura: 94%]
  1 • Preâmbulo  (11p)                  [capitulo, rosto, sintético]     conf=0.60
  2 • PREFACE  (4p)                     [capitulo, prefacio, ✓índice]    conf=0.90
  3 • INTRODUCTION AND ANALYSIS  (375p) [capitulo, introducao, ✓índice]  conf=0.90
  4 • THE REPUBLIC                      [capitulo]                       conf=0.85
    4.1 • BOOK I  (497p)                [livro, ✓índice]                 conf=0.80
    4.2 • BOOK II  (364p)               [livro, ✓índice]                 conf=0.80
    4.3 • BOOK III  (538p)              [livro, ✓índice]                 conf=0.80
    ...
```

No V5 o indentado mostra o aninhamento real; cada linha traz `[tipo, papel, …]` e
`conf=` específica do nó. O cabeçalho troca `índice: n/n` por `cobertura: NN%`.

#### 📤 Avisos (`diagnostico.avisos`) — a trilha do parser

Toda decisão heurística vira um aviso legível. Ex.: Dom Casmurro (`--id 55752 --v5`):

```text
  aviso: segmentação guiada pelo índice do livro: 148/148 âncoras localizadas
  aviso: 11 parágrafos antes da primeira divisão viraram a folha de rosto (papel=rosto)
  aviso: numeração fora de sequência em 1: [500, 70] — possível divisão perdida na segmentação
```

Leia-os para entender **por que** um livro parseou daquele jeito.

#### 💾 O que o `--json` grava

O objeto completo (`Livro` no V4, `LivroV5` no V5), serializado com `asdict`: metadados
bibliográficos + `indice_original` + a árvore inteira (com todos os parágrafos, `linhas`,
`marcas`, `itens`, `celulas`) + `notas_rodape` + `diagnostico` + `estatisticas`. É o
mesmo conteúdo de `livro.para_json()` na API de biblioteca.

### 🐍 Como biblioteca

```python
from gutendex_pro import GutendexClient

cli = GutendexClient()

# V4 — árvore fixa (Capítulo → Subcapítulo → Seção)
livro = cli.obter("dom casmurro")            # ou cli.obter(55752)
print(livro.arvore())
livro.para_json("dom_casmurro.json")

# V5 — árvore recursiva única (divisoes[])
livro_v5 = cli.obter_v5(55201)
print(livro_v5.arvore())
livro_v5.para_json("republica_v5.json")
```

Parsing direto de um HTML já em mãos (sem rede):

```python
from gutendex_pro import parsear_html, parsear_html_v5

resultado_v4 = parsear_html(html)        # dict: pre_textual/capitulos/pos_textual/...
resultado_v5 = parsear_html_v5(html)     # dict: divisoes/diagnostico/...
```

### 📄 Trechos da saída JSON

<details open>
<summary><b>Parágrafo de <code>verso</code> — texto plano + linhas preservadas</b></summary>

```json
{
  "caminho": "2.p11",
  "texto": "“How doth the little crocodile Improve his shining tail, And pour the waters of the Nile On every golden scale! ...",
  "tipo": "verso",
  "tag": "p",
  "classes": ["poem"],
  "n_palavras": 40,
  "linhas": [
    "“How doth the little crocodile",
    "Improve his shining tail,",
    "And pour the waters of the Nile",
    "..."
  ]
}
```

</details>

<details>
<summary><b>Nota de rodapé — reinserível via <code>referencias[]</code></b></summary>

```json
{
  "id": "Footnote_A_1",
  "texto": "M. Cornelii Frontonis Reliquiae, Berlin, 1816. There are...",
  "referencias": ["2.4.p2"],
  "caminho": "2.4.p3",
  "ancora": "Footnote_A_1"
}
```

O parágrafo `2.4.p2` carrega uma `marca` `tipo=nota` apontando para `Footnote_A_1` — é o
elo que permite reinserir a nota no ponto exato onde é chamada.

</details>

<details>
<summary><b>Marca de página impressa — habilita citação canônica</b></summary>

```json
{ "offset_palavra": 0, "tipo": "pagina", "valor": "Ed. Steph. 327" }
```

Marcadores Stephanus/folio preservados no fluxo do texto — permitem responder *"onde
Platão diz X"* com a citação acadêmica *"República 327a"*.

</details>

---

## 🎭 Os dois contratos: V4 e V5

O pacote parseia **uma vez** e oferece **duas formas de saída, chamáveis
separadamente**. Escolha conforme o consumidor.

| | 🟦 **V4** | 🟩 **V5** |
|---|---|---|
| **Entrypoint** | `parsear_html` / `obter` / (sem flag) | `parsear_html_v5` / `obter_v5` / `--v5` |
| **Forma** | 3 listas: `pre_textual` / `capitulos` / `pos_textual` | 1 lista recursiva: `divisoes[]` |
| **Aninhamento** | fixo: Capítulo → Subcapítulo → Seção → Subseção | livre (profundidade ilimitada) |
| **pré/corpo/pós** | listas separadas | derivados do campo `papel` de cada nó |
| **Por nó** | `papel` só no topo | `papel`, `tipo`, `origem` e **`confianca` por nó** |
| **Estabilidade** | congelado, byte-a-byte (`tests/snapshots/v4/`) | evolui (`tests/snapshots/v5/`) |

Ambos compartilham o mesmo *payload* rico de parágrafo, marcas e notas (abaixo).

<details>
<summary><b>💡 Por que o V5? (exemplo ao vivo — a <i>República</i> de Platão)</b></summary>

<br>

O V4 achata estruturas profundas. O HTML da *República* tem `THE REPUBLIC` contendo
`BOOK I`…`BOOK X`; no V4 isso vira **1 capítulo + 37 subcapítulos**. No V5 a hierarquia
é preservada:

```text
4 • THE REPUBLIC              [capitulo]        conf=0.85
  4.1 • BOOK I  (495p)        [livro, ✓índice]  conf=0.80
  4.2 • BOOK II (349p)        [livro, ✓índice]  conf=0.80
```

`tipo=livro` é inferido do rótulo (`BOOK`); `confianca` é calculada por nó.

</details>

---

## 📦 Contrato de saída

### 🔗 Comum a V4 e V5

<table>
<tr><td>

**`Paragrafo` — carga rica, sem perda**

Além de `texto` (plano, sempre presente, pronto para busca/embedding), o parágrafo
carrega estrutura conforme o `tipo`:

- `verso` / `pre` → **`linhas[]`** — versos preservados (poesia em `span`, em `<p>` com
  `<br>`, e `<pre>` mantendo a indentação);
- `lista` → **`itens[]`**; `tabela` → **`celulas[][]`**;
- **`marcas[]`** — eventos ancorados ao texto que antes eram descartados em silêncio,
  cada um com `offset_palavra`, `tipo` (`nota` \| `pagina` \| `sidenote`) e `valor`:
  chamada de nota, número de página impressa (Stephanus/folio → citação canônica tipo
  *"República 327a"*) e notas de margem (o texto delas é preservado).

</td></tr>
</table>

**`NotaRodape`** carrega `id`, `rotulo`, `texto` e `referencias[]` — os `caminho`s dos
parágrafos que a citam, ligando chamada↔corpo pelo par `FNanchor_X`↔`Footnote_X`. A nota
é **reinserível** no ponto exato onde é chamada.

**`diagnostico`** traz a estratégia usada, `confianca`, `avisos[]` (a trilha de toda
inferência do parser) e a **`cobertura_texto`** = `palavras_capturadas / palavras_miolo`
(palavras visíveis do corpo após remover boilerplate e sumário). Abaixo de ~0,9 o parser
emite aviso — é a guarda que detecta perda de blocos inteiros.

> Todo nó carrega um `caminho` pontilhado: divisão `2.1`, parágrafo `2.1.p3`.

### 🟦 V4

```text
Livro
├─ metadados (titulo, autores, idiomas, assuntos, …)
├─ indice_original[]        # sumário publicado do livro
├─ pre_textual[Capitulo]    # prefácio, dedicatória, introdução, epígrafe…
├─ capitulos[Capitulo]      # o miolo
├─ pos_textual[Capitulo]    # apêndice, notas, glossário, índice remissivo…
├─ notas_rodape[]
├─ diagnostico
└─ estatisticas
```

Nós pré/pós-textuais também são `Capitulo` — a separação é pelo `papel` semântico, não
pelo tipo.

### 🟩 V5

```text
LivroV5
├─ metadados + schema_versao ("5.0")
├─ indice_original[]
├─ divisoes[Divisao]        # árvore única, ordem do livro; pré/corpo/pós vêm do papel
│    └─ filhos[Divisao]     # recursivo, profundidade livre
├─ notas_rodape[]
├─ diagnostico
└─ estatisticas
```

Cada `Divisao` tem: `caminho`, `tipo` (`capitulo`\|`parte`\|`livro`\|`secao`\|…), `papel`
(`conteudo`\|`rosto`\|`prefacio`\|`apendice`\|…), `origem` (proveniência:
`heading`\|`indice`\|`container`\|…), `confianca` (0–1, específica do nó), `paragrafos[]`
e `filhos[]`. Helpers: `livro.por_papel("conteudo")`, `livro.iter_divisoes()`,
`livro.buscar(caminho_ou_ancora)`.

---

## 🔬 Como funciona (pipeline)

O parse roda uma vez (`_parsear_estrutura`, em `parser.py`) e dois builders consomem o
resultado:

```text
                            ┌── normalizar()     → parsear_html()      🟦 V4
_parsear_estrutura(html) ───┤
                            └── normalizar_v5()  → parsear_html_v5()   🟩 V5
```

Etapas do `_parsear_estrutura`:

1. **🏷️ Metadados** — campos bibliográficos do `#pg-machine-header` (HTML novo) ou de um
   `<pre>` de cabeçalho (legado).
2. **🧹 Boilerplate** — remove os seletores do Gutenberg e os marcadores
   `*** START/END OF … PROJECT GUTENBERG ***`.
3. **📑 Índice** — captura o sumário publicado (em container `.toc`/`nav`, em `<table>`
   irmã de um heading "Contents"/"Índice", ou lista "nua" cheia de links `#…`) e o
   remove da árvore.
4. **🎯 Cascata de estratégias** — a primeira que funciona vence, e sempre devolve algo:
   `indice` → `headings` → `containers` (`div.chapter`…) → `pseudo` (negrito/centralizado
   promovido a título) → `separadores` (`<hr>`) → `documento` (livro inteiro = 1 divisão).
   O índice guia a segmentação só quando os headings são pouco confiáveis (ausentes ou
   invertidos, como em Dom Casmurro); quando são coerentes, eles vencem e o índice apenas
   confirma títulos por âncora.

Depois cada builder colapsa a árvore `_No` para o seu contrato (V4 achata em 4 níveis e
separa pré/corpo/pós; V5 mantém a recursão e deriva papel/tipo/confiança por nó). Toda
inferência do parser é registrada em `diagnostico.avisos`.

---

## 🧪 Testar: harness de snapshot

Não há suíte de testes unitários; a rede de segurança é um **harness de regressão por
snapshot**, que roda 100% offline (parseia os HTMLs já em `.cache_gutendex/`, sem tocar a
API):

```bash
python tools/snapshot.py                  # compara com tests/snapshots/{v4,v5}/ — sai !=0 se algo mudou
python tools/snapshot.py --update         # (re)grava as baselines após uma mudança intencional
python tools/snapshot.py --ids 11 55201   # só um subconjunto
```

> [!WARNING]
> O harness congela **os dois contratos**: uma divergência em `v4/` é uma **regressão
> não intencional** (o V4 é estável), enquanto uma divergência em `v5/` é **esperada**
> quando as heurísticas do V5 mudam. Rode antes/depois de qualquer mudança de heurística;
> só use `--update` quando o diff for esperado.

---

## 🗂️ Layout do pacote

Módulos por responsabilidade, de baixo para cima (cada um importa só dos anteriores):

| Módulo | Responsabilidade |
|--------|------------------|
| `modelos.py` | dataclasses do contrato V4 + `Marca` + `_No` + `NOMES_NIVEL` |
| `modelos_v5.py` | contrato V5: `Divisao` (recursiva) + `LivroV5` |
| `texto.py` | análise de rótulos (romanos, ordinais), `classificar_papel`, `tipo_de_divisao` |
| `html_util.py` | utilidades de HTML: texto+marcas, extração de verso/pre/lista/tabela, boilerplate |
| `metadados.py` | `extrair_metadados_header` |
| `indice.py` | `extrair_indice` + detecção de índice invertido |
| `estrategias.py` | a cascata de segmentação |
| `normalizar.py` | colapso para o contrato V4 |
| `normalizar_v5.py` | colapso para o contrato V5 (recursivo, papel/confiança por nó) |
| `parser.py` | `_parsear_estrutura` + `parsear_html`(`_v5`) + notas/estatísticas/confiança |
| `cliente.py` | `GutendexClient` (API + cache + fallback ZIP→HTM) |
| `cli.py` / `__main__.py` | CLI + `python -m gutendex_pro` |

---

## 🧬 Famílias de HTML cobertas

O corpus em `.cache_gutendex/` cobre as 5 formas distintas de marcação observadas:

| id | Livro | Família |
|----|-------|---------|
| `11` | Alice in Wonderland | 🟢 semântico moderno (`div.chapter` + `p.poem`) |
| `1656` | Apology (Platão) | 🟢 semântico raso (diálogo sem capítulos reais) |
| `2680` | Meditations | 🟢 semântico + notas `div.footnote` |
| `15877` | Thoughts of M. Aurelius | 🟡 legado com âncoras `FNanchor↔Footnote` + TOC em tabela |
| `52190` | Ecce Homo | 🟠 aninhamento profundo `h2`→`h5` |
| `55752` | Dom Casmurro | 🔴 índice invertido (título em `h4`, capítulo em `h5`) |
| `55201` | República (Jowett) | 🔴 aparato crítico (sidenotes, marcadores Stephanus, versalete) |
| `43098` | Selected Works of Voltairine | 🟣 coletânea heterogênea (poesia em `span`) |

<div align="center">

<br>

Análise detalhada das famílias e do modelo em
**[`docs/modelo_estruturado_v5.md`](docs/modelo_estruturado_v5.md)**

</div>
