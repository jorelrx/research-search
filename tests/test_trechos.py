"""Testes do recorte em trechos — função pura, sem banco, sem rede, sem modelo."""
from __future__ import annotations

import pytest

from comum import config
from research.fragmentar import trechos_de


@pytest.fixture(autouse=True)
def alvo_pequeno(monkeypatch):
    """Alvo pequeno torna os casos legíveis. Ajustado para permitir sobreposição."""
    monkeypatch.setattr(config, "TRECHO_ALVO", 25)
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
    juntos = " ".join(trechos_de(texto))
    assert juntos.count("a a a") == 1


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
