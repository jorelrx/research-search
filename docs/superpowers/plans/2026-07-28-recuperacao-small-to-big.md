# Recuperação small-to-big — plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Corrigir o recall da busca densa fatiando o índice vetorial em trechos de ~200 palavras, sem alterar a identidade do fragmento nem as asserções ancoradas nele.

**Architecture:** O fragmento continua sendo a unidade de armazenamento, exibição e ancoragem. Só o índice do Qdrant fica mais fino: cada fragmento vira N pontos (um por trecho), todos com a chave do fragmento pai no payload. A fusão RRF colapsa os trechos de volta ao pai pelo melhor rank, então nada de `search/` depois da fusão precisa saber que trecho existe.

**Tech Stack:** Python 3.12, BGE-M3 via FlagEmbedding, Qdrant 1.12.4, Postgres 16, pytest (novo, só para as funções puras).

**Spec:** `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`

## Global Constraints

- Identificadores, docstrings, comentários e ajuda de CLI em **português**. Não traduzir para inglês.
- `gutendex_pro/` é intocado. Nenhuma tarefa deste plano abre um arquivo dessa pasta.
- `research` escreve, `search` lê. Os dois importam de `comum`, nunca o contrário, e nunca um do outro.
- A tabela `fragmento` **não muda de schema nem de conteúdo**. Os mesmos `caminho`s, o mesmo texto, a mesma `ordem_global`.
- `research/fragmentar.py::fragmentar()` **não é alterada**. A tarefa 1 só acrescenta funções novas ao arquivo.
- `VERSAO_FRAGMENTADOR` **não é incrementada** — ela registra a versão dos fragmentos armazenados, que não mudam.
- Trecho **nunca cruza fronteira de fragmento**.
- Pooling é por **máximo** (melhor trecho vence), nunca por soma.
- Nenhuma dependência nova em tempo de execução. `pytest` entra em `requirements.txt` como dependência de teste, e é a única adição permitida por este plano.
- Cross-module: importar helpers explicitamente por nome. Nunca `import *`.
- `comum/config.py` é o único módulo autorizado a ler variáveis de ambiente.

## Estrutura de arquivos

| arquivo | responsabilidade | tarefa |
|---|---|---|
| `research/fragmentar.py` | ganha `_sentencas()` e `trechos_de()`, funções puras. `fragmentar()` intocada. | 1 |
| `comum/config.py` | novas constantes `TRECHO_ALVO`, `TRECHO_SOBREPOSICAO_FRASES`, `LIMITE_ESTRATEGIA` | 1, 5 |
| `tests/test_trechos.py` | testes das funções puras de recorte | 1 |
| `requirements.txt` | acrescenta `pytest` | 1 |
| `tools/avaliar_busca.py` | a régua: mede auto-recuperação, em dois modos (linha-base e varredura) | 2 |
| `docs/COMANDOS.md` | documenta o avaliador | 2 |
| `comum/bge.py` | `max_length` de 1024 para 8192 | 4 |
| `research/gravar_vetores.py` | emite N pontos por fragmento; apaga o livro antes de inserir | 4 |
| `search/fusao.py` | colapso por chave antes do RRF | 5 |
| `search/buscar.py` | `limite` das estratégias vem de config | 5 |

## Ordem e dependências

```
Tarefa 1 (trechos_de)  ──┬──►  Tarefa 2 (avaliador + linha de base)  ──►  Tarefa 3 (calibração)
                         │                                                      │
                         └──►  Tarefa 4 (indexação N:1)  ◄─────────────────────┘
                                        │
                                        ▼
                               Tarefa 5 (pooling + limite)
                                        │
                                        ▼
                               Tarefa 6 (migração + verificação)
```

A tarefa 3 escolhe os valores que a tarefa 4 vai gravar. As tarefas 1 a 3 **não tocam o acervo** — Postgres, Neo4j e a coleção `fragmentos` ficam intactos, preservando a linha de base.

---

### Task 1: Recorte em trechos (função pura)

**Files:**
- Modify: `research/fragmentar.py` (acrescentar ao fim, antes de `fragmentar()` não é necessário — ordem livre, mas `import re` sobe para o topo)
- Modify: `comum/config.py:44-49` (bloco `---- fragmentação ----`)
- Create: `tests/test_trechos.py`
- Modify: `requirements.txt`

**Interfaces:**
- Consumes: `comum.config.TRECHO_ALVO`, `comum.config.TRECHO_SOBREPOSICAO_FRASES` (criadas nesta tarefa)
- Produces: `research.fragmentar.trechos_de(texto: str, alvo: int | None = None, sobreposicao: int | None = None) -> list[str]` — usada pelas tarefas 2 e 4. Recebe o texto puro de um fragmento (`Fragmento.texto`), devolve a lista de trechos na ordem de leitura. Devolve `[]` para texto vazio. Os dois parâmetros opcionais existem para que o avaliador (Tarefa 2) compare recortes candidatos **sem mutar `config` global**; omitidos, valem os valores de `comum/config.py`.

- [ ] **Step 1: Acrescentar as constantes de configuração**

Em `comum/config.py`, no bloco `# ---- fragmentação ----`, logo depois de `VERSAO_FRAGMENTADOR = "1.0"`:

```python
# ---- recorte em trechos (unidade de RECUPERAÇÃO, não de armazenamento) -----
# O fragmento continua sendo o que se guarda, exibe e cita; o trecho é só a
# janela que vai ao modelo de embedding. Medido neste acervo, fragmento de
# 350-600 palavras satura o espaço vetorial e deixa de discriminar — ver
# docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md §2.
TRECHO_ALVO = _inteiro("TRECHO_ALVO", 200)
# Repetir a última sentença do trecho anterior garante que qualquer par de
# sentenças vizinhas esteja junto em pelo menos um trecho. 0 desliga.
TRECHO_SOBREPOSICAO_FRASES = _inteiro("TRECHO_SOBREPOSICAO_FRASES", 1)
```

- [ ] **Step 2: Escrever os testes que falham**

