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
