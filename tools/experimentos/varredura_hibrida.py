"""Varredura de tamanho de chunk medindo o PIPELINE REAL (densa+esparsa via RRF).

Diferenca crucial para tools/avaliar_busca.py --varrer, que mede so' o vetor denso:
aqui a coleccao temporaria recebe OS DOIS vetores (denso e esparso, mesmo forward
pass do BGE-M3, mesma config IDF da producao) e a fusao usa `search.fusao.fundir`
de verdade — incluindo o colapso de trechos no fragmento pai.

Sem Neo4j: a estrategia grafo fica fora por decisao explicita (medido em A/B que
ela piora o ranking em 15/15 consultas onde faz diferenca).

Dois modos de consulta:
  - verbatim: a frase do meio do fragmento, literal (favorece a esparsa)
  - degradada: so' metade das palavras de conteudo, alternadas — proxy barato e
    deterministico de parafrase, para ver se o tamanho do chunk importa mais
    quando a sobreposicao lexical cai
"""
import random
import re
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "src")

import psycopg
from qdrant_client import models

from infrastructure.config.settings import settings
from infrastructure.embeddings.bge_m3 import encode_documents as codificar_documentos, encode_query as codificar_pergunta
from infrastructure.persistence.qdrant.client import client as cliente
from application.chunking.slice_windows import SliceWindows
from domain.chunking.chunking_policy import WindowPolicy
from domain.retrieval.query import _STOPWORDS
from domain.retrieval.result import Result
from domain.retrieval.rrf import fuse

def trechos_de(text: str, alvo: int | None = None, sobreposicao: int | None = None) -> list[str]:
    """Wrapper for backward compatibility."""
    target = alvo if alvo is not None else 150
    overlap = sobreposicao if sobreposicao is not None else 1
    slicer = SliceWindows(WindowPolicy(target=target, overlap_sentences=overlap))
    windows = slicer(text)
    return [window.text for window in windows]

SEMENTE = 42
FAIXAS = [(25, 150), (150, 300), (300, 450), (450, 600), (600, 800), (800, 10_000)]
CONSULTAS_POR_FAIXA = 10
LIMITE = 80
COLECAO = "varredura_hibrida_temp"
AMOSTRA = 300

# (alvo, sobreposicao); alvo 0 = controle, fragmento inteiro sem recorte
CANDIDATOS = [(0, 0), (100, 1), (150, 1), (250, 1), (400, 1)]


def carregar_fragmentos() -> list[dict]:
    with psycopg.connect(settings().postgres_dsn) as conexao:
        linhas = conexao.execute(
            "SELECT livro_id, caminho, trilha, texto, n_palavras "
            "  FROM fragmento WHERE indexavel ORDER BY livro_id, ordem_global"
        ).fetchall()
    return [{"livro_id": l[0], "caminho": l[1], "trilha": l[2],
             "texto": l[3], "n_palavras": l[4]} for l in linhas]


def frases_longas(texto: str) -> list[str]:
    partes = re.split(r"(?<=[.!?])\s+", texto)
    return [p.strip() for p in partes if len(p.split()) >= 12]


def degradar(frase: str) -> str:
    """Metade das palavras de conteudo, alternadas. Proxy de parafrase."""
    palavras = [p for p in re.findall(r"[\wÀ-ÿ]+", frase)
                if p.lower() not in _STOPWORDS]
    return " ".join(palavras[::2])


