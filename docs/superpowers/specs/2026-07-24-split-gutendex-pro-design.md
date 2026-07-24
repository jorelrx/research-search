# Design — Quebrar `gutendex_pro.py` em pacote

**Data:** 2026-07-24
**Objetivo:** Aplicar Clean Code + SOLID e reestruturar o script único `gutendex_pro.py`
(1496 linhas) num pacote Python de módulos menores e focados, **sem alterar o
comportamento observável** (contrato JSON idêntico byte-a-byte).

## Decisões (confirmadas com o usuário)

1. **Dividir + atualizar CLAUDE.md** — a regra "single-file / copy-pasteable" é
   substituída por uma seção "package layout". Documentação fica coerente com o código.
2. **Compat de CLI pode quebrar** — `python gutendex_pro.py` deixa de existir; vira
   `python -m gutendex_pro`. O import documentado
   `from gutendex_pro import GutendexClient` **continua funcionando** via `__init__.py`.
3. **Split + polish leve** — mover código pra módulos, arrumar imports, docstrings de
   módulo, remover duplicação óbvia. **Sem** reescrever a cascata de estratégias como
   classes. Lógica idêntica.
4. **Verificação por snapshot** — golden byte-a-byte dos 4 IDs em cache offline.

## Restrições invioláveis

- **Contrato JSON preservado.** Os nomes de campo das dataclasses SÃO o schema. Nenhum
  campo renomeado, removido ou reordenado.
- **Português em todo lugar** — identificadores, docstrings, help de CLI. Não traduzir.
- **Sem novas dependências.** Continua `requests` + `beautifulsoup4` + `lxml`.
- **Comportamento idêntico.** Mesma lógica de parsing, só reorganizada.

## Layout do pacote `gutendex_pro/`

| Arquivo | Conteúdo | Depende de |
|---|---|---|
| `modelos.py` | Todas dataclasses (`Autor`, `Ilustracao`, `NotaRodape`, `Paragrafo`, `_Base`, `Secao`, `Subcapitulo`, `Capitulo`, `EntradaIndice`, `Diagnostico`, `Estatisticas`, `Livro`, `_No`) + `NOMES_NIVEL` | — |
| `texto.py` | `romano_para_int`, `sem_acento`, `analisar_titulo`, `classificar_papel`, `_limpar`, `_normalizar`, `ORDINAIS`, `RE_ORD`/`RE_NUM`/`RE_DIVISAO`/`RE_SO_NUMERO`/`RE_SO_ROMANO_OU_NUM` | — |
| `html_util.py` | `extrair_html_do_zip`, `_texto`, `_classes`, `_epub_type`, `_tipo_paragrafo`, `_ancora_de`, `_paragrafo_de`, `SELETORES_BOILERPLATE`, `_remover_boilerplate_legado`, `RE_MARCADOR_PG`/`RE_CLASSE_*`/`RE_REF_NOTA`/`RE_CAMPO_HEADER`/`RE_TOC_TITULO` | modelos, texto |
| `metadados.py` | `extrair_metadados_header` | html_util |
| `indice.py` | `extrair_indice`, `_entradas_do_bloco`, `_profundidade_lista`, `_links_internos`, `_e_pagina`, `_indice_inverte_headings` | modelos, texto, html_util |
| `estrategias.py` | `_estrategia_indice`, `_headings_reais`, `_remover_h1_do_titulo`, `_construir_por_headings`, `_reconciliar_com_indice`, `_estrategia_containers`, `_parece_titulo`, `_estrategia_pseudo`, `_estrategia_separadores` | modelos, texto, html_util, indice |
| `normalizar.py` | `normalizar`, `_preencher`, `_para_secao`, `_para_subcapitulo`, `_para_capitulo`, `_no_sintetico`, `_repropagar` (e helpers de path) | modelos, texto |
| `parser.py` | `parsear_html` (orquestra pipeline), `coletar_notas`, `calcular_estatisticas`, `calcular_confianca` | modelos, texto, html_util, metadados, indice, estrategias, normalizar |
| `cliente.py` | `GutendexClient` (paginação API + cache `.cache_gutendex/` + fallback ZIP→HTM) | parser, modelos |
| `cli.py` | `main`, impressão de árvore/estatísticas/avisos, parsing de argv | cliente, modelos |
| `__init__.py` | Reexporta API pública: `GutendexClient`, `Livro`, `parsear_html` | — |
| `__main__.py` | `import sys; from .cli import main; sys.exit(main())` | cli |

### Regra de visibilidade de helpers

- Helper `_privado` usado só dentro do seu módulo dono → permanece `_privado`.
- Helper `_privado` consumido por **outro** módulo → importado explicitamente pelo
  nome (`from .html_util import _texto`). Mantém o prefixo `_` (sinaliza "interno ao
  pacote"), mas o import cruzado é explícito e rastreável. Sem `import *`.

## Fluxo de dados (inalterado)

```
cli.main → GutendexClient.obter → obter_html → parsear_html
  parsear_html:
    extrair_metadados_header (metadados)
    strip boilerplate (html_util)
    extrair_indice (indice)
    cascata de estratégias (estrategias): indice→headings→containers→pseudo→separadores→documento
    normalizar (normalizar)
    coletar_notas / calcular_estatisticas / calcular_confianca (parser)
  → Livro (asdict) → JSON
```

## Verificação — zero regressão

**Golden já capturado** (HEAD atual, offline, dos 4 IDs em `.cache_gutendex/`):

| ID | Livro | Bytes |
|---|---|---|
| 1656 | apology | 117749 |
| 52190 | nietzsche | 379327 |
| 55201 | república (plato) | 3066454 |
| 55752 | dom casmurro | 838251 |

Salvo em `/tmp/golden/{id}.json`.

**Critério de aceite:** após o split, `python -m gutendex_pro --id {id} --json out.json`
para cada ID deve produzir arquivo **byte-a-byte idêntico** ao golden. `diff` limpo nos
4 = zero regressão. Qualquer delta = bug introduzido no move, corrigir antes de concluir.

## Fora de escopo (YAGNI)

- Reescrever cascata como Strategy pattern com classes/DI.
- Testes unitários novos (o golden snapshot é a rede de segurança).
- Type-checking estrito / mudanças de assinatura pública.
- Qualquer mudança de lógica de parsing.

## Atualização do CLAUDE.md

- Seção "Conventions" → trocar "Keep the script single-file" pela descrição do layout
  de pacote e regra de visibilidade de helpers.
- "Commands" → `python -m gutendex_pro ...` no lugar de `python gutendex_pro.py ...`.
- "Parsing pipeline" → apontar cada etapa pro módulo correspondente.
- Manter todo o resto (contrato de saída, distinções semânticas) intacto.