Criar `tests/test_trechos.py`:

```python
"""Testes do recorte em trechos — função pura, sem banco, sem rede, sem modelo."""
from __future__ import annotations

import pytest

from comum import config
from research.fragmentar import trechos_de


@pytest.fixture(autouse=True)
def alvo_pequeno(monkeypatch):
    """Alvo de 20 palavras torna os casos legíveis no próprio teste."""
    monkeypatch.setattr(config, "TRECHO_ALVO", 20)
    monkeypatch.setattr(config, "TRECHO_SOBREPOSICAO_FRASES", 1)


def _frase(palavra: str, quantas: int) -> str:
    return " ".join([palavra] * quantas) + "."


def test_texto_vazio_devolve_lista_vazia():
    assert trechos_de("") == []
    assert trechos_de("   ") == []


def test_texto_menor_que_o_alvo_devolve_um_trecho_so():
    texto = "Primeira frase curta. Segunda frase curta."
    assert trechos_de(texto) == [texto]


def test_texto_sem_pontuacao_final_nao_perde_nada():
    texto = "uma frase sem ponto final"
    assert trechos_de(texto) == [texto]


def test_corta_em_fronteira_de_sentenca():
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    trechos = trechos_de(texto)
    assert len(trechos) > 1
    for trecho in trechos:
        assert trecho.endswith(".")


def test_sentenca_maior_que_o_alvo_vira_trecho_proprio_inteira():
    gigante = _frase("g", 50)
    trechos = trechos_de(f"{_frase('a', 5)} {gigante} {_frase('b', 5)}")
    assert gigante in trechos


def test_sobreposicao_repete_a_ultima_sentenca_do_anterior():
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    trechos = trechos_de(texto)
    for anterior, seguinte in zip(trechos, trechos[1:]):
        ultima = anterior.split(". ")[-1]
        assert seguinte.startswith(ultima.rstrip("."))


def test_sem_sobreposicao_quando_desligada(monkeypatch):
    monkeypatch.setattr(config, "TRECHO_SOBREPOSICAO_FRASES", 0)
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    assert trechos_de(texto) == [_frase("a", 12), _frase("b", 12), _frase("c", 12)]


def test_um_trecho_so_nao_gera_sobreposicao():
    texto = "Frase única e curta."
    assert trechos_de(texto) == [texto]


def test_parametros_explicitos_vencem_a_config():
    """O avaliador compara recortes candidatos sem mutar config global."""
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    assert len(trechos_de(texto, alvo=100, sobreposicao=0)) == 1
    assert len(trechos_de(texto, alvo=12, sobreposicao=0)) == 3


def test_nenhuma_sentenca_se_perde():
    texto = " ".join(_frase(letra, 8) for letra in "abcdefghij")
    juntos = " ".join(trechos_de(texto))
    for letra in "abcdefghij":
        assert f"{letra} {letra}" in juntos


def test_sempre_progride_em_texto_de_sentencas_gigantes():
    """Sentenças que estouram o alvo não podem travar o laço nem duplicar."""
    texto = " ".join(_frase(letra, 40) for letra in "abcde")
    trechos = trechos_de(texto)
    assert len(trechos) == 5
```

- [ ] **Step 3: Rodar os testes e confirmar que falham**

Run: `python -m pytest tests/test_trechos.py -v`
Expected: FAIL — `ImportError: cannot import name 'trechos_de' from 'research.fragmentar'`

- [ ] **Step 4: Implementar**

Em `research/fragmentar.py`, garantir `import re` no topo (junto dos imports de stdlib, antes dos de terceiros) e acrescentar:

```python
def _sentencas(texto: str) -> list[str]:
    """Fronteira de sentença: .!? seguido de espaço.

    Heurística deliberadamente simples. Abreviação ("Mr. Smith") gera uma
    fronteira a mais — o custo é um trecho ligeiramente menor, nunca texto
    perdido, porque nenhum caractere é descartado no caminho.
    """
    partes = re.split(r"(?<=[.!?])\s+", texto.strip())
    return [parte for parte in partes if parte]


def trechos_de(texto: str, alvo: int | None = None,
               sobreposicao: int | None = None) -> list[str]:
    """Fatia o texto de um fragmento em janelas de ~`alvo` palavras.

    Unidade de RECUPERAÇÃO, não de armazenamento: o trecho existe só para ir
    ao modelo de embedding. O texto continua guardado uma vez só, em
    `Fragmento.texto`.

    Corta sempre em fronteira de sentença. As últimas `sobreposicao` sentenças
    de cada janela reabrem a seguinte, para que qualquer par de sentenças
    vizinhas esteja junto em pelo menos um trecho — uma ideia que se completa
    ao longo do corte não fica partida entre dois vetores.

    Sentença que sozinha excede o alvo vira trecho próprio, inteira: cortá-la
    no meio destruiria justamente o que o trecho existe para preservar.

    `alvo` e `sobreposicao` omitidos valem os de `comum/config.py`. Existem
    como parâmetro para que o avaliador compare recortes candidatos sem mutar
    a configuração global do processo.
    """
    alvo = config.TRECHO_ALVO if alvo is None else alvo
    sobreposicao = (config.TRECHO_SOBREPOSICAO_FRASES
                    if sobreposicao is None else sobreposicao)

    sentencas = _sentencas(texto)
    if not sentencas:
        return []

    tamanhos = [len(sentenca.split()) for sentenca in sentencas]
    trechos: list[str] = []
    inicio = 0
    total = len(sentencas)

    while inicio < total:
        fim = inicio
        palavras = 0
        # a primeira sentença entra sempre, mesmo que sozinha estoure o alvo
        while fim < total and (fim == inicio or palavras + tamanhos[fim] <= alvo):
            palavras += tamanhos[fim]
            fim += 1

        trechos.append(" ".join(sentencas[inicio:fim]))
        if fim >= total:
            break
        # +1 garante progresso mesmo quando a sobreposição pediria regressão
        inicio = max(fim - sobreposicao, inicio + 1)

    return trechos
```

