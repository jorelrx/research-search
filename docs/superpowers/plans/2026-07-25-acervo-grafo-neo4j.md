# Acervo Semântico — Plano 2: grafo estrutural e conhecimento (Neo4j) — Plano de Implementação

> **Para trabalhadores agênticos:** SUB-SKILL OBRIGATÓRIA: use `superpowers:subagent-driven-development` (recomendado) ou `superpowers:executing-plans` para implementar tarefa a tarefa. Os passos usam checkbox (`- [ ]`) para acompanhamento.

**Goal:** Povoar o Neo4j (Camada 1 estrutural + Camada 2 de conhecimento) durante o
`ingerir`, sem depender de LLM em nenhum passo obrigatório — a extração de entidade/
relação vem de spaCy+GLiNER+GLiREL (grátis, local, determinístico) — e ligar isso à
busca via E5 (grafo de entidades) e E7 (vizinhança). LLM (`comum/llm.py`, local ou
OpenAI) continua existindo só como passe **opcional**, disparado manualmente via
`research enriquecer`, nunca pelo `ingerir`.

**Architecture:** `research/gravar_grafo.py` escreve a Camada 1 (determinística) no
ingest — já implementado, sem mudança. `research/extrair_entidades.py` (novo) roda
**sempre** no ingest: por Fragmento, spaCy separa sentenças em grupos que cabem na
janela do GLiNER, GLiNER extrai entidade tipada, GLiREL classifica relação tipada
entre pares — tudo grátis, sem chamar API nenhuma. As asserções vão para a mesma
tabela `assercao` (livro-razão) que o LLM já usa; `research/consolidar.py` (já
implementado) deriva `Entidade`/`MENCIONA`/`RELACIONA` no Neo4j via noisy-OR, sem
saber nem se importar com qual provedor gerou o voto. `research enriquecer` (LLM,
já implementado) continua existindo como passe adicional e opcional sobre um livro
já ingerido, somando peso na mesma consolidação. `search/estrategias/grafo.py` (E5)
e `search/vizinhanca.py` (E7) leem o grafo consolidado sem saber a proveniência.

**Tech Stack:** Python 3.11+, Neo4j 5 (já provisionado), spaCy (`pt_core_news_sm`/
`en_core_web_sm`), `gliner` (zero-shot NER), `glirel` (zero-shot relation
extraction), `openai` (só para o `research enriquecer` opcional), psycopg 3,
qdrant-client.

**Spec:** [`docs/superpowers/specs/2026-07-25-acervo-grafo-neo4j-design.md`](../specs/2026-07-25-acervo-grafo-neo4j-design.md)
(sub-projeto, **redesenhado** — Camada 2 agora nasce de extração grátis, LLM é
opcional) + [`docs/superpowers/specs/2026-07-25-acervo-semantico-design.md`](../specs/2026-07-25-acervo-semantico-design.md)
§6.3/§7/§8/§9 (spec mestre — modelo de dados; §7/§8 assumem Camada 2 só via LLM,
o sub-projeto desvia disso deliberadamente, ver §1 do sub-projeto).

## Estado atual do branch (`feat/grafo-neo4j`)

Já implementado e commitado, **sem mudança nesta versão do plano**:
- `comum/llm.py` (`Provedor`, `obter_provedor`, `nivel_do_modelo`) — vira uso
  exclusivo do `research enriquecer`, opcional.
- `research/gravar_grafo.py` (Camada 1 estrutural) — sem mudança.
- `research/consolidar.py` (noisy-OR, `assercao[]` → `Entidade`/`MENCIONA`/
  `RELACIONA`) — sem mudança, é o ponto de encontro dos dois caminhos.
- `research/enriquecer.py` (LLM, janelas, resolução de entidade, livro-razão) —
  **modificado nesta Tarefa 3** (extrai resolução de entidade pro módulo
  compartilhado; a mecânica de janela/LLM em si não muda).
- `infra/colecoes.py` (índice `tipo` em `entidades`) — sem mudança.

O que este plano acrescenta/rework: extração grátis obrigatória (Tarefas 1-4),
desacoplar LLM do `ingerir` (Tarefa 5), consistência entre bancos (Tarefa 6),
busca E5/E7 (Tarefas 7-8) — nenhuma delas foi implementada ainda.

## Global Constraints

- **Sem testes automatizados.** Cada tarefa termina com um **comando de
  verificação real**, saída esperada escrita no passo. Não criar `tests/`,
  `pytest`, `unittest` nem fixtures.
- **Português em todo identificador, docstring, texto de CLI.** Só os nomes dos
  pacotes `research`/`search`/`infra` ficam em inglês.
- **Imports cruzados explícitos por nome.** Nunca `import *`.
- **`gutendex_pro/` é imutável.** Nenhuma tarefa altera arquivo dentro dele.
- **Ordem de dependência acíclica:** `comum` não importa de `infra`/`research`/
  `search`. `research` e `search` não importam um do outro.
- **Todos os comandos rodam a partir da raiz do repositório** (`c:\dev\research`).
- **`search` nunca escreve no acervo.**
- **`ingerir` nunca chama LLM.** Nenhum módulo importado por
  `research/ingerir.py` (direta ou transitivamente) pode importar `comum.llm`.
- **Postgres, Qdrant e Neo4j já estão no ar** (containers `acervo-postgres`/
  `acervo-qdrant`/`acervo-neo4j`). Tabelas `enriquecimento`/`enriquecimento_janela`/
  `assercao` e coleções Qdrant `divisoes`/`entidades` já existem (algumas com
  dados desta sessão de desenvolvimento — não vazias).
- Commits frequentes, um por tarefa no mínimo, mensagem em português com prefixo
  convencional (`feat:`, `chore:`, `docs:`, `refactor:`).

---

## Estrutura de arquivos deste plano

| Arquivo | Responsabilidade |
|---|---|
| `comum/config.py` | Modificado: `GLINER_MODELO`, `GLIREL_MODELO`, `SPACY_MODELO_PT/EN`, limiares, `NIVEL_MODELO["local:gliner_glirel"]` |
| `comum/nlp_local.py` | Novo: carrega spaCy/GLiNER/GLiREL uma vez por processo |
| `requirements.txt` | Modificado: `spacy`, `gliner`, `glirel` |
| `.env.example` | Modificado: seção de extração grátis (opcional), comentário do LLM atualizado |
| `research/resolver_entidade.py` | Novo: resolução de entidade extraída de `enriquecer.py`, compartilhada |
| `research/enriquecer.py` | Modificado: usa `resolver_entidade` compartilhado, perde a versão local da função |
| `research/extrair_entidades.py` | Novo: spaCy+GLiNER+GLiREL por fragmento → `assercao[]` → `consolidar` |
| `research/ingerir.py` | Modificado: passo 6 chama `extrair_entidades` (obrigatório, sem LLM), perde parâmetro `enriquecer` |
| `research/cli.py` | Modificado: remove `--sem-enriquecer`; `_listar` ganha colunas `pg`/`qd`/`neo` |
| `infra/cli.py` | Modificado: `status` compara contagens Postgres × Qdrant × Neo4j |
| `search/preparar.py` | Modificado: `Consulta.ngramas` |
| `search/estrategias/grafo.py` | Novo: E5 |
| `search/vizinhanca.py` | Novo: E7 |
| `search/buscar.py` | Modificado: registra E5, chama E7 |
| `search/apresentar.py` | Modificado: imprime notas/vizinhos |
| `search/serializar.py` | Modificado: `--json` inclui notas/vizinhos |

---

## Tarefa 1: Configuração e dependências da extração local

**Arquivos:**
- Modificar: `comum/config.py`
- Modificar: `requirements.txt`
- Modificar: `.env.example`

