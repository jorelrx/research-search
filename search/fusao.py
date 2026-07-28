"""Reciprocal Rank Fusion entre as listas das estratégias.

RRF combina rankings sem precisar que os scores sejam comparáveis entre si —
o score do Qdrant denso e o do esparso vivem em escalas diferentes, e é por
isso que somar score cru não funciona.
"""
from __future__ import annotations

from comum import config
from comum.modelos import Resultado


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


def fundir(listas: dict[str, list[Resultado]],
           corte: int = 40) -> list[tuple[str, float, dict[str, float]]]:
    """Devolve [(chave, score_fundido, {estrategia: score_bruto}), …] ordenado."""
    acumulado: dict[str, float] = {}
    detalhe: dict[str, dict[str, float]] = {}

    for estrategia, resultados in listas.items():
        peso = config.PESOS.get(estrategia, 1.0)
        for posicao, resultado in enumerate(_melhor_por_chave(resultados), start=1):
            chave = resultado.chave
            acumulado[chave] = acumulado.get(chave, 0.0) + peso / (config.RRF_K + posicao)
            detalhe.setdefault(chave, {})[estrategia] = resultado.score

    ordenado = sorted(acumulado.items(), key=lambda par: par[1], reverse=True)
    return [(chave, score, detalhe[chave]) for chave, score in ordenado[:corte]]
