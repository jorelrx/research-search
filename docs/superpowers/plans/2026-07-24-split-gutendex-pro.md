# Split gutendex_pro em Pacote — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reestruturar `gutendex_pro.py` (1496 linhas, single-file) num pacote `gutendex_pro/` de módulos focados, com comportamento byte-a-byte idêntico.

**Architecture:** Move puro do código existente pra módulos por responsabilidade, construídos bottom-up por dependência (modelos → texto → html_util → metadados → indice → estrategias → normalizar → parser → cliente → cli). Sem reescrita de lógica. Golden snapshot dos 4 IDs em cache é a rede de segurança.

**Tech Stack:** Python 3, `requests` + `beautifulsoup4` + `lxml`. Sem novas deps.

## Global Constraints

- **Contrato JSON preservado** — nomes/ordem de campos das dataclasses são o schema; nenhum renomeado/removido/reordenado.
- **Português em tudo** — identificadores, docstrings, help de CLI. Não traduzir.
- **Sem novas dependências** — só `requests`, `beautifulsoup4`, `lxml`.
- **Comportamento idêntico** — mesma lógica de parsing, só movida.
- **Golden**: `/tmp/golden/{1656,52190,55201,55752}.json` gerados do HEAD atual. Bytes: 117749 / 379327 / 3066454 / 838251. Critério de aceite final = diff limpo nos 4.
- **Sem `import *`** — imports cruzados explícitos por nome.
- O `gutendex_pro.py` original permanece intocado até a Task final de corte, pra permitir regenerar golden/comparar a qualquer momento.

## Estratégia de execução

Construímos o pacote `gutendex_pro/` **ao lado** do `gutendex_pro.py` original (que fica como `gutendex_pro_legado.py` no fim). Cada task move um bloco de código e verifica que o pacote parcial importa sem erro. A verificação funcional completa (golden diff) só roda na Task 10, quando o grafo está inteiro. Antes disso, o smoke test de cada task é `python -c "import gutendex_pro.<modulo>"`.

**Preparação (antes da Task 1):**
```bash
mkdir -p gutendex_pro
# baseline já existe em /tmp/golden/ ; se não, regenerar:
# for id in 1656 52190 55201 55752; do python gutendex_pro.py --id $id --json /tmp/golden/$id.json; done
```

---

### Task 1: `modelos.py` — dataclasses e contrato

**Files:**
- Create: `gutendex_pro/__init__.py` (vazio por ora)
- Create: `gutendex_pro/modelos.py`
- Reference: `gutendex_pro.py:94-308` (dataclasses), `:771-786` (`_No`), `:1096` (`NOMES_NIVEL`)

**Interfaces:**
- Produces: dataclasses `Autor`, `Ilustracao`, `NotaRodape`, `Paragrafo`, `_Base`, `Secao`, `Subcapitulo`, `Capitulo`, `EntradaIndice`, `Diagnostico`, `Estatisticas`, `Livro`, `_No`; constante `NOMES_NIVEL`.

- [ ] **Step 1: Criar `gutendex_pro/__init__.py` vazio**

```python
```

- [ ] **Step 2: Copiar dataclasses pra `modelos.py`**

Copiar de `gutendex_pro.py` verbatim: todas as dataclasses das linhas 94-308, a dataclass `_No` (771-786), e `NOMES_NIVEL = ["Capítulo", "Subcapítulo", "Seção", "Subseção"]` (1096). Topo do arquivo com imports necessários:

```python
"""Dataclasses do contrato de saída (schema JSON) e nós internos de parsing."""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
# ... (colar as dataclasses exatamente como no original)
NOMES_NIVEL = ["Capítulo", "Subcapítulo", "Seção", "Subseção"]
```

Nota: `_No` referencia `Tag` do bs4 se tiver campo tipado com `Tag`; checar `gutendex_pro.py:771-786`. Se usar `Tag`, adicionar `from bs4 import Tag` (ou `from bs4.element import Tag`) — copiar o mesmo import do original.

- [ ] **Step 3: Verificar import**

Run: `python -c "import gutendex_pro.modelos as m; print(m.Livro, m.NOMES_NIVEL)"`
Expected: imprime a classe `Livro` e a lista de níveis, sem erro.