**Interfaces:**
- Consome: nada novo.
- Produz: `comum.config.GLINER_MODELO`, `GLIREL_MODELO`, `SPACY_MODELO_PT`,
  `SPACY_MODELO_EN`, `GLINER_LIMITE_PALAVRAS`, `GLINER_LIMIAR`, `GLIREL_LIMIAR`,
  `GLIREL_TOP_K`, e a entrada `"local:gliner_glirel"` em `NIVEL_MODELO`.

- [ ] **Passo 1: Acrescentar a `comum/config.py`**

Acrescentar ao final do arquivo (depois do bloco `NIVEL_PADRAO`):

```python

# ---- extração grátis (Camada 2, obrigatória no ingest, sem LLM) ------------
# IDs de checkpoint abaixo são o melhor palpite no momento do design — confirmar
# no Hugging Face Hub (huggingface.co/urchade, huggingface.co/jackboyla) no
# Passo 4 desta tarefa, antes de seguir para as tarefas seguintes.
GLINER_MODELO = _texto("GLINER_MODELO", "urchade/gliner_multi")
GLIREL_MODELO = _texto("GLIREL_MODELO", "jackboyla/glirel-large-v0")
SPACY_MODELO_PT = _texto("SPACY_MODELO_PT", "pt_core_news_sm")
SPACY_MODELO_EN = _texto("SPACY_MODELO_EN", "en_core_web_sm")

GLINER_LIMITE_PALAVRAS = _inteiro("GLINER_LIMITE_PALAVRAS", 250)
GLINER_LIMIAR = _real("GLINER_LIMIAR", 0.5)
GLIREL_LIMIAR = _real("GLIREL_LIMIAR", 0.3)
GLIREL_TOP_K = _inteiro("GLIREL_TOP_K", 1)

NIVEL_MODELO["local:gliner_glirel"] = (0.35, "baixo")
```

- [ ] **Passo 2: Acrescentar a `requirements.txt`**

```
spacy>=3.7
gliner>=0.2
glirel>=0.1
```

- [ ] **Passo 3: Atualizar `.env.example`**

Trocar o comentário da seção de LLM (ele hoje diz "só o enriquecimento usa —
Plano 3", o que ficou impreciso — o enriquecimento nunca fez parte do `ingerir`
nesta versão do plano):

```
# LLM (só o comando `research enriquecer`, manual — nunca roda no `ingerir`)
```

Acrescentar, depois do bloco de LLM e antes de `# embeddings`:

```
# extração grátis (Camada 2, obrigatória no ingest) — raramente precisa mudar
# GLINER_MODELO=urchade/gliner_multi
# GLIREL_MODELO=jackboyla/glirel-large-v0
# SPACY_MODELO_PT=pt_core_news_sm
# SPACY_MODELO_EN=en_core_web_sm
```

- [ ] **Passo 4: Instalar dependências e confirmar os IDs de modelo**

```bash
pip install spacy gliner glirel
python -m spacy download pt_core_news_sm
python -m spacy download en_core_web_sm
```

Rodar:

```bash
python -c "
from gliner import GLiNER
m = GLiNER.from_pretrained('urchade/gliner_multi')
print(m.predict_entities('Sócrates foi discípulo de ninguém, mas influenciou Platão.',
                          ['pessoa', 'conceito', 'lugar', 'obra', 'escola'], threshold=0.3))
"
```

Esperado: lista de dicts com chaves `text`, `label`, `start`, `end`, `score`,
contendo pelo menos `Sócrates` e `Platão` como `pessoa`. Se `urchade/gliner_multi`
não existir/carregar, procurar no Hugging Face Hub um checkpoint GLiNER
multi-idioma equivalente e atualizar `GLINER_MODELO` no Passo 1 antes de seguir.

Rodar:

```bash
python -c "
import spacy
from glirel import GLiREL
nlp = spacy.load('en_core_web_sm')
m = GLiREL.from_pretrained('jackboyla/glirel-large-v0')
texto = 'Derren Nesbitt had a history of being cast in \"Doctor Who\", having played villainous warlord Tegana in the 1964 First Doctor serial \"Marco Polo\".'
doc = nlp(texto)
tokens = [t.text for t in doc]
labels = ['country of origin', 'licensed to broadcast to', 'father', 'followed by', 'characters']
ner = [[26, 27, 'PERSON', 'Marco Polo'], [22, 23, 'Q2989412', 'First Doctor']]
for r in m.predict_relations(tokens, labels, threshold=0.0, ner=ner, top_k=1):
    print(r)
"
```

Esperado: pelo menos uma relação impressa, com chaves incluindo `head_pos`,
`tail_pos`, `label`, `score`. **Anotar exatamente o formato de `head_pos`/
`tail_pos`** (é uma lista de 2 índices `[inicio, fim]` **ambos inclusivos**,
ex. `[26, 27]` cobrindo os tokens 26 e 27 = "Marco Polo"? confirmar contando
os tokens do `texto` acima). Esse formato é o que a Tarefa 4 usa para casar a
relação de volta com a entidade — se divergir do que a Tarefa 4 assume
(documentado lá), ajustar `_indices_para_entidade`/o casamento antes de
prosseguir.

- [ ] **Passo 5: Commit**

```bash
git add comum/config.py requirements.txt .env.example
git commit -m "chore: configuracao e dependencias da extracao gratis (spaCy+GLiNER+GLiREL)"
```

---

## Tarefa 2: Carregamento dos modelos locais

**Arquivos:**
- Criar: `comum/nlp_local.py`
- Modificar: `requirements.txt`

**Interfaces:**
- Consome: `comum.config.GLINER_MODELO`, `GLIREL_MODELO`, `SPACY_MODELO_PT`,
  `SPACY_MODELO_EN`.
- Produz: `comum.nlp_local.spacy_de(idioma: str) -> spacy.Language`,
  `comum.nlp_local.gliner() -> GLiNER`, `comum.nlp_local.glirel() -> GLiREL`.

**Achado confirmado na Tarefa 1 (ver `task-1-report.md` no workspace deste
plano):** `glirel==1.2.1` (a versão que `glirel>=0.1` resolve hoje) quebra com
`huggingface_hub>=1.0` — `GLiREL.from_pretrained(...)` levanta `TypeError:
GLiREL._from_pretrained() missing 2 required keyword-only arguments: 'proxies'
and 'resume_download'` (o `ModelHubMixin.from_pretrained` novo da
`huggingface_hub` não repassa mais esses dois parâmetros pro hook interno, e o
`GLiREL._from_pretrained` publicado ainda os exige sem default — bug de
compatibilidade entre as duas libs, não do seu código). O Passo 1 abaixo já
inclui o contorno verificado (chamar `_from_pretrained` direto suprindo os 2
kwargs que faltam, só quando esse `TypeError` específico aparecer — se a
`huggingface_hub`/`glirel` instalada não tiver o bug, o caminho normal
`from_pretrained` é usado sem contorno nenhum). Além disso, `glirel` importa
`loguru` em tempo de execução sem declará-lo como dependência — o Passo 1.1
acrescenta a linha que falta em `requirements.txt`.

- [ ] **Passo 1: Criar `comum/nlp_local.py`**

