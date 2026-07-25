"""Orquestra o pipeline de parsing: metadados → boilerplate → índice → estratégias → normalizar → estatísticas."""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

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
from .normalizar_v5 import normalizar_v5
from .modelos_v5 import LivroV5
from .texto import PAPEIS


RE_ROTULO_NOTA = re.compile(r"^\s*(\[[^\]]{1,5}\]|\(\d{1,4}\)|\d{1,4}[.\)])")


def _coletar_notas(nos: List[Any], iter_paragrafos) -> List[NotaRodape]:
    """Extrai notas, remove-as da árvore e liga cada chamada ao caminho que a cita.
    `nos` é a lista (já materializada) de nós que carregam parágrafos; funciona para
    a árvore V4 (iter_nos) e para a V5 (iter_divisoes)."""
    # 1. captura o conteúdo das notas antes de removê-las da árvore
    notas: List[NotaRodape] = []
    for p in iter_paragrafos():
        if p.tipo != "nota":
            continue
        m = RE_ROTULO_NOTA.match(p.texto)
        notas.append(NotaRodape(texto=p.texto, id=p.ancora,
                                rotulo=(m.group(1) if m else ""),
                                caminho=p.caminho, ancora=p.ancora))
    por_id = {n.id: n for n in notas if n.id}

    # 2. notas não permanecem como parágrafos da divisão — remove e renumera
    for no in nos:
        restantes = [p for p in no.paragrafos if p.tipo != "nota"]
        if len(restantes) != len(no.paragrafos):
            for i, p in enumerate(restantes, start=1):
                p.indice = i
                p.caminho = f"{no.caminho}.p{i}"
            no.paragrafos = restantes

    # 3. liga cada chamada de nota (marca) ao caminho do parágrafo que a cita
    for p in iter_paragrafos():
        for marca in p.marcas:
            if marca.tipo != "nota":
                continue
            nota = por_id.get(marca.valor)
            if nota is not None and p.caminho not in nota.referencias:
                nota.referencias.append(p.caminho)
    return notas


def coletar_notas(livro: Livro) -> List[NotaRodape]:
    return _coletar_notas(list(livro.iter_nos()), livro.iter_paragrafos)


def coletar_notas_v5(livro: "LivroV5") -> List[NotaRodape]:
    return _coletar_notas(list(livro.iter_divisoes()), livro.iter_paragrafos)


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


_POSICAO_PAPEL = {p: pos for p, pos, _ in PAPEIS}


def calcular_estatisticas_v5(livro: LivroV5) -> Estatisticas:
    est = Estatisticas(n_notas_rodape=len(livro.notas_rodape))
    for d in livro.divisoes:                      # divisões de topo → pré/corpo/pós
        pos = _POSICAO_PAPEL.get(d.papel, "corpo")
        if pos == "pre" or d.papel == "rosto":
            est.n_pre_textual += 1
        elif pos == "pos":
            est.n_pos_textual += 1
        else:
            est.n_capitulos += 1
    for d in livro.iter_divisoes():               # aninhadas → subcapítulos/seções
        if d.profundidade == 1:
            est.n_subcapitulos += 1
        elif d.profundidade >= 2:
            est.n_secoes += 1
        est.n_ilustracoes += len(d.ilustracoes)
    todos = list(livro.iter_paragrafos())
    est.n_paragrafos = len(todos)
    est.n_palavras = sum(p.n_palavras for p in todos)
    est.n_caracteres = sum(p.n_caracteres for p in todos)
    return est


def _contar_palavras_capturadas(nos: List[Any]) -> int:
    """Soma palavras de parágrafos + títulos de toda a árvore. Serve tanto para a
    árvore V4 (subcapitulos/secoes/subsecoes) quanto para a V5 (filhos)."""
    total = 0
    for no in nos:
        total += sum(p.n_palavras for p in no.paragrafos)
        if no.titulo and not no.sintetico:
            total += len(no.titulo.split())
        filhos = (getattr(no, "filhos", None) or getattr(no, "subcapitulos", None)
                  or getattr(no, "secoes", None) or getattr(no, "subsecoes", None) or [])
        total += _contar_palavras_capturadas(filhos)
    return total


