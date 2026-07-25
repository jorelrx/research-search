# Acervo Semântico — Plano 2: grafo estrutural e conhecimento (Neo4j) — Plano de Implementação

> **Para trabalhadores agênticos:** SUB-SKILL OBRIGATÓRIA: use `superpowers:subagent-driven-development` (recomendado) ou `superpowers:executing-plans` para implementar tarefa a tarefa. Os passos usam checkbox (`- [ ]`) para acompanhamento.

**Objetivo:** Povoar o Neo4j (hoje vazio) com o grafo estrutural do V5 e a camada de conhecimento consolidado a partir de enriquecimento por LLM, e ligar isso à busca via E5 (grafo de entidades) e E7 (vizinhança).

**Arquitetura:** Continua sobre `research` (escreve) / `search` (lê) / `comum` (compartilhado) da fundação. `research/gravar_grafo.py` escreve a Camada 1 (determinística, sem LLM) no ingest. `research/enriquecer.py` chama um `Provedor` de LLM (`comum/llm.py`, local via LM Studio ou OpenAI real) por janelas de fragmentos, grava asserções append-only em Postgres (`assercao`, livro-razão). `research/consolidar.py` deriva `Entidade`/`MENCIONA`/`RELACIONA` no Neo4j a partir das asserções, sem gastar token, com fórmula noisy-OR. `search/estrategias/grafo.py` (E5) e `search/vizinhanca.py` (E7) leem esse grafo.

**Tech Stack:** Python 3.11+, Neo4j 5 (já provisionado), `openai` (cliente genérico — fala tanto com LM Studio quanto com a API OpenAI real), psycopg 3, qdrant-client.

**Spec:** [`docs/superpowers/specs/2026-07-25-acervo-grafo-neo4j-design.md`](../specs/2026-07-25-acervo-grafo-neo4j-design.md) (sub-projeto) + [`docs/superpowers/specs/2026-07-25-acervo-semantico-design.md`](../specs/2026-07-25-acervo-semantico-design.md) §6.3/§7/§8/§9 (spec mestre — modelo de dados e regras detalhadas)

## Restrições globais

- **Sem testes automatizados.** Mesma decisão da fundação. Cada tarefa termina com um **comando de verificação real** cuja saída esperada está escrita no passo. Não criar `tests/`, `pytest`, `unittest` nem fixtures.
- **Português em todo identificador, docstring, texto de CLI e prompt de sistema do LLM.** Mesma exceção da fundação: só os nomes dos pacotes `research`/`search`/`infra`.
- **Imports cruzados explícitos por nome.** Nunca `import *`.
- **`gutendex_pro/` é imutável.** Nenhuma tarefa altera arquivo dentro dele (só importa `sem_acento`, `LivroV5`, `Divisao`, já usados na fundação).
- **Ordem de dependência acíclica:** `comum` não importa de `infra`/`research`/`search`. `research` e `search` não importam um do outro.
- **Todos os comandos rodam a partir da raiz do repositório** (`c:\dev\research`).
- **`search` nunca escreve no acervo.**
- **Postgres, Qdrant e Neo4j já estão no ar** (containers `acervo-postgres`/`acervo-qdrant`/`acervo-neo4j`, deixados rodando pela fundação). Tabelas `enriquecimento`/`enriquecimento_janela`/`assercao` e coleções Qdrant `divisoes`/`entidades` já existem, vazias.
- **Escopo deste plano exclui:** E4 lexical, E6 estrutural, E3 rerank, subcomandos `procedencia`/`lacunas`/`reindexar`. Ver spec do sub-projeto §2.
- **`research enriquecer` precisa de um provedor de LLM respondendo.** Default: LM Studio local em `http://localhost:1234/v1` com um modelo carregado (ex. `qwen/qwen3.5-9b`). Para usar a OpenAI real, o usuário troca `LLM_PROVEDOR=openai` + `LLM_MODELO` + `LLM_API_KEY` no `.env` — nenhum código muda.
- Commits frequentes, um por tarefa no mínimo, mensagem em português com prefixo convencional (`feat:`, `chore:`, `docs:`).

---

## Estrutura de arquivos deste plano

| Arquivo | Responsabilidade |
|---|---|
| `comum/config.py` | Modificado: variáveis de LLM, `NIVEL_MODELO`, `JANELA_EXTRACAO`, `TOKENS_SAIDA_MAX` |
| `comum/llm.py` | Novo: `Provedor`, cliente compatível OpenAI (local e real), `nivel_do_modelo` |
| `infra/colecoes.py` | Modificado: índice de payload `tipo` na coleção `entidades` |
| `research/gravar_grafo.py` | Novo: Camada 1 estrutural → Neo4j |
| `research/enriquecer.py` | Novo: janelas → LLM → `assercao[]` |
| `research/consolidar.py` | Novo: `assercao[]` → `Entidade`/`MENCIONA`/`RELACIONA` no Neo4j |
| `research/ingerir.py` | Modificado: passos `grafo` e `conhecimento`, `remover()` em ordem inversa completa |
| `research/cli.py` | Modificado: `enriquecer`, `consolidar`, `--sem-enriquecer`, `listar` com 3 contagens |
| `infra/cli.py` | Modificado: `status` compara contagens Postgres × Qdrant × Neo4j |
| `search/preparar.py` | Modificado: `Consulta.ngramas` |
| `search/estrategias/grafo.py` | Novo: E5 |
| `search/vizinhanca.py` | Novo: E7 |
| `search/buscar.py` | Modificado: registra E5, chama E7 |
| `search/apresentar.py` | Modificado: imprime notas |
| `search/serializar.py` | Modificado: `--json` inclui notas/vizinhos |

---

## Tarefa 1: Configuração e Provedor de LLM

**Arquivos:**
- Modificar: `comum/config.py`
- Criar: `comum/llm.py`
- Modificar: `infra/colecoes.py`

**Interfaces:**
- Consome: nada novo (usa `openai` já presente em `requirements.txt` desde a fundação).
- Produz:
  - `comum.config`: `LLM_PROVEDOR: str`, `LLM_MODELO: str`, `LLM_BASE_URL: str`, `LLM_API_KEY: str`, `LLM_TIMEOUT: int`, `JANELA_EXTRACAO: int`, `TOKENS_SAIDA_MAX: int`, `NIVEL_MODELO: dict[str, tuple[float, str]]`, `NIVEL_PADRAO: tuple[float, str]`.
  - `comum.llm.Provedor` (protocolo com `estruturar(sistema: str, mensagem: str, esquema: dict) -> dict`).
  - `comum.llm.obter_provedor() -> Provedor`.
  - `comum.llm.nivel_do_modelo() -> tuple[float, str]`.

- [ ] **Passo 1: Acrescentar a `comum/config.py`**

Acrescentar ao final do arquivo (depois de `config_fts_de`):

```python

# ---- LLM (enriquecimento) --------------------------------------------------
LLM_PROVEDOR = _texto("LLM_PROVEDOR", "local")
LLM_MODELO = _texto("LLM_MODELO", "qwen/qwen3.5-9b")
LLM_BASE_URL = _texto("LLM_BASE_URL", "http://localhost:1234/v1")
LLM_API_KEY = _texto("LLM_API_KEY", "lm-studio")
LLM_TIMEOUT = _inteiro("LLM_TIMEOUT", 120)
JANELA_EXTRACAO = _inteiro("JANELA_EXTRACAO", 3000)
TOKENS_SAIDA_MAX = _inteiro("TOKENS_SAIDA_MAX", 1500)

NIVEL_MODELO: dict[str, tuple[float, str]] = {
    "local:qwen/qwen3.5-9b": (0.40, "baixo"),
    "openai:gpt-4o-mini":    (0.60, "medio"),
    "openai:gpt-4o":         (0.85, "alto"),
}
NIVEL_PADRAO: tuple[float, str] = (0.50, "medio")
```