```python
"""spaCy, GLiNER, GLiREL — carregados uma vez por processo e reaproveitados.

Mesmo padrão de `comum/bge.py`: o custo de carregar fica pago uma vez só,
mesmo processando muitos livros/fragmentos em sequência.
"""
from __future__ import annotations

from . import config

_spacy_pt = None
_spacy_en = None
_gliner = None
_glirel = None


def spacy_de(idioma: str):
    """spaCy do idioma do fragmento. `pt` tem modelo próprio; qualquer outro
    código cai no modelo em inglês — mesma convenção de degradação de
    `config.config_fts_de` (idioma não mapeado não é erro, é aproximação)."""
    global _spacy_pt, _spacy_en
    import spacy

    if (idioma or "").lower()[:2] == "pt":
        if _spacy_pt is None:
            _spacy_pt = spacy.load(config.SPACY_MODELO_PT)
        return _spacy_pt
    if _spacy_en is None:
        _spacy_en = spacy.load(config.SPACY_MODELO_EN)
    return _spacy_en


def gliner():
    """GLiNER zero-shot NER, carregado sob demanda."""
    global _gliner
    if _gliner is None:
        from gliner import GLiNER

        _gliner = GLiNER.from_pretrained(config.GLINER_MODELO)
    return _gliner


def glirel():
    """GLiREL zero-shot relation extraction, carregado sob demanda.

    `glirel==1.2.1` quebra com `huggingface_hub>=1.0`: `.from_pretrained()` não
    repassa mais `proxies`/`resume_download` pro hook `_from_pretrained`, que o
    glirel ainda exige sem default (bug de compatibilidade entre as libs,
    verificado na Tarefa 1). Contorno: cair pra `_from_pretrained` direto só
    quando esse `TypeError` específico aparecer — se uma versão futura do
    glirel corrigir isso, o caminho normal volta a ser usado sem mudança
    nenhuma aqui.
    """
    global _glirel
    if _glirel is None:
        from glirel import GLiREL

        try:
            _glirel = GLiREL.from_pretrained(config.GLIREL_MODELO)
        except TypeError as erro:
            if "resume_download" not in str(erro) and "proxies" not in str(erro):
                raise
            _glirel = GLiREL._from_pretrained(
                model_id=config.GLIREL_MODELO, revision=None, cache_dir=None,
                force_download=False, proxies=None, resume_download=False,
                local_files_only=False, token=None,
            )
    return _glirel
```

- [ ] **Passo 1.1: Acrescentar a dependência indireta que falta em `requirements.txt`**

`glirel` importa `loguru` em tempo de execução sem declará-lo — sem esta linha,
`from glirel import GLiREL` falha com `ModuleNotFoundError: No module named
'loguru'` (verificado na Tarefa 1). Acrescentar ao final de `requirements.txt`:

```
loguru
```

- [ ] **Passo 2: Verificar carregamento**

```bash
python -c "
from comum.nlp_local import spacy_de, gliner, glirel
print(spacy_de('pt').meta['name'])
print(spacy_de('en').meta['name'])
print(type(gliner()).__name__)
print(type(glirel()).__name__)
"
```

Esperado: nomes dos modelos spaCy carregados, seguidos de `GLiNER` e `GLiREL`
(ou o nome de classe real das bibliotecas — anotar se diferir).

- [ ] **Passo 3: Commit**

```bash
git add comum/nlp_local.py
git commit -m "feat: carregamento de spaCy/GLiNER/GLiREL como singletons de processo"
```

---

## Tarefa 3: Resolução de entidade compartilhada

**Arquivos:**
- Criar: `research/resolver_entidade.py`
- Modificar: `research/enriquecer.py`

**Interfaces:**
- Consome: `comum.config.COLECAO_ENTIDADES`, `comum.bge.codificar_pergunta`,
  `comum.bge.ponto_id`, `comum.qdrant.cliente`, `research.fragmentar.slug`.
- Produz: `research.resolver_entidade.resolver_entidade(nome: str, tipo: str,
  cache: dict[str, str], nomes_por_chave: dict[str, str]) -> str` — usada tanto
  pela extração grátis (Tarefa 4) quanto pelo enriquecimento por LLM.

Esta é a mesma função que hoje vive como `_resolver_entidade` dentro de
`research/enriquecer.py` (linhas ~124-169) — só muda de arquivo e de nome
(sem underscore, porque agora é compartilhada entre módulos).

- [ ] **Passo 1: Criar `research/resolver_entidade.py`**

```python
"""Resolução de entidade — compartilhada entre a extração grátis (Tarefa 4) e o
enriquecimento por LLM (`research/enriquecer.py`).

Normalização → similaridade densa (>0,92, mesmo tipo) → nova entidade. A regra
não muda conforme quem gerou a menção — a coleção Qdrant `entidades` é o
dicionário canônico do acervo inteiro, e as duas vias escrevem/leem dele.
"""
from __future__ import annotations

from qdrant_client import models

from comum import config
from comum.bge import codificar_pergunta, ponto_id
from comum.qdrant import cliente
from .fragmentar import slug

_LIMIAR_SIMILARIDADE = 0.92


def resolver_entidade(nome: str, tipo: str, cache: dict[str, str],
                       nomes_por_chave: dict[str, str]) -> str:
    """Normalização → similaridade densa (>0,92, mesmo tipo) → nova entidade.

    `tipo` de uma entidade vista pela primeira vez só como ponta de relação
    (sem menção própria no mesmo grupo/janela) fica aproximado — limitação
    aceita, ver spec mestre §8 e sub-spec §9.

    `nomes_por_chave` (chave → nome canônico) é atualizado a cada chave
    criada/reutilizada — quem monta prompt/contexto usa isto para injetar
    nomes legíveis em vez das chaves internas normalizadas.
    """
    normalizado = slug(nome)
    if not normalizado:
        return ""
    if normalizado in cache:
        chave = cache[normalizado]
        nomes_por_chave.setdefault(chave, nome)
        return chave

    denso, _ = codificar_pergunta(nome)
    achados = cliente().query_points(
        collection_name=config.COLECAO_ENTIDADES, query=denso, using="denso",
        query_filter=models.Filter(must=[
            models.FieldCondition(key="tipo", match=models.MatchValue(value=tipo))
        ]),
        limit=1, with_payload=True,
    ).points
    if achados and achados[0].score > _LIMIAR_SIMILARIDADE:
        chave = achados[0].payload["chave"]
        cache[normalizado] = chave
        nomes_por_chave[chave] = achados[0].payload.get("nome_canonico", nome)
        return chave

    chave = f"entidade:{normalizado}"
    cliente().upsert(
        collection_name=config.COLECAO_ENTIDADES,
        points=[models.PointStruct(
            id=ponto_id(chave), vector={"denso": denso},
            payload={"chave": chave, "nome_canonico": nome, "tipo": tipo},
        )],
        wait=True,
    )
    cache[normalizado] = chave
    nomes_por_chave[chave] = nome
    return chave
```

- [ ] **Passo 2: Modificar `research/enriquecer.py`**

Trocar o bloco de imports (topo do arquivo):

```python
from __future__ import annotations

import json

from qdrant_client import models

from comum import config
from comum.bge import codificar_pergunta, ponto_id
from comum.llm import Provedor, nivel_do_modelo, obter_provedor
from comum.postgres import conectar
from comum.qdrant import cliente
from . import consolidar as modulo_consolidar
from .fragmentar import slug

_LIMIAR_SIMILARIDADE = 0.92
```

por:

```python
from __future__ import annotations

import json

from comum import config
from comum.llm import Provedor, nivel_do_modelo, obter_provedor
from comum.postgres import conectar
from . import consolidar as modulo_consolidar
from .resolver_entidade import resolver_entidade
```

Apagar inteira a função `_resolver_entidade` (o bloco `def _resolver_entidade(...)
... return nome`, hoje entre a definição de `_normalizar_caminho` e
`_gravar_assercao`).

Trocar as duas chamadas que restaram, dentro de `_processar_janela`:

```python
        chave = _resolver_entidade(mencao["nome"], mencao["tipo"], cache_entidades,
                                    nomes_por_chave)
```
por
```python
        chave = resolver_entidade(mencao["nome"], mencao["tipo"], cache_entidades,
                                   nomes_por_chave)
```

e

```python
        chave_sujeito = _resolver_entidade(relacao["sujeito"], "conceito", cache_entidades,
                                            nomes_por_chave)
        chave_objeto = _resolver_entidade(relacao["objeto"], "conceito", cache_entidades,
                                           nomes_por_chave)
```
por
```python
        chave_sujeito = resolver_entidade(relacao["sujeito"], "conceito", cache_entidades,
                                           nomes_por_chave)
        chave_objeto = resolver_entidade(relacao["objeto"], "conceito", cache_entidades,
                                          nomes_por_chave)
```

