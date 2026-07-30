# Remoção dos últimos rastros do contrato V4

**Data:** 2026-07-30
**Escopo:** repositório inteiro, exceto `docs/superpowers/{plans,specs}/` anteriores a esta data.

## Contexto

O contrato V4 (`Livro`, `parsear_html`, `normalizar.py`, árvore fixa
Capítulo/Subcapítulo/Seção) foi descontinuado na Task 2 do refactor de Clean
Architecture — o código executável já não existe. O que sobrou é rastro: docstrings que
se descrevem como "port de X, V4 descontinuado", uma função morta que implementa a
fórmula de confiança V4, nove dumps JSON em formato V4 versionados na raiz, um documento
de design escrito como proposta *contra* o v4, e o namespace `v5/` que só fazia sentido
enquanto existiam dois contratos.

O objetivo é que ninguém que abra o repositório amanhã precise saber que houve um V4.

## Decisões

1. **O rótulo "V5" também sai.** Com um contrato só, versionar o nome não informa nada.
   `tests/snapshots/v5/` vira `tests/snapshots/`, `docs/modelo_estruturado_v5.md` vira
   `docs/modelo_estruturado.md`.
2. **Documentos históricos ficam intactos.** `docs/superpowers/plans/` e
   `docs/superpowers/specs/` registram o que foi decidido e por quê; reescrevê-los apaga
   a justificativa da descontinuação. Consequência aceita: eles citam
   `tests/snapshots/{v4,v5}/` e `modelo_estruturado_v5.md`, caminhos que deixarão de
   existir. São registro, não guia de navegação.
3. **O inventário de perdas do v4 vira invariante afirmativo.** As 11 perdas medidas na
   seção 2 de `modelo_estruturado_v5.md` são o *porquê* de metade das regras de extração.
   Cada uma vira uma garantia do modelo ("poesia span-based é capturada como verso"), sem
   citar o parser antigo.
4. **Zero mudança de comportamento.** `tools/snapshot.py` tem que continuar reportando os
   8 livros idênticos depois de tudo. Se um snapshot divergir, é bug da limpeza.

## Frentes

Cinco frentes independentes, um commit cada. A única dependência de ordem é C antes de D:
o rename do arquivo acontece primeiro, e a reescrita do conteúdo vem depois, para o `git
mv` ser visível como rename no histórico em vez de virar delete + create.

### A. Código morto e docstrings em `src/`

- Deletar `compute_confidence` (`infrastructure/parsing/gutenberg_parser.py:145-153`):
  implementa a fórmula de confiança V4, não tem chamador. A confiança viva é a média por
  divisão calculada em `GutenbergParser.parse`.
- Ajustar o comentário `normalise.py:19` ("Same scale as compute_confidence") para
  descrever a escala em si.
- Reescrever os cabeçalhos de docstring de `domain/parsing/book_structure.py:1-7`,
  `infrastructure/parsing/normalise.py:1-7` e
  `infrastructure/parsing/gutenberg_parser.py:1-6` para dizerem o que o módulo é, sem
  referência a `gutendex_pro`, a "port de", a V4 nem a `task-2-brief.md`.
- Tirar o sufixo `, as in V4` do comentário `normalise.py:141`.
- Remover `compute_confidence` da lista do passo 6 em `CLAUDE.md:117`.

### B. Dumps JSON V4 na raiz

`git rm` nos nove arquivos: `alice.json`, `apology.json`, `dom_casmurro_pro.json`,
`meditations.json`, `nietzsche.json`, `republica_plato.json`, `republica_plato_pro.json`,
`selected_works_voltairine.json`, `thoughts_marcus_aurelius.json`.

Todos têm o formato antigo (chave raiz `capitulos`, campos em português) e nenhum código
os lê — a regressão de parsing vive em `tests/snapshots/`. São ~9,7 MB.

### C. Rename para sem versão

- `git mv tests/snapshots/v5/*.json tests/snapshots/`; o diretório `v5/` some.
- `tools/snapshot.py`: `snapshot_path` passa a devolver `SNAP_DIR / f"{book_id}.json"`;
  o `mkdir` cria `SNAP_DIR`; o rótulo `v5` sai das quatro linhas de `print` e das duas
  entradas de `divergent`.
- `git mv docs/modelo_estruturado_v5.md docs/modelo_estruturado.md`.
- Atualizar as referências vivas: `CLAUDE.md:86` e `:91`, `README.md:149` e `:173`.

### D. Reescrita de `docs/modelo_estruturado.md`

O documento está velho em dois eixos: o enquadramento (análise do v4 + *proposta* de um
v5) e os nomes de campo, que são os do schema português extinto (`divisoes`, `caminho`,
`papel`, `blocos`, `confianca`) e não os do schema atual (`divisions`, `path`, `role`,
`blocks`, `confidence`).

Forma nova, como descrição do contrato único já entregue:

1. **Famílias de HTML observadas** — a tabela dos 8 livros. Mantida: `snapshot.py:29`
   (`FAMILIES`) e `README.md:170` dependem dela.
2. **Princípios do modelo** — zero perda, árvore recursiva única, texto plano sempre
   presente, eventos pontuais como `Mark`, endereçabilidade estável por `path`.
3. **Invariantes de captura** — a seção 2 antiga convertida: cada perda medida vira a
   garantia correspondente, sem citar o parser antigo.
4. **Schema** — o mesmo bloco JSON, com os nomes de campo reais em inglês.
5. **Receitas de extração por família** — mantidas.
6. **Verificação de cobertura** — mantida, sem o "teria denunciado o bug nº 1".
7. **Consumo como base de conhecimento** — mantido.
8. **Pendências** — `spans` inline, `role` multilíngue de/es/it/la, `figura` como bloco no
   fluxo.

Some: a seção 5 (ordem de implementação — tudo entregue), a seção 6 (status "V4 e V5
coexistem", `parsear_html_v5`, `obter_v5`, CLI `--v5`), a frase "o v4 permanece gerável a
partir do v5 por adaptador" e a menção aos "9 JSONs gerados na raiz" (removidos na frente
B).

### E. Sobras vazias do refactor

- `git rm search/estrategias/__init__.py` — arquivo vazio, pacote sem conteúdo, nenhum
  import. `search/cli.py`, `__init__.py` e `__main__.py` ficam: são o wrapper de
  compatibilidade em português documentado no CLAUDE.md.
- Apagar o diretório `comum/`, que contém apenas `__pycache__` (não versionado).

## Verificação

| Comando | Critério |
|---------|----------|
| `python tools/snapshot.py` | 8 livros `ok`, saída `8 snapshots match`, exit 0 — prova o rename de caminho e o comportamento inalterado |
| `python -m pytest tests/` | tudo passa, incluindo `test_dependency_rule.py` |
| `git grep -in "v4"` | nenhum acerto fora de `docs/superpowers/` |
| `git grep -n "modelo_estruturado_v5\|snapshots/v5"` | nenhum acerto fora de `docs/superpowers/` |

`snapshot.py` deve rodar **antes** da frente A também, para ter a linha de base contra a
qual comparar depois de mexer no parser.

## Fora de escopo

- `search/cli.py` e o pacote `search/` — wrapper de compatibilidade vivo, não é rastro V4.
- Os nomes de campo em português nos blobs `content` de `assertion` e nos rótulos de
  `ENTITY_TYPES`/`RELATION_VERBS` — exceção deliberada e documentada, sem relação com V4.
- Qualquer mudança em heurística de parsing.