- [ ] **Step 5: Rodar os testes e confirmar que passam**

Run: `python -m pytest tests/test_trechos.py -v`
Expected: PASS, 10 testes.

- [ ] **Step 6: Acrescentar pytest às dependências**

Em `requirements.txt`, ao fim do arquivo:

```
pytest>=8.0
```

- [ ] **Step 7: Confirmar que `fragmentar()` não regrediu**

O recorte em trechos não pode ter mexido na fragmentação. Rodar contra o acervo, que está intacto:

Run: `python -m research listar`
Expected: os 4 livros com as mesmas contagens de hoje — 11 (92/91/91/92), 1656 (34/34/34/34), 2680 (184/184/184/184), 55201 (610/609/609/610).

- [ ] **Step 8: Commit**

```bash
git add research/fragmentar.py comum/config.py tests/test_trechos.py requirements.txt
git commit -m "feat: recorte em trechos com sobreposicao, funcao pura e testada"
```

---

### Task 2: O avaliador e a linha de base

**Files:**
- Create: `tools/avaliar_busca.py`
- Modify: `docs/COMANDOS.md`
- Create: `docs/medicoes/2026-07-28-linha-base-busca.txt` (saída da medição, versionada)

**Interfaces:**
- Consumes: `research.fragmentar.trechos_de` (Tarefa 1), `comum.bge.codificar_documentos`, `comum.bge.codificar_pergunta`, `comum.qdrant.cliente`, `comum.config`
- Produces: `python tools/avaliar_busca.py --linha-base` e `--varrer`. A tarefa 3 usa `--varrer`; a tarefa 6 usa `--linha-base` de novo para comparar.

**Contexto que o implementador precisa:** este acervo tem 4 livros e 918 fragmentos indexáveis. A coleção Qdrant de produção chama-se `fragmentos` (`config.COLECAO_FRAGMENTOS`) e tem dois vetores nomeados: `denso` (1024 dimensões, cosseno) e `esparso`. O avaliador só usa o `denso` — a busca esparsa já está saudável e mediria outra coisa.

- [ ] **Step 1: Escrever o avaliador**

Criar `tools/avaliar_busca.py`:

```python
"""Régua da busca: uma frase tirada de dentro do fragmento traz o próprio fragmento?

Mede só a recuperação DENSA. A esparsa é lexical e resolve consulta literal por
construção — incluí-la mascararia exatamente o defeito que estamos medindo.

Dois modos:
  --linha-base  mede contra a coleção de produção, sem escrever em lugar nenhum
  --varrer      constrói coleções descartáveis com recortes candidatos e compara

A varredura NÃO toca o acervo: não usa `research ingerir`, não escreve no
Postgres nem no Neo4j, não gera asserção. A única escrita é uma coleção Qdrant
temporária, apagada ao fim de cada configuração.
"""
from __future__ import annotations

import argparse
import random
import re
import sys
from pathlib import Path

import psycopg
from qdrant_client import models

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from comum import config                                            # noqa: E402
from comum.bge import codificar_documentos, codificar_pergunta      # noqa: E402
from comum.qdrant import cliente                                    # noqa: E402
from research.fragmentar import trechos_de                          # noqa: E402

SEMENTE = 42
FAIXAS = [(25, 150), (150, 300), (300, 450), (450, 600), (600, 800), (800, 10_000)]
CONSULTAS_POR_FAIXA = 6
PROFUNDIDADE = 20
COLECAO_TEMPORARIA = "avaliacao_temporaria"


def _fragmentos() -> list[dict]:
    with psycopg.connect(config.POSTGRES_DSN) as conexao:
        linhas = conexao.execute(
            "SELECT livro_id, caminho, trilha, texto, n_palavras "
            "  FROM fragmento WHERE indexavel ORDER BY livro_id, ordem_global"
        ).fetchall()
    return [
        {"livro_id": l[0], "caminho": l[1], "trilha": l[2],
         "texto": l[3], "n_palavras": l[4]}
        for l in linhas
    ]


def _sentencas_longas(texto: str) -> list[str]:
    partes = re.split(r"(?<=[.!?])\s+", texto)
    return [p.strip() for p in partes if len(p.split()) >= 12]


def _consultas(fragmentos: list[dict]) -> list[tuple[str, dict, str]]:
    """(faixa, fragmento, frase-do-meio). Semente fixa: a amostra é reprodutível."""
    aleatorio = random.Random(SEMENTE)
    consultas: list[tuple[str, dict, str]] = []
    for minimo, maximo in FAIXAS:
        rotulo = f"{minimo}-{maximo}"
        candidatos = [f for f in fragmentos if minimo <= f["n_palavras"] < maximo]
        aleatorio.shuffle(candidatos)
        escolhidos = 0
        for fragmento in candidatos:
            frases = _sentencas_longas(fragmento["texto"])
            if len(frases) < 3:
                continue
            # a do meio: a abertura domina o vetor e falsearia o resultado
            consultas.append((rotulo, fragmento, frases[len(frases) // 2]))
            escolhidos += 1
            if escolhidos >= CONSULTAS_POR_FAIXA:
                break
    return consultas


def _posicao(achados, livro_id: int, caminho: str) -> int:
    """Posição do fragmento pai, ou 0 se não apareceu. Colapsa trechos irmãos."""
    vistos: list[tuple[int, str]] = []
    for ponto in achados:
        chave = (ponto.payload["livro_id"], ponto.payload["caminho"])
        if chave in vistos:
            continue
        vistos.append(chave)
        if chave == (livro_id, caminho):
            return len(vistos)
    return 0


def _medir(consultas, buscar_denso) -> dict[str, list[int]]:
    placar: dict[str, list[int]] = {}
    for rotulo, fragmento, frase in consultas:
        denso, _ = codificar_pergunta(frase)
        achados = buscar_denso(denso)
        placar.setdefault(rotulo, []).append(
            _posicao(achados, fragmento["livro_id"], fragmento["caminho"])
        )
    return placar


def _relatorio(titulo: str, placar: dict[str, list[int]]) -> str:
    linhas = [f"\n=== {titulo} ===",
              f"{'faixa':>10} {'n':>4} {'rank 1':>8} {'top-5':>8} {'fora':>7}"]
    todas: list[int] = []
    for rotulo, posicoes in placar.items():
        todas.extend(posicoes)
        linhas.append(_linha(rotulo, posicoes))
    linhas.append(_linha("TOTAL", todas))
    return "\n".join(linhas)


def _linha(rotulo: str, posicoes: list[int]) -> str:
    n = len(posicoes) or 1
    r1 = sum(1 for p in posicoes if p == 1)
    t5 = sum(1 for p in posicoes if 1 <= p <= 5)
    fora = sum(1 for p in posicoes if p == 0)
    return (f"{rotulo:>10} {len(posicoes):>4} "
            f"{r1/n:>7.0%} {t5/n:>7.0%} {fora/n:>6.0%}")


def _buscar_na_producao(denso):
    return cliente().query_points(
        collection_name=config.COLECAO_FRAGMENTOS, query=denso,
        using="denso", limit=PROFUNDIDADE, with_payload=True,
    ).points


def _indexar_temporaria(fragmentos: list[dict], alvo: int, sobreposicao: int) -> int:
    """Reconstrói a coleção descartável com o recorte candidato. Devolve nº de pontos."""
    qd = cliente()
    qd.delete_collection(collection_name=COLECAO_TEMPORARIA)
    qd.create_collection(
        collection_name=COLECAO_TEMPORARIA,
        vectors_config={"denso": models.VectorParams(
            size=config.DIMENSAO_DENSA, distance=models.Distance.COSINE)},
    )

    unidades = []
    for fragmento in fragmentos:
        # alvo 0 = controle: o fragmento inteiro, como está hoje em produção
        pedacos = ([fragmento["texto"]] if alvo == 0
                   else trechos_de(fragmento["texto"], alvo, sobreposicao))
        for indice, pedaco in enumerate(pedacos):
            unidades.append((fragmento, indice, f"{fragmento['trilha']}\n\n{pedaco}"))

    enviados = 0
    for comeco in range(0, len(unidades), 32):
        lote = unidades[comeco:comeco + 32]
        densos, _ = codificar_documentos([texto for _, _, texto in lote])
        qd.upsert(
            collection_name=COLECAO_TEMPORARIA,
            points=[
                models.PointStruct(
                    id=enviados + posicao,
                    vector={"denso": denso},
                    payload={"livro_id": fragmento["livro_id"],
                             "caminho": fragmento["caminho"],
                             "trecho_indice": indice},
                )
                for posicao, ((fragmento, indice, _), denso)
                in enumerate(zip(lote, densos))
            ],
            wait=True,
        )
        enviados += len(lote)
        print(f"  indexando: {enviados}/{len(unidades)}", flush=True)
    return enviados


def _buscar_na_temporaria(denso):
    return cliente().query_points(
        collection_name=COLECAO_TEMPORARIA, query=denso,
        using="denso", limit=PROFUNDIDADE * 4, with_payload=True,
    ).points


def main() -> int:
    analisador = argparse.ArgumentParser(
        prog="python tools/avaliar_busca.py",
        description="Mede auto-recuperação densa. Não escreve no acervo.")
    analisador.add_argument("--linha-base", action="store_true",
                            help="mede contra a coleção de produção")
    analisador.add_argument("--varrer", action="store_true",
                            help="compara recortes candidatos em coleção descartável")
    analisador.add_argument("--amostra", type=int, default=300,
                            help="fragmentos indexados na varredura (0 = todos)")
    lidos = analisador.parse_args()

    if not (lidos.linha_base or lidos.varrer):
        analisador.error("escolha --linha-base ou --varrer")

    fragmentos = _fragmentos()
    print(f"{len(fragmentos)} fragmentos indexáveis no acervo")

    if lidos.linha_base:
        consultas = _consultas(fragmentos)
        print(f"{len(consultas)} consultas")
        placar = _medir(consultas, _buscar_na_producao)
        print(_relatorio("linha de base — coleção de produção", placar))

    if lidos.varrer:
        aleatorio = random.Random(SEMENTE)
        corpo = list(fragmentos)
        if lidos.amostra and lidos.amostra < len(corpo):
            aleatorio.shuffle(corpo)
            corpo = corpo[:lidos.amostra]
        consultas = _consultas(corpo)
        print(f"varredura sobre {len(corpo)} fragmentos, {len(consultas)} consultas")
        print("ATENÇÃO: números da varredura só se comparam ENTRE SI —")
        print("o corpo é menor que o acervo, então não batem com --linha-base.\n")

        # (alvo, sobreposicao); alvo 0 é o controle "como está hoje"
        candidatos = [(0, 0), (150, 1), (200, 0), (200, 1), (250, 1), (350, 1)]
        for alvo, sobreposicao in candidatos:
            rotulo = ("controle: fragmento inteiro" if alvo == 0
                      else f"alvo {alvo} palavras, sobreposição {sobreposicao}")
            print(f"\n--- {rotulo} ---")
            pontos = _indexar_temporaria(corpo, alvo, sobreposicao)
            placar = _medir(consultas, _buscar_na_temporaria)
            print(f"{pontos} pontos indexados")
            print(_relatorio(rotulo, placar))

        cliente().delete_collection(collection_name=COLECAO_TEMPORARIA)
        print(f"\ncoleção {COLECAO_TEMPORARIA} apagada")

    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: Verificar que o avaliador roda e não escreve no acervo**

Antes de medir, guardar o estado para comparar depois:

Run: `python -m research listar`
Anotar as 4 linhas.

- [ ] **Step 3: Medir a linha de base**

Run: `python tools/avaliar_busca.py --linha-base 2>&1 | tee docs/medicoes/2026-07-28-linha-base-busca.txt`

Expected: uma tabela por faixa mais a linha TOTAL. Os números de hoje, medidos com o mesmo método, foram: **rank 1 = 39%, top-5 = 64%, fora = 22%**. O resultado deve ficar próximo disso (a amostragem tem semente fixa, então deve bater exatamente se nada mudou no acervo).

Se divergir muito de 22% de "fora", **parar e investigar** antes de seguir — significa que o acervo mudou entre a spec e agora, e a linha de base ficaria comparando coisas diferentes.

- [ ] **Step 4: Confirmar que o acervo não foi tocado**

Run: `python -m research listar`
Expected: idêntico ao Step 2.

- [ ] **Step 5: Documentar o comando**

Em `docs/COMANDOS.md`, acrescentar uma seção ao fim:

```markdown
## Avaliação da busca (`tools/avaliar_busca.py`)