- [ ] **Passo 3: Verificar que `enriquecer.py` ainda importa e roda**

```bash
python -c "from research import enriquecer; print(enriquecer.enriquecer)"
```

Esperado: imprime a referência da função sem `ImportError`/`AttributeError`
(confirma que a extração da função não quebrou o módulo).

Se LM Studio estiver rodando, opcionalmente confirmar o comportamento real:

```bash
python -m research enriquecer 1656
```

Esperado: mesmo comportamento de antes (janelas, balanço final) — a mudança foi
só de onde a função mora, não da lógica.

- [ ] **Passo 4: Commit**

```bash
git add research/resolver_entidade.py research/enriquecer.py
git commit -m "refactor: extrai resolucao de entidade para modulo compartilhado"
```

---

## Tarefa 4: Extração grátis — spaCy + GLiNER + GLiREL, por fragmento

**Arquivos:**
- Criar: `research/extrair_entidades.py`

**Interfaces:**
- Consome: `comum.config`, `comum.nlp_local.spacy_de/gliner/glirel`,
  `comum.postgres.conectar`, `research.resolver_entidade.resolver_entidade`,
  `research.consolidar.consolidar`.
- Produz: `research.extrair_entidades.extrair(livro_id: int) -> dict` (chaves
  `livro_id`, `fragmentos`, `ok`, `erro`).

**Convenção de índice confirmada na Tarefa 1** (ver `task-1-report.md` no
workspace deste plano, rodando o exemplo real do README do GLiREL): a entrada
`ner=[[inicio, fim, tipo, texto], ...]` usa `fim` **inclusivo** (token 26 a 27
= 2 tokens), mas a *saída* `relacao["head_pos"]`/`["tail_pos"]` usa `fim`
**exclusivo**, estilo slice do Python (`[26, 28]` cobre os mesmos 2 tokens
26-27). São convenções diferentes na mesma chamada — o código abaixo já
subtrai 1 do fim da saída antes de casar com `chaves_por_span` (que foi
indexado com o fim inclusivo de `_indices_para_entidade`). Sem esse ajuste,
`chaves_por_span.get(...)` nunca bate e toda relação é descartada em
silêncio — confirmado empiricamente na Tarefa 1, não é uma hipótese.

- [ ] **Passo 1: Criar `research/extrair_entidades.py`**

```python
"""Fragmento → spaCy (grupos de sentenças) → GLiNER (entidade) → GLiREL
(relação) → assercao[]. Camada 2 grátis e obrigatória: roda sempre no
`ingerir`, sem chamar LLM.

Mesmo formato de asserção que o enriquecimento por LLM (mesma tabela
`assercao`, mesmo `consolidar` noisy-OR) — só muda quem gera o voto e como.
Erro num fragmento não trava os outros: a política é "pular", igual ao LLM.
"""
from __future__ import annotations

import json

from comum import config
from comum.nlp_local import gliner, glirel, spacy_de
from comum.postgres import conectar
from .consolidar import consolidar
from .resolver_entidade import resolver_entidade

_TIPOS_ENTIDADE = ["pessoa", "conceito", "lugar", "obra", "escola"]
_VERBOS_RELACAO = ["DEFINE", "CRITICA", "CITA", "INFLUENCIA", "OPOE", "EXEMPLIFICA"]
_PROVEDOR = "local"
_MODELO = "gliner_glirel"


def _carregar_fragmentos(cursor, livro_id: int) -> list[tuple]:
    cursor.execute(
        """
        SELECT caminho, texto, idioma
          FROM fragmento
         WHERE livro_id = %s AND indexavel
         ORDER BY ordem_global
        """,
        (livro_id,),
    )
    return cursor.fetchall()


def _agrupar_sentencas(doc, limite_palavras: int) -> list:
    """Sentenças contíguas até ~limite_palavras — cabe na janela de contexto do
    GLiNER/GLiREL (bem menor que um Fragmento inteiro)."""
    grupos = []
    inicio_token: int | None = None
    fim_token = 0
    palavras = 0
    for sentenca in doc.sents:
        n = len(sentenca)
        if inicio_token is not None and palavras + n > limite_palavras:
            grupos.append(doc[inicio_token:fim_token])
            inicio_token = None
            palavras = 0
        if inicio_token is None:
            inicio_token = sentenca.start
        fim_token = sentenca.end
        palavras += n
    if inicio_token is not None:
        grupos.append(doc[inicio_token:fim_token])
    return grupos


def _posicoes_token(grupo) -> list[tuple[int, int]]:
    """(início, fim) em caractere de cada token do grupo, relativo a
    `grupo.text` — mesma base de `grupo.start_char`, já que `Span.text` é
    exatamente `doc.text[grupo.start_char:grupo.end_char]`."""
    base = grupo.start_char
    return [(token.idx - base, token.idx - base + len(token.text)) for token in grupo]


def _indices_para_entidade(posicoes: list[tuple[int, int]], inicio: int, fim: int
                            ) -> tuple[int, int] | None:
    """Índices de token (início, fim — AMBOS INCLUSIVOS, convenção do parâmetro
    `ner` do GLiREL) cujo intervalo de caractere sobrepõe [inicio, fim) da
    entidade devolvida pelo GLiNER."""
    indices = [i for i, (ini_tok, fim_tok) in enumerate(posicoes)
               if fim_tok > inicio and ini_tok < fim]
    return (indices[0], indices[-1]) if indices else None


def _gravar_assercao(cursor, enriquecimento_id: int, livro_id: int, numero: int,
                      tipo: str, sujeito: str, verbo: str | None, objeto: str | None,
                      origem_caminho: str, conteudo: dict, confianca: float,
                      nivel: float) -> None:
    cursor.execute(
        """
        INSERT INTO assercao (enriquecimento_id, livro_id, janela, tipo, sujeito,
            verbo, objeto, origem_caminho, conteudo, confianca, peso)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (enriquecimento_id, livro_id, numero, tipo, sujeito, verbo, objeto,
         origem_caminho, json.dumps(conteudo, ensure_ascii=False),
         confianca, nivel * confianca),
    )


def _processar_fragmento(cursor, enriquecimento_id: int, livro_id: int, numero: int,
                          caminho: str, texto: str, idioma: str,
                          cache_entidades: dict[str, str],
                          nomes_por_chave: dict[str, str], nivel: float) -> None:
    doc = spacy_de(idioma)(texto)

    for grupo in _agrupar_sentencas(doc, config.GLINER_LIMITE_PALAVRAS):
        texto_grupo = grupo.text
        entidades = gliner().predict_entities(
            texto_grupo, _TIPOS_ENTIDADE, threshold=config.GLINER_LIMIAR
        )
        if not entidades:
            continue

        posicoes = _posicoes_token(grupo)
        ner: list[list] = []
        chaves_por_span: dict[tuple[int, int], str] = {}
        for entidade in entidades:
            indices = _indices_para_entidade(posicoes, entidade["start"], entidade["end"])
            if indices is None:
                continue
            chave = resolver_entidade(entidade["text"], entidade["label"],
                                       cache_entidades, nomes_por_chave)
            if not chave:
                continue
            ner.append([indices[0], indices[1], entidade["label"], entidade["text"]])
            chaves_por_span[indices] = chave
            _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                              chave, None, None, caminho,
                              {"nome": entidade["text"], "tipo": entidade["label"]},
                              float(entidade["score"]), nivel)

        if len(ner) < 2:
            continue
        tokens = [token.text for token in grupo]
        relacoes = glirel().predict_relations(
            tokens, _VERBOS_RELACAO, threshold=config.GLIREL_LIMIAR,
            ner=ner, top_k=config.GLIREL_TOP_K,
        )
        for relacao in relacoes:
            # head_pos/tail_pos vêm com fim EXCLUSIVO (slice); chaves_por_span
            # foi indexado com fim INCLUSIVO — subtrai 1 pra casar (ver nota
            # de convenção de índice no início desta tarefa).
            posicao_sujeito = (relacao["head_pos"][0], relacao["head_pos"][-1] - 1)
            posicao_objeto = (relacao["tail_pos"][0], relacao["tail_pos"][-1] - 1)
            chave_sujeito = chaves_por_span.get(posicao_sujeito)
            chave_objeto = chaves_por_span.get(posicao_objeto)
            if not chave_sujeito or not chave_objeto:
                continue
            _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "relacao",
                              chave_sujeito, relacao["label"], chave_objeto,
                              caminho, relacao, float(relacao["score"]), nivel)


def extrair(livro_id: int) -> dict:
    nivel, rotulo = config.NIVEL_MODELO.get(f"{_PROVEDOR}:{_MODELO}", config.NIVEL_PADRAO)
    ok, erro_n = 0, 0

    with conectar() as conexao:
        with conexao.cursor() as cursor:
            fragmentos = _carregar_fragmentos(cursor, livro_id)

            cursor.execute(
                """
                INSERT INTO enriquecimento (livro_id, provedor, modelo, nivel, rotulo_nivel)
                VALUES (%s,%s,%s,%s,%s) RETURNING id
                """,
                (livro_id, _PROVEDOR, _MODELO, nivel, rotulo),
            )
            enriquecimento_id = cursor.fetchone()[0]

            cache_entidades: dict[str, str] = {}
            nomes_por_chave: dict[str, str] = {}
            for numero, (caminho, texto, idioma) in enumerate(fragmentos, start=1):
                cursor.execute(
                    """
                    INSERT INTO enriquecimento_janela
                        (enriquecimento_id, janela, caminho_inicio, caminho_fim, estado)
                    VALUES (%s,%s,%s,%s,'pendente')
                    """,
                    (enriquecimento_id, numero, caminho, caminho),
                )
                try:
                    _processar_fragmento(cursor, enriquecimento_id, livro_id, numero,
                                          caminho, texto, idioma,
                                          cache_entidades, nomes_por_chave, nivel)
                    cursor.execute(
                        "UPDATE enriquecimento_janela SET estado='ok', atualizado_em=now() "
                        "WHERE enriquecimento_id=%s AND janela=%s",
                        (enriquecimento_id, numero),
                    )
                    ok += 1
                except Exception as erro:                          # noqa: BLE001
                    cursor.execute(
                        "UPDATE enriquecimento_janela SET estado='erro', erro=%s, "
                        "atualizado_em=now() WHERE enriquecimento_id=%s AND janela=%s",
                        (str(erro)[:500], enriquecimento_id, numero),
                    )
                    erro_n += 1

            cursor.execute(
                "UPDATE enriquecimento SET concluido_em=now(), janelas_ok=%s, "
                "janelas_erro=%s WHERE id=%s",
                (ok, erro_n, enriquecimento_id),
            )

    print(f"    conhecimento (grátis) {livro_id} · {_PROVEDOR}:{_MODELO} · "
          f"{len(fragmentos)} fragmentos · {ok} ok · {erro_n} erro")
    consolidar([livro_id])
    return {"livro_id": livro_id, "fragmentos": len(fragmentos), "ok": ok, "erro": erro_n}
```