def montar_consultas(fragmentos: list[dict]) -> list[tuple]:
    """(faixa, fragmento, frase_verbatim, frase_degradada). Semente fixa."""
    aleatorio = random.Random(SEMENTE)
    consultas = []
    for minimo, maximo in FAIXAS:
        rotulo = f"{minimo}-{maximo}"
        candidatos = [f for f in fragmentos if minimo <= f["n_palavras"] < maximo]
        aleatorio.shuffle(candidatos)
        escolhidos = 0
        for fragmento in candidatos:
            frases = frases_longas(fragmento["texto"])
            if len(frases) < 3:
                continue
            frase = frases[len(frases) // 2]
            consultas.append((rotulo, fragmento, frase, degradar(frase)))
            escolhidos += 1
            if escolhidos >= CONSULTAS_POR_FAIXA:
                break
    return consultas


def indexar(fragmentos: list[dict], alvo: int, sobreposicao: int) -> int:
    qd = cliente()
    try:
        qd.delete_collection(collection_name=COLECAO)
    except Exception:
        pass
    qd.create_collection(
        collection_name=COLECAO,
        vectors_config={"dense": models.VectorParams(
            size=settings().dense_dim, distance=models.Distance.COSINE)},
        sparse_vectors_config={"sparse": models.SparseVectorParams(
            modifier=models.Modifier.IDF)},
    )

    unidades = []
    for fragmento in fragmentos:
        pedacos = ([fragmento["texto"]] if alvo == 0
                   else trechos_de(fragmento["texto"], alvo, sobreposicao))
        for indice, pedaco in enumerate(pedacos):
            unidades.append((fragmento, indice, f"{fragmento['trilha']}\n\n{pedaco}"))

    enviados = 0
    for comeco in range(0, len(unidades), 32):
        lote = unidades[comeco:comeco + 32]
        densos, esparsos = codificar_documentos([t for _, _, t in lote])
        qd.upsert(
            collection_name=COLECAO,
            points=[
                models.PointStruct(
                    id=enviados + posicao,
                    vector={"dense": denso,
                            "sparse": models.SparseVector(
                                indices=list(esparso.keys()),
                                values=list(esparso.values()))},
                    payload={"book_id": frag["livro_id"], "path": frag["caminho"]},
                )
                for posicao, ((frag, _, _), denso, esparso)
                in enumerate(zip(lote, densos, esparsos))
            ],
            wait=True,
        )
        enviados += len(lote)
        if enviados % 320 == 0 or enviados >= len(unidades):
            print(f"    indexando {enviados}/{len(unidades)}", flush=True)
    return enviados


def buscar_hibrido(denso, esparso) -> list[str]:
    """densa + esparsa fundidas com o RRF REAL. Devolve chaves ordenadas."""
    qd = cliente()
    pontos_d = qd.query_points(collection_name=COLECAO, query=denso,
                               using="dense", limit=LIMITE, with_payload=True).points
    pontos_e = qd.query_points(
        collection_name=COLECAO,
        query=models.SparseVector(indices=list(esparso.keys()),
                                  values=list(esparso.values())),
        using="sparse", limit=LIMITE, with_payload=True).points

    def para_resultado(pontos, nome):
        return [Result(book_id=p.payload["book_id"], path=p.payload["path"],
                       score=float(p.score), strategy=nome) for p in pontos]

    fundidos = fuse({"dense": para_resultado(pontos_d, "dense"),
                     "sparse": para_resultado(pontos_e, "sparse")},
                    weights={}, k=settings().rrf_k, cutoff=LIMITE)
    return [chave for chave, _, _ in fundidos]


def posicao(chaves: list[str], livro_id: int, caminho: str) -> int:
    alvo = f"{livro_id}:{caminho}"
    return chaves.index(alvo) + 1 if alvo in chaves else 0


def linha(rotulo: str, posicoes: list[int]) -> str:
    n = len(posicoes) or 1
    r1 = sum(1 for p in posicoes if p == 1)
    t5 = sum(1 for p in posicoes if 1 <= p <= 5)
    fora = sum(1 for p in posicoes if p == 0)
    return f"{rotulo:>12} {len(posicoes):>4} {r1/n:>7.0%} {t5/n:>7.0%} {fora/n:>6.0%}"


def relatorio(titulo: str, placar: dict[str, list[int]]) -> None:
    print(f"\n  --- {titulo} ---")
    print(f"{'faixa':>12} {'n':>4} {'rank 1':>8} {'top-5':>8} {'fora':>7}")
    todas = []
    for rotulo, posicoes in placar.items():
        todas.extend(posicoes)
        print(linha(rotulo, posicoes))
    print(linha("TOTAL", todas))
    return todas


def main() -> None:
    fragmentos = carregar_fragmentos()
    print(f"{len(fragmentos)} fragmentos indexaveis no acervo")

    aleatorio = random.Random(SEMENTE)
    corpo = list(fragmentos)
    if AMOSTRA and AMOSTRA < len(corpo):
        aleatorio.shuffle(corpo)
        corpo = corpo[:AMOSTRA]

    consultas = montar_consultas(corpo)
    print(f"varredura sobre {len(corpo)} fragmentos, {len(consultas)} consultas")
    print("NOTA: numeros so' se comparam ENTRE SI (amostra menor que o acervo)\n")

    # vetores das perguntas: calculados UMA vez, reusados em todas as configuracoes
    print("codificando as perguntas uma unica vez...")
    vetores = []
    for rotulo, fragmento, verbatim, degradada in consultas:
        vetores.append((rotulo, fragmento,
                        codificar_pergunta(verbatim),
                        codificar_pergunta(degradada)))
    print(f"  {len(vetores)} perguntas x 2 modos codificadas\n")

    resumo = {}
    for alvo, sobreposicao in CANDIDATOS:
        nome = ("controle: fragmento inteiro" if alvo == 0
                else f"alvo {alvo}, sobreposicao {sobreposicao}")
        print(f"\n{'='*70}\n{nome}")
        pontos = indexar(corpo, alvo, sobreposicao)
        print(f"  {pontos} pontos indexados")

        placar_v, placar_d = {}, {}
        for rotulo, fragmento, (dv, ev), (dd, ed) in vetores:
            chaves_v = buscar_hibrido(dv, ev)
            chaves_d = buscar_hibrido(dd, ed)
            placar_v.setdefault(rotulo, []).append(
                posicao(chaves_v, fragmento["livro_id"], fragmento["caminho"]))
            placar_d.setdefault(rotulo, []).append(
                posicao(chaves_d, fragmento["livro_id"], fragmento["caminho"]))

        tv = relatorio("consulta VERBATIM (favorece esparsa)", placar_v)
        td = relatorio("consulta DEGRADADA (proxy de parafrase)", placar_d)
        resumo[nome] = (tv, td, pontos)

    print(f"\n\n{'='*70}\nRESUMO — TOTAL por configuracao\n{'='*70}")
    print(f"{'configuracao':>30} {'pontos':>7} | {'verbatim r1/t5/fora':>22} | {'degradada r1/t5/fora':>22}")
    for nome, (tv, td, pontos) in resumo.items():
        def fmt(t):
            n = len(t) or 1
            return (f"{sum(1 for p in t if p==1)/n:>5.0%}"
                    f"{sum(1 for p in t if 1<=p<=5)/n:>6.0%}"
                    f"{sum(1 for p in t if p==0)/n:>6.0%}")
        print(f"{nome:>30} {pontos:>7} | {fmt(tv):>22} | {fmt(td):>22}")

    cliente().delete_collection(collection_name=COLECAO)
    print(f"\ncolecao {COLECAO} apagada")


if __name__ == "__main__":
    main()
