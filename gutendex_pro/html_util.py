"""Utilidades de HTML: extração de ZIP, texto de tags, remoção de boilerplate."""
from __future__ import annotations

import io
import re
import zipfile
from typing import Dict, List, Optional

from bs4 import BeautifulSoup, NavigableString
from bs4.element import Tag

from .modelos import Ilustracao, Paragrafo
from .texto import _normalizar


# ===========================================================================
# 3. Zip -> HTML
# ===========================================================================

def extrair_html_do_zip(conteudo: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        candidatos = [i for i in z.infolist()
                      if i.filename.lower().endswith((".htm", ".html")) and not i.is_dir()]
        if not candidatos:
            raise ValueError("nenhum .htm dentro do zip")
        bruto = z.read(max(candidatos, key=lambda i: i.file_size))
    m = re.search(rb'charset=["\']?\s*([\w\-]+)', bruto[:4096], re.I)
    codec = m.group(1).decode("ascii", "ignore") if m else "utf-8"
    try:
        return bruto.decode(codec, errors="replace")
    except LookupError:
        return bruto.decode("utf-8", errors="replace")


# ===========================================================================
# 4. Limpeza e metadados do arquivo
# ===========================================================================

SELETORES_BOILERPLATE = ["#pg-header", "#pg-footer", ".pg-boilerplate",
                         "#pg-start-separator", "#pg-end-separator",
                         "#pg-machine-header", "script", "style"]
BLOCOS_CONTEUDO = {"p", "blockquote", "pre", "table", "ul", "ol", "dl", "figure"}
HEADINGS = ["h1", "h2", "h3", "h4", "h5", "h6"]

RE_MARCADOR_PG = re.compile(r"\*{3}\s*(START|END) OF (?:THE|THIS)\s+PROJECT GUTENBERG", re.I)
RE_CAMPO_HEADER = re.compile(r"^\s*(?P<chave>[A-Za-z ]+?)\s*:\s*(?P<valor>.+)$", re.S)
RE_TOC_TITULO = re.compile(r"^(contents?|table of contents|indice|sumario|conteudo|"
                           r"table des mati.res)\b", re.I)
RE_CLASSE_TITULO = re.compile(r"chap|head|titl|subtit|sect|divis|part\b|book", re.I)
RE_CLASSE_NOTA = re.compile(r"footnote|fnote|endnote|sidenote|marginnote|nota", re.I)


TAGS_INLINE = {
    "a", "abbr", "b", "bdi", "bdo", "big", "cite", "code", "del", "em",
    "font", "i", "ins", "kbd", "mark", "q", "s", "samp", "small", "span",
    "strong", "sub", "sup", "time", "tt", "u", "var", "wbr",
}

# Marcadores de número de página / Stephanus (margem) — removidos do texto do
# parágrafo, igual às notas laterais (ex.: <span class="stpagenum">419</span>Republic).
RE_CLASSE_PAGINA = re.compile(r"page ?n(?:um|o)|pagenumber|pageno|folio", re.I)

# Âncoras de chamada de nota no corpo (o número em sobrescrito) — o href/id aponta
# para a nota, então removemos o marcador do texto (ex.:
# <a href="#Footnoteintro1" id="FnAnchorintro1"><span class="sp">1</span></a>).
RE_REF_NOTA = re.compile(r"footnote|fnanchor|fnref|noteref|_ftn|#fn\d|#note", re.I)


def _texto(el: Tag) -> str:
    partes: List[str] = []

    def _percorrer(no: Tag) -> None:
        for filho in no.children:
            if isinstance(filho, NavigableString):
                partes.append(str(filho))
            elif isinstance(filho, Tag):
                classes = " ".join(_classes(filho))
                if RE_CLASSE_NOTA.search(classes) or RE_CLASSE_PAGINA.search(classes):
                    continue  # nota/sidenote/número de página não entra no texto
                if filho.name == "a" and (
                        RE_REF_NOTA.search(filho.get("href") or "")
                        or RE_REF_NOTA.search(filho.get("id") or "")):
                    continue  # chamada de nota (sobrescrito) não entra no texto
                if filho.name == "br":
                    partes.append("\n")
                elif filho.name in TAGS_INLINE:
                    _percorrer(filho)
                else:
                    partes.append("\n")
                    _percorrer(filho)
                    partes.append("\n")

    _percorrer(el)
    linhas = [re.sub(r"\s+", " ", l).strip() for l in "".join(partes).split("\n")]
    return "\n".join(l for l in linhas if l)


def _classes(el: Tag) -> List[str]:
    valor = el.get("class") or []
    return list(valor) if isinstance(valor, list) else [valor]


def _epub_type(el: Tag) -> str:
    return el.get("epub:type") or el.get("epub_type") or ""


def _tipo_paragrafo(el: Tag) -> str:
    classes = " ".join(_classes(el)).lower()
    if el.name == "blockquote" or "quote" in classes:
        return "citacao"
    if el.name == "pre" or re.search(r"poem|verse|stanza", classes):
        return "verso"
    if RE_CLASSE_NOTA.search(classes) or el.find_parent(class_=RE_CLASSE_NOTA):
        return "nota"
    if el.name in {"ul", "ol", "dl"}:
        return "lista"
    if el.name == "table":
        return "tabela"
    return "texto"


def _remover_boilerplate_legado(corpo: Tag) -> None:
    filhos = [c for c in corpo.children if isinstance(c, Tag)]
    inicio = fim = None
    for i, filho in enumerate(filhos):
        m = RE_MARCADOR_PG.search(filho.get_text(" ", strip=True)[:5000])
        if not m:
            continue
        if m.group(1).upper() == "START" and inicio is None:
            inicio = i
        elif m.group(1).upper() == "END" and fim is None:
            fim = i
    if fim is not None:
        for filho in filhos[fim:]:
            if filho.parent is not None:
                filho.decompose()
    if inicio is not None:
        for filho in filhos[:inicio + 1]:
            if filho.parent is not None:
                filho.decompose()
    for el in list(corpo.find_all(["pre", "p", "div", "span", "section"])):
        if el.parent is None:
            continue
        texto = el.get_text(" ", strip=True)
        if len(texto) < 400 and RE_MARCADOR_PG.search(texto):
            el.decompose()


def _ancora_de(el: Tag) -> str:
    if el.get("id"):
        return el["id"]
    marcador = el.find("a", id=True) or el.find("a", attrs={"name": True})
    if marcador:
        return marcador.get("id") or marcador.get("name") or ""
    pai = el.find_parent(class_=re.compile(r"chapter|section|division", re.I))
    return pai.get("id", "") if pai is not None else ""


def _paragrafo_de(el: Tag, destino_ilustracoes: Optional[List[Ilustracao]]) -> Optional[Paragrafo]:
    if destino_ilustracoes is not None:
        for img in el.find_all("img"):
            destino_ilustracoes.append(Ilustracao(src=img.get("src", ""),
                                                  alt=img.get("alt", "")))
    texto = _normalizar(_texto(el).replace("\n", " "))
    if not texto:
        return None
    return Paragrafo(indice=0, caminho="", texto=texto, tipo=_tipo_paragrafo(el),
                     tag=el.name, classes=_classes(el), ancora=el.get("id", ""),
                     n_palavras=len(texto.split()), n_caracteres=len(texto))


def _headings_reais(corpo: Tag) -> List[Tag]:
    return [h for h in corpo.find_all(HEADINGS) if not h.get("data-sintetico")]