- [ ] **Passo 2: Verificar em um livro já no acervo (sem LM Studio — confirma independência de LLM)**

```bash
python -c "
from research.extrair_entidades import extrair
print(extrair(1656))
"
```

Esperado: dict `{'livro_id': 1656, 'fragmentos': N, 'ok': N, 'erro': 0 (ou baixo)}`,
sem nenhuma tentativa de conexão com LM Studio/OpenAI.

Rodar:

```bash
docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT provedor, modelo, count(*) FROM enriquecimento e JOIN assercao a ON a.enriquecimento_id=e.id WHERE e.livro_id=1656 GROUP BY provedor, modelo;"
```

Esperado: linha `local | gliner_glirel | <N> `, N > 0.

Rodar:

```bash
python -c "
from research.consolidar import consolidar
print(consolidar([1656]))
"
docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (e:Entidade) RETURN e.nome_canonico, e.tipo, e.peso ORDER BY e.peso DESC LIMIT 5"
```

Esperado: até 5 entidades, peso baixo (em torno de 0,1-0,35, condizente com um
único provedor de nível "baixo" e confiança do GLiNER/GLiREL variável).

- [ ] **Passo 3: Commit**

```bash
git add research/extrair_entidades.py
git commit -m "feat: extracao gratis de entidade/relacao (spaCy+GLiNER+GLiREL) por fragmento"
```

---

## Tarefa 5: Desacoplar o LLM do `ingerir`

**Arquivos:**
- Modificar: `research/ingerir.py`
- Modificar: `research/cli.py`

**Interfaces:**
- Consome: `research.extrair_entidades.extrair`.
- Produz: `research.ingerir.ingerir(livro_id: int, forcar: bool = False) -> dict`
  (perde o parâmetro `enriquecer`); CLI perde a flag `--sem-enriquecer`;
  `research enriquecer`/`research consolidar` continuam existindo, inalterados,
  como comandos manuais.

- [ ] **Passo 1: Substituir `research/ingerir.py`**

```python
"""Orquestra o pipeline de ingestão. Cada etapa grava seu progresso antes da seguinte."""
from __future__ import annotations

from comum import config
from . import extrair_entidades, gravar_grafo, gravar_texto, gravar_vetores
from .fonte import obter_livro
from .fragmentar import fragmentar


class CoberturaInsuficiente(RuntimeError):
    """O parser perdeu conteúdo demais — livro não entra no acervo."""


def ingerir(livro_id: int, forcar: bool = False) -> dict:
    print(f"\n=== livro {livro_id} ===")
    print("1/6 obtendo e parseando…")
    livro = obter_livro(livro_id)

    cobertura = livro.diagnostico.cobertura_texto
    print(f"    {livro.titulo} · cobertura {cobertura:.1%} · "
          f"confiança {livro.diagnostico.confianca:.2f}")
    if cobertura < config.COBERTURA_MINIMA and not forcar:
        for aviso in livro.diagnostico.avisos[:5]:
            print(f"    aviso: {aviso}")
        raise CoberturaInsuficiente(
            f"cobertura {cobertura:.1%} abaixo de {config.COBERTURA_MINIMA:.0%}. "
            f"use --forcar para ignorar."
        )

    print("2/6 fragmentando…")
    fragmentos = fragmentar(livro)
    indexaveis = sum(1 for f in fragmentos if f.indexavel)
    print(f"    {len(fragmentos)} fragmentos ({indexaveis} indexáveis)")

    print("3/6 gravando texto no Postgres…")
    gravados = gravar_texto.gravar(livro, fragmentos)
    gravar_texto.marcar_etapa(livro_id, "texto", "ok")

    print("4/6 vetorizando e gravando no Qdrant…")
    try:
        enviados = gravar_vetores.gravar(fragmentos)
        gravar_texto.marcar_etapa(livro_id, "vetores", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "vetores", "erro", str(erro))
        raise

    print("5/6 gravando grafo estrutural no Neo4j…")
    try:
        gravar_grafo.gravar(livro, fragmentos)
        gravar_texto.marcar_etapa(livro_id, "grafo", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "grafo", "erro", str(erro))
        raise

    print("6/6 extraindo conhecimento (spaCy+GLiNER+GLiREL, sem LLM)…")
    try:
        extrair_entidades.extrair(livro_id)
        gravar_texto.marcar_etapa(livro_id, "conhecimento", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "conhecimento", "erro", str(erro))
        raise

    gravar_texto.marcar_etapa(livro_id, "concluido", "ok")
    print(f"    concluído: {gravados} fragmentos · {enviados} vetores\n")
    return {"livro_id": livro_id, "titulo": livro.titulo,
            "fragmentos": gravados, "vetores": enviados}


def remover(livro_id: int) -> None:
    """Ordem inversa da escrita, para nunca sobrar órfão: Neo4j → Qdrant → Postgres."""
    gravar_grafo.remover(livro_id)
    gravar_vetores.remover(livro_id)
    gravar_texto.remover(livro_id)
```