Mede auto-recuperação densa: uma frase tirada do meio de um fragmento deve
trazer o próprio fragmento. É a régua para saber se uma mudança no índice
melhorou ou piorou o recall.

```bash
python tools/avaliar_busca.py --linha-base       # mede a coleção de produção
python tools/avaliar_busca.py --varrer           # compara recortes candidatos
python tools/avaliar_busca.py --varrer --amostra 0   # varredura no acervo inteiro (lento)
```

Nenhum dos modos escreve no acervo. A varredura usa uma coleção Qdrant
temporária (`avaliacao_temporaria`), apagada ao fim.

Os números da varredura só se comparam entre si — ela indexa uma amostra menor
que o acervo, então não batem com `--linha-base`.
```

- [ ] **Step 6: Commit**

```bash
git add tools/avaliar_busca.py docs/COMANDOS.md docs/medicoes/2026-07-28-linha-base-busca.txt
git commit -m "feat: avaliador de auto-recuperacao densa e linha de base medida"
```

---

### Task 3: Calibrar o recorte

**Files:**
- Modify: `comum/config.py` (valores de `TRECHO_ALVO` e `TRECHO_SOBREPOSICAO_FRASES`)
- Create: `docs/medicoes/2026-07-28-calibracao-trechos.txt` (saída da varredura, versionada)

**Interfaces:**
- Consumes: `python tools/avaliar_busca.py --varrer` (Tarefa 2)
- Produces: os valores finais de `config.TRECHO_ALVO` e `config.TRECHO_SOBREPOSICAO_FRASES`, que a Tarefa 4 usa ao indexar.

Esta tarefa **não escreve código de produção além de dois números**. O trabalho é rodar a medição e escolher com base nela.

- [ ] **Step 1: Rodar a varredura**

A varredura embeda a amostra inteira uma vez por configuração, em CPU. São 6 configurações sobre 300 fragmentos — conte com 40 a 60 minutos. Rodar em segundo plano.

Run: `python tools/avaliar_busca.py --varrer --amostra 300 2>&1 | tee docs/medicoes/2026-07-28-calibracao-trechos.txt`

Expected: seis blocos de relatório, um por configuração, começando pelo controle `(0, 0)`.

- [ ] **Step 2: Escolher pela linha TOTAL**

Critério de escolha, nesta ordem de prioridade:

1. **Menor "fora"** — é a métrica que corresponde ao sintoma relatado (o trecho que não aparece de jeito nenhum).
2. Empate em "fora": **maior top-5**.
3. Empate nos dois: **maior alvo**, porque menos trechos significa índice menor e ingestão mais rápida.

O controle `(0, 0)` reproduz o comportamento atual dentro da varredura. **Se nenhuma configuração bater o controle, parar e reportar** — significa que a premissa do design não se confirmou nesta amostra, e a decisão de seguir é do usuário, não do implementador.

- [ ] **Step 3: Gravar os valores escolhidos**

Em `comum/config.py`, atualizar os padrões das duas constantes para os valores vencedores. Exemplo, se a vencedora tiver sido alvo 200 com sobreposição 1 (os valores iniciais), nada muda e isso deve ser dito no relatório da tarefa.

Acrescentar ao comentário do bloco a referência ao dado:

```python
# Valores escolhidos pela varredura de 2026-07-28 — ver docs/medicoes/2026-07-28-calibracao-trechos.txt
```

- [ ] **Step 4: Confirmar que o acervo segue intacto**

Run: `python -m research listar`
Expected: as mesmas 4 linhas de sempre.

Run: `python -c "from comum.qdrant import cliente; print([c.name for c in cliente().get_collections().collections])"`
Expected: `['fragmentos', 'divisoes', 'entidades']` — sem `avaliacao_temporaria`, que a varredura apaga ao fim.

- [ ] **Step 5: Commit**

```bash
git add comum/config.py docs/medicoes/2026-07-28-calibracao-trechos.txt
git commit -m "feat: calibra o recorte em trechos pela varredura medida"
```

---

### Task 4: Indexação N:1 no Qdrant

**Files:**
- Modify: `comum/bge.py:55-58`
- Modify: `research/gravar_vetores.py:31-58`

**Interfaces:**
- Consumes: `research.fragmentar.trechos_de(texto) -> list[str]` (Tarefa 1); os valores calibrados de `config.TRECHO_ALVO` e `config.TRECHO_SOBREPOSICAO_FRASES` (Tarefa 3)
- Produces: a coleção `fragmentos` passa a ter N pontos por fragmento. **O payload não muda de formato** — continua carregando `livro_id` e `caminho` do fragmento pai, mais um campo novo `trecho_indice` (inteiro, só para depuração). A Tarefa 5 depende disso: as estratégias de busca leem `payload["caminho"]` e recebem a chave do pai, como sempre.

- [ ] **Step 1: Corrigir o truncamento no BGE-M3**

Em `comum/bge.py`, na função `codificar_documentos`, trocar `max_length=1024` por `max_length=8192` e acrescentar o porquê:

```python
    saida = modelo().encode(
        # 8192 é o nativo do BGE-M3. O trecho fica muito abaixo disso, então o
        # teto nunca morde — é rede de segurança, não ajuste de desempenho. O
        # custo de computação é pelo comprimento real da entrada, não pelo teto.
        # Com 1024 (o valor anterior) treze fragmentos deste acervo eram cortados
        # em silêncio, incluindo a Analogia do Sol em 55201/3.f78.
        textos, batch_size=8, max_length=8192,
        return_dense=True, return_sparse=True, return_colbert_vecs=False,
    )