def _cobertura(nos: List[Any], palavras_miolo: int, avisos: List[str]) -> Tuple[int, float]:
    capturadas = _contar_palavras_capturadas(nos)
    cobertura = round(capturadas / palavras_miolo, 3) if palavras_miolo else 1.0
    if cobertura < 0.9 and palavras_miolo > 200:
        avisos.append(f"cobertura de texto baixa ({cobertura:.0%}): "
                      f"{capturadas}/{palavras_miolo} palavras capturadas — "
                      f"conteúdo possivelmente descartado (verso/tabela/aparato?)")
    return capturadas, cobertura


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

class Estrutura(NamedTuple):
    """Resultado intermediário do parse, compartilhado por V4 e V5. As duas versões
    só divergem no builder final (normalizar × normalizar_v5)."""
    metadados: Dict[str, Any]
    entradas_indice: List[Any]
    preambulo: List[Paragrafo]
    raizes: List[_No]
    estrategia: str
    palavras_miolo: int
    niveis: List[int]
    avisos: List[str]


def _parsear_estrutura(html: str) -> Estrutura:
    """Pipeline até a árvore `_No` recursiva (metadados → boilerplate → índice →
    cascata de estratégias). Não decide a forma final da saída."""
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
    niveis = sorted({int(h.name[1]) for h in corpo.find_all(HEADINGS)})
    return Estrutura(metadados, entradas_indice, preambulo, raizes, estrategia,
                     palavras_miolo, niveis, avisos)


def _diagnostico(e: Estrutura, avisos: List[str], palavras_capturadas: int,
                 cobertura: float) -> Diagnostico:
    return Diagnostico(
        estrategia=e.estrategia,
        niveis_html=[f"h{n}" for n in e.niveis],
        entradas_indice=len(e.entradas_indice),
        entradas_indice_localizadas=sum(1 for x in e.entradas_indice if x.encontrada_no_texto),
        palavras_miolo=e.palavras_miolo,
        palavras_capturadas=palavras_capturadas,
        cobertura_texto=cobertura,
        avisos=avisos)


def parsear_html(html: str) -> Dict[str, Any]:
    """Contrato V4: pre_textual/capitulos/pos_textual (Capítulo→Subcapítulo→Seção)."""
    e = _parsear_estrutura(html)
    avisos = list(e.avisos)
    pre, capitulos, pos = normalizar(e.preambulo, e.raizes, avisos)
    capturadas, cobertura = _cobertura(pre + capitulos + pos, e.palavras_miolo, avisos)
    diag = _diagnostico(e, avisos, capturadas, cobertura)
    return {"metadados": e.metadados, "indice_original": e.entradas_indice,
            "pre_textual": pre, "capitulos": capitulos, "pos_textual": pos,
            "diagnostico": diag}


def parsear_html_v5(html: str) -> Dict[str, Any]:
    """Contrato V5: lista única `divisoes[]` recursiva, papel/confiança por nó."""
    e = _parsear_estrutura(html)
    avisos = list(e.avisos)
    divisoes = normalizar_v5(e.preambulo, e.raizes, e.estrategia, avisos)
    capturadas, cobertura = _cobertura(divisoes, e.palavras_miolo, avisos)
    diag = _diagnostico(e, avisos, capturadas, cobertura)
    todas = [d for raiz in divisoes for d in raiz.iter_divisoes()]
    diag.nos_sinteticos = sum(1 for d in todas if d.sintetico)
    diag.confianca = round(sum(d.confianca for d in divisoes) / len(divisoes), 2) \
        if divisoes else 0.0
    return {"metadados": e.metadados, "indice_original": e.entradas_indice,
            "divisoes": divisoes, "diagnostico": diag}