- [ ] **Step 4: Commit**

```bash
git add gutendex_pro/__init__.py gutendex_pro/modelos.py
git commit -m "refactor: extrai dataclasses para gutendex_pro/modelos.py"
```

---

### Task 2: `texto.py` — parsing de rótulos e helpers de texto

**Files:**
- Create: `gutendex_pro/texto.py`
- Reference: `gutendex_pro.py:310-435` (helpers texto/rótulo), `:606-607` (`RE_SO_ROMANO_OU_NUM`)

**Interfaces:**
- Produces: `romano_para_int`, `sem_acento`, `analisar_titulo`, `classificar_papel`, `_limpar`, `_normalizar`; constantes `ORDINAIS`, `RE_ORD`, `RE_NUM`, `RE_DIVISAO`, `RE_SO_NUMERO`, `RE_SO_ROMANO_OU_NUM`.

- [ ] **Step 1: Copiar helpers pra `texto.py`**

Copiar verbatim de `gutendex_pro.py`: `romano_para_int` (310), `sem_acento` (322), `ORDINAIS` (330), `RE_ORD`/`RE_NUM`/`RE_DIVISAO`/`RE_SO_NUMERO` (334-343), `_limpar` (346), `_normalizar` (350), `analisar_titulo` (354), `classificar_papel` (418), `RE_SO_ROMANO_OU_NUM` (606). Topo:

```python
"""Análise de rótulos (numeração, ordinais, romanos) e normalização de texto."""
from __future__ import annotations
import re
import unicodedata
from typing import List, Optional, Tuple
```

- [ ] **Step 2: Verificar import + comportamento**

Run: `python -c "from gutendex_pro.texto import romano_para_int, analisar_titulo; print(romano_para_int('XIV'), analisar_titulo('Capítulo II Do amor'))"`
Expected: `14` e uma tupla `(titulo, rotulo, numero)` sem erro.

- [ ] **Step 3: Commit**

```bash
git add gutendex_pro/texto.py
git commit -m "refactor: extrai helpers de texto/rótulo para gutendex_pro/texto.py"
```

---

### Task 3: `html_util.py` — extração de HTML, texto de tags, boilerplate

**Files:**
- Create: `gutendex_pro/html_util.py`
- Reference: `gutendex_pro.py:437-537` (`extrair_html_do_zip`, seletores, regex classe, `_texto`/`_classes`/`_epub_type`/`_tipo_paragrafo`), `:575-604` (`_remover_boilerplate_legado`), `:787-811` (`_ancora_de`, `_paragrafo_de`), `:462-484` (regex header/toc/nota/pagina)

**Interfaces:**
- Consumes: `from .modelos import Ilustracao, Paragrafo`; `from .texto import _limpar` (se usado por `_texto`/`_paragrafo_de` — verificar no original).
- Produces: `extrair_html_do_zip`, `_texto`, `_classes`, `_epub_type`, `_tipo_paragrafo`, `_ancora_de`, `_paragrafo_de`, `_remover_boilerplate_legado`, `SELETORES_BOILERPLATE`, `RE_MARCADOR_PG`, `RE_CAMPO_HEADER`, `RE_TOC_TITULO`, `RE_CLASSE_TITULO`, `RE_CLASSE_NOTA`, `RE_CLASSE_PAGINA`, `RE_REF_NOTA`.

- [ ] **Step 1: Copiar pra `html_util.py`**

Copiar verbatim: `extrair_html_do_zip` (437), `SELETORES_BOILERPLATE` (456), `RE_MARCADOR_PG`/`RE_CAMPO_HEADER`/`RE_TOC_TITULO`/`RE_CLASSE_TITULO`/`RE_CLASSE_NOTA` (462-467), `RE_CLASSE_PAGINA` (478), `RE_REF_NOTA` (483), `_texto` (486), `_classes` (515), `_epub_type` (520), `_tipo_paragrafo` (524), `_remover_boilerplate_legado` (575), `_ancora_de` (787), `_paragrafo_de` (797). Topo:

```python
"""Utilidades de HTML: extração de ZIP, texto de tags, remoção de boilerplate."""
from __future__ import annotations
import io, re, zipfile
from typing import List, Optional
from bs4 import BeautifulSoup
from bs4.element import Tag
from .modelos import Ilustracao, Paragrafo
from .texto import _limpar  # ajustar conforme o que o original usa dentro destes helpers
```

Ao colar, resolver cada nome livre (funções/regex/constantes referenciadas dentro dos corpos) importando de `.texto` ou `.modelos`. Rodar Step 2 vai revelar faltantes.

- [ ] **Step 2: Verificar import**

Run: `python -c "import gutendex_pro.html_util as h; print(h.SELETORES_BOILERPLATE[:2])"`
Expected: imprime início da lista de seletores. `NameError`/`ImportError` = falta resolver import cruzado; corrigir e repetir.

- [ ] **Step 3: Commit**

```bash
git add gutendex_pro/html_util.py
git commit -m "refactor: extrai utilidades de HTML para gutendex_pro/html_util.py"
```

---

### Task 4: `metadados.py`

**Files:**
- Create: `gutendex_pro/metadados.py`
- Reference: `gutendex_pro.py:539-573` (`extrair_metadados_header`)

**Interfaces:**
- Consumes: `from .html_util import RE_CAMPO_HEADER, _texto` (e o que o corpo usar); `from bs4 import BeautifulSoup`.
- Produces: `extrair_metadados_header`.

- [ ] **Step 1: Copiar `extrair_metadados_header` pra `metadados.py`**

```python
"""Extração de metadados bibliográficos do header (novo #pg-machine-header ou <pre> legado)."""
from __future__ import annotations
from typing import Any, Dict
from bs4 import BeautifulSoup
from .html_util import RE_CAMPO_HEADER  # + o que mais o corpo referenciar
# ... colar extrair_metadados_header verbatim
```

- [ ] **Step 2: Verificar import**

Run: `python -c "from gutendex_pro.metadados import extrair_metadados_header as f; print(f)"`
Expected: imprime a função sem erro.

- [ ] **Step 3: Commit**

```bash
git add gutendex_pro/metadados.py
git commit -m "refactor: extrai extrair_metadados_header para gutendex_pro/metadados.py"
```

---

### Task 5: `indice.py` — extração do índice publicado

**Files:**
- Create: `gutendex_pro/indice.py`
- Reference: `gutendex_pro.py:609-769` (`_e_pagina`, `_profundidade_lista`, `_entradas_do_bloco`, `_links_internos`, `extrair_indice`, `_indice_inverte_headings`)

**Interfaces:**
- Consumes: `from .modelos import EntradaIndice`; helpers de `.html_util` (`_texto`, `_classes`, `_ancora_de`, `RE_TOC_TITULO`, `RE_CLASSE_PAGINA`, etc.); de `.texto` (`sem_acento`, `RE_SO_ROMANO_OU_NUM`, etc.).
- Produces: `extrair_indice`, `_entradas_do_bloco`, `_profundidade_lista`, `_links_internos`, `_e_pagina`, `_indice_inverte_headings`.

- [ ] **Step 1: Copiar pra `indice.py`**

```python
"""Captura da tabela de conteúdo publicada e detecção de índice invertido."""
from __future__ import annotations
from typing import List, Tuple
from bs4.element import Tag
from .modelos import EntradaIndice
from .texto import sem_acento, RE_SO_ROMANO_OU_NUM  # + o que o corpo usar
from .html_util import _texto, _classes, _ancora_de, RE_TOC_TITULO, RE_CLASSE_PAGINA  # ajustar
# ... colar as 6 funções verbatim
```

- [ ] **Step 2: Verificar import**

Run: `python -c "from gutendex_pro.indice import extrair_indice; print(extrair_indice)"`
Expected: imprime a função sem erro.

- [ ] **Step 3: Commit**

```bash
git add gutendex_pro/indice.py
git commit -m "refactor: extrai extração de índice para gutendex_pro/indice.py"
```

---

### Task 6: `estrategias.py` — cascata de segmentação