- [ ] **Passo 2: Modificar `research/cli.py`**

Trocar a assinatura de chamada dentro de `_ingerir`:

```python
            modulo_ingerir.ingerir(livro_id, forcar=lidos.forcar,
                                    enriquecer=not lidos.sem_enriquecer)
```
por
```python
            modulo_ingerir.ingerir(livro_id, forcar=lidos.forcar)
```

Remover a linha da flag no parser de `ingerir` (dentro de `main`):

```python
    p.add_argument("--sem-enriquecer", action="store_true", dest="sem_enriquecer",
                   help="pula a etapa de enriquecimento por LLM (mais rápido, sem custo)")
```

(As linhas de `enriquecer`/`consolidar` sub-parsers e `_enriquecer`/`_consolidar`
funções continuam exatamente como estão — não mudam.)

- [ ] **Passo 3: Verificar o pipeline completo sem LLM**

**Sem LM Studio rodando** (confirma que o `ingerir` nunca depende de LLM):

```bash
python -m research ingerir 1656
```

Esperado: `1/6`...`6/6` + `concluído: ...`, sem nenhuma tentativa de rede para
LM Studio/OpenAI, sem a palavra "enriquecendo" (não existe mais nesse caminho).

```bash
docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT etapa, estado FROM ingestao WHERE livro_id=1656;"
```

Esperado: `concluido | ok`.

```bash
python -m research ingerir 1656 --forcar
```

Esperado: roda de novo sem erro (idempotente — `gravar_grafo`/`extrair_entidades`
usam `MERGE`/livro-razão append-only).

Confirmar que a flag antiga sumiu:

```bash
python -m research ingerir --help
```

Esperado: **sem** `--sem-enriquecer` na lista de opções.

- [ ] **Passo 4: Commit**

```bash
git add research/ingerir.py research/cli.py
git commit -m "refactor: desacopla LLM do ingerir, conhecimento gratis vira etapa obrigatoria"
```

---

## Tarefa 6: Consistência entre os três bancos

**Arquivos:**
- Modificar: `infra/cli.py`
- Modificar: `research/cli.py`

**Interfaces:**
- Consome: `comum.qdrant.cliente`, `comum.neo4j.driver`.
- Produz: `infra status` com contagem comparada Postgres × Qdrant × Neo4j;
  `research listar` com colunas `qd`/`neo` e etapa `parcial` quando divergem.

- [ ] **Passo 1: Substituir `infra/cli.py`**

```python
"""Comandos de infraestrutura: python -m infra <comando>"""
from __future__ import annotations

import argparse
import sys

from comum import config, neo4j, postgres, qdrant
from . import ciclo


def _status() -> int:
    problemas = 0
    for nome, ok, detalhe in ciclo.situacao():
        marca = "ok  " if ok else "FORA"
        print(f"  {marca}  {nome:9s}  {detalhe}")
        problemas += 0 if ok else 1

    if problemas == 0:
        with postgres.conectar() as conexao:
            livros = conexao.execute("SELECT count(*) FROM livro").fetchone()[0]
            fragmentos_pg = conexao.execute("SELECT count(*) FROM fragmento").fetchone()[0]
        fragmentos_qd = qdrant.cliente().count(
            collection_name=config.COLECAO_FRAGMENTOS
        ).count
        with neo4j.driver().session() as sessao:
            fragmentos_neo = sessao.run(
                "MATCH (f:Fragmento) RETURN count(f) AS n"
            ).single()["n"]

        print(f"\n  acervo: {livros} livros · {fragmentos_pg} fragmentos")
        if fragmentos_pg != fragmentos_qd or fragmentos_pg != fragmentos_neo:
            print(f"  ! divergência entre bancos: postgres={fragmentos_pg} "
                  f"qdrant={fragmentos_qd} neo4j={fragmentos_neo}")
            print("    rode:  python -m research listar   (mostra por livro)")
    else:
        print(f"\n  {problemas} serviço(s) fora. rode:  python -m infra start")
    return 1 if problemas else 0


def _reset() -> int:
    print("Isto APAGA todos os dados dos três bancos, sem volta.")
    if input('digite "APAGAR" para confirmar: ').strip() != "APAGAR":
        print("cancelado.")
        return 1
    ciclo.zerar()
    ciclo.subir()
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m infra", description="Infraestrutura do acervo semântico."
    )
    analisador.add_argument(
        "comando", choices=["start", "stop", "status", "reset"],
        help="start: sobe e provisiona · stop: derruba · status: saúde · reset: apaga tudo",
    )
    lidos = analisador.parse_args(argumentos)

    if lidos.comando == "start":
        ciclo.subir()
        return 0
    if lidos.comando == "stop":
        ciclo.derrubar()
        return 0
    if lidos.comando == "status":
        return _status()
    return _reset()


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Passo 2: Modificar `research/cli.py`**

Acrescentar aos imports do topo:

```python
from qdrant_client import models

from comum import config
from comum.neo4j import driver
from comum.qdrant import cliente
```

Substituir a função `_listar` inteira:

```python
def _listar() -> int:
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT l.id, l.titulo, l.cobertura, count(f.caminho) AS fragmentos,
                   coalesce(i.etapa, 'sem ingestão') AS etapa
              FROM livro l
              LEFT JOIN fragmento f ON f.livro_id = l.id
              LEFT JOIN ingestao  i ON i.livro_id = l.id
             GROUP BY l.id, l.titulo, l.cobertura, i.etapa
             ORDER BY l.id
            """
        ).fetchall()
    if not linhas:
        print("acervo vazio. rode:  python -m research descobrir \"<termo>\"")
        return 0

    print(f"\n {'id':>7}  {'título':40s} {'cob':>6s} {'pg':>6s} {'qd':>6s} "
          f"{'neo':>6s}  etapa")
    for livro_id, titulo, cobertura, fragmentos_pg, etapa in linhas:
        fragmentos_qd = cliente().count(
            collection_name=config.COLECAO_FRAGMENTOS,
            count_filter=models.Filter(must=[
                models.FieldCondition(key="livro_id", match=models.MatchValue(value=livro_id))
            ]),
        ).count
        with driver().session() as sessao:
            fragmentos_neo = sessao.run(
                "MATCH (f:Fragmento {livro_id: $id}) RETURN count(f) AS n", id=livro_id
            ).single()["n"]

        etapa_exibida = etapa
        if etapa == "concluido" and (fragmentos_pg != fragmentos_qd
                                      or fragmentos_pg != fragmentos_neo):
            etapa_exibida = "parcial"
        print(f" {livro_id:>7}  {titulo[:40]:40s} {cobertura or 0:>6.1%} "
              f"{fragmentos_pg:>6} {fragmentos_qd:>6} {fragmentos_neo:>6}  {etapa_exibida}")
    print()
    return 0
```

- [ ] **Passo 3: Verificar**

```bash
python -m infra status
```

Esperado: `acervo: N livros · M fragmentos`, sem linha de divergência (Postgres/
Qdrant/Neo4j batendo — Tarefa 5 já ingeriu o grafo dos livros de teste).

```bash
python -m research listar
```

Esperado: colunas `pg`/`qd`/`neo` com o mesmo número em cada linha, etapa
`concluido` para os livros já ingeridos com grafo.

Simular divergência de propósito:

```bash
docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (f:Fragmento {livro_id: 1656}) DETACH DELETE f"
python -m research listar
```

Esperado: a linha do livro 1656 mostra `neo` menor que `pg`/`qd` e etapa `parcial`.

```bash
python -m research ingerir 1656
python -m research listar
```

Esperado: `parcial` volta a `concluido`, três contagens batendo.

- [ ] **Passo 4: Commit**

```bash
git add infra/cli.py research/cli.py
git commit -m "feat: consistencia entre postgres, qdrant e neo4j em infra status e research listar"
```

---

## Tarefa 7: Busca — E5, grafo de entidades

**Arquivos:**
- Modificar: `search/preparar.py`
- Criar: `search/estrategias/grafo.py`
- Modificar: `search/buscar.py`

**Interfaces:**
- Consome: `comum.neo4j.driver`, `comum.qdrant.cliente`, `comum.bge.codificar_pergunta`,
  `research.fragmentar.slug`.
- Produz: `search.preparar.Consulta.ngramas: list[str]`;
  `search.estrategias.grafo.executar(consulta, filtros, limite) -> list[Resultado]`
  (mesma assinatura de `densa`/`esparsa`); `search.buscar.ESTRATEGIAS` com
  `"grafo"` registrada.

- [ ] **Passo 1: Substituir `search/preparar.py`**

```python
"""Pergunta → representações consultáveis. Sem LLM, tudo determinístico."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from qdrant_client import models

