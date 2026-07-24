"""Captura da tabela de conteúdo publicada e detecção de índice invertido."""
from __future__ import annotations

import copy
import re
from typing import List, Optional, Tuple

from bs4.element import Tag

from .modelos import EntradaIndice
from .texto import sem_acento, RE_SO_ROMANO_OU_NUM, _limpar
from .html_util import _classes, HEADINGS, RE_TOC_TITULO, _headings_reais


def _e_pagina(texto: str) -> bool:
    """True se o texto é só um número (romano ou arábico) — rótulo de página."""
    limpo = re.sub(r"\s+", "", texto)
    return bool(limpo) and RE_SO_ROMANO_OU_NUM.match(limpo) is not None


def _profundidade_lista(a: Tag, bloco: Tag) -> int:
    """Nível de uma entrada de índice pelo aninhamento <ul>/<ol> ou class toc-level-N."""
    m = re.search(r"toc[\-_]?level[\-_]?(\d)", " ".join(
        _classes(a) + (_classes(a.parent) if isinstance(a.parent, Tag) else [])))
    if m:
        return int(m.group(1))
    prof = 0
    for p in a.parents:
        if p is bloco:
            break
        if isinstance(p, Tag) and p.name in {"ul", "ol"}:
            prof += 1
    return prof


def _entradas_do_bloco(bloco: Tag) -> List[EntradaIndice]:
    """Extrai (titulo, ancora, nivel) de uma <table>/<ul>/<ol> de índice.

    A âncora é o primeiro link interno da linha. O título é o texto da linha
    menos os rótulos de página (células/links que são só um número), com
    fallback para o texto do próprio link.
    """
    entradas: List[EntradaIndice] = []
    linhas = bloco.find_all(["tr", "li"])
    if linhas:
        base: Optional[int] = None
        for linha in linhas:
            links = linha.find_all("a", href=re.compile(r"^#"))
            if not links:
                continue
            ancora = links[0]["href"].lstrip("#")
            if linha.name == "tr":
                celulas = linha.find_all(["td", "th"], recursive=False)
                titulo = _limpar(" ".join(
                    c.get_text(" ", strip=True) for c in celulas
                    if not _e_pagina(c.get_text(" ", strip=True))))
                nivel = 1
            else:  # <li>: texto próprio, sem as sublistas aninhadas
                clone = copy.copy(linha)
                for sub in clone.find_all(["ul", "ol"]):
                    sub.decompose()
                titulo = _limpar(clone.get_text(" ", strip=True))
                prof = _profundidade_lista(links[0], bloco)
                if base is None:
                    base = prof
                nivel = max(1, prof - base + 1)
            if not titulo:
                titulo = _limpar(links[0].get_text(" ", strip=True))
            if titulo:
                entradas.append(EntradaIndice(titulo=titulo, ancora=ancora, nivel=nivel))
    else:
        for a in bloco.find_all("a", href=re.compile(r"^#")):
            titulo = _limpar(a.get_text(" ", strip=True))
            if titulo:
                entradas.append(EntradaIndice(titulo=titulo,
                                              ancora=a["href"].lstrip("#"), nivel=1))
    return entradas


def _links_internos(el: Tag) -> int:
    return len(el.find_all("a", href=re.compile(r"^#")))


def extrair_indice(corpo: Tag) -> Tuple[List[EntradaIndice], List[Tag]]:
    """
    Localiza o índice publicado (mesmo em <table> irmã de um heading) e devolve
    as entradas com nível. O segundo valor são os elementos a remover da árvore
    (o bloco do índice e, quando houver, o heading que o titula).
    """
    candidatos: List[Tuple[Tag, Optional[Tag]]] = []  # (bloco_lista_ou_tabela, heading)

    # 1. contêineres explícitos de TOC
    for c in corpo.select("#pg-toc, .toc, #toc, nav, .contents, #contents, "
                          "[epub\\:type=toc]"):
        if isinstance(c, Tag):
            candidatos.append((c, None))

    # 2. heading de índice ("Contents"/"Índice"/...) + tabela/lista nos irmãos
    if not candidatos:
        for h in corpo.find_all(HEADINGS):
            if not RE_TOC_TITULO.match(sem_acento(h.get_text(" ", strip=True))):
                continue
            for sib in h.find_next_siblings():
                if not isinstance(sib, Tag):
                    continue
                if sib.name in HEADINGS:
                    break
                bloco = sib if sib.name in {"table", "ul", "ol"} \
                    else sib.find(["table", "ul", "ol"])
                if bloco is not None and _links_internos(bloco) >= 2:
                    candidatos.append((bloco, h))
                    break
            if candidatos:
                break

    # 3. lista/tabela "nua": maioria do texto são links internos (#...)
    if not candidatos:
        for bloco in corpo.find_all(["ul", "ol", "table"]):
            if bloco.find_parent(["ul", "ol", "table"]) is not None:
                continue
            if _links_internos(bloco) < 3:
                continue
            total = len(bloco.get_text("", strip=True)) or 1
            dos_links = sum(len(a.get_text("", strip=True))
                            for a in bloco.find_all("a", href=re.compile(r"^#")))
            if dos_links / total >= 0.5:
                candidatos.append((bloco, None))
                break

    for bloco, heading in candidatos:
        entradas = _entradas_do_bloco(bloco)
        # índice titulado por um heading explícito ("Contents"/"Índice") é
        # confiável já com 2 entradas; um bloco "nu" exige 3 para evitar falso
        # positivo
        if len(entradas) < (2 if heading is not None else 3):
            continue
        remover: List[Tag] = [bloco]
        # se o bloco está embrulhado num container só de índice (div.center>table),
        # remove o container inteiro
        pai = bloco.parent
        if isinstance(pai, Tag) and pai is not corpo and pai.name != "body" \
                and _links_internos(pai) == _links_internos(bloco):
            remover = [pai]
        if heading is not None:
            remover.append(heading)
        return entradas, remover
    return [], []


def _indice_inverte_headings(corpo: Tag, entradas: List[EntradaIndice]) -> bool:
    """
    True quando as âncoras do índice caem, de forma uniforme, num único nível de
    heading que fica ABAIXO do nível mais raso do documento — sinal de que a
    profundidade das tags inverteu os capítulos reais (ex.: capítulo em <h5> com
    o título em <h4> logo acima). Nesse caso o índice deve guiar a segmentação.
    """
    niveis: List[int] = []
    for e in entradas:
        el = corpo.find(id=e.ancora) or corpo.find("a", attrs={"name": e.ancora})
        if el is None:
            continue
        h = el if el.name in HEADINGS else el.find_parent(HEADINGS)
        if h is not None:
            niveis.append(int(h.name[1]))
    if not entradas or len(niveis) < 0.8 * len(entradas):
        return False
    if len(set(niveis)) != 1:
        return False
    todos = sorted({int(h.name[1]) for h in _headings_reais(corpo)})
    return bool(todos) and niveis[0] > todos[0]