**Files:**
- Create: `gutendex_pro/estrategias.py`
- Reference: `gutendex_pro.py:812-954` (`_estrategia_indice`), `:956-1006` (`_headings_reais`, `_remover_h1_do_titulo`, `_construir_por_headings`), `:1008-1094` (`_reconciliar_com_indice`, `_estrategia_containers`, `_parece_titulo`, `_estrategia_pseudo`, `_estrategia_separadores`)

**Interfaces:**
- Consumes: `from .modelos import _No, Paragrafo, EntradaIndice`; helpers de `.texto`, `.html_util`, `.indice`.
- Produces: `_estrategia_indice`, `_headings_reais`, `_remover_h1_do_titulo`, `_construir_por_headings`, `_reconciliar_com_indice`, `_estrategia_containers`, `_parece_titulo`, `_estrategia_pseudo`, `_estrategia_separadores`.

- [ ] **Step 1: Copiar pra `estrategias.py`**

Copiar verbatim as 9 funções. Topo:

```python
"""Cascata de estratégias de segmentação: índice → headings → containers → pseudo → separadores."""
from __future__ import annotations
from typing import List, Tuple
from bs4.element import Tag
from .modelos import _No, Paragrafo, EntradaIndice
from .texto import analisar_titulo, classificar_papel  # + o que os corpos usarem
from .html_util import _texto, _classes, _ancora_de, _paragrafo_de, _tipo_paragrafo  # ajustar
from .indice import _indice_inverte_headings  # se referenciado
```

Resolver todos os nomes livres via Step 2.

- [ ] **Step 2: Verificar import**

Run: `python -c "from gutendex_pro.estrategias import _estrategia_indice, _construir_por_headings; print('ok')"`
Expected: imprime `ok`.

- [ ] **Step 3: Commit**

```bash
git add gutendex_pro/estrategias.py
git commit -m "refactor: extrai cascata de estratégias para gutendex_pro/estrategias.py"
```

---

### Task 7: `normalizar.py` — colapso pro contrato de 4 níveis

**Files:**
- Create: `gutendex_pro/normalizar.py`
- Reference: `gutendex_pro.py:1099-1221` (`_preencher`, `_para_secao`, `_para_subcapitulo`, `_para_capitulo`, `_no_sintetico`, `normalizar`, e quaisquer helpers de path como `_repropagar`)

**Interfaces:**
- Consumes: `from .modelos import _No, _Base, Secao, Subcapitulo, Capitulo, Paragrafo, NOMES_NIVEL`; helpers de `.texto`.
- Produces: `normalizar`, `_preencher`, `_para_secao`, `_para_subcapitulo`, `_para_capitulo`, `_no_sintetico` (+ helpers de path presentes no bloco).

- [ ] **Step 1: Copiar pra `normalizar.py`**

```python
"""Colapso da árvore para o contrato fixo Capítulo→Subcapítulo→Seção→Parágrafo e split pre/corpo/pos."""
from __future__ import annotations
from typing import List, Tuple
from .modelos import _No, _Base, Secao, Subcapitulo, Capitulo, Paragrafo, NOMES_NIVEL
from .texto import classificar_papel  # + o que os corpos usarem
# ... colar verbatim as funções de 1099-1221
```

- [ ] **Step 2: Verificar import**

Run: `python -c "from gutendex_pro.normalizar import normalizar; print(normalizar)"`
Expected: imprime a função sem erro.

- [ ] **Step 3: Commit**

```bash
git add gutendex_pro/normalizar.py
git commit -m "refactor: extrai normalizar para gutendex_pro/normalizar.py"
```

---

### Task 8: `parser.py` — orquestração do pipeline

**Files:**
- Create: `gutendex_pro/parser.py`
- Reference: `gutendex_pro.py:1223-1335` (`coletar_notas`, `calcular_estatisticas`, `calcular_confianca`, `parsear_html`)

**Interfaces:**
- Consumes: tudo dos módulos anteriores (`.modelos`, `.metadados`, `.html_util`, `.indice`, `.estrategias`, `.normalizar`).
- Produces: `parsear_html`, `coletar_notas`, `calcular_estatisticas`, `calcular_confianca`.

- [ ] **Step 1: Copiar pra `parser.py`**