from comum.bge import codificar_pergunta
from comum.modelos import Filtros

_STOPWORDS = {
    "a", "o", "os", "as", "de", "da", "do", "das", "dos", "e", "em", "um", "uma",
    "para", "por", "com", "que", "se", "não", "é", "são", "the", "an", "of", "in",
    "on", "at", "to", "and", "is", "are", "for", "with", "that", "this", "it",
    "as", "by", "or", "be", "was", "were",
}


@dataclass
class Consulta:
    texto: str
    denso: list[float] = field(default_factory=list)
    esparso: dict[int, float] = field(default_factory=dict)
    ngramas: list[str] = field(default_factory=list)


def _ngramas(texto: str, tamanho_max: int = 3) -> list[str]:
    """1 a 3 palavras, sem stopword — candidatos a nome de entidade (E5)."""
    palavras = [p for p in re.findall(r"[\wÀ-ÿ]+", texto.lower()) if p not in _STOPWORDS]
    ngramas = []
    for tamanho in range(1, tamanho_max + 1):
        for inicio in range(len(palavras) - tamanho + 1):
            ngramas.append(" ".join(palavras[inicio:inicio + tamanho]))
    return ngramas


def preparar(pergunta: str) -> Consulta:
    """Um forward pass do BGE-M3 produz denso e esparso de uma vez."""
    denso, esparso = codificar_pergunta(pergunta)
    return Consulta(texto=pergunta, denso=denso, esparso=esparso,
                     ngramas=_ngramas(pergunta))


def filtro_qdrant(filtros: Filtros) -> models.Filter | None:
    """Filtro de payload — aplicado ANTES da busca vetorial, não depois."""
    condicoes: list[models.FieldCondition] = []
    if filtros.livros:
        condicoes.append(models.FieldCondition(
            key="livro_id", match=models.MatchAny(any=filtros.livros)))
    if filtros.autores:
        condicoes.append(models.FieldCondition(
            key="autores", match=models.MatchAny(any=filtros.autores)))
    if filtros.idioma:
        condicoes.append(models.FieldCondition(
            key="idioma", match=models.MatchValue(value=filtros.idioma)))
    if filtros.papel:
        condicoes.append(models.FieldCondition(
            key="papel", match=models.MatchValue(value=filtros.papel)))
    if filtros.voz:
        condicoes.append(models.FieldCondition(
            key="voz", match=models.MatchValue(value=filtros.voz)))
    return models.Filter(must=condicoes) if condicoes else None
```

- [ ] **Passo 2: Criar `search/estrategias/grafo.py`**

```python
"""E5 — grafo de entidades. Multi-hop: entidade → relação → fragmentos de origem.

Entrada determinística, sem LLM (§9 da spec mestre): casa n-gramas da pergunta
contra Entidade.nome_canonico/aliases; se falhar, similaridade do vetor denso
do nome na coleção `entidades` (>0,92). Não conhece nenhuma outra estratégia,
nem se a Entidade veio da extração grátis ou do LLM.
"""
from __future__ import annotations

from comum import config
from comum.bge import codificar_pergunta
from comum.modelos import Filtros, Resultado
from comum.neo4j import driver
from comum.qdrant import cliente
from research.fragmentar import slug
from ..preparar import Consulta

NOME = "grafo"
_LIMIAR_SIMILARIDADE = 0.92


def _casar_por_nome(ngramas: list[str]) -> str | None:
    normalizados = list({slug(n) for n in ngramas if n})
    if not normalizados:
        return None
    with driver().session() as sessao:
        registro = sessao.run(
            "MATCH (e:Entidade) "
            "WHERE toLower(e.nome_canonico) IN $normalizados "
            "   OR any(alias IN coalesce(e.aliases, []) WHERE toLower(alias) IN $normalizados) "
            "RETURN e.chave AS chave LIMIT 1",
            normalizados=normalizados,
        ).single()
    return registro["chave"] if registro else None


def _casar_por_similaridade(pergunta: str) -> str | None:
    denso, _ = codificar_pergunta(pergunta)
    achados = cliente().query_points(
        collection_name=config.COLECAO_ENTIDADES, query=denso, using="denso", limit=1,
    ).points
    if achados and achados[0].score > _LIMIAR_SIMILARIDADE:
        return achados[0].payload["chave"]
    return None


def executar(consulta: Consulta, filtros: Filtros, limite: int = 60) -> list[Resultado]:
    chave = _casar_por_nome(consulta.ngramas) or _casar_por_similaridade(consulta.texto)
    if not chave:
        return []

    with driver().session() as sessao:
        registros = sessao.run(
            """
            MATCH (e:Entidade {chave: $chave})<-[m:MENCIONA]-(f:Fragmento)
            RETURN f.livro_id AS livro_id, f.caminho AS caminho, m.peso AS peso
            UNION
            MATCH (e:Entidade {chave: $chave})-[:RELACIONA]-(:Entidade)<-[m:MENCIONA]-(f:Fragmento)
            RETURN f.livro_id AS livro_id, f.caminho AS caminho, m.peso AS peso
            """,
            chave=chave,
        ).data()

    if filtros.livros:
        registros = [r for r in registros if r["livro_id"] in filtros.livros]
    registros.sort(key=lambda r: r["peso"] or 0.0, reverse=True)

    return [
        Resultado(livro_id=r["livro_id"], caminho=r["caminho"],
                  score=float(r["peso"] or 0.5), estrategia=NOME)
        for r in registros[:limite]
    ]
```

- [ ] **Passo 3: Modificar `search/buscar.py`**

Trocar a linha de import das estratégias:

```python
from .estrategias import densa, esparsa
```
por
```python
from .estrategias import densa, esparsa, grafo
```

Trocar o dicionário `ESTRATEGIAS`:

```python
ESTRATEGIAS = {densa.NOME: densa, esparsa.NOME: esparsa}
```
por
```python
ESTRATEGIAS = {densa.NOME: densa, esparsa.NOME: esparsa, grafo.NOME: grafo}
```

- [ ] **Passo 4: Verificar**

```bash
python -c "from search.preparar import preparar; c = preparar('o que Sócrates disse sobre a justiça?'); print(c.ngramas[:10])"
```

Esperado: lista de n-gramas sem stopwords, incluindo `"sócrates"` e `"justiça"`.

```bash
python -m search "sócrates" --explicar --top 3
```

Esperado (assumindo que a Tarefa 4 já consolidou entidade `socrates` no 1656):
pelo menos uma passagem com `grafo` na lista de estratégias, e no bloco
`--explicar` uma linha `grafo   score bruto ...`.

Se nenhuma entidade tiver sido consolidada ainda, o esperado é `0 passagens com
estratégia grafo` e um aviso — **não** um erro/exceção:

```bash
python -m search "isto não deveria achar nada no grafo"
```

- [ ] **Passo 5: Commit**

```bash
git add search/preparar.py search/estrategias/grafo.py search/buscar.py
git commit -m "feat: E5 grafo de entidades na busca"
```

---

## Tarefa 8: Busca — E7, vizinhança

**Arquivos:**
- Criar: `search/vizinhanca.py`
- Modificar: `search/buscar.py`
- Modificar: `search/apresentar.py`
- Modificar: `search/serializar.py`

**Interfaces:**
- Consome: `comum.postgres.conectar`, `comum.modelos.Fragmento`/`Passagem`.
- Produz: `search.vizinhanca.expandir(passagens: list[Passagem]) -> None`
  (preenche `passagem.vizinhos`/`passagem.notas` no lugar, só para o top-3).

- [ ] **Passo 1: Criar `search/vizinhanca.py`**

```python
"""E7 — expansão de contexto: vizinhos por ordem_global e notas citadas.

Como E3 (rerank) fica fora do escopo deste sub-projeto, "top" aqui é direto
pós-fusão RRF, não pós-rerank (desvio documentado na spec do sub-projeto).
Sidenotes já vêm inline em `Fragmento.marcas` — não precisam de consulta extra.
O título da divisão-pai já está em `Fragmento.trilha` — idem.
"""
from __future__ import annotations

