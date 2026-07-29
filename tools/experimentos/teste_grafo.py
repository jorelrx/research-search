"""A/B: estrategia grafo ajuda ou atrapalha? Roda as mesmas consultas com e sem ela."""
import sys
sys.path.insert(0, ".")
sys.path.insert(0, "src")

from tools.avaliar_busca import _fragmentos, _consultas
from domain.retrieval.filters import Filters
from presentation.cli.container import build

fragmentos = _fragmentos()
consultas = _consultas(fragmentos)


def posicao_do_pai(passagens, livro_id, caminho):
    for i, p in enumerate(passagens, start=1):
        f = p.fragment
        if f.book_id == livro_id and f.path == caminho:
            return i
    return 0


def rodar(rotulo, search_acervo):
    placar = {}
    for faixa, fragmento, frase in consultas:
        passagens, candidatos, avisos = search_acervo(frase, Filters(), top=20)
        pos = posicao_do_pai(passagens, fragmento["livro_id"], fragmento["caminho"])
        placar.setdefault(faixa, []).append(pos)
    todas = []
    print(f"\n=== {rotulo} ===")
    print(f"{'faixa':>10} {'n':>3} {'rank1':>6} {'top5':>6} {'fora':>6}")
    for faixa, posicoes in placar.items():
        todas.extend(posicoes)
        n = len(posicoes)
        r1 = sum(1 for p in posicoes if p == 1)
        t5 = sum(1 for p in posicoes if 1 <= p <= 5)
        fora = sum(1 for p in posicoes if p == 0)
        print(f"{faixa:>10} {n:>3} {r1/n:>5.0%} {t5/n:>5.0%} {fora/n:>5.0%}")
    n = len(todas)
    r1 = sum(1 for p in todas if p == 1)
    t5 = sum(1 for p in todas if 1 <= p <= 5)
    fora = sum(1 for p in todas if p == 0)
    print(f"{'TOTAL':>10} {n:>3} {r1/n:>5.0%} {t5/n:>5.0%} {fora/n:>5.0%}")
    return placar


container = build()
search_com_grafo = container.search_acervo
placar_com = rodar("COM grafo (Neo4j ativo)", search_com_grafo)

# desliga a estrategia grafo sem precisar parar o container: remove do fan-out
import dataclasses
search_sem_grafo = dataclasses.replace(
    search_com_grafo,
    strategies=[s for s in search_com_grafo.strategies if s.name != "graph"],
)

placar_sem = rodar("SEM grafo (so densa+esparsa)", search_sem_grafo)

print("\n=== diferenca por consulta (so onde mudou) ===")
for faixa in placar_com:
    for i, (pc, ps) in enumerate(zip(placar_com[faixa], placar_sem[faixa])):
        if pc != ps:
            print(f"{faixa} consulta#{i}: com_grafo={pc or 'FORA'} sem_grafo={ps or 'FORA'}")