```

- [ ] **Step 2: Reescrever `gravar()` para N pontos por fragmento**

Em `research/gravar_vetores.py`, acrescentar o import e substituir a função `gravar` inteira:

```python
from .fragmentar import trechos_de
```

```python
def gravar(fragmentos: list[Fragmento]) -> int:
    """Codifica os trechos dos fragmentos indexáveis. Devolve quantos pontos foram enviados.

    Um fragmento vira N pontos, um por trecho, todos com a chave do fragmento
    PAI no payload — a busca recupera trechos mas devolve fragmentos, e nada em
    `search/` depois da fusão precisa saber que trecho existe.

    Apaga os pontos do livro antes de inserir. A relação é 1:N e o número de
    trechos pode cair entre duas ingestões (o parâmetro mudou, ou o texto foi
    reparseado). Sem a limpeza, os pontos de índice alto sobreviveriam órfãos:
    vetores de texto que não existe mais, ainda competindo no ranking.
    """
    indexaveis = [f for f in fragmentos if f.indexavel]
    if not indexaveis:
        return 0

    for livro_id in {f.livro_id for f in indexaveis}:
        remover(livro_id)

    unidades = [
        (fragmento, indice, f"{fragmento.trilha}\n\n{trecho}")
        for fragmento in indexaveis
        for indice, trecho in enumerate(trechos_de(fragmento.texto))
    ]

    qd = cliente()
    enviados = 0
    for inicio in range(0, len(unidades), LOTE):
        lote = unidades[inicio:inicio + LOTE]
        densos, esparsos = codificar_documentos([texto for _, _, texto in lote])
        pontos = [
            models.PointStruct(
                id=ponto_id(f"{fragmento.chave}#{indice}"),
                vector={
                    "denso": denso,
                    "esparso": models.SparseVector(
                        indices=list(esparso.keys()), values=list(esparso.values())
                    ),
                },
                payload={**_payload(fragmento), "trecho_indice": indice},
            )
            for (fragmento, indice, _), denso, esparso in zip(lote, densos, esparsos)
        ]
        qd.upsert(collection_name=config.COLECAO_FRAGMENTOS, points=pontos, wait=True)
        enviados += len(pontos)
        print(f"  vetores: {enviados}/{len(unidades)}")
    return enviados
```

- [ ] **Step 3: Verificar num livro só, sem tocar nos outros**

O livro 1656 (*Apology*) é o menor: 34 fragmentos. **Não usar `python -m research
ingerir --forcar`** — o pipeline completo roda o passo 6 (extração de conhecimento),
que faz `INSERT` sem `ON CONFLICT` em `assercao` (`research/extrair_entidades.py:95`,
append-only por design). Rodar o pipeline inteiro só para testar a indexação
duplicaria as asserções já extraídas do livro, sem necessidade — a Tarefa 6 faz wipe
total de qualquer forma.

Chamar `gravar_vetores.gravar()` direto sobre os fragmentos que já estão no Postgres:

Run:
```bash
python -c "
import psycopg
from comum import config
from comum.modelos import Fragmento
from research.gravar_vetores import gravar

with psycopg.connect(config.POSTGRES_DSN) as conexao:
    linhas = conexao.execute(
        'SELECT livro_id, caminho, caminho_divisao, obra_chave, ordem_global, '
        'trilha, titulo_divisao, texto, tipo, papel, voz, idioma, config_fts, '
        'autores, ano, n_palavras, pagina, ancora, confianca, divisao_sintetica, '
        'estrutura, marcas, indexavel FROM fragmento WHERE livro_id = 1656'
    ).fetchall()

fragmentos = [
    Fragmento(livro_id=l[0], caminho=l[1], caminho_divisao=l[2], obra_chave=l[3],
              ordem_global=l[4], trilha=l[5], titulo_divisao=l[6], texto=l[7],
              texto_indexado='', tipo=l[8], papel=l[9], voz=l[10], idioma=l[11],
              config_fts=l[12], autores=l[13] or [], ano=l[14], n_palavras=l[15],
              pagina=l[16], ancora=l[17], confianca=l[18] or 0.0,
              divisao_sintetica=l[19], estrutura=l[20] or {}, marcas=l[21] or [],
              indexavel=l[22])
    for l in linhas
]
enviados = gravar(fragmentos)
print(f'pontos enviados: {enviados} (fragmentos indexaveis: {sum(1 for f in fragmentos if f.indexavel)})')
"
```
Expected: pontos enviados maior que o número de fragmentos indexáveis (34) — algo em
torno de 60 a 90.

- [ ] **Step 4: Confirmar a relação N:1 no Qdrant**

Run:
```bash
python -c "
from comum.qdrant import cliente
from comum import config
qd = cliente()
total = qd.count(config.COLECAO_FRAGMENTOS,
                 count_filter={'must':[{'key':'livro_id','match':{'value':1656}}]}).count
res = qd.scroll(config.COLECAO_FRAGMENTOS,
                scroll_filter={'must':[{'key':'livro_id','match':{'value':1656}}]},
                limit=5, with_payload=True)[0]
print('pontos do livro 1656:', total, '(fragmentos indexaveis: 34)')
for p in res:
    print(' ', p.payload['caminho'], 'trecho', p.payload['trecho_indice'])
"
```
Expected: mais de 34 pontos; os `caminho`s são os do fragmento pai (`3.f11`, não `3.f11#0`); `trecho_indice` presente e começando em 0.

- [ ] **Step 5: Confirmar que o Postgres não mudou**

Run: `python -m research listar`
Expected: o livro 1656 mantém `pg=34 idx=34 neo=34`. Só a coluna `qd` sobe.

Um `qd` maior que `idx` é agora o estado **correto** e esperado — `research/listar` vai passar a mostrar divergência entre bancos. Isso é ruído do relatório, não defeito. Não corrigir aqui: a Tarefa 6 trata disso depois da migração completa, quando todos os livros estiverem no formato novo.

