"""Utilidades de HTML: extração de ZIP, texto de tags, remoção de boilerplate."""
from __future__ import annotations

import io
import re
import zipfile
from typing import List, Optional, Tuple

from bs4 import NavigableString
from bs4.element import Tag

from .modelos import Ilustracao, Marca, Paragrafo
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
# Containers de verso: poesia costuma usar <div class="poem"><div class="stanza">
# com as linhas em <span> — que não são BLOCOS_CONTEUDO, então sem tratamento
# dedicado o texto do poema se perde por inteiro.
RE_CLASSE_VERSO = re.compile(r"poem|verse|stanza|strophe|vers[oa]|poes|canto", re.I)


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


def _texto_com_marcas(el: Tag) -> Tuple[str, List[Marca]]:
    """Texto plano do elemento + as marcas (nota/página/sidenote) que antes eram
    silenciosamente descartadas. Cada marca guarda quantas palavras vêm antes dela."""
    partes: List[str] = []
    marcas: List[Marca] = []

    def _offset() -> int:
        return len("".join(partes).split())

    def _percorrer(no: Tag) -> None:
        for filho in no.children:
            if isinstance(filho, NavigableString):
                partes.append(str(filho))
            elif isinstance(filho, Tag):
                classes = " ".join(_classes(filho))
                if RE_CLASSE_PAGINA.search(classes):
                    num = filho.get_text(" ", strip=True)
                    if num:
                        marcas.append(Marca(_offset(), "pagina", num))
                    continue
                if RE_CLASSE_NOTA.search(classes):
                    conteudo = filho.get_text(" ", strip=True)
                    if conteudo:                 # sidenote/nota de margem carrega texto
                        marcas.append(Marca(_offset(), "sidenote", _normalizar(conteudo)))
                    continue
                if filho.name == "a" and (
                        RE_REF_NOTA.search(filho.get("href") or "")
                        or RE_REF_NOTA.search(filho.get("id") or "")):
                    alvo = (filho.get("href") or "").lstrip("#") or filho.get("id") or ""
                    marcas.append(Marca(_offset(), "nota", alvo))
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
    return "\n".join(l for l in linhas if l), marcas


def _texto(el: Tag) -> str:
    return _texto_com_marcas(el)[0]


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


def _eh_container_verso(el: Tag) -> bool:
    """div/section marcado como poema/estrofe cujo conteúdo real vive em <span>/<br>."""
    if el.name not in {"div", "section", "p"}:
        return False
    if not RE_CLASSE_VERSO.search(" ".join(_classes(el))):
        return False
    pai = el.find_parent(["div", "section"])
    while pai is not None:                       # estrofe dentro de poema já capturável
        if RE_CLASSE_VERSO.search(" ".join(_classes(pai))):
            return False
        pai = pai.find_parent(["div", "section"])
    return True


def _linhas_de(el: Tag) -> List[str]:
    """Linhas de um verso/pre. <pre> preserva indentação; verso usa as quebras de _texto."""
    if el.name == "pre":
        linhas = [l.rstrip() for l in el.get_text().split("\n")]
    else:
        linhas = [l for l in _texto(el).split("\n") if l]
    while linhas and not linhas[0].strip():       # apara linhas vazias das bordas
        linhas.pop(0)
    while linhas and not linhas[-1].strip():
        linhas.pop()
    return linhas


def _itens_de(el: Tag) -> List[str]:
    itens: List[str] = []
    for li in el.find_all(["li", "dt", "dd"], recursive=True):
        if li.find_parent(["ul", "ol", "dl"]) is not el:
            continue                             # só o nível de topo da lista
        t = _normalizar(_texto(li).replace("\n", " "))
        if t:
            itens.append(t)
    return itens


def _celulas_de(el: Tag) -> List[List[str]]:
    linhas: List[List[str]] = []
    for tr in el.find_all("tr"):
        celulas = [_normalizar(_texto(c).replace("\n", " "))
                   for c in tr.find_all(["td", "th"], recursive=False)]
        if any(celulas):
            linhas.append(celulas)
    return linhas


def _paragrafo_de(el: Tag, destino_ilustracoes: Optional[List[Ilustracao]]) -> Optional[Paragrafo]:
    if destino_ilustracoes is not None:
        for img in el.find_all("img"):
            destino_ilustracoes.append(Ilustracao(src=img.get("src", ""),
                                                  alt=img.get("alt", "")))
    tipo = "pre" if el.name == "pre" else _tipo_paragrafo(el)
    if _eh_container_verso(el):
        tipo = "verso"

    linhas: List[str] = []
    itens: List[str] = []
    celulas: List[List[str]] = []
    marcas: List[Marca] = []
    if tipo in ("verso", "pre"):
        linhas = _linhas_de(el)
        texto = _normalizar(" ".join(linhas))
    elif tipo == "lista":
        itens = _itens_de(el)
        texto = _normalizar(_texto(el).replace("\n", " "))
    elif tipo == "tabela":
        celulas = _celulas_de(el)
        texto = _normalizar(_texto(el).replace("\n", " "))
    else:
        bruto, marcas = _texto_com_marcas(el)
        texto = _normalizar(bruto.replace("\n", " "))

    if not texto and not itens and not celulas:
        return None
    # notas trazem a âncora no <a> interno; demais parágrafos usam o id próprio
    ancora = el.get("id", "") or (_ancora_de(el) if tipo == "nota" else "")
    return Paragrafo(indice=0, caminho="", texto=texto, tipo=tipo,
                     tag=el.name, classes=_classes(el), ancora=ancora,
                     n_palavras=len(texto.split()), n_caracteres=len(texto),
                     linhas=linhas, itens=itens, celulas=celulas, marcas=marcas)


def _headings_reais(corpo: Tag) -> List[Tag]:
    return [h for h in corpo.find_all(HEADINGS) if not h.get("data-sintetico")]