- [ ] **Passo 2: Criar `comum/llm.py`**

```python
"""Provedor de LLM: um método só, `estruturar`. `search` nunca importa isto.

LM Studio e a OpenAI real falam a mesma API (Chat Completions + JSON Schema
estrito) — por isso um cliente só serve os dois, trocando base_url/chave.
"""
from __future__ import annotations

import json
from typing import Protocol

from openai import OpenAI

from . import config


class Provedor(Protocol):
    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict: ...


class _ClienteCompativel:
    def __init__(self, modelo: str, base_url: str | None, api_key: str, timeout: int):
        self._modelo = modelo
        self._cliente = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict:
        resposta = self._cliente.chat.completions.create(
            model=self._modelo,
            messages=[{"role": "system", "content": sistema},
                      {"role": "user", "content": mensagem}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "extracao", "strict": True, "schema": esquema},
            },
            max_tokens=config.TOKENS_SAIDA_MAX,
            timeout=config.LLM_TIMEOUT,
        )
        return json.loads(resposta.choices[0].message.content)


def obter_provedor() -> Provedor:
    """Lê `LLM_PROVEDOR` do .env. 'local' (default) fala com LM Studio; 'openai' com a API real."""
    if config.LLM_PROVEDOR == "openai":
        return _ClienteCompativel(config.LLM_MODELO, None, config.LLM_API_KEY, config.LLM_TIMEOUT)
    return _ClienteCompativel(config.LLM_MODELO, config.LLM_BASE_URL,
                               config.LLM_API_KEY, config.LLM_TIMEOUT)


def nivel_do_modelo() -> tuple[float, str]:
    """(nível, rótulo) do modelo configurado — cai em NIVEL_PADRAO se não catalogado."""
    chave = f"{config.LLM_PROVEDOR}:{config.LLM_MODELO}"
    return config.NIVEL_MODELO.get(chave, config.NIVEL_PADRAO)
```

- [ ] **Passo 3: Modificar `infra/colecoes.py`**

Acrescentar ao final da função `criar_colecoes`, antes do `return criadas` (garante o índice mesmo em coleção já existente — `create_payload_index` é idempotente):

```python
    qd.create_payload_index(
        config.COLECAO_ENTIDADES, "tipo", field_schema=models.PayloadSchemaType.KEYWORD
    )

    return criadas
```

- [ ] **Passo 4: Verificar configuração**

Rodar: `python -c "from comum import config; print(config.LLM_PROVEDOR, config.LLM_MODELO, config.NIVEL_MODELO)"`
Esperado: `local qwen/qwen3.5-9b {'local:qwen/qwen3.5-9b': (0.4, 'baixo'), ...}`

Rodar: `python -m infra start`
Esperado: `criadas: nenhuma (já existiam)` (idempotente) e sem erro — confirma que o índice `tipo` foi criado na coleção `entidades` sem quebrar nada.

Rodar (**pré-requisito: LM Studio aberto, servidor local ligado, modelo `qwen/qwen3.5-9b` carregado**):

```bash
python -c "
from comum.llm import obter_provedor
p = obter_provedor()
esquema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}},
           'required': ['ok'], 'additionalProperties': False}
print(p.estruturar('Responda sempre em JSON.', 'Responda ok=true.', esquema))
"
```

Esperado: `{'ok': True}` (ou equivalente). Se o LM Studio não estiver rodando, anotar isso e prosseguir — as tarefas seguintes dependem dele, mas a configuração em si está correta.

- [ ] **Passo 5: Commit**

```bash
git add comum/config.py comum/llm.py infra/colecoes.py
git commit -m "feat: configuracao e provedor de LLM (local LM Studio e OpenAI real)"
```

---

## Tarefa 2: Camada 1 — grafo estrutural no Neo4j

**Arquivos:**
- Criar: `research/gravar_grafo.py`
- Modificar: `research/ingerir.py`

**Interfaces:**
- Consome: `comum.neo4j.driver`, `comum.modelos.Fragmento`, `research.fragmentar.slug`, `research.fragmentar.obra_chave_de`, `gutendex_pro.modelos_v5.LivroV5`/`Divisao`.
- Produz:
  - `research.gravar_grafo.gravar(livro: LivroV5, fragmentos: list[Fragmento]) -> None`
  - `research.gravar_grafo.remover(livro_id: int) -> None`

- [ ] **Passo 1: Criar `research/gravar_grafo.py`**