- [ ] **Step 6: Commit**

```bash
git add comum/bge.py research/gravar_vetores.py
git commit -m "feat: indexa um ponto por trecho, com a chave do fragmento pai no payload"
```

---

### Task 5: Pooling por máximo e profundidade de candidatos

**Files:**
- Modify: `search/fusao.py:13-27`
- Modify: `search/buscar.py:25`
- Modify: `comum/config.py` (bloco `---- busca ----`)

**Interfaces:**
- Consumes: a coleção com N pontos por fragmento (Tarefa 4)
- Produces: nenhuma interface nova. `fundir()` mantém exatamente a mesma assinatura e o mesmo tipo de retorno — `list[tuple[str, float, dict[str, float]]]`. `buscar()` também. Nada a jusante muda.

- [ ] **Step 1: Acrescentar a constante de profundidade**

Em `comum/config.py`, no bloco `# ---- busca ----`, logo depois de `TOP_PADRAO`:

```python
# Quantos resultados cada estratégia devolve antes da fusão. Com um ponto por
# TRECHO, vários resultados colapsam no mesmo fragmento pai — 60 trechos viram
# bem menos pais distintos. O valor cobre essa perda de profundidade.
LIMITE_ESTRATEGIA = _inteiro("LIMITE_ESTRATEGIA", 150)
```

- [ ] **Step 2: Usar a constante no fan-out**

Em `search/buscar.py`, na função `_rodar_estrategias`, trocar o `60` literal:

```python
            nome: executor.submit(modulo.executar, consulta, filtros,
                                  config.LIMITE_ESTRATEGIA)
```

- [ ] **Step 3: Colapsar por chave antes do RRF**

Em `search/fusao.py`, acrescentar a função e usá-la em `fundir`:

```python
def _melhor_por_chave(resultados: list[Resultado]) -> list[Resultado]:
    """Colapsa vários trechos do mesmo fragmento na melhor ocorrência.

    O índice tem um ponto por trecho, mas o payload carrega a chave do
    fragmento PAI — então uma lista pode trazer o mesmo pai várias vezes.
    Somar as contribuições daria vantagem a fragmento longo, que tem mais
    trechos e portanto mais bilhetes de loteria no sorteio. Preservar só a
    primeira ocorrência faz o pai valer o rank do seu melhor trecho, que é o
    comportamento padrão de recuperação com documento-pai.

    A lista chega ordenada por relevância, então a primeira é a melhor.
    """
    vistos: set[str] = set()
    colapsados: list[Resultado] = []
    for resultado in resultados:
        if resultado.chave in vistos:
            continue
        vistos.add(resultado.chave)
        colapsados.append(resultado)
    return colapsados
```

E dentro de `fundir`, trocar o laço interno:

```python
    for estrategia, resultados in listas.items():
        peso = config.PESOS.get(estrategia, 1.0)
        for posicao, resultado in enumerate(_melhor_por_chave(resultados), start=1):
```

- [ ] **Step 4: Escrever o teste do colapso**

Criar `tests/test_fusao.py`:

```python
"""Testes da fusão RRF — função pura sobre listas de Resultado."""
from __future__ import annotations

from comum.modelos import Resultado
from search.fusao import _melhor_por_chave, fundir


def _r(livro_id: int, caminho: str, score: float) -> Resultado:
    return Resultado(livro_id=livro_id, caminho=caminho,
                     score=score, estrategia="densa")


def test_colapso_preserva_a_primeira_ocorrencia():
    lista = [_r(1, "a", 0.9), _r(1, "a", 0.8), _r(1, "b", 0.7)]
    colapsada = _melhor_por_chave(lista)
    assert [r.chave for r in colapsada] == ["1:a", "1:b"]
    assert colapsada[0].score == 0.9


def test_colapso_preserva_a_ordem():
    lista = [_r(1, "b", 0.9), _r(1, "a", 0.8), _r(1, "b", 0.7)]
    assert [r.chave for r in _melhor_por_chave(lista)] == ["1:b", "1:a"]


def test_colapso_de_lista_vazia():
    assert _melhor_por_chave([]) == []


def test_fragmento_longo_nao_ganha_por_ter_mais_trechos():
    """O pai com 4 trechos ranqueados nao pode passar na frente de quem ficou em 1o."""
    lista = [_r(1, "curto", 0.9)] + [_r(1, "longo", 0.8) for _ in range(4)]
    fundidos = fundir({"densa": lista})
    assert fundidos[0][0] == "1:curto"


def test_fundir_mantem_o_formato_de_retorno():
    fundidos = fundir({"densa": [_r(1, "a", 0.9)]})
    chave, score, detalhe = fundidos[0]
    assert chave == "1:a"
    assert score > 0
    assert detalhe == {"densa": 0.9}
```

- [ ] **Step 5: Rodar os testes**

Run: `python -m pytest tests/ -v`
Expected: PASS — os 10 da Tarefa 1 mais os 5 novos.

Sem o colapso, `test_fragmento_longo_nao_ganha_por_ter_mais_trechos` falharia: as quatro contribuições de `1:longo` somariam `4 × 1/(60+n)` e passariam na frente de `1:curto`, que tem uma só.

- [ ] **Step 6: Verificar a busca ponta a ponta**

O livro 1656 já está no formato novo desde a Tarefa 4. Buscar algo dele:

Run: `python -m search "quem foi Meleto" --explicar --top 5`
Expected: passagens da *Apology* com `caminho` de fragmento (`3.f11`), sem nenhum sufixo `#0`. Nenhuma passagem repetida na lista.

- [ ] **Step 7: Commit**

```bash
git add search/fusao.py search/buscar.py comum/config.py tests/test_fusao.py
git commit -m "feat: colapsa trechos no fragmento pai pelo melhor rank antes do RRF"
```

---

### Task 6: Migração e verificação

**Files:**
- Create: `docs/medicoes/2026-07-28-resultado-busca.txt` (medição final, versionada)
- Modify: `README.md` (nota sobre a relação N:1 no relatório de contagens)