Colar as 4 funções verbatim. Resolver imports de todos os símbolos que `parsear_html` chama (metadados, boilerplate, extrair_indice, as estratégias, normalizar). Topo:

```python
"""Orquestra o pipeline de parsing: metadados → boilerplate → índice → estratégias → normalizar → estatísticas."""
from __future__ import annotations
from typing import Any, Dict, List
from bs4 import BeautifulSoup
from .modelos import Livro, Diagnostico, Estatisticas, NotaRodape
from .metadados import extrair_metadados_header
from .html_util import SELETORES_BOILERPLATE, _remover_boilerplate_legado, RE_MARCADOR_PG  # + resto
from .indice import extrair_indice, _indice_inverte_headings
from .estrategias import (_estrategia_indice, _construir_por_headings, _reconciliar_com_indice,
                          _estrategia_containers, _estrategia_pseudo, _estrategia_separadores,
                          _headings_reais, _remover_h1_do_titulo)
from .normalizar import normalizar
# ... colar coletar_notas, calcular_estatisticas, calcular_confianca, parsear_html
```

- [ ] **Step 2: Verificar import + parse offline**

Run: `python -c "from gutendex_pro.parser import parsear_html; html=open('.cache_gutendex/55752-h.html',encoding='utf-8').read(); d=parsear_html(html); print(d['diagnostico']['estrategia'], len(d['capitulos']))"`
Expected: imprime a estratégia e nº de capítulos (>0) sem erro. Este é o primeiro teste funcional real.

- [ ] **Step 3: Commit**

```bash
git add gutendex_pro/parser.py
git commit -m "refactor: extrai parsear_html + estatísticas para gutendex_pro/parser.py"
```

---

### Task 9: `cliente.py` + `cli.py` + `__main__.py` + `__init__.py`

**Files:**
- Create: `gutendex_pro/cliente.py`, `gutendex_pro/cli.py`, `gutendex_pro/__main__.py`
- Modify: `gutendex_pro/__init__.py`
- Reference: `gutendex_pro.py:1337-1455` (`GutendexClient`), `:1457-fim` (`main` + bloco `if __name__`)

**Interfaces:**
- Consumes: `.parser`, `.modelos`.
- Produces: `GutendexClient`, `main`; API pública em `__init__`.

- [ ] **Step 1: Criar `cliente.py`**

Colar `GutendexClient` verbatim. Topo:

```python
"""Cliente Gutendex: paginação da API, cache em disco (.cache_gutendex/), fallback ZIP→HTM."""
from __future__ import annotations
from typing import Any, Dict, List, Optional
import requests
from .parser import parsear_html
from .modelos import Livro  # + o que o corpo usar
```

- [ ] **Step 2: Criar `cli.py`**

Colar `main` e funções de impressão de árvore/estatísticas verbatim. Trocar qualquer referência a `sys.argv`/entrada por parâmetro `argv`. Topo:

```python
"""Interface de linha de comando: argumentos, impressão de árvore, estatísticas e avisos."""
from __future__ import annotations
import argparse, json, sys
from dataclasses import asdict
from typing import List, Optional
from .cliente import GutendexClient
from .modelos import Livro  # + o que a impressão usar
```

- [ ] **Step 3: Criar `__main__.py`**

```python
import sys
from .cli import main
sys.exit(main())
```

- [ ] **Step 4: Preencher `__init__.py` com API pública**

```python
"""gutendex_pro — fetch e normalização de livros de domínio público (Gutendex + Project Gutenberg)."""
from .cliente import GutendexClient
from .modelos import Livro
from .parser import parsear_html

__all__ = ["GutendexClient", "Livro", "parsear_html"]
```

- [ ] **Step 5: Verificar import público + CLI**

Run: `python -c "from gutendex_pro import GutendexClient, Livro, parsear_html; print('api ok')"`
Expected: `api ok`.
Run: `python -m gutendex_pro --id 55752 --json /tmp/novo_55752.json`
Expected: roda igual ao original, imprime estatísticas + avisos, salva JSON.

- [ ] **Step 6: Commit**