from comum.modelos import Fragmento, Passagem
from comum.postgres import conectar

_JANELA = 1

_COLUNAS = (
    "livro_id, caminho, caminho_divisao, obra_chave, ordem_global, trilha, "
    "titulo_divisao, texto, tipo, papel, voz, idioma, config_fts, autores, ano, "
    "n_palavras, pagina, ancora, confianca, divisao_sintetica, estrutura, marcas"
)


def _linha_para_fragmento(linha: tuple) -> Fragmento:
    return Fragmento(
        livro_id=linha[0], caminho=linha[1], caminho_divisao=linha[2],
        obra_chave=linha[3], ordem_global=linha[4], trilha=linha[5],
        titulo_divisao=linha[6], texto=linha[7], texto_indexado="",
        tipo=linha[8], papel=linha[9], voz=linha[10], idioma=linha[11],
        config_fts=linha[12], autores=linha[13] or [], ano=linha[14],
        n_palavras=linha[15], pagina=linha[16], ancora=linha[17],
        confianca=linha[18] or 0.0, divisao_sintetica=linha[19],
        estrutura=linha[20] or {}, marcas=linha[21] or [],
    )


def _carregar_vizinhos(cursor, livro_id: int, ordem_global: int) -> list[Fragmento]:
    cursor.execute(
        f"""
        SELECT {_COLUNAS} FROM fragmento
         WHERE livro_id = %s AND ordem_global BETWEEN %s AND %s AND ordem_global != %s
         ORDER BY ordem_global
        """,
        (livro_id, ordem_global - _JANELA, ordem_global + _JANELA, ordem_global),
    )
    return [_linha_para_fragmento(linha) for linha in cursor.fetchall()]


def _notas_do_fragmento(cursor, livro_id: int, fragmento: Fragmento) -> list[dict]:
    ids_nota = [m["valor"] for m in fragmento.marcas if m.get("tipo") == "nota"]
    if not ids_nota:
        return []
    cursor.execute(
        "SELECT id_nota, rotulo, texto FROM nota WHERE livro_id = %s AND id_nota = ANY(%s)",
        (livro_id, ids_nota),
    )
    return [{"rotulo": r[1], "texto": r[2]} for r in cursor.fetchall()]


def expandir(passagens: list[Passagem]) -> None:
    """Preenche `passagem.vizinhos` e `passagem.notas` no lugar, só para o top-3."""
    if not passagens:
        return
    with conectar() as conexao:
        with conexao.cursor() as cursor:
            for passagem in passagens[:3]:
                f = passagem.fragmento
                passagem.vizinhos = _carregar_vizinhos(cursor, f.livro_id, f.ordem_global)
                passagem.notas = _notas_do_fragmento(cursor, f.livro_id, f)
```

- [ ] **Passo 2: Modificar `search/buscar.py`**

Acrescentar ao import:

```python
from . import vizinhanca
```

Chamar `vizinhanca.expandir(passagens)` logo antes do `return` de `buscar`:

```python
    vizinhanca.expandir(passagens)
    return passagens, candidatos, avisos
```

- [ ] **Passo 3: Modificar `search/apresentar.py`**

Acrescentar, depois do bloco `if explicar:` e antes de
`print(f"└ {passagem.url}\n")`:

```python
        if passagem.notas:
            for nota in passagem.notas:
                print(f"│ nota [{nota['rotulo']}]: {_cortar(nota['texto'], 30)}")
        if passagem.vizinhos:
            print(f"│ {len(passagem.vizinhos)} fragmento(s) vizinho(s) — ver --json")
```

- [ ] **Passo 4: Modificar `search/serializar.py`**

Acrescentar `"notas"` e `"vizinhos"` ao dict de cada passagem:

```python
            {
                "score": p.score,
                "estrategias": p.estrategias,
                "scores_por_estrategia": p.scores_por_estrategia,
                "titulo_livro": p.titulo_livro,
                "autores": p.autores_nomes,
                "url": p.url,
                "fragmento": asdict(p.fragmento),
                "notas": p.notas,
                "vizinhos": [asdict(v) for v in p.vizinhos],
            }
```

- [ ] **Passo 5: Verificar**

```bash
python -m search "the nature of the soul" --top 3
```

Esperado: até 3 passagens; para as que tiverem nota de rodapé próxima, uma
linha `nota [X]: ...` aparece.

```bash
python -m search "the nature of the soul" --json | python -m json.tool | head -60
```

Esperado: cada passagem no JSON tem `notas` (lista, pode ser vazia) e
`vizinhos` (lista de `Fragmento`, 0-2 itens — só as 3 primeiras passagens têm
vizinhos preenchidos).

```bash
docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT ordem_global FROM fragmento WHERE livro_id=1656 ORDER BY ordem_global LIMIT 5;"
```

Comparar com os `ordem_global` dos vizinhos retornados na passagem
correspondente — confirma que são mesmo os fragmentos adjacentes.

- [ ] **Passo 6: Commit**

```bash
git add search/vizinhanca.py search/buscar.py search/apresentar.py search/serializar.py
git commit -m "feat: E7 vizinhanca - fragmentos adjacentes e notas na apresentacao e no json"
```

---

## Verificação final do plano

Depois da Tarefa 8, rodar em sequência (**sem LM Studio** — confirma que o
acervo inteiro funciona sem LLM; LM Studio só entra se alguém rodar
`research enriquecer` manualmente):

1. `python -m infra status` — três bancos `ok`, contagens batendo.
2. `python -m research listar` — todos os livros `concluido` (não `parcial`),
   colunas `pg`/`qd`/`neo` iguais.
3. `python -m search "sócrates" --explicar --top 5` — pelo menos uma passagem
   com `grafo` na composição, se houver entidade consolidada com esse nome.
4. `python -m search "o que é justiça?" --top 3` — passagens com
   `notas`/vizinhos quando aplicável, sem erro mesmo que E5 devolva vazio.
5. `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (n) RETURN labels(n)[0] AS rotulo, count(*) ORDER BY rotulo"`
   — confirma nós de todos os rótulos esperados (`Livro`, `Autor`, `Assunto`,
   `Divisao`, `Fragmento`, `Nota`, `Entidade`) presentes e com contagem > 0
   (exceto `Assunto`, que pode ficar vazio — não bloqueante).
6. (Opcional, com LM Studio ligado) `python -m research enriquecer 1656` — passe
   adicional por cima da extração grátis; reconferir passo 5 e ver o peso das
   entidades concordantes subir (`docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (e:Entidade) RETURN e.nome_canonico, e.peso, e.concordancia ORDER BY e.peso DESC LIMIT 5"`).
