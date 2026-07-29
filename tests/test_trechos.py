"""Testes do recorte em trechos — função pura, sem banco, sem rede, sem modelo."""
from __future__ import annotations

from application.chunking.slice_windows import SliceWindows
from domain.chunking.chunking_policy import WindowPolicy

def trechos_de(text: str, alvo: int | None = None, sobreposicao: int | None = None) -> list[str]:
    """Wrapper for backward compatibility with tests."""
    from comum import config
    target = alvo if alvo is not None else config.TRECHO_ALVO
    overlap = sobreposicao if sobreposicao is not None else config.TRECHO_SOBREPOSICAO_FRASES
    slicer = SliceWindows(WindowPolicy(target=target, overlap_sentences=overlap))
    windows = slicer(text)
    return [window.text for window in windows]


def _frase(palavra: str, quantas: int) -> str:
    return " ".join([palavra] * quantas) + "."


def test_texto_vazio_devolve_lista_vazia():
    assert trechos_de("") == []
    assert trechos_de("   ") == []


def test_texto_menor_que_o_alvo_devolve_um_trecho_so():
    texto = "Primeira frase curta. Segunda frase curta."
    assert trechos_de(texto, alvo=200, sobreposicao=1) == [texto]


def test_texto_sem_pontuacao_final_nao_perde_nada():
    texto = "uma frase sem ponto final"
    assert trechos_de(texto, alvo=200, sobreposicao=1) == [texto]


def test_corta_em_fronteira_de_sentenca():
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    trechos = trechos_de(texto, alvo=20, sobreposicao=1)
    assert len(trechos) > 1
    for trecho in trechos:
        assert trecho.endswith(".")


def test_sentenca_maior_que_o_alvo_vira_trecho_proprio_inteira():
    gigante = _frase("g", 50)
    trechos = trechos_de(f"{_frase('a', 5)} {gigante} {_frase('b', 5)}",
                         alvo=20, sobreposicao=1)
    assert gigante in trechos


def test_sobreposicao_repete_a_ultima_sentenca_do_anterior():
    """alvo=24: duas sentencas de 12 palavras cabem juntas, a sobreposicao fica visivel."""
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    trechos = trechos_de(texto, alvo=24, sobreposicao=1)
    assert len(trechos) > 1
    for anterior, seguinte in zip(trechos, trechos[1:]):
        ultima = anterior.split(". ")[-1]
        assert seguinte.startswith(ultima.rstrip("."))


def test_sem_sobreposicao_quando_desligada():
    """alvo=20: cada sentenca de 12 palavras vira trecho proprio (24 > 20)."""
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    assert trechos_de(texto, alvo=20, sobreposicao=0) == [
        _frase("a", 12), _frase("b", 12), _frase("c", 12)
    ]


def test_um_trecho_so_nao_gera_sobreposicao():
    texto = "Frase única e curta."
    assert trechos_de(texto, alvo=200, sobreposicao=1) == [texto]


def test_nenhuma_sentenca_se_perde():
    texto = " ".join(_frase(letra, 8) for letra in "abcdefghij")
    juntos = " ".join(trechos_de(texto, alvo=20, sobreposicao=1))
    for letra in "abcdefghij":
        assert f"{letra} {letra}" in juntos


def test_sempre_progride_em_texto_de_sentencas_gigantes():
    """Sentenças que estouram o alvo não podem travar o laço nem duplicar."""
    texto = " ".join(_frase(letra, 40) for letra in "abcde")
    trechos = trechos_de(texto, alvo=20, sobreposicao=1)
    assert len(trechos) == 5


def test_parametros_explicitos_vencem_a_config(monkeypatch):
    """Prova que alvo/sobreposicao explicitos ignoram a config, nao so' que combinam com ela."""
    from comum import config
    monkeypatch.setattr(config, "TRECHO_ALVO", 999)
    monkeypatch.setattr(config, "TRECHO_SOBREPOSICAO_FRASES", 5)
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    # a config (999) fundiria tudo num trecho so; o explicito (12) forca 3
    assert len(trechos_de(texto, alvo=12, sobreposicao=0)) == 3


def test_parametros_omitidos_usam_a_config(monkeypatch):
    from comum import config
    monkeypatch.setattr(config, "TRECHO_ALVO", 12)
    monkeypatch.setattr(config, "TRECHO_SOBREPOSICAO_FRASES", 0)
    texto = f"{_frase('a', 12)} {_frase('b', 12)} {_frase('c', 12)}"
    assert len(trechos_de(texto)) == 3