```python
"""LivroV5 + Fragmento[] → Neo4j. Camada 1: estrutural, determinística, sem LLM."""
from __future__ import annotations

from gutendex_pro.modelos_v5 import Divisao, LivroV5

from comum.modelos import Fragmento
from comum.neo4j import driver
from .fragmentar import obra_chave_de, slug


def _gravar_livro_autores_assuntos(tx, livro: LivroV5) -> None:
    tx.run(
        "MERGE (l:Livro {id: $id}) "
        "SET l.titulo = $titulo, l.obra_chave = $obra_chave, l.ano = $ano, "
        "    l.idiomas = $idiomas",
        id=livro.id, titulo=livro.titulo, obra_chave=obra_chave_de(livro),
        ano=livro.ano_publicacao, idiomas=livro.idiomas,
    )
    for pessoa in livro.autores:
        tx.run(
            "MERGE (a:Autor {slug: $slug}) "
            "SET a.nome = $nome, a.ano_nascimento = $nasc, a.ano_morte = $morte "
            "WITH a MATCH (l:Livro {id: $id}) "
            "MERGE (a)-[:ESCREVEU]->(l)",
            slug=slug(pessoa.nome), nome=pessoa.nome,
            nasc=pessoa.ano_nascimento, morte=pessoa.ano_morte, id=livro.id,
        )
    for pessoa in livro.tradutores:
        tx.run(
            "MERGE (a:Autor {slug: $slug}) "
            "SET a.nome = $nome, a.ano_nascimento = $nasc, a.ano_morte = $morte "
            "WITH a MATCH (l:Livro {id: $id}) "
            "MERGE (a)-[:TRADUZIU]->(l)",
            slug=slug(pessoa.nome), nome=pessoa.nome,
            nasc=pessoa.ano_nascimento, morte=pessoa.ano_morte, id=livro.id,
        )
    for assunto in livro.assuntos:
        tx.run(
            "MERGE (s:Assunto {nome: $nome}) "
            "WITH s MATCH (l:Livro {id: $id}) "
            "MERGE (l)-[:TRATA_DE]->(s)",
            nome=assunto, id=livro.id,
        )


def _gravar_divisoes(tx, livro: LivroV5) -> None:
    def descer(divisao: Divisao, pai: Divisao | None) -> None:
        chave = f"{livro.id}:{divisao.caminho}"
        tx.run(
            "MERGE (d:Divisao {chave: $chave}) "
            "SET d.livro_id = $livro_id, d.caminho = $caminho, d.titulo = $titulo, "
            "    d.tipo = $tipo, d.papel = $papel, d.profundidade = $profundidade",
            chave=chave, livro_id=livro.id, caminho=divisao.caminho,
            titulo=divisao.titulo or divisao.rotulo, tipo=divisao.tipo,
            papel=divisao.papel, profundidade=divisao.profundidade,
        )
        if pai is None:
            tx.run(
                "MATCH (l:Livro {id: $id}), (d:Divisao {chave: $chave}) "
                "MERGE (l)-[:TEM_DIVISAO]->(d)",
                id=livro.id, chave=chave,
            )
        else:
            tx.run(
                "MATCH (p:Divisao {chave: $pai}), (d:Divisao {chave: $chave}) "
                "MERGE (p)-[:TEM_FILHA]->(d)",
                pai=f"{livro.id}:{pai.caminho}", chave=chave,
            )
        for filha in divisao.filhos:
            descer(filha, divisao)

    for raiz in livro.divisoes:
        descer(raiz, None)


def _gravar_fragmentos(tx, fragmentos: list[Fragmento]) -> None:
    anterior: str | None = None
    for fragmento in fragmentos:
        tx.run(
            "MERGE (f:Fragmento {chave: $chave}) "
            "SET f.livro_id = $livro_id, f.caminho = $caminho, "
            "    f.ordem_global = $ordem_global "
            "WITH f MATCH (d:Divisao {chave: $div_chave}) "
            "MERGE (d)-[:CONTEM]->(f)",
            chave=fragmento.chave, livro_id=fragmento.livro_id,
            caminho=fragmento.caminho, ordem_global=fragmento.ordem_global,
            div_chave=f"{fragmento.livro_id}:{fragmento.caminho_divisao}",
        )
        if anterior is not None:
            tx.run(
                "MATCH (a:Fragmento {chave: $anterior}), (b:Fragmento {chave: $atual}) "
                "MERGE (a)-[:PROXIMO]->(b)",
                anterior=anterior, atual=fragmento.chave,
            )
        anterior = fragmento.chave


def _gravar_notas(tx, livro: LivroV5) -> None:
    for nota in livro.notas_rodape:
        id_nota = nota.id or nota.ancora or nota.caminho
        chave = f"{livro.id}:{id_nota}"
        tx.run(
            "MERGE (n:Nota {chave: $chave}) SET n.rotulo = $rotulo",
            chave=chave, rotulo=nota.rotulo,
        )
        for caminho_ref in nota.referencias:
            tx.run(
                "MATCH (f:Fragmento {chave: $f_chave}) "
                "MERGE (n:Nota {chave: $n_chave}) "
                "MERGE (f)-[:CITA]->(n)",
                f_chave=f"{livro.id}:{caminho_ref}", n_chave=chave,
            )


def gravar(livro: LivroV5, fragmentos: list[Fragmento]) -> None:
    """MERGE em tudo — reingerir não duplica nó nem relação."""
    with driver().session() as sessao:
        sessao.execute_write(_gravar_livro_autores_assuntos, livro)
        sessao.execute_write(_gravar_divisoes, livro)
        sessao.execute_write(_gravar_fragmentos, fragmentos)
        sessao.execute_write(_gravar_notas, livro)


def remover(livro_id: int) -> None:
    """Apaga Livro/Divisao/Fragmento/Nota do livro. Autor/Assunto sobrevivem
    se outro livro ainda referencia (nunca são apagados aqui)."""
    with driver().session() as sessao:
        sessao.run("MATCH (f:Fragmento {livro_id: $id}) DETACH DELETE f", id=livro_id)
        sessao.run("MATCH (d:Divisao {livro_id: $id}) DETACH DELETE d", id=livro_id)
        sessao.run(
            "MATCH (n:Nota) WHERE n.chave STARTS WITH $prefixo DETACH DELETE n",
            prefixo=f"{livro_id}:",
        )
        sessao.run("MATCH (l:Livro {id: $id}) DETACH DELETE l", id=livro_id)
```

- [ ] **Passo 2: Modificar `research/ingerir.py`**

Substituir o conteúdo inteiro por:

```python
"""Orquestra o pipeline de ingestão. Cada etapa grava seu progresso antes da seguinte."""
from __future__ import annotations

from comum import config
from . import gravar_grafo, gravar_texto, gravar_vetores
from .fonte import obter_livro
from .fragmentar import fragmentar


class CoberturaInsuficiente(RuntimeError):
    """O parser perdeu conteúdo demais — livro não entra no acervo."""


def ingerir(livro_id: int, forcar: bool = False) -> dict:
    print(f"\n=== livro {livro_id} ===")
    print("1/5 obtendo e parseando…")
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

    print("2/5 fragmentando…")
    fragmentos = fragmentar(livro)
    indexaveis = sum(1 for f in fragmentos if f.indexavel)
    print(f"    {len(fragmentos)} fragmentos ({indexaveis} indexáveis)")

    print("3/5 gravando texto no Postgres…")
    gravados = gravar_texto.gravar(livro, fragmentos)
    gravar_texto.marcar_etapa(livro_id, "texto", "ok")

    print("4/5 vetorizando e gravando no Qdrant…")
    try:
        enviados = gravar_vetores.gravar(fragmentos)
        gravar_texto.marcar_etapa(livro_id, "vetores", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "vetores", "erro", str(erro))
        raise

    print("5/5 gravando grafo estrutural no Neo4j…")
    try:
        gravar_grafo.gravar(livro, fragmentos)
        gravar_texto.marcar_etapa(livro_id, "grafo", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "grafo", "erro", str(erro))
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

(A Tarefa 5 estende este arquivo de novo, acrescentando a etapa de enriquecimento.)

- [ ] **Passo 3: Verificar com um livro já no acervo**

Rodar: `python -m research ingerir 1656`
Esperado: chega até `5/5 gravando grafo estrutural no Neo4j…` e `concluído: ...` sem erro.

Rodar: `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (l:Livro {id: 1656}) RETURN l.titulo, l.obra_chave"`
Esperado: uma linha com o título do livro 1656 (Apology).

Rodar: `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (:Livro {id:1656})-[:TEM_DIVISAO]->(:Divisao)-[:CONTEM]->(f:Fragmento) RETURN count(f)"`
Esperado: contagem igual à de fragmentos do livro 1656 no Postgres (`docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT count(*) FROM fragmento WHERE livro_id=1656;"`).

Rodar: `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (:Fragmento {livro_id:1656})-[:PROXIMO]->(:Fragmento) RETURN count(*)"`
Esperado: N-1, onde N é o número de fragmentos (uma cadeia contínua).

Rodar: `python -m research ingerir 1656` de novo.
Esperado: mesmas contagens acima (idempotente, `MERGE` não duplica).

- [ ] **Passo 4: Commit**

```bash
git add research/gravar_grafo.py research/ingerir.py
git commit -m "feat: grafo estrutural no Neo4j (camada 1) no pipeline de ingestao"
```

---

## Tarefa 3: Enriquecimento — janelas, LLM, resolução de entidade, asserções

**Arquivos:**
- Criar: `research/enriquecer.py`

**Interfaces:**
- Consome: `comum.config`, `comum.llm.obter_provedor`, `comum.llm.nivel_do_modelo`, `comum.bge.codificar_pergunta`, `comum.bge.ponto_id`, `comum.postgres.conectar`, `comum.qdrant.cliente`, `research.fragmentar.slug`, `research.consolidar.consolidar` (Tarefa 4).
- Produz: `research.enriquecer.enriquecer(livro_id: int) -> dict` (com chaves `livro_id`, `janelas`, `ok`, `erro`).

- [ ] **Passo 1: Criar `research/enriquecer.py`**

