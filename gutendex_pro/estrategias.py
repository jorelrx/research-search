"""Cascata de estratégias de segmentação: índice → headings → containers → pseudo → separadores."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from bs4 import BeautifulSoup, NavigableString
from bs4.element import Tag

from .modelos import _No, EntradaIndice, Ilustracao, Paragrafo
from .texto import _normalizar, sem_acento
from .html_util import (BLOCOS_CONTEUDO, HEADINGS, RE_CLASSE_TITULO, RE_TOC_TITULO,
                        _ancora_de, _classes, _eh_container_verso, _epub_type,
                        _headings_reais, _paragrafo_de, _texto)


def _eh_bloco_capturavel(el: Tag) -> bool:
    return el.name in BLOCOS_CONTEUDO or _eh_container_verso(el)


def _dentro_de_bloco(el: Tag, corpo: Tag) -> bool:
    """True se el está aninhado dentro de outro bloco capturável (evita dupla captura)."""
    for p in el.parents:
        if p is corpo:
            return False
        if isinstance(p, Tag) and _eh_bloco_capturavel(p):
            return True
    return False


# --- 6a. estratégia INDICE --------------------------------------------------

def _estrategia_indice(corpo: Tag, entradas: List[EntradaIndice],
                       avisos: List[str]) -> Optional[Tuple[List[Paragrafo], List[_No]]]:
    """Segmenta o documento pelas âncoras do índice; hierarquia = nível do índice."""
    if len(entradas) < 3:
        return None

    # posição de cada elemento no documento
    posicao: Dict[int, int] = {}
    for i, el in enumerate(corpo.descendants):
        if isinstance(el, Tag):
            posicao[id(el)] = i

    def alvo_da(ancora: str) -> Tuple[Optional[Tag], bool]:
        """Devolve (elemento_marcador, texto_do_marcador_e_conteudo)."""
        el = corpo.find(id=ancora)
        if el is not None:
            return el, False
        a = corpo.find("a", attrs={"name": ancora})
        if a is None:
            return None, False
        # <a name> vazio dentro de um parágrafo: o parágrafo é conteúdo da divisão
        if not a.get_text(strip=True):
            pai = a.find_parent(list(BLOCOS_CONTEUDO))
            if pai is not None:
                return pai, True
        return a, False

    marcadores: List[Tuple[int, EntradaIndice, Tag, bool]] = []
    for entrada in entradas:
        el, marcador_eh_conteudo = alvo_da(entrada.ancora)
        if el is not None and id(el) in posicao:
            entrada.encontrada_no_texto = True
            marcadores.append((posicao[id(el)], entrada, el, marcador_eh_conteudo))

    taxa = len(marcadores) / len(entradas)
    if taxa < 0.6:
        avisos.append(f"índice descartado como guia: só {len(marcadores)} de "
                      f"{len(entradas)} âncoras localizadas no texto")
        return None
    marcadores.sort(key=lambda t: t[0])
    if [m[1].ancora for m in marcadores] != \
       [e.ancora for e in entradas if e.encontrada_no_texto]:
        avisos.append("índice descartado como guia: âncoras fora de ordem no texto")
        return None
    conteudo_por_no: Dict[int, bool] = {}

    # nós na ordem do documento, hierarquia pelo nível do índice
    raizes: List[_No] = []
    pilha: List[_No] = []
    nos_por_posicao: List[Tuple[int, _No]] = []
    for pos, entrada, el, marcador_eh_conteudo in marcadores:
        # O título curado do índice é a fonte primária. O texto do elemento só
        # serve se o elemento for "pequeno" (um heading ou marcador), nunca um
        # container com o capítulo inteiro dentro nem um parágrafo de conteúdo.
        titulo_local = ""
        eh_container = el.find(list(BLOCOS_CONTEUDO)) is not None and \
            el.name not in BLOCOS_CONTEUDO
        if marcador_eh_conteudo:
            pass                                   # título fica sendo o do índice
        elif el.name in set(HEADINGS) or (not eh_container and
                                          len(el.get_text(strip=True)) <= 120):
            titulo_local = _texto(el)
        elif eh_container:
            primeiro = el.find(list(HEADINGS) + ["p"])
            if primeiro is not None and len(primeiro.get_text(strip=True)) <= 90 and (
                    primeiro.name in set(HEADINGS) or _parece_titulo(primeiro)):
                titulo_local = _texto(primeiro)
        no = _No(rank=entrada.nivel, tag=el.name,
                 titulo_bruto=entrada.titulo or titulo_local,
                 ancora=entrada.ancora, classes=_classes(el), sintetico=False,
                 epub_type=_epub_type(el), titulo_indice=entrada.titulo)
        while pilha and pilha[-1].rank >= no.rank:
            pilha.pop()
        (pilha[-1].filhos if pilha else raizes).append(no)
        pilha.append(no)
        nos_por_posicao.append((pos, no))
        conteudo_por_no[id(el)] = marcador_eh_conteudo

    # distribui os blocos de conteúdo entre os marcadores
    preambulo: List[Paragrafo] = []
    marcador_ids = {id(el) for _, _, el, _ in marcadores}

    # headings antes do primeiro marcador (folha de rosto: título, autor,
    # editora...) viram parágrafos do preâmbulo, para não sumirem nem poluírem
    # os capítulos
    primeiro_pos = marcadores[0][0]
    for h in corpo.find_all(HEADINGS):
        if h.get("data-sintetico") or id(h) not in posicao:
            continue
        if posicao[id(h)] >= primeiro_pos:
            break
        texto_h = _normalizar(_texto(h).replace("\n", " "))
        if texto_h:
            preambulo.append(Paragrafo(indice=0, caminho="", texto=texto_h,
                                       tipo="texto", tag=h.name, classes=_classes(h),
                                       ancora=h.get("id", ""),
                                       n_palavras=len(texto_h.split()),
                                       n_caracteres=len(texto_h)))

    def dono_de(pos_bloco: int) -> Optional[_No]:
        atual = None
        for pos, no in nos_por_posicao:
            if pos <= pos_bloco:
                atual = no
            else:
                break
        return atual

    for el in corpo.descendants:
        if not isinstance(el, Tag) or not _eh_bloco_capturavel(el):
            continue
        if id(el) not in posicao:
            continue
        # ignora blocos aninhados dentro de outro bloco de conteúdo ou verso
        if _dentro_de_bloco(el, corpo):
            continue
        # o elemento que É o marcador: se for título curto, ignora; se for um
        # parágrafo com <a name> dentro, é conteúdo da divisão que ali começa
        if id(el) in marcador_ids and not conteudo_por_no.get(id(el)) \
                and len(el.get_text(strip=True)) <= 120:
            continue
        # ignora parágrafos que são o título visual da divisão
        if _parece_titulo(el) and len(el.get_text(strip=True)) <= 90:
            dono_titulo = dono_de(posicao[id(el)])
            if dono_titulo is not None and _normalizar(_texto(el).replace("\n", " ")) in (
                    _normalizar(dono_titulo.titulo_bruto.replace("\n", " ")),
                    _normalizar(dono_titulo.titulo_indice)):
                continue
        dono = dono_de(posicao[id(el)])
        par = _paragrafo_de(el, dono.ilustracoes if dono else None)
        if par is None:
            continue
        # rótulo órfão do índice ("CONTENTS", "ÍNDICE") que sobrou da remoção
        if dono is None and RE_TOC_TITULO.match(sem_acento(par.texto)) \
                and par.n_palavras <= 5:
            continue
        (dono.blocos if dono else preambulo).append(par)

    avisos.append(f"segmentação guiada pelo índice do livro: "
                  f"{len(marcadores)}/{len(entradas)} âncoras localizadas")
    return preambulo, raizes


# --- 6b. estratégia HEADINGS (com reconciliação pelo índice) ----------------

def _remover_h1_do_titulo(corpo: Tag, avisos: List[str]) -> None:
    h1s = corpo.find_all("h1")
    if len(h1s) == 1 and len(_headings_reais(corpo)) > 1:
        h1s[0].decompose()
        avisos.append("h1 único tratado como título do livro, não como divisão")


def _construir_por_headings(corpo: Tag) -> Tuple[List[Paragrafo], List[_No]]:
    niveis = sorted({int(h.name[1]) for h in corpo.find_all(HEADINGS)})
    rank_de = {n: i for i, n in enumerate(niveis)}
    preambulo: List[Paragrafo] = []
    raizes: List[_No] = []
    pilha: List[_No] = []

    def abrir(el: Tag) -> None:
        rank = rank_de.get(int(el.name[1]))
        if rank is None:
            return
        no = _No(rank=rank, tag=el.name, titulo_bruto=_texto(el), ancora=_ancora_de(el),
                 classes=_classes(el), sintetico=bool(el.get("data-sintetico")),
                 epub_type=_epub_type(el))
        while pilha and pilha[-1].rank >= rank:
            pilha.pop()
        (pilha[-1].filhos if pilha else raizes).append(no)
        pilha.append(no)

    def caminhar(no_tag: Tag) -> None:
        for filho in no_tag.children:
            if isinstance(filho, NavigableString) or not isinstance(filho, Tag):
                continue
            if filho.name in HEADINGS:
                abrir(filho)
            elif filho.name in BLOCOS_CONTEUDO or _eh_container_verso(filho):
                destino = pilha[-1] if pilha else None
                par = _paragrafo_de(filho, destino.ilustracoes if destino else None)
                if par is not None:
                    (destino.blocos if destino else preambulo).append(par)
            elif filho.name == "img":
                if pilha:
                    pilha[-1].ilustracoes.append(
                        Ilustracao(src=filho.get("src", ""), alt=filho.get("alt", "")))
            else:
                caminhar(filho)

    caminhar(corpo)
    return preambulo, raizes


def _reconciliar_com_indice(raizes: List[_No], entradas: List[EntradaIndice],
                            avisos: List[str]) -> int:
    """Confirma/corrige títulos dos nós usando as âncoras do índice."""
    por_ancora = {e.ancora: e for e in entradas if e.ancora}
    confirmados = 0

    def visitar(no: _No) -> None:
        nonlocal confirmados
        entrada = por_ancora.get(no.ancora)
        if entrada:
            entrada.encontrada_no_texto = True
            no.titulo_indice = entrada.titulo
            confirmados += 1
        for f in no.filhos:
            visitar(f)

    for r in raizes:
        visitar(r)
    if entradas and confirmados:
        avisos.append(f"{confirmados} divisões confirmadas pelo índice do livro")
    return confirmados


# --- 6c. fallbacks ----------------------------------------------------------

def _estrategia_containers(corpo: Tag, avisos: List[str]) -> bool:
    seletor = ("div.chapter, section.chapter, div.chap, div[class*=chapter], "
               "section[class*=chapter], div.section, div[class*=division], "
               "section[epub\\:type*=chapter], section[epub\\:type*=part]")
    containers = [c for c in corpo.select(seletor) if c.get_text(strip=True)]
    if len(containers) < 3:
        return False
    identidades = {id(c) for c in containers}
    for c in containers:
        profundidade = sum(1 for p in c.parents if id(p) in identidades)
        h = BeautifulSoup("", "lxml").new_tag(f"h{min(2 + profundidade, 6)}")
        h["data-sintetico"] = "1"
        if c.get("id"):
            h["id"] = c["id"]
        c.insert(0, h)
    avisos.append(f"sem headings: divisão por {len(containers)} containers")
    return True


def _parece_titulo(el: Tag) -> bool:
    texto = el.get_text(" ", strip=True)
    if not (0 < len(texto) <= 90) or len(texto.split()) > 14:
        return False
    if RE_CLASSE_TITULO.search(" ".join(_classes(el))):
        return True
    if el.get("align") == "center" and len(texto.split()) <= 10:
        return True
    filhos = [c for c in el.children if isinstance(c, Tag)]
    if filhos and all(c.name in {"b", "strong", "big", "span", "a", "i", "em"} for c in filhos):
        sem_tags = "".join(c.get_text(" ", strip=True) for c in filhos)
        return bool(sem_tags) and _normalizar(sem_tags) == _normalizar(texto)
    return False


def _estrategia_pseudo(corpo: Tag, avisos: List[str]) -> bool:
    blocos = corpo.find_all(["p", "div"])
    candidatos = [el for el in blocos if el.name == "p" or not el.find(["p", "div"])]
    titulos = [el for el in candidatos if _parece_titulo(el)]
    if not (2 < len(titulos) <= 2000) or len(titulos) > 0.5 * max(len(candidatos), 1):
        return False
    for el in titulos:
        el.name = "h2"
        el["data-sintetico"] = "1"
    avisos.append(f"sem headings: {len(titulos)} parágrafos promovidos a título")
    return True


def _estrategia_separadores(corpo: Tag, avisos: List[str]) -> bool:
    hrs = corpo.find_all("hr")
    if not (2 < len(hrs) <= 500):
        return False
    for hr in hrs:
        hr.name = "h2"
        hr["data-sintetico"] = "1"
        hr.string = ""
    avisos.append(f"sem headings: divisão por {len(hrs)} separadores <hr>")
    return True
