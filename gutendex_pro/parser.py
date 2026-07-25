"""Orquestra o pipeline de parsing: metadados → boilerplate → índice → estratégias → normalizar → estatísticas."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup

from .modelos import (Livro, Diagnostico, Estatisticas, NotaRodape, Paragrafo,
                       Secao, Subcapitulo, _No)
from .metadados import extrair_metadados_header
from .html_util import SELETORES_BOILERPLATE, _remover_boilerplate_legado, HEADINGS, _headings_reais
from .indice import extrair_indice, _indice_inverte_headings
from .estrategias import (_estrategia_indice, _construir_por_headings, _reconciliar_com_indice,
                          _estrategia_containers, _estrategia_pseudo, _estrategia_separadores,
                          _remover_h1_do_titulo)
from .normalizar import normalizar


RE_ROTULO_NOTA = re.compile(r"^\s*(\[[^\]]{1,5}\]|\(\d{1,4}\)|\d{1,4}[.\)])")


def coletar_notas(livro: Livro) -> List[NotaRodape]:
    # 1. captura o conteúdo das notas antes de removê-las da árvore
    notas: List[NotaRodape] = []
    for p in livro.iter_paragrafos():
        if p.tipo != "nota":
            continue
        m = RE_ROTULO_NOTA.match(p.texto)
        notas.append(NotaRodape(texto=p.texto, id=p.ancora,
                                rotulo=(m.group(1) if m else ""),
                                caminho=p.caminho, ancora=p.ancora))
    por_id = {n.id: n for n in notas if n.id}

    # 2. notas não permanecem como parágrafos do capítulo — remove e renumera
    for no in livro.iter_nos():
        restantes = [p for p in no.paragrafos if p.tipo != "nota"]
        if len(restantes) != len(no.paragrafos):
            for i, p in enumerate(restantes, start=1):
                p.indice = i
                p.caminho = f"{no.caminho}.p{i}"
            no.paragrafos = restantes

    # 3. liga cada chamada de nota (marca) ao caminho do parágrafo que a cita
    for p in livro.iter_paragrafos():
        for marca in p.marcas:
            if marca.tipo != "nota":
                continue
            nota = por_id.get(marca.valor)
            if nota is not None and p.caminho not in nota.referencias:
                nota.referencias.append(p.caminho)
    return notas


def calcular_estatisticas(livro: Livro) -> Estatisticas:
    est = Estatisticas(n_pre_textual=len(livro.pre_textual),
                       n_capitulos=len(livro.capitulos),
                       n_pos_textual=len(livro.pos_textual),
                       n_notas_rodape=len(livro.notas_rodape))
    for no in livro.iter_nos():
        est.n_ilustracoes += len(no.ilustracoes)
        if isinstance(no, Subcapitulo):
            est.n_subcapitulos += 1
        elif isinstance(no, Secao):
            est.n_secoes += 1
    todos = list(livro.iter_paragrafos())
    est.n_paragrafos = len(todos)
    est.n_palavras = sum(p.n_palavras for p in todos)
    est.n_caracteres = sum(p.n_caracteres for p in todos)
    return est


def _contar_palavras_capturadas(nos: List[Any]) -> int:
    """Soma palavras de parágrafos + títulos de toda a árvore (pre+corpo+pos)."""
    total = 0
    for no in nos:
        total += sum(p.n_palavras for p in no.paragrafos)
        if no.titulo and not no.sintetico:
            total += len(no.titulo.split())
        filhos = (getattr(no, "subcapitulos", None) or getattr(no, "secoes", None)
                  or getattr(no, "subsecoes", None) or [])
        total += _contar_palavras_capturadas(filhos)
    return total


def calcular_confianca(diag: Diagnostico) -> float:
    base = {"indice": 0.95, "headings": 0.85, "containers": 0.70,
            "pseudo": 0.50, "separadores": 0.40, "documento": 0.20}.get(diag.estrategia, 0.2)
    if diag.entradas_indice:
        base += 0.05 * (diag.entradas_indice_localizadas / diag.entradas_indice)
    base -= min(0.2, 0.02 * diag.nos_sinteticos)
    return round(max(0.0, min(1.0, base)), 2)


# ===========================================================================
# 8. Pipeline
# ===========================================================================

def parsear_html(html: str) -> Dict[str, Any]:
    soup = BeautifulSoup(html, "lxml")
    avisos: List[str] = []

    metadados = extrair_metadados_header(soup)
    for seletor in SELETORES_BOILERPLATE:
        for el in soup.select(seletor):
            el.decompose()

    corpo = soup.body or soup
    _remover_boilerplate_legado(corpo)

    entradas_indice, blocos_indice = extrair_indice(corpo)
    for el in blocos_indice:
        el.decompose()

    # Denominador da cobertura: palavras visíveis do miolo, já sem boilerplate nem
    # sumário. Medido aqui porque as estratégias adiante mutam a árvore.
    palavras_miolo = len(corpo.get_text(" ", strip=True).split())

    estrategia = ""
    resultado: Optional[Tuple[List[Paragrafo], List[_No]]] = None

    # O índice só guia a segmentação quando ela é claramente melhor que as tags:
    # headings praticamente ausentes, ou headings que invertem os capítulos
    # reais (âncoras do índice num nível abaixo do topo). Quando o documento tem
    # headings coerentes, eles vencem e o índice serve só para confirmar títulos.
    n_headings = len(_headings_reais(corpo))
    if entradas_indice and (n_headings < 2
                            or _indice_inverte_headings(corpo, entradas_indice)):
        resultado = _estrategia_indice(corpo, entradas_indice, avisos)
        if resultado:
            estrategia = "indice"
    elif entradas_indice:
        avisos.append(f"headings ({n_headings}) coerentes: índice usado só para "
                      f"confirmar títulos ({len(entradas_indice)} entradas)")

    if resultado is None:
        _remover_h1_do_titulo(corpo, avisos)
        if len(_headings_reais(corpo)) >= 2:
            estrategia = "headings"
        elif _estrategia_containers(corpo, avisos):
            estrategia = "containers"
        elif _estrategia_pseudo(corpo, avisos):
            estrategia = "pseudo"
        elif _estrategia_separadores(corpo, avisos):
            estrategia = "separadores"
        else:
            estrategia = "documento"
        resultado = _construir_por_headings(corpo)
        if entradas_indice:
            _reconciliar_com_indice(resultado[1], entradas_indice, avisos)

    preambulo, raizes = resultado
    pre, capitulos, pos = normalizar(preambulo, raizes, avisos)

    palavras_capturadas = _contar_palavras_capturadas(pre + capitulos + pos)
    cobertura = round(palavras_capturadas / palavras_miolo, 3) if palavras_miolo else 1.0
    if cobertura < 0.9 and palavras_miolo > 200:
        avisos.append(f"cobertura de texto baixa ({cobertura:.0%}): "
                      f"{palavras_capturadas}/{palavras_miolo} palavras capturadas — "
                      f"conteúdo possivelmente descartado (verso/tabela/aparato?)")

    niveis = sorted({int(h.name[1]) for h in corpo.find_all(HEADINGS)})
    diag = Diagnostico(
        estrategia=estrategia,
        niveis_html=[f"h{n}" for n in niveis],
        entradas_indice=len(entradas_indice),
        entradas_indice_localizadas=sum(1 for e in entradas_indice if e.encontrada_no_texto),
        palavras_miolo=palavras_miolo,
        palavras_capturadas=palavras_capturadas,
        cobertura_texto=cobertura,
        avisos=avisos)

    return {"metadados": metadados, "indice_original": entradas_indice,
            "pre_textual": pre, "capitulos": capitulos, "pos_textual": pos,
            "diagnostico": diag}