```python
"""Janelas de fragmentos → LLM → assercao[] (append-only). Sem retry, sem backoff.

Livro-razão, não cache: toda afirmação que o modelo faz fica gravada para sempre,
com a assinatura de quem a fez. Erro numa janela não trava as outras — a próxima
chamada de `research enriquecer <id>` reprocessa só o que não ficou 'ok'.
"""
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

_ESQUEMA_EXTRACAO = {
    "type": "object",
    "properties": {
        "mencoes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nome": {"type": "string"},
                    "tipo": {"type": "string",
                             "enum": ["pessoa", "conceito", "lugar", "obra", "escola"]},
                    "origem_caminho": {"type": "string"},
                    "confianca": {"type": "number"},
                },
                "required": ["nome", "tipo", "origem_caminho", "confianca"],
                "additionalProperties": False,
            },
        },
        "relacoes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sujeito": {"type": "string"},
                    "verbo": {"type": "string",
                              "enum": ["DEFINE", "CRITICA", "CITA", "INFLUENCIA",
                                       "OPOE", "EXEMPLIFICA"]},
                    "objeto": {"type": "string"},
                    "origem_caminho": {"type": "string"},
                    "confianca": {"type": "number"},
                },
                "required": ["sujeito", "verbo", "objeto", "origem_caminho", "confianca"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["mencoes", "relacoes"],
    "additionalProperties": False,
}

_SISTEMA = (
    "Você extrai entidades e relações de um trecho de livro para um grafo de "
    "conhecimento filosófico/literário. Tipos de entidade: pessoa, conceito, lugar, "
    "obra, escola. Verbos de relação: DEFINE, CRITICA, CITA, INFLUENCIA, OPOE, "
    "EXEMPLIFICA. Toda menção e toda relação DEVEM apontar, em origem_caminho, "
    "exatamente um dos caminhos entre colchetes no texto que sustenta a afirmação — "
    "nunca invente um caminho que não apareça no texto. Se o trecho não sustenta "
    "nenhuma afirmação clara, devolva listas vazias. Responda só com o JSON do schema."
)


def _carregar_fragmentos(cursor, livro_id: int) -> list[tuple]:
    cursor.execute(
        """
        SELECT caminho, ordem_global, n_palavras, texto
          FROM fragmento
         WHERE livro_id = %s AND indexavel
         ORDER BY ordem_global
        """,
        (livro_id,),
    )
    return cursor.fetchall()


def _planejar_janelas(fragmentos: list[tuple]) -> list[list[tuple]]:
    """Contíguas, ~JANELA_EXTRACAO tokens (aproximado por palavras × 1,3)."""
    janelas: list[list[tuple]] = []
    atual: list[tuple] = []
    tokens = 0
    for fragmento in fragmentos:
        aprox = int(fragmento[2] * 1.3)
        if atual and tokens + aprox > config.JANELA_EXTRACAO:
            janelas.append(atual)
            atual, tokens = [], 0
        atual.append(fragmento)
        tokens += aprox
    if atual:
        janelas.append(atual)
    return janelas


def _mensagem(janela: list[tuple], conhecidas: list[str]) -> str:
    corpo = "\n\n".join(f"[{caminho}] {texto}" for caminho, _, _, texto in janela)
    if not conhecidas:
        return corpo
    cabecalho = ("Entidades já conhecidas neste livro (reuse o nome exato quando for "
                 "a mesma entidade): " + ", ".join(sorted(conhecidas)[:30]) + "\n\n")
    return cabecalho + corpo


def _resolver_entidade(nome: str, tipo: str, cache: dict[str, str]) -> str:
    """Normalização → similaridade densa (>0,92, mesmo tipo) → nova entidade.

    `tipo` de uma entidade vista pela primeira vez só como ponta de relação
    (sem menção própria na mesma janela) fica aproximado — limitação aceita
    neste sub-projeto, ver spec §8.
    """
    normalizado = slug(nome)
    if not normalizado:
        return ""
    if normalizado in cache:
        return cache[normalizado]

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
    return chave


def _gravar_assercao(cursor, enriquecimento_id: int, livro_id: int, janela: int,
                      tipo: str, sujeito: str, verbo: str | None, objeto: str | None,
                      origem_caminho: str, conteudo: dict, confianca: float,
                      nivel: float) -> None:
    cursor.execute(
        """
        INSERT INTO assercao (enriquecimento_id, livro_id, janela, tipo, sujeito,
            verbo, objeto, origem_caminho, conteudo, confianca, peso)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (enriquecimento_id, livro_id, janela, tipo, sujeito, verbo, objeto,
         origem_caminho, json.dumps(conteudo, ensure_ascii=False),
         confianca, nivel * confianca),
    )


def _processar_janela(cursor, enriquecimento_id: int, livro_id: int, numero: int,
                       janela: list[tuple], cache_entidades: dict[str, str],
                       nivel: float, provedor: Provedor) -> None:
    caminhos_validos = {f[0] for f in janela}
    conhecidas = list(cache_entidades.values())
    resultado = provedor.estruturar(
        _SISTEMA, _mensagem(janela, conhecidas), _ESQUEMA_EXTRACAO
    )

    for mencao in resultado.get("mencoes", []):
        if mencao.get("origem_caminho") not in caminhos_validos:
            continue
        chave = _resolver_entidade(mencao["nome"], mencao["tipo"], cache_entidades)
        if not chave:
            continue
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                          chave, None, None, mencao["origem_caminho"],
                          mencao, float(mencao["confianca"]), nivel)

    for relacao in resultado.get("relacoes", []):
        if relacao.get("origem_caminho") not in caminhos_validos:
            continue
        chave_sujeito = _resolver_entidade(relacao["sujeito"], "conceito", cache_entidades)
        chave_objeto = _resolver_entidade(relacao["objeto"], "conceito", cache_entidades)
        if not chave_sujeito or not chave_objeto:
            continue
        # garante que as duas pontas também viram nó Entidade na consolidação
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                          chave_sujeito, None, None, relacao["origem_caminho"],
                          {"nome": relacao["sujeito"], "tipo": "conceito"},
                          float(relacao["confianca"]), nivel)
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                          chave_objeto, None, None, relacao["origem_caminho"],
                          {"nome": relacao["objeto"], "tipo": "conceito"},
                          float(relacao["confianca"]), nivel)
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "relacao",
                          chave_sujeito, relacao["verbo"], chave_objeto,
                          relacao["origem_caminho"], relacao,
                          float(relacao["confianca"]), nivel)


def enriquecer(livro_id: int) -> dict:
    nivel, rotulo = nivel_do_modelo()
    provedor = obter_provedor()
    ok, erro_n, total_janelas = 0, 0, 0

    with conectar() as conexao:
        with conexao.cursor() as cursor:
            fragmentos = _carregar_fragmentos(cursor, livro_id)
            janelas = _planejar_janelas(fragmentos)
            total_janelas = len(janelas)

            cursor.execute(
                """
                INSERT INTO enriquecimento (livro_id, provedor, modelo, nivel, rotulo_nivel)
                VALUES (%s,%s,%s,%s,%s) RETURNING id
                """,
                (livro_id, config.LLM_PROVEDOR, config.LLM_MODELO, nivel, rotulo),
            )
            enriquecimento_id = cursor.fetchone()[0]

            for numero, janela in enumerate(janelas, start=1):
                cursor.execute(
                    """
                    INSERT INTO enriquecimento_janela
                        (enriquecimento_id, janela, caminho_inicio, caminho_fim, estado)
                    VALUES (%s,%s,%s,%s,'pendente')
                    """,
                    (enriquecimento_id, numero, janela[0][0], janela[-1][0]),
                )

            cache_entidades: dict[str, str] = {}
            for numero, janela in enumerate(janelas, start=1):
                print(f"    janela {numero}/{total_janelas}…")
                try:
                    _processar_janela(cursor, enriquecimento_id, livro_id, numero,
                                       janela, cache_entidades, nivel, provedor)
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

    print(f"    enriquecimento {livro_id} · {config.LLM_PROVEDOR}:{config.LLM_MODELO} · "
          f"{total_janelas} janelas · {ok} ok · {erro_n} erro")
    if erro_n:
        print(f"    para tentar de novo:  python -m research enriquecer {livro_id}")

    modulo_consolidar.consolidar([livro_id])
    return {"livro_id": livro_id, "janelas": total_janelas, "ok": ok, "erro": erro_n}
```