**Interfaces:**
- Consumes: tudo das tarefas 1 a 5
- Produces: a prova de que o design funcionou, ou de que não funcionou.

**Esta tarefa contém a única operação destrutiva do plano.** `python -m infra reset` apaga Postgres, Qdrant e Neo4j inteiros, incluindo as asserções já extraídas dos 4 livros. Elas são reextraídas na reingestão.

- [ ] **Step 1: Pedir confirmação explícita ao usuário**

Antes de rodar qualquer coisa desta tarefa, apresentar ao usuário:

```
A migração vai apagar os três bancos e reingerir os 4 livros do zero:
  - Postgres: 4 livros, 920 fragmentos, todas as asserções
  - Qdrant: as três coleções
  - Neo4j: o grafo inteiro

As asserções são reextraídas na reingestão (passo 6 do pipeline).
O comando `infra reset` exige digitar APAGAR para confirmar.

Posso prosseguir?
```

**Não prosseguir sem resposta afirmativa.** Se o usuário recusar, a tarefa fica bloqueada e isso é reportado — não há caminho alternativo que produza a verificação.

- [ ] **Step 2: Apagar tudo**

Run: `python -m infra reset`
Digitar `APAGAR` quando solicitado.

- [ ] **Step 3: Recriar a infraestrutura**

Run: `python -m infra start`
Expected: `infraestrutura pronta.` com as três coleções criadas.

- [ ] **Step 4: Reingerir os 4 livros**

O HTML já está em `.cache_gutendex/`, então não há rede envolvida. A extração de conhecimento (passo 6) é a parte lenta — conte com 20 a 40 minutos no total. Rodar em segundo plano.

Run: `python -m research ingerir 11 1656 2680 55201 --forcar`
Expected: `balanço: 4 ingeridos · 0 falhos`.

Sobre o `--forcar`: hoje os quatro livros passam na porta de cobertura (a menor é 94.3%, do 55201, contra o `COBERTURA_MINIMA` de 90%). A flag está aí como rede de segurança caso o reparse mude alguma cobertura, não porque seja necessária.

- [ ] **Step 5: Conferir o estado dos bancos**

Run: `python -m research listar`
Expected: os 4 livros com `pg` e `idx` idênticos aos de hoje (92/91, 34/34, 184/184, 610/609) e `neo` igual ao `pg`. A coluna `qd` agora é **maior** que `idx` — é o comportamento correto do índice N:1.

- [ ] **Step 6: Documentar a divergência esperada no relatório**

`python -m infra status` e `python -m research listar` comparam contagens entre bancos e alertam quando divergem. Com o índice N:1 essa divergência passa a ser permanente e correta.

Em `README.md`, na seção que descreve `research listar` (ou, se não houver seção específica, junto da primeira menção ao comando), acrescentar:

```markdown
> A coluna `qd` (pontos no Qdrant) é maior que `idx` (fragmentos indexáveis) por
> construção: o índice guarda um ponto por **trecho** de ~200 palavras, e um
> fragmento tem vários. Ver `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`.
```

- [ ] **Step 7: Medir o resultado**

Run: `python tools/avaliar_busca.py --linha-base 2>&1 | tee docs/medicoes/2026-07-28-resultado-busca.txt`

Comparar com `docs/medicoes/2026-07-28-linha-base-busca.txt` (Tarefa 2). Critério de sucesso da spec §8, na linha TOTAL:

| métrica | linha de base | alvo |
|---|---|---|
| top-5 | 64% | **≥ 85%** |
| fora do top-20 | 22% | **≤ 5%** |

Se não bater, **reportar o número real sem maquiar**. O design tem um critério explícito justamente para que a falha seja visível. Não ajustar o critério para caber no resultado.

- [ ] **Step 8: Verificação qualitativa — a Analogia do Sol**

O caso concreto que motivou o diagnóstico: `55201/3.f78` tinha 664 tokens cortados, e a parte cortada continha a Analogia do Sol.

Run:
```bash
python -m search "a ideia do bem e o sol causa do conhecimento e da verdade" --json --top 10 | python -c "
import sys, json
b = sys.stdin.read(); d = json.loads(b[b.find('{'):])
for i, p in enumerate(d['passagens'], 1):
    f = p['fragmento']
    marca = '  <<< ALVO' if (f['livro_id'], f['caminho']) == (55201, '3.f78') else ''
    print(f\"{i}. {f['livro_id']}/{f['caminho']} score {p['score']:.4f}{marca}\")
"
```
Expected: `55201/3.f78` aparece na lista. Antes desta mudança ele não aparecia nem no top-10.

- [ ] **Step 9: Commit**

```bash
git add docs/medicoes/2026-07-28-resultado-busca.txt README.md
git commit -m "feat: migra o acervo para o indice por trechos e registra a medicao final"
```

---

## Notas para quem implementa

**O acervo é o laboratório.** As tarefas 1 a 3 foram desenhadas para não escrever nele, porque a linha de base medida na Tarefa 2 é o único ponto de comparação que existe. Se alguma tarefa dessas alterar `fragmento`, a coleção `fragmentos` ou o Neo4j, a verificação da Tarefa 6 perde o sentido.

**A Tarefa 4 deixa o acervo em estado misto de propósito** — só o livro 1656 no formato novo, os outros três no antigo. Isso é intencional: permite verificar a mudança sem pagar a reingestão inteira. A Tarefa 6 uniformiza.

**Os bancos precisam estar de pé** (`python -m infra status`). Se o Docker Desktop estiver parado, `python -m infra start` sobe os três containers.

**Modelos em CPU são lentos.** O BGE-M3 leva 15-25 s para carregar e cerca de 0,8 s por item codificado. Qualquer comando que embeda em lote deve rodar em segundo plano.

**O aviso de versão do Qdrant** (`client version 1.18.0 is incompatible with server version 1.12.4`) aparece em toda execução e é pré-existente. Não é parte deste trabalho e não deve ser "corrigido" de passagem.
