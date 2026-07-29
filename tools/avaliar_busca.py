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

from infrastructure.config.settings import settings                 # noqa: E402
from infrastructure.embeddings.bge_m3 import encode_documents as codificar_documentos, encode_query as codificar_pergunta      # noqa: E402
from infrastructure.persistence.qdrant.client import client as cliente  # noqa: E402
from application.chunking.slice_windows import SliceWindows
from domain.chunking.chunking_policy import WindowPolicy

def trechos_de(text: str, alvo: int | None = None, sobreposicao: int | None = None) -> list[str]:
    """Wrapper for backward compatibility."""
    target = alvo if alvo is not None else 150
    overlap = sobreposicao if sobreposicao is not None else 1
    slicer = SliceWindows(WindowPolicy(target=target, overlap_sentences=overlap))
    windows = slicer(text)
    return [window.text for window in windows]

SEMENTE = 42
FAIXAS = [(25, 150), (150, 300), (300, 450), (450, 600), (600, 800), (800, 10_000)]
CONSULTAS_POR_FAIXA = 6
PROFUNDIDADE = 20
# Tanto a produção quanto a coleção descartável são N pontos por fragmento
# (um por trecho) — nenhuma das duas é mais 1:1. O limite precisa sobrar
# margem para colapsar de volta a PROFUNDIDADE fragmentos distintos depois
# da deduplicação em `_melhor_por_chave` (ver search/fusao.py).
LIMITE_BUSCA = PROFUNDIDADE * 4
COLECAO_TEMPORARIA = "avaliacao_temporaria"


def _fragmentos() -> list[dict]:
    with psycopg.connect(settings().postgres_dsn) as conexao:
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
        chave = (ponto.payload["book_id"], ponto.payload["path"])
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


def _buscar(colecao: str, denso, usando: str = "dense"):
    return cliente().query_points(
        collection_name=colecao, query=denso,
        using=usando, limit=LIMITE_BUSCA, with_payload=True,
    ).points


def _indexar_temporaria(fragmentos: list[dict], alvo: int, sobreposicao: int) -> int:
    """Reconstrói a coleção descartável com o recorte candidato. Devolve nº de pontos."""
    qd = cliente()
    qd.delete_collection(collection_name=COLECAO_TEMPORARIA)
    qd.create_collection(
        collection_name=COLECAO_TEMPORARIA,
        vectors_config={"dense": models.VectorParams(
            size=settings().dense_dim, distance=models.Distance.COSINE)},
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
                    vector={"dense": denso},
                    payload={"book_id": fragmento["livro_id"],
                             "path": fragmento["caminho"],
                             "window_index": indice},
                )
                for posicao, ((fragmento, indice, _), denso)
                in enumerate(zip(lote, densos))
            ],
            wait=True,
        )
        enviados += len(lote)
        print(f"  indexando: {enviados}/{len(unidades)}", flush=True)
    return enviados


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
        placar = _medir(consultas, lambda denso: _buscar(settings().fragments_collection, denso))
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
            placar = _medir(consultas, lambda denso: _buscar(COLECAO_TEMPORARIA, denso))
            print(f"{pontos} pontos indexados")
            print(_relatorio(rotulo, placar))

        cliente().delete_collection(collection_name=COLECAO_TEMPORARIA)
        print(f"\ncoleção {COLECAO_TEMPORARIA} apagada")

    return 0


if __name__ == "__main__":
    sys.exit(main())