Este arquivo importa `research.consolidar`, criado na Tarefa 4 — a ordem das tarefas importa aqui: **Tarefa 4 antes de rodar de verdade**, mas o arquivo pode ser criado agora (import só falha ao *executar*, não ao editar).

- [ ] **Passo 2: Commit**

```bash
git add research/enriquecer.py
git commit -m "feat: enriquecimento por LLM em janelas, com resolucao de entidade e livro-razao"
```

(A verificação de execução real fica para o fim da Tarefa 4, que também precisa existir para `enriquecer()` completar sem erro de import.)

---

## Tarefa 4: Consolidação — asserções → grafo de conhecimento

**Arquivos:**
- Criar: `research/consolidar.py`

**Interfaces:**
- Consome: `comum.postgres.conectar`, `comum.neo4j.driver`.
- Produz: `research.consolidar.consolidar(livro_ids: list[int]) -> dict` (com chave `entidades`).

- [ ] **Passo 1: Criar `research/consolidar.py`**

```python
"""assercao[] → nós Entidade + arestas MENCIONA/RELACIONA no Neo4j.

Puramente derivado do que já está em Postgres: não chama LLM, pode rodar de novo
a qualquer momento (mudou NIVEL_MODELO ou a fórmula) sem gastar um token.
Fórmula noisy-OR (§8 da spec): peso_final = 1 − Π(1 − pesoᵢ), onde pesoᵢ = nível
do modelo × confiança declarada. Concordância acumula: dois modelos fracos
concordando ultrapassam um forte sozinho.
"""
from __future__ import annotations

from comum.neo4j import driver
from comum.postgres import conectar


def _entidades_afetadas(cursor, livro_ids: list[int]) -> set[str]:
    cursor.execute(
        """
        SELECT sujeito FROM assercao WHERE livro_id = ANY(%s) AND tipo='mencao'
        UNION
        SELECT sujeito FROM assercao WHERE livro_id = ANY(%s) AND tipo='relacao'
        UNION
        SELECT objeto FROM assercao
         WHERE livro_id = ANY(%s) AND tipo='relacao' AND objeto IS NOT NULL
        """,
        (livro_ids, livro_ids, livro_ids),
    )
    return {linha[0] for linha in cursor.fetchall()}


def _noisy_or(linhas: list[tuple], indice_confianca: int, indice_nivel: int) -> float:
    complemento = 1.0
    for linha in linhas:
        complemento *= (1 - linha[indice_nivel] * linha[indice_confianca])
    return 1 - complemento


def _linhas_mencao(cursor, chave: str) -> list[tuple]:
    """(confianca, nivel, modelo, conteudo, enriquecimento_id, origem_caminho, livro_id)."""
    cursor.execute(
        """
        SELECT a.confianca, e.nivel, e.modelo, a.conteudo, a.enriquecimento_id,
               a.origem_caminho, a.livro_id
          FROM assercao a JOIN enriquecimento e ON e.id = a.enriquecimento_id
         WHERE a.sujeito = %s AND a.tipo = 'mencao'
        """,
        (chave,),
    )
    return cursor.fetchall()


def _gravar_entidade(tx, chave: str, linhas: list[tuple]) -> None:
    peso_final = _noisy_or(linhas, 0, 1)
    nome_canonico = linhas[0][3].get("nome", chave)
    tipo = linhas[0][3].get("tipo", "conceito")
    aliases = sorted({l[3].get("nome", "") for l in linhas} - {nome_canonico, ""})
    tx.run(
        "MERGE (e:Entidade {chave: $chave}) "
        "SET e.nome_canonico=$nome, e.tipo=$tipo, e.aliases=$aliases, e.peso=$peso, "
        "    e.concordancia=$concordancia, e.nivel_max=$nivel_max, e.modelos=$modelos",
        chave=chave, nome=nome_canonico, tipo=tipo, aliases=aliases, peso=peso_final,
        concordancia=len({l[4] for l in linhas}),
        nivel_max=max(l[1] for l in linhas), modelos=sorted({l[2] for l in linhas}),
    )
    por_fragmento: dict[str, list[tuple]] = {}
    for linha in linhas:
        por_fragmento.setdefault(f"{linha[6]}:{linha[5]}", []).append(linha)
    for chave_fragmento, grupo in por_fragmento.items():
        tx.run(
            "MATCH (f:Fragmento {chave: $f_chave}), (e:Entidade {chave: $e_chave}) "
            "MERGE (f)-[m:MENCIONA]->(e) "
            "SET m.peso=$peso, m.concordancia=$concordancia, "
            "    m.nivel_max=$nivel_max, m.modelos=$modelos",
            f_chave=chave_fragmento, e_chave=chave, peso=_noisy_or(grupo, 0, 1),
            concordancia=len({l[4] for l in grupo}),
            nivel_max=max(l[1] for l in grupo), modelos=sorted({l[2] for l in grupo}),
        )


def _linhas_relacao(cursor, livro_ids: list[int]) -> dict[tuple[str, str, str], list[tuple]]:
    cursor.execute(
        """
        SELECT a.sujeito, a.verbo, a.objeto, a.confianca, e.nivel, e.modelo,
               a.origem_caminho, a.enriquecimento_id
          FROM assercao a JOIN enriquecimento e ON e.id = a.enriquecimento_id
         WHERE a.tipo = 'relacao'
           AND (a.sujeito, a.verbo, a.objeto) IN (
               SELECT DISTINCT sujeito, verbo, objeto FROM assercao
                WHERE livro_id = ANY(%s) AND tipo = 'relacao'
           )
        """,
        (livro_ids,),
    )
    grupos: dict[tuple[str, str, str], list[tuple]] = {}
    for linha in cursor.fetchall():
        grupos.setdefault((linha[0], linha[1], linha[2]), []).append(linha)
    return grupos


def _gravar_relacao(tx, sujeito: str, verbo: str, objeto: str, linhas: list[tuple]) -> None:
    tx.run(
        "MATCH (s:Entidade {chave: $sujeito}), (o:Entidade {chave: $objeto}) "
        "MERGE (s)-[r:RELACIONA {verbo: $verbo}]->(o) "
        "SET r.peso=$peso, r.concordancia=$concordancia, "
        "    r.nivel_max=$nivel_max, r.modelos=$modelos, r.origens=$origens",
        sujeito=sujeito, objeto=objeto, verbo=verbo, peso=_noisy_or(linhas, 3, 4),
        concordancia=len({l[7] for l in linhas}),
        nivel_max=max(l[4] for l in linhas), modelos=sorted({l[5] for l in linhas}),
        origens=sorted({l[6] for l in linhas}),
    )


def consolidar(livro_ids: list[int]) -> dict:
    with conectar() as conexao:
        with conexao.cursor() as cursor:
            chaves = _entidades_afetadas(cursor, livro_ids)
            linhas_por_entidade = {chave: _linhas_mencao(cursor, chave) for chave in chaves}
            grupos_relacao = _linhas_relacao(cursor, livro_ids)

    with driver().session() as sessao:
        for chave, linhas in linhas_por_entidade.items():
            if linhas:
                sessao.execute_write(_gravar_entidade, chave, linhas)
        for (sujeito, verbo, objeto), linhas in grupos_relacao.items():
            sessao.execute_write(_gravar_relacao, sujeito, verbo, objeto, linhas)

    return {"entidades": len(chaves)}
```

