"""Reciprocal Rank Fusion entre as listas das estratégias.

RRF combina rankings sem precisar que os scores sejam comparáveis entre si —
o score do Qdrant denso e o do esparso vivem em escalas diferentes, e é por
isso que somar score cru não funciona.
"""
from __future__ import annotations

from comum import config
from comum.modelos import Resultado


def fundir(listas: dict[str, list[Resultado]],
           corte: int = 40) -> list[tuple[str, float, dict[str, float]]]:
    """Devolve [(chave, score_fundido, {estrategia: score_bruto}), …] ordenado."""
    acumulado: dict[str, float] = {}
    detalhe: dict[str, dict[str, float]] = {}

    for estrategia, resultados in listas.items():
        peso = config.PESOS.get(estrategia, 1.0)
        for posicao, resultado in enumerate(resultados, start=1):
            chave = resultado.chave
            acumulado[chave] = acumulado.get(chave, 0.0) + peso / (config.RRF_K + posicao)
            detalhe.setdefault(chave, {})[estrategia] = resultado.score

    ordenado = sorted(acumulado.items(), key=lambda par: par[1], reverse=True)
    return [(chave, score, detalhe[chave]) for chave, score in ordenado[:corte]]