```bash
git add gutendex_pro/cliente.py gutendex_pro/cli.py gutendex_pro/__main__.py gutendex_pro/__init__.py
git commit -m "refactor: extrai GutendexClient + CLI + entrypoint do pacote"
```

---

### Task 10: Verificação golden byte-a-byte + corte do legado

**Files:**
- Modify: `gutendex_pro.py` → renomear pra `gutendex_pro_legado.py` (ou deletar após diff limpo)
- Modify: `CLAUDE.md`

**Interfaces:**
- Consumes: nada novo.
- Produces: pacote validado; CLAUDE.md atualizado.

- [ ] **Step 1: Regenerar saídas do pacote pros 4 IDs**

```bash
for id in 1656 52190 55201 55752; do python -m gutendex_pro --id $id --json /tmp/novo/$id.json; done
```
(criar `/tmp/novo` antes)

- [ ] **Step 2: Diff byte-a-byte contra golden**

```bash
for id in 1656 52190 55201 55752; do
  if diff -q /tmp/golden/$id.json /tmp/novo/$id.json >/dev/null; then echo "$id OK"; else echo "$id DIFF"; fi
done
```
Expected: os 4 imprimem `OK`. Qualquer `DIFF` = bug de move; usar `diff` completo pra localizar o símbolo mal-importado e corrigir o módulo culpado antes de prosseguir. **Não** avançar com qualquer `DIFF`.

- [ ] **Step 3: Remover/renomear o script legado**

Após os 4 OK:
```bash
git rm gutendex_pro.py
```
(ou `git mv gutendex_pro.py gutendex_pro_legado.py` se quiser manter referência; padrão: remover — o pacote é a fonte única agora.)

- [ ] **Step 4: Atualizar CLAUDE.md**

- Seção "Overview"/"Conventions": trocar "single standalone Python CLI script `gutendex_pro.py`" e "Keep the script single-file and copy-pasteable" pela descrição do pacote `gutendex_pro/` e a tabela de módulos + regra de visibilidade de helpers (imports cruzados explícitos, sem `import *`).
- Seção "Commands": `python -m gutendex_pro --id 1497 --arvore` no lugar de `python gutendex_pro.py ...`; manter os exemplos de flags. Import: `from gutendex_pro import GutendexClient` continua válido.
- Seção "Parsing pipeline": anotar em cada etapa o módulo dono (`extrair_metadados_header` → `metadados.py`, `extrair_indice` → `indice.py`, cascata → `estrategias.py`, `normalizar` → `normalizar.py`, `parsear_html` → `parser.py`).
- Manter intactos: contrato de saída, distinções semânticas (level/papel/sintetico/confirmado), diagnostics.

- [ ] **Step 5: Verificação final + commit**

Run: `python -m gutendex_pro --id 55752 --arvore | head -20`
Expected: árvore impressa sem erro.

```bash
git add -A
git commit -m "refactor: conclui split em pacote; remove script legado; atualiza CLAUDE.md"
```

---

## Self-Review

**Spec coverage:** cada módulo do spec tem task (1-9); CLAUDE.md update = Task 10 Step 4; golden verification = Task 10 Steps 1-2; compat de import via `__init__` = Task 9 Step 4; CLI vira `python -m` = Task 9 Step 5. Sem gaps.

**Placeholder scan:** os `# ... colar verbatim` referenciam blocos exatos por linha do arquivo fonte (não são TODOs abertos) — o engenheiro copia código existente identificado por número de linha. Aceitável pra refactor de move: reproduzir 1400 linhas no plano seria pior. Cada task tem smoke test concreto (`python -c ...`) e comando de commit real.

**Type consistency:** nomes de símbolos batem entre "Produces" e "Consumes" cruzando as tasks (ex.: `parsear_html` produzido na Task 8, consumido na Task 9; `_No` na Task 1, consumido em 6/7). `NOMES_NIVEL`, `extrair_indice`, `normalizar`, `GutendexClient` consistentes em todo o plano.

**Risco conhecido:** imports cruzados de helpers `_privados` só são descobertos rodando cada smoke test — por isso cada task tem o `python -c "import ..."` que revela `NameError`/`ImportError` faltantes antes do commit. A rede final é o golden diff da Task 10.