- [ ] **Passo 2: Verificar o enriquecimento e a consolidação ponta a ponta**

**Pré-requisito:** LM Studio rodando em `http://localhost:1234/v1` com `qwen/qwen3.5-9b` (ou o modelo configurado em `LLM_MODELO`) carregado.

Rodar: `python -m research enriquecer 1656`
Esperado: uma linha `janela N/M…` por janela, terminando em
`enriquecimento 1656 · local:qwen/qwen3.5-9b · M janelas · X ok · Y erro`.

Rodar: `docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT tipo, count(*) FROM assercao WHERE livro_id=1656 GROUP BY tipo;"`
Esperado: pelo menos uma linha `mencao` com contagem > 0 (se o livro tiver alguma entidade reconhecível — Apology de Platão deve mencionar `socrates`, `atenas`, etc).

Rodar: `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (e:Entidade) RETURN e.nome_canonico, e.tipo, e.peso ORDER BY e.peso DESC LIMIT 5"`
Esperado: até 5 entidades com peso entre 0 e 1 (peso de um único modelo local ~0,36, conforme §8 da spec mestre).

Rodar: `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (:Fragmento)-[m:MENCIONA]->(:Entidade) RETURN count(m)"`
Esperado: contagem > 0.

Rodar: `python -m research consolidar 1656` de novo (sem reenriquecer).
Esperado: `consolidado: N entidades afetadas` e as contagens acima **inalteradas** — confirma que reconsolidar sem novo enriquecimento é idempotente e não gasta token.

- [ ] **Passo 3: Commit**

```bash
git add research/consolidar.py
git commit -m "feat: consolidacao noisy-OR de assercoes em Entidade/MENCIONA/RELACIONA"
```

---

## Tarefa 5: CLI de enriquecimento e pipeline completo

**Arquivos:**
- Modificar: `research/cli.py`
- Modificar: `research/ingerir.py`

**Interfaces:**
- Consome: `research.enriquecer.enriquecer`, `research.consolidar.consolidar`.
- Produz: `research.ingerir.ingerir(livro_id: int, forcar: bool = False, enriquecer: bool = True) -> dict` (assinatura estendida); comandos `python -m research enriquecer`/`consolidar`; flag `--sem-enriquecer` em `ingerir`.

- [ ] **Passo 1: Modificar `research/ingerir.py`**

Substituir o conteúdo inteiro por:

```python
"""Orquestra o pipeline de ingestão. Cada etapa grava seu progresso antes da seguinte."""
from __future__ import annotations

from comum import config
from . import enriquecer as modulo_enriquecer
from . import gravar_grafo, gravar_texto, gravar_vetores
from .fonte import obter_livro
from .fragmentar import fragmentar


class CoberturaInsuficiente(RuntimeError):
    """O parser perdeu conteúdo demais — livro não entra no acervo."""


def ingerir(livro_id: int, forcar: bool = False, enriquecer: bool = True) -> dict:
    print(f"\n=== livro {livro_id} ===")
    print("1/5 obtendo e parseando…")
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

    print("2/5 fragmentando…")
    fragmentos = fragmentar(livro)
    indexaveis = sum(1 for f in fragmentos if f.indexavel)
    print(f"    {len(fragmentos)} fragmentos ({indexaveis} indexáveis)")

    print("3/5 gravando texto no Postgres…")
    gravados = gravar_texto.gravar(livro, fragmentos)
    gravar_texto.marcar_etapa(livro_id, "texto", "ok")

    print("4/5 vetorizando e gravando no Qdrant…")
    try:
        enviados = gravar_vetores.gravar(fragmentos)
        gravar_texto.marcar_etapa(livro_id, "vetores", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "vetores", "erro", str(erro))
        raise

    print("5/5 gravando grafo estrutural no Neo4j…")
    try:
        gravar_grafo.gravar(livro, fragmentos)
        gravar_texto.marcar_etapa(livro_id, "grafo", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "grafo", "erro", str(erro))
        raise

    if enriquecer:
        print("    enriquecendo com LLM…")
        try:
            modulo_enriquecer.enriquecer(livro_id)
            gravar_texto.marcar_etapa(livro_id, "conhecimento", "ok")
        except Exception as erro:                                  # noqa: BLE001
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

Substituir o conteúdo inteiro por:

```python
"""Comandos de pesquisa: python -m research <comando>

Esta camada só ESCREVE no acervo. Nunca lê para responder pergunta.
"""
from __future__ import annotations

import argparse
import sys

from comum.postgres import conectar
from . import consolidar as modulo_consolidar
from . import enriquecer as modulo_enriquecer
from . import ingerir as modulo_ingerir
from .fonte import descobrir


def _descobrir(lidos) -> int:
    achados = descobrir(lidos.termo, idioma=lidos.idioma, limite=lidos.limite)
    if not achados:
        print("nada encontrado.")
        return 1
    print(f"\n {'id':>7}  {'título':45s} {'autor':28s} {'idi':4s} {'downloads':>10s}")
    for bruto in achados:
        autores = ", ".join(a["name"] for a in bruto.get("authors", [])) or "—"
        idiomas = ",".join(bruto.get("languages", []))
        print(f" {bruto['id']:>7}  {bruto['title'][:45]:45s} {autores[:28]:28s} "
              f"{idiomas[:4]:4s} {bruto.get('download_count', 0):>10,}")
    ids = " ".join(str(b["id"]) for b in achados[:5])
    print(f"\n ingerir:  python -m research ingerir {ids}\n")

    if lidos.ingerir_todos:
        for bruto in achados:
            modulo_ingerir.ingerir(bruto["id"], forcar=lidos.forcar)
    return 0


def _ingerir(lidos) -> int:
    ok, falhos = 0, []
    for livro_id in lidos.ids:
        try:
            modulo_ingerir.ingerir(livro_id, forcar=lidos.forcar,
                                    enriquecer=not lidos.sem_enriquecer)
            ok += 1
        except Exception as erro:                                  # noqa: BLE001
            print(f"    FALHOU: {erro}\n")
            falhos.append(livro_id)
    print(f"balanço: {ok} ingeridos · {len(falhos)} falhos"
          + (f" ({', '.join(map(str, falhos))})" if falhos else ""))
    return 1 if falhos else 0


def _enriquecer(lidos) -> int:
    for livro_id in lidos.ids:
        modulo_enriquecer.enriquecer(livro_id)
    return 0


def _consolidar(lidos) -> int:
    resultado = modulo_consolidar.consolidar(lidos.ids)
    print(f"consolidado: {resultado['entidades']} entidades afetadas")
    return 0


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
    print(f"\n {'id':>7}  {'título':45s} {'cob':>6s} {'frag':>7s}  etapa")
    for livro_id, titulo, cobertura, fragmentos, etapa in linhas:
        print(f" {livro_id:>7}  {titulo[:45]:45s} {cobertura or 0:>6.1%} "
              f"{fragmentos:>7}  {etapa}")
    print()
    return 0


def _remover(lidos) -> int:
    for livro_id in lidos.ids:
        modulo_ingerir.remover(livro_id)
        print(f"removido: {livro_id}")
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m research",
        description="Pesquisa livros e escreve no acervo.",
    )
    sub = analisador.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("descobrir", help="procura candidatos no Gutendex")
    p.add_argument("termo")
    p.add_argument("--idioma", default=None)
    p.add_argument("--limite", type=int, default=10)
    p.add_argument("--ingerir-todos", action="store_true", dest="ingerir_todos")
    p.add_argument("--forcar", action="store_true")

    p = sub.add_parser("ingerir", help="estrutura e grava no acervo")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--forcar", action="store_true",
                   help="ignora a porta de cobertura mínima")
    p.add_argument("--sem-enriquecer", action="store_true", dest="sem_enriquecer",
                   help="pula a etapa de enriquecimento por LLM (mais rápido, sem custo)")

    p = sub.add_parser("enriquecer",
                       help="roda só a etapa de conhecimento (LLM) sobre livro já ingerido")
    p.add_argument("ids", nargs="+", type=int)

    p = sub.add_parser("consolidar",
                       help="reconsolida assercao[] -> grafo, sem chamar LLM")
    p.add_argument("ids", nargs="+", type=int)

    sub.add_parser("listar", help="mostra o acervo atual")

    p = sub.add_parser("remover", help="apaga o livro dos bancos")
    p.add_argument("ids", nargs="+", type=int)

    lidos = analisador.parse_args(argumentos)
    if lidos.comando == "descobrir":
        return _descobrir(lidos)
    if lidos.comando == "ingerir":
        return _ingerir(lidos)
    if lidos.comando == "enriquecer":
        return _enriquecer(lidos)
    if lidos.comando == "consolidar":
        return _consolidar(lidos)
    if lidos.comando == "listar":
        return _listar()
    return _remover(lidos)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Passo 3: Verificar o pipeline completo**

**Pré-requisito:** LM Studio rodando (como na Tarefa 4).

Rodar: `python -m research ingerir 1656`
Esperado: `1/5`...`5/5` + `enriquecendo com LLM…` + `enriquecimento 1656 · ... · N janelas · X ok · Y erro` + `concluído: ...`.

Rodar: `docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT etapa, estado FROM ingestao WHERE livro_id=1656;"`
Esperado: `concluido | ok`.

Rodar: `python -m research ingerir 2680 --sem-enriquecer` (Meditations, também já no acervo)
Esperado: pula direto de `5/5` para `concluído: ...`, sem a linha `enriquecendo com LLM…`. Confirma a flag.

Rodar: `docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT etapa FROM ingestao WHERE livro_id=2680;"`
Esperado: `concluido` (chegou ao fim mesmo sem enriquecer).

- [ ] **Passo 4: Commit**

```bash
git add research/cli.py research/ingerir.py
git commit -m "feat: comandos enriquecer/consolidar e flag --sem-enriquecer no pipeline"
```

---

## Tarefa 6: Consistência entre os três bancos

**Arquivos:**
- Modificar: `infra/cli.py`
- Modificar: `research/cli.py`

**Interfaces:**
- Consome: `comum.qdrant.cliente`, `comum.neo4j.driver`.
- Produz: `infra status` com contagem comparada Postgres × Qdrant × Neo4j; `research listar` com colunas `qd`/`neo` e etapa `parcial` quando divergem.

- [ ] **Passo 1: Modificar `infra/cli.py`**

Substituir o conteúdo inteiro por:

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

Substituir o conteúdo inteiro por:

```python
"""Comandos de pesquisa: python -m research <comando>

Esta camada só ESCREVE no acervo. Nunca lê para responder pergunta.
"""
from __future__ import annotations

import argparse
import sys

from qdrant_client import models

from comum import config
from comum.neo4j import driver
from comum.postgres import conectar
from comum.qdrant import cliente
from . import consolidar as modulo_consolidar
from . import enriquecer as modulo_enriquecer
from . import ingerir as modulo_ingerir
from .fonte import descobrir


def _descobrir(lidos) -> int:
    achados = descobrir(lidos.termo, idioma=lidos.idioma, limite=lidos.limite)
    if not achados:
        print("nada encontrado.")
        return 1
    print(f"\n {'id':>7}  {'título':45s} {'autor':28s} {'idi':4s} {'downloads':>10s}")
    for bruto in achados:
        autores = ", ".join(a["name"] for a in bruto.get("authors", [])) or "—"
        idiomas = ",".join(bruto.get("languages", []))
        print(f" {bruto['id']:>7}  {bruto['title'][:45]:45s} {autores[:28]:28s} "
              f"{idiomas[:4]:4s} {bruto.get('download_count', 0):>10,}")
    ids = " ".join(str(b["id"]) for b in achados[:5])
    print(f"\n ingerir:  python -m research ingerir {ids}\n")

    if lidos.ingerir_todos:
        for bruto in achados:
            modulo_ingerir.ingerir(bruto["id"], forcar=lidos.forcar)
    return 0


def _ingerir(lidos) -> int:
    ok, falhos = 0, []
    for livro_id in lidos.ids:
        try:
            modulo_ingerir.ingerir(livro_id, forcar=lidos.forcar,
                                    enriquecer=not lidos.sem_enriquecer)
            ok += 1
        except Exception as erro:                                  # noqa: BLE001
            print(f"    FALHOU: {erro}\n")
            falhos.append(livro_id)
    print(f"balanço: {ok} ingeridos · {len(falhos)} falhos"
          + (f" ({', '.join(map(str, falhos))})" if falhos else ""))
    return 1 if falhos else 0


def _enriquecer(lidos) -> int:
    for livro_id in lidos.ids:
        modulo_enriquecer.enriquecer(livro_id)
    return 0


def _consolidar(lidos) -> int:
    resultado = modulo_consolidar.consolidar(lidos.ids)
    print(f"consolidado: {resultado['entidades']} entidades afetadas")
    return 0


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


def _remover(lidos) -> int:
    for livro_id in lidos.ids:
        modulo_ingerir.remover(livro_id)
        print(f"removido: {livro_id}")
    return 0


def main(argumentos: list[str] | None = None) -> int:
    analisador = argparse.ArgumentParser(
        prog="python -m research",
        description="Pesquisa livros e escreve no acervo.",
    )
    sub = analisador.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("descobrir", help="procura candidatos no Gutendex")
    p.add_argument("termo")
    p.add_argument("--idioma", default=None)
    p.add_argument("--limite", type=int, default=10)
    p.add_argument("--ingerir-todos", action="store_true", dest="ingerir_todos")
    p.add_argument("--forcar", action="store_true")

    p = sub.add_parser("ingerir", help="estrutura e grava no acervo")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--forcar", action="store_true",
                   help="ignora a porta de cobertura mínima")
    p.add_argument("--sem-enriquecer", action="store_true", dest="sem_enriquecer",
                   help="pula a etapa de enriquecimento por LLM (mais rápido, sem custo)")

    p = sub.add_parser("enriquecer",
                       help="roda só a etapa de conhecimento (LLM) sobre livro já ingerido")
    p.add_argument("ids", nargs="+", type=int)

    p = sub.add_parser("consolidar",
                       help="reconsolida assercao[] -> grafo, sem chamar LLM")
    p.add_argument("ids", nargs="+", type=int)

    sub.add_parser("listar", help="mostra o acervo atual")

    p = sub.add_parser("remover", help="apaga o livro dos bancos")
    p.add_argument("ids", nargs="+", type=int)

    lidos = analisador.parse_args(argumentos)
    if lidos.comando == "descobrir":
        return _descobrir(lidos)
    if lidos.comando == "ingerir":
        return _ingerir(lidos)
    if lidos.comando == "enriquecer":
        return _enriquecer(lidos)
    if lidos.comando == "consolidar":
        return _consolidar(lidos)
    if lidos.comando == "listar":
        return _listar()
    return _remover(lidos)


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Passo 3: Verificar**

Rodar: `python -m infra status`
Esperado: `acervo: N livros · M fragmentos`, sem linha de divergência (Postgres/Qdrant/Neo4j batendo, já que a Tarefa 2/5 ingeriu o grafo dos mesmos livros).

Rodar: `python -m research listar`
Esperado: colunas `pg`/`qd`/`neo` com o mesmo número em cada linha, etapa `concluido` (não `parcial`) para os livros já ingeridos com grafo.

Rodar: `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (f:Fragmento {livro_id: 1656}) DETACH DELETE f"` (simula divergência de propósito)
Rodar: `python -m research listar` de novo.
Esperado: a linha do livro 1656 mostra `neo` menor que `pg`/`qd` e etapa `parcial`.

Rodar: `python -m research ingerir 1656` (reingerir corrige)
Rodar: `python -m research listar` de novo.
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
- Consome: `comum.neo4j.driver`, `comum.qdrant.cliente`, `comum.bge.codificar_pergunta`, `research.fragmentar.slug`.
- Produz: `search.preparar.Consulta.ngramas: list[str]`; `search.estrategias.grafo.executar(consulta, filtros, limite) -> list[Resultado]` (mesma assinatura de `densa`/`esparsa`); `search.buscar.ESTRATEGIAS` com `"grafo"` registrada.

- [ ] **Passo 1: Modificar `search/preparar.py`**

Substituir o conteúdo inteiro por:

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
do nome na coleção `entidades` (>0,92). Não conhece nenhuma outra estratégia.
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

Trocar a linha de import das estratégias e o dicionário `ESTRATEGIAS`:

```python
from .estrategias import densa, esparsa, grafo
```

```python
ESTRATEGIAS = {densa.NOME: densa, esparsa.NOME: esparsa, grafo.NOME: grafo}
```

(O resto de `search/buscar.py` não muda nesta tarefa — a Tarefa 8 volta a este arquivo para acrescentar E7.)

- [ ] **Passo 4: Verificar**

Rodar: `python -c "from search.preparar import preparar; c = preparar('o que Sócrates disse sobre a justiça?'); print(c.ngramas[:10])"`
Esperado: lista de n-gramas sem stopwords, incluindo `"sócrates"` e `"justiça"`.

Rodar: `python -m search "sócrates" --explicar --top 3`
Esperado (assumindo que a Tarefa 4 já enriqueceu e consolidou o 1656 com uma entidade `socrates`): pelo menos uma passagem com `grafo` na lista de estratégias, e no bloco `--explicar` uma linha `grafo   score bruto ...`.

Se nenhuma entidade tiver sido consolidada ainda (Tarefa 4 pulada ou LM Studio indisponível), o esperado é `0 passagens com estratégia grafo` e um aviso — **não** um erro/exceção. Confirmar rodando `python -m search "isto não deveria achar nada no grafo"` sem que o comando quebre.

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
- Produz: `search.vizinhanca.expandir(passagens: list[Passagem]) -> None` (preenche `passagem.vizinhos`/`passagem.notas` no lugar, só para o top-3).

- [ ] **Passo 1: Criar `search/vizinhanca.py`**

```python
"""E7 — expansão de contexto: vizinhos por ordem_global e notas citadas.

Como E3 (rerank) fica fora do escopo deste sub-projeto, "top" aqui é direto
pós-fusão RRF, não pós-rerank (desvio documentado na spec do sub-projeto §4.2).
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

No import, acrescentar `vizinhanca`:

```python
from . import vizinhanca
```

E, na função `buscar`, chamar `vizinhanca.expandir(passagens)` logo antes do `return`:

```python
    vizinhanca.expandir(passagens)
    return passagens, candidatos, avisos
```

- [ ] **Passo 3: Modificar `search/apresentar.py`**

Acrescentar, depois do bloco `if explicar:` e antes de `print(f"└ {passagem.url}\n")`:

```python
        if passagem.notas:
            for nota in passagem.notas:
                print(f"│ nota [{nota['rotulo']}]: {_cortar(nota['texto'], 30)}")
        if passagem.vizinhos:
            print(f"│ {len(passagem.vizinhos)} fragmento(s) vizinho(s) — ver --json")
```

- [ ] **Passo 4: Modificar `search/serializar.py`**

Substituir o conteúdo inteiro por:

```python
"""Saída --json: contrato estável para API, front-end e geração de resposta (fase 2)."""
from __future__ import annotations

import json
from dataclasses import asdict

from comum.modelos import Passagem


def como_json(pergunta: str, passagens: list[Passagem], candidatos: int,
              milissegundos: int, avisos: list[str] | None = None) -> str:
    return json.dumps({
        "pergunta": pergunta,
        "candidatos": candidatos,
        "milissegundos": milissegundos,
        "avisos": avisos or [],
        "passagens": [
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
            for p in passagens
        ],
    }, ensure_ascii=False, indent=2)
```

- [ ] **Passo 5: Verificar**

Rodar: `python -m search "the nature of the soul" --top 3`
Esperado: até 3 passagens; para as que tiverem nota de rodapé próxima (ex. Meditations tem várias), uma linha `nota [X]: ...` aparece.

Rodar: `python -m search "the nature of the soul" --json | python -m json.tool | head -60`
Esperado: cada passagem no JSON tem as chaves `notas` (lista, pode ser vazia) e `vizinhos` (lista de objetos `Fragmento` completos, 0 a 2 itens — só as 3 primeiras passagens têm vizinhos preenchidos, as demais têm lista vazia).

Rodar: `docker exec -i acervo-postgres psql -U acervo -d acervo -c "SELECT ordem_global FROM fragmento WHERE livro_id=1656 ORDER BY ordem_global LIMIT 5;"` e comparar com os `ordem_global` dos vizinhos retornados na passagem correspondente — confirma que são mesmo os fragmentos adjacentes.

- [ ] **Passo 6: Commit**

```bash
git add search/vizinhanca.py search/buscar.py search/apresentar.py search/serializar.py
git commit -m "feat: E7 vizinhanca - fragmentos adjacentes e notas na apresentacao e no json"
```

---

## Verificação final do plano

Depois da Tarefa 8, rodar em sequência (com LM Studio ativo):

1. `python -m infra status` — três bancos `ok`, contagens batendo.
2. `python -m research listar` — todos os livros `concluido` (não `parcial`), colunas `pg`/`qd`/`neo` iguais.
3. `python -m search "sócrates" --explicar --top 5` — pelo menos uma passagem com `grafo` na composição, se houver entidade consolidada com esse nome.
4. `python -m search "o que é justiça?" --top 3` — passagens com `notas`/vizinhos quando aplicável, sem erro mesmo que E5 devolva vazio.
5. `docker exec -i acervo-neo4j cypher-shell -u neo4j -p acervo123 "MATCH (n) RETURN labels(n)[0] AS rotulo, count(*) ORDER BY rotulo"` — confirma nós de todos os rótulos esperados (`Livro`, `Autor`, `Assunto`, `Divisao`, `Fragmento`, `Nota`, `Entidade`) presentes e com contagem > 0 (exceto `Assunto`, que pode ficar vazio se os livros ingeridos não tiverem `assuntos` no Gutendex — não bloqueante, ver spec do sub-projeto §8).
