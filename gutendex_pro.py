#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gutendex_pro.py
===============

Versão 4 — a estruturação mais completa possível de um livro do Project
Gutenberg, com **saída padronizada independente de como o livro foi montado**.

Contrato de saída (sempre o mesmo)
----------------------------------
    Livro
     ├── metadados bibliográficos (Gutendex + cabeçalho do arquivo)
     ├── indice_original[]        índice do livro como publicado (título+âncora+nível)
     ├── pre_textual[Capitulo]    prefácio, dedicatória, introdução, epígrafe...
     ├── capitulos[Capitulo]      o corpo da obra
     │     └── subcapitulos[] └── secoes[] └── subsecoes[] (recursivo)
     │            todos com: paragrafos[], ilustracoes[], papel, rotulo,
     │            numero_detectado, ancora, caminho ("2.1.p3"), sintetico,
     │            confirmado_pelo_indice
     ├── pos_textual[Capitulo]    apêndice, notas, glossário, índice remissivo...
     ├── notas_rodape[]           notas coletadas de todo o livro
     ├── diagnostico              estrategia, confianca (0-1), avisos[], niveis_html
     └── estatisticas

Como a estrutura é descoberta (cascata, a melhor vence)
-------------------------------------------------------
  1. `indice`      o índice do livro guia a segmentação: cada âncora do índice
                   marca o início de uma divisão; o aninhamento <ul>/<ol> do
                   índice dá a hierarquia. É a fonte mais confiável que existe,
                   pois foi curada por um humano.
  2. `headings`    <h1>..<h6>; títulos são conferidos/corrigidos pelo índice
                   quando as âncoras coincidem (confirmado_pelo_indice).
  3. `containers`  <div class="chapter">, <section epub:type="chapter">...
  4. `pseudo`      parágrafos que se comportam como título (negrito/centrado/class)
  5. `separadores` <hr> dividindo o texto
  6. `documento`   capítulo único com o texto inteiro (nunca falha)

Papel semântico de cada divisão (`papel`)
-----------------------------------------
  conteudo | rosto | prefacio | introducao | dedicatoria | epigrafe |
  agradecimentos | prologo | epilogo | posfacio | apendice | notas | glossario |
  bibliografia | indice_remissivo | lista_ilustracoes | errata | biografia |
  nota_transcritor
O `rosto` (folha de rosto: título, autor, editora antes do corpo) é imposto ao
preâmbulo sintético e vai para `pre_textual`.
Divisões pré-textuais antes do corpo vão para `pre_textual`; pós-textuais
depois do corpo vão para `pos_textual`; o miolo fica em `capitulos`.

Uso
---
    python gutendex_pro.py 1497 --arvore
    python gutendex_pro.py "dom casmurro" --idioma pt --json saida.json

    from gutendex_pro import GutendexClient
    livro = GutendexClient().obter("dom casmurro")
    livro.diagnostico.confianca          # 0.0 a 1.0
    for cap in livro.capitulos: ...

Dependências: pip install requests beautifulsoup4 lxml
"""

from __future__ import annotations

import argparse
import copy
import io
import json
import re
import sys
import unicodedata
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

__all__ = ["GutendexClient", "Livro", "Capitulo", "Subcapitulo", "Secao",
           "Paragrafo", "parsear_html"]

API_URL = "https://gutendex.com/books"
ZIP_URL = "https://www.gutenberg.org/cache/epub/{id}/pg{id}-h.zip"
HTM_URL = "https://www.gutenberg.org/files/{id}/{id}-h/{id}-h.htm"
USER_AGENT = "gutendex-pro/4.0 (script de estudo; contato: seu-email@exemplo.com)"
TIMEOUT = 90


# ===========================================================================
# 1. Modelo de saída
# ===========================================================================

@dataclass
class Autor:
    nome: str
    nome_normalizado: str = ""
    ano_nascimento: Optional[int] = None
    ano_morte: Optional[int] = None


@dataclass
class Ilustracao:
    src: str
    alt: str = ""


@dataclass
class NotaRodape:
    caminho: str          # caminho do parágrafo de origem
    ancora: str
    texto: str


@dataclass
class Paragrafo:
    indice: int
    caminho: str
    texto: str
    tipo: str = "texto"               # texto|citacao|verso|nota|lista|tabela
    tag: str = "p"
    classes: List[str] = field(default_factory=list)
    ancora: str = ""
    n_palavras: int = 0
    n_caracteres: int = 0


@dataclass
class _Base:
    numero: int = 0                   # posição entre irmãos (sempre preenchido)
    caminho: str = ""
    titulo: str = ""
    rotulo: str = ""                  # "CAPÍTULO I", quando detectado
    numero_detectado: Optional[int] = None
    papel: str = "conteudo"
    ancora: str = ""
    tag_origem: str = ""
    classes: List[str] = field(default_factory=list)
    sintetico: bool = False
    confirmado_pelo_indice: bool = False
    paragrafos: List[Paragrafo] = field(default_factory=list)
    ilustracoes: List[Ilustracao] = field(default_factory=list)


@dataclass
class Secao(_Base):
    subsecoes: List["Secao"] = field(default_factory=list)

    def iter_nos(self) -> Iterable["Secao"]:
        yield self
        for s in self.subsecoes:
            yield from s.iter_nos()


@dataclass
class Subcapitulo(_Base):
    secoes: List[Secao] = field(default_factory=list)


@dataclass
class Capitulo(_Base):
    subcapitulos: List[Subcapitulo] = field(default_factory=list)


@dataclass
class EntradaIndice:
    titulo: str
    ancora: str = ""
    nivel: int = 1
    encontrada_no_texto: bool = False


@dataclass
class Diagnostico:
    estrategia: str = ""
    confianca: float = 0.0
    niveis_html: List[str] = field(default_factory=list)
    entradas_indice: int = 0
    entradas_indice_localizadas: int = 0
    nos_sinteticos: int = 0
    avisos: List[str] = field(default_factory=list)


@dataclass
class Estatisticas:
    n_pre_textual: int = 0
    n_capitulos: int = 0
    n_subcapitulos: int = 0
    n_secoes: int = 0
    n_pos_textual: int = 0
    n_paragrafos: int = 0
    n_ilustracoes: int = 0
    n_notas_rodape: int = 0
    n_palavras: int = 0
    n_caracteres: int = 0


@dataclass
class Livro:
    id: int
    titulo: str
    subtitulo: str = ""
    autores: List[Autor] = field(default_factory=list)
    tradutores: List[Autor] = field(default_factory=list)
    editora: str = ""
    local_publicacao: str = ""
    ano_publicacao: Optional[int] = None
    publicacao_original: str = ""
    data_lancamento_gutenberg: str = ""
    creditos: str = ""
    direitos: str = ""
    idiomas: List[str] = field(default_factory=list)
    assuntos: List[str] = field(default_factory=list)
    estantes: List[str] = field(default_factory=list)
    downloads: int = 0
    formatos: Dict[str, str] = field(default_factory=dict)
    url_html: str = ""
    url_gutenberg: str = ""
    indice_original: List[EntradaIndice] = field(default_factory=list)
    pre_textual: List[Capitulo] = field(default_factory=list)
    capitulos: List[Capitulo] = field(default_factory=list)
    pos_textual: List[Capitulo] = field(default_factory=list)
    notas_rodape: List[NotaRodape] = field(default_factory=list)
    diagnostico: Diagnostico = field(default_factory=Diagnostico)
    estatisticas: Estatisticas = field(default_factory=Estatisticas)

    # ---- navegação --------------------------------------------------------
    def _todos_topo(self) -> List[Capitulo]:
        return self.pre_textual + self.capitulos + self.pos_textual

    def iter_nos(self) -> Iterable[_Base]:
        for cap in self._todos_topo():
            yield cap
            for sub in cap.subcapitulos:
                yield sub
                for sec in sub.secoes:
                    yield from sec.iter_nos()

    def iter_paragrafos(self) -> Iterable[Paragrafo]:
        for no in self.iter_nos():
            yield from no.paragrafos

    def texto_completo(self) -> str:
        return "\n\n".join(p.texto for p in self.iter_paragrafos())

    def buscar(self, caminho_ou_ancora: str) -> Optional[_Base]:
        for no in self.iter_nos():
            if caminho_ou_ancora in (no.caminho, no.ancora):
                return no
        return None

    def para_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def para_json(self, caminho: Optional[str] = None, indent: int = 2) -> str:
        texto = json.dumps(self.para_dict(), ensure_ascii=False, indent=indent)
        if caminho:
            Path(caminho).write_text(texto, encoding="utf-8")
        return texto

    def arvore(self, max_paragrafos: int = 0) -> str:
        d = self.diagnostico
        linhas = [self.titulo + (f": {self.subtitulo}" if self.subtitulo else ""),
                  f"  [estratégia: {d.estrategia} | confiança: {d.confianca:.2f} | "
                  f"índice: {d.entradas_indice_localizadas}/{d.entradas_indice}]"]

        def desenhar(no: _Base, recuo: int, marca: str) -> None:
            extras = []
            if no.papel != "conteudo":
                extras.append(no.papel)
            if no.confirmado_pelo_indice:
                extras.append("✓índice")
            if no.sintetico:
                extras.append("sintético")
            sufixo = f"  ({len(no.paragrafos)}p)" if no.paragrafos else ""
            sufixo += f"  [{', '.join(extras)}]" if extras else ""
            sufixo += f"  #{no.ancora}" if no.ancora else ""
            linhas.append("  " * recuo + f"{no.caminho} {marca} {no.titulo}" + sufixo)
            for p in no.paragrafos[:max_paragrafos]:
                linhas.append("  " * (recuo + 1) + f"· {p.texto[:70]}")

        def bloco(nome: str, caps: List[Capitulo]) -> None:
            if not caps:
                return
            linhas.append(f"  == {nome} ==")
            for cap in caps:
                desenhar(cap, 1, "▣")
                for sub in cap.subcapitulos:
                    desenhar(sub, 2, "●")
                    for sec in sub.secoes:
                        def descer(no: Secao, recuo: int) -> None:
                            desenhar(no, recuo, "○" if recuo == 3 else "·")
                            for filho in no.subsecoes:
                                descer(filho, recuo + 1)
                        descer(sec, 3)

        bloco("pré-textual", self.pre_textual)
        bloco("corpo", self.capitulos)
        bloco("pós-textual", self.pos_textual)
        return "\n".join(linhas)


# ===========================================================================
# 2. Rótulos, números e papéis semânticos
# ===========================================================================

ROMANOS = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def romano_para_int(s: str) -> Optional[int]:
    s = s.upper().strip(". ")
    if not s or any(c not in ROMANOS for c in s):
        return None
    total, anterior = 0, 0
    for c in reversed(s):
        valor = ROMANOS[c]
        total = total - valor if valor < anterior else total + valor
        anterior = max(anterior, valor)
    return total or None


def sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


PALAVRAS_DIVISAO = (r"(?:PARTE|PART|LIVRO|BOOK|LIBRO|TOMO|VOLUME|VOL|CAPITULO|"
                    r"CHAPTER|CHAPITRE|CAPITOLO|CAP|CANTO|CARTA|LETTER|ATO|ACT|"
                    r"ACTE|EPISODIO|SECAO|SECTION|CENA|SCENE|ESCENA)")
ORDINAIS = {"PRIMEIR": 1, "SEGUND": 2, "TERCEIR": 3, "QUART": 4, "QUINT": 5,
            "SEXT": 6, "SETIM": 7, "OITAV": 8, "NON": 9, "DECIM": 10,
            "FIRST": 1, "SECOND": 2, "THIRD": 3, "FOURTH": 4, "FIFTH": 5,
            "SIXTH": 6, "SEVENTH": 7, "EIGHTH": 8, "NINTH": 9, "TENTH": 10}
RE_ORD = (r"(?:PRIMEIR[AO]|SEGUND[AO]|TERCEIR[AO]|QUART[AO]|QUINT[AO]|SEXT[AO]|"
          r"SETIM[AO]|OITAV[AO]|NON[AO]|DECIM[AO]|FIRST|SECOND|THIRD|FOURTH|"
          r"FIFTH|SIXTH|SEVENTH|EIGHTH|NINTH|TENTH)")
RE_NUM = r"(?:[IVXLCDM]{1,7}(?![A-Za-z])|\d{1,4})"

RE_DIVISAO = re.compile(
    rf"^\s*(?:(?P<ord1>{RE_ORD})\s+)?{PALAVRAS_DIVISAO}\b\.?\s*"
    rf"(?:(?P<ord2>{RE_ORD})|(?P<num>{RE_NUM}))?\s*[\.\:\-–—]?\s*(?P<resto>.*)$",
    re.I | re.S)
RE_SO_NUMERO = re.compile(rf"^\s*(?P<num>{RE_NUM})\s*[\.\)\-–—:]?\s*(?P<resto>.*)$", re.S)


def _limpar(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" .:—–-\t\n")


def _normalizar(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def analisar_titulo(texto: str) -> Tuple[str, str, Optional[int]]:
    """(titulo, rotulo, numero_detectado) — informativo, não estrutural."""
    linhas = [l for l in (x.strip() for x in texto.split("\n")) if l]
    if not linhas:
        return "", "", None
    cabeca, cauda = linhas[0], " ".join(linhas[1:])

    for regex in (RE_DIVISAO, RE_SO_NUMERO):
        m = regex.match(sem_acento(cabeca))
        if not m:
            continue
        num_txt = m.group("num") or ""
        numero = int(num_txt) if num_txt.isdigit() else romano_para_int(num_txt)
        if numero is None and regex is RE_DIVISAO:
            alvo = sem_acento(m.group("ord1") or m.group("ord2") or "").upper()
            numero = next((v for p, v in ORDINAIS.items() if alvo.startswith(p)), None)
        if numero is None or numero > 999:
            continue
        corte = m.start("resto")
        rotulo = _limpar(cabeca[:corte])
        if not rotulo:
            continue
        titulo = _limpar(" ".join(x for x in (cabeca[corte:], cauda) if x.strip()))
        return (titulo or rotulo), rotulo, numero

    return _limpar(" ".join(linhas)), "", None


# --- papéis semânticos ------------------------------------------------------

PAPEIS: List[Tuple[str, str, re.Pattern]] = [
    # (papel, posicao pre|pos|qualquer, regex sobre o título SEM acento)
    ("nota_transcritor", "qualquer", re.compile(r"transcriber|transcritor|nota do (editor|revisor)", re.I)),
    ("sumario", "pre", re.compile(r"^(contents?|table of contents|indice|sumario|conteudo)\b", re.I)),
    ("lista_ilustracoes", "pre", re.compile(r"(list of )?(illustrations|ilustracoes|figuras|plates)\b", re.I)),
    ("dedicatoria", "pre", re.compile(r"^(dedicat|to my|a mem?oria de)", re.I)),
    ("epigrafe", "pre", re.compile(r"^ep[i]?graf", re.I)),
    ("agradecimentos", "pre", re.compile(r"^(acknowledg|agradecimento)", re.I)),
    ("prefacio", "pre", re.compile(r"^(preface|prefacio|foreword|advertencia|ao leitor|"
                                   r"to the reader|preambulo|avant.propos)", re.I)),
    ("prologo", "pre", re.compile(r"^pr[oó]?log", re.I)),
    ("introducao", "pre", re.compile(r"^(introduction|introducao|introducc?ion|"
                                     r"introductory|analysis)\b", re.I)),
    ("epilogo", "pos", re.compile(r"^ep[i]?log", re.I)),
    ("posfacio", "pos", re.compile(r"^(afterword|posfacio|conclusao|conclusion|l.envoi)\b", re.I)),
    ("apendice", "pos", re.compile(r"^(appendix|apendice|anexo|supplement)", re.I)),
    ("notas", "pos", re.compile(r"^(notes?|notas)\b", re.I)),
    ("glossario", "pos", re.compile(r"^(glossary|glossario|vocabular)", re.I)),
    ("bibliografia", "pos", re.compile(r"^(bibliograph|obras consultadas|references)", re.I)),
    ("indice_remissivo", "pos", re.compile(r"^index\b|indice (remissivo|onomastico|alfabetico)", re.I)),
    ("errata", "pos", re.compile(r"^errat", re.I)),
    ("biografia", "pos", re.compile(r"(about the author|sobre o autor|biograph|memoir of)", re.I)),
]

EPUB_TYPE_PARA_PAPEL = {
    "preface": "prefacio", "foreword": "prefacio", "introduction": "introducao",
    "prologue": "prologo", "epilogue": "epilogo", "afterword": "posfacio",
    "dedication": "dedicatoria", "epigraph": "epigrafe", "appendix": "apendice",
    "glossary": "glossario", "bibliography": "bibliografia", "index": "indice_remissivo",
    "acknowledgments": "agradecimentos", "toc": "sumario", "loi": "lista_ilustracoes",
    "footnotes": "notas", "endnotes": "notas", "chapter": "conteudo", "part": "conteudo",
}


def classificar_papel(titulo: str, classes: List[str], epub_type: str = "") -> Tuple[str, str]:
    """Devolve (papel, posicao_preferida) para uma divisão de topo."""
    if epub_type:
        for chave, papel in EPUB_TYPE_PARA_PAPEL.items():
            if chave in epub_type.lower():
                posicao = next((pos for p, pos, _ in PAPEIS if p == papel), "qualquer")
                return papel, posicao
    alvo = sem_acento(titulo)
    juntas = " ".join(classes).lower()
    for papel, posicao, regex in PAPEIS:
        if regex.search(alvo) or (papel in juntas and papel != "notas"):
            return papel, posicao
    return "conteudo", "corpo"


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


def extrair_metadados_header(soup: BeautifulSoup) -> Dict[str, Any]:
    campos: Dict[str, str] = {}
    bloco = soup.select_one("#pg-machine-header")
    linhas: List[str] = []
    if bloco:
        linhas = [_texto(p).replace("\n", " ") for p in bloco.find_all(["p", "div", "li"])]
    else:
        cabecalho = soup.select_one("#pg-header") or soup.find("pre")
        if cabecalho:
            linhas = _texto(cabecalho).split("\n")
    for linha in linhas:
        m = RE_CAMPO_HEADER.match(linha)
        if m:
            campos.setdefault(sem_acento(m.group("chave")).strip().lower(),
                              m.group("valor").strip())

    dados: Dict[str, Any] = {
        "data_lancamento_gutenberg": campos.get("release date", ""),
        "creditos": campos.get("credits", ""),
        "publicacao_original": campos.get("original publication", ""),
        "editora": "", "local_publicacao": "", "ano_publicacao": None,
    }
    linha_pub = dados["publicacao_original"]
    if linha_pub:
        anos = re.findall(r"\b(1[0-9]{3}|20[0-9]{2})\b", linha_pub)
        if anos:
            dados["ano_publicacao"] = int(anos[-1])
        corpo = re.sub(r",?\s*\b(1[0-9]{3}|20[0-9]{2})\b\s*\.?$", "", linha_pub).strip(" ,")
        if ":" in corpo:
            local, editora = corpo.split(":", 1)
            dados["local_publicacao"], dados["editora"] = local.strip(), editora.strip(" ,")
        else:
            dados["editora"] = corpo
    return dados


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


# ===========================================================================
# 5. Índice do livro: extração com hierarquia
# ===========================================================================

RE_SO_ROMANO_OU_NUM = re.compile(r"^[IVXLCDMivxlcdm\d]+$")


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


# ===========================================================================
# 6. Árvore bruta e estratégias
# ===========================================================================

@dataclass
class _No:
    rank: int
    tag: str
    titulo_bruto: str
    ancora: str
    classes: List[str]
    sintetico: bool
    epub_type: str = ""
    titulo_indice: str = ""           # título vindo do índice, quando houver
    papel_forcado: str = ""           # papel imposto (ex.: "rosto" p/ folha de rosto)
    blocos: List[Paragrafo] = field(default_factory=list)
    ilustracoes: List[Ilustracao] = field(default_factory=list)
    filhos: List["_No"] = field(default_factory=list)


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

    for el in corpo.find_all(list(BLOCOS_CONTEUDO)):
        if id(el) not in posicao:
            continue
        # ignora blocos aninhados dentro de outro bloco de conteúdo
        pai_bloco = el.find_parent(list(BLOCOS_CONTEUDO))
        if pai_bloco is not None:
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

def _headings_reais(corpo: Tag) -> List[Tag]:
    return [h for h in corpo.find_all(HEADINGS) if not h.get("data-sintetico")]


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
            elif filho.name in BLOCOS_CONTEUDO:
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


# ===========================================================================
# 7. Normalização para o contrato final
# ===========================================================================

NOMES_NIVEL = ["Capítulo", "Subcapítulo", "Seção", "Subseção"]


def _preencher(destino: _Base, no: _No, numero: int, caminho: str, rotulo_nivel: str) -> None:
    titulo, rotulo, numero_detectado = analisar_titulo(no.titulo_bruto)
    if no.titulo_indice:
        t_ind, r_ind, n_ind = analisar_titulo(no.titulo_indice)
        titulo = titulo or t_ind
        rotulo = rotulo or r_ind
        numero_detectado = numero_detectado if numero_detectado is not None else n_ind
        if not no.titulo_bruto.strip():
            titulo = t_ind or no.titulo_indice
        destino.confirmado_pelo_indice = True
    destino.numero = numero
    destino.caminho = caminho
    destino.titulo = titulo or f"{rotulo_nivel} {numero}"
    destino.rotulo = rotulo
    destino.numero_detectado = numero_detectado
    destino.ancora = no.ancora
    destino.tag_origem = no.tag
    destino.classes = no.classes
    destino.sintetico = no.sintetico or not titulo
    destino.ilustracoes = no.ilustracoes
    for i, p in enumerate(no.blocos, start=1):
        p.indice = i
        p.caminho = f"{caminho}.p{i}"
    destino.paragrafos = no.blocos


def _para_secao(no: _No, numero: int, prefixo: str, profundidade: int = 2) -> Secao:
    caminho = f"{prefixo}.{numero}"
    secao = Secao()
    _preencher(secao, no, numero, caminho, NOMES_NIVEL[min(profundidade, 3)])
    secao.subsecoes = [_para_secao(f, i, caminho, profundidade + 1)
                       for i, f in enumerate(no.filhos, start=1)]
    return secao


def _para_subcapitulo(no: _No, numero: int, prefixo: str) -> Subcapitulo:
    caminho = f"{prefixo}.{numero}"
    sub = Subcapitulo()
    _preencher(sub, no, numero, caminho, NOMES_NIVEL[1])
    sub.secoes = [_para_secao(f, i, caminho) for i, f in enumerate(no.filhos, start=1)]
    return sub


def _para_capitulo(no: _No, numero: int, prefixo_papel: str = "") -> Capitulo:
    caminho = f"{prefixo_papel}{numero}"
    cap = Capitulo()
    _preencher(cap, no, numero, caminho, NOMES_NIVEL[0])
    cap.papel, _ = classificar_papel(cap.titulo, cap.classes, no.epub_type)
    if no.papel_forcado:
        cap.papel = no.papel_forcado
    cap.subcapitulos = [_para_subcapitulo(f, i, caminho)
                        for i, f in enumerate(no.filhos, start=1)]
    return cap


def _no_sintetico(titulo: str, blocos: List[Paragrafo], papel: str = "") -> _No:
    no = _No(rank=0, tag="", titulo_bruto=titulo, ancora="", classes=[], sintetico=True,
             papel_forcado=papel)
    no.blocos = blocos
    return no


def normalizar(preambulo: List[Paragrafo], raizes: List[_No],
               avisos: List[str]) -> Tuple[List[Capitulo], List[Capitulo], List[Capitulo]]:
    """Devolve (pre_textual, capitulos, pos_textual)."""
    while len(raizes) == 1 and raizes[0].filhos and not raizes[0].blocos:
        avisos.append(f"raiz única {raizes[0].titulo_bruto[:40]!r} desembrulhada")
        preambulo = preambulo + raizes[0].blocos
        raizes = raizes[0].filhos

    if not raizes:
        avisos.append("nenhuma divisão: capítulo único sintético com o texto inteiro")
        raizes = [_no_sintetico("Texto integral", preambulo)]
        preambulo = []
    elif len(preambulo) >= 2:
        avisos.append(f"{len(preambulo)} parágrafos antes da primeira divisão "
                      f"viraram a folha de rosto (pré-textual)")
        raizes = [_no_sintetico("Preâmbulo", preambulo, papel="rosto")] + raizes
    elif preambulo:
        raizes[0].blocos = preambulo + raizes[0].blocos

    provisorios = [_para_capitulo(no, i) for i, no in enumerate(raizes, start=1)]

    # remove o sumário duplicado (já capturado em indice_original)
    provisorios = [c for c in provisorios
                   if not (c.papel == "sumario" and not c.subcapitulos)]

    # separa pré/corpo/pós pela posição relativa ao miolo
    indices_conteudo = [i for i, c in enumerate(provisorios) if c.papel == "conteudo"]
    if not indices_conteudo:
        return [], provisorios, []
    primeiro, ultimo = indices_conteudo[0], indices_conteudo[-1]

    pre = [c for i, c in enumerate(provisorios) if i < primeiro and c.papel != "conteudo"]
    pos = [c for i, c in enumerate(provisorios) if i > ultimo and c.papel != "conteudo"]
    corpo = [c for i, c in enumerate(provisorios)
             if c not in pre and c not in pos]

    def renumerar(caps: List[Capitulo], prefixo: str) -> None:
        for i, cap in enumerate(caps, start=1):
            antigo = cap.caminho
            cap.caminho = f"{prefixo}{i}"
            cap.numero = i
            _repropagar(cap, antigo, cap.caminho)

    def _repropagar(no: Any, antigo: str, novo: str) -> None:
        for p in no.paragrafos:
            p.caminho = novo + p.caminho[len(antigo):]
        filhos = (getattr(no, "subcapitulos", None) or getattr(no, "secoes", None)
                  or getattr(no, "subsecoes", None) or [])
        for f in filhos:
            f_antigo = f.caminho
            f.caminho = novo + f.caminho[len(antigo):]
            _repropagar(f, f_antigo, f.caminho)

    renumerar(pre, "pre.")
    renumerar(corpo, "")
    renumerar(pos, "pos.")
    if pre or pos:
        avisos.append(f"{len(pre)} divisões pré-textuais e {len(pos)} pós-textuais "
                      f"separadas do corpo")
    return pre, corpo, pos


def coletar_notas(livro: Livro) -> List[NotaRodape]:
    notas = [NotaRodape(caminho=p.caminho, ancora=p.ancora, texto=p.texto)
             for p in livro.iter_paragrafos() if p.tipo == "nota"]
    # notas não permanecem como parágrafos do capítulo — remove e renumera
    for no in livro.iter_nos():
        restantes = [p for p in no.paragrafos if p.tipo != "nota"]
        if len(restantes) != len(no.paragrafos):
            for i, p in enumerate(restantes, start=1):
                p.indice = i
                p.caminho = f"{no.caminho}.p{i}"
            no.paragrafos = restantes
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

    niveis = sorted({int(h.name[1]) for h in corpo.find_all(HEADINGS)})
    diag = Diagnostico(
        estrategia=estrategia,
        niveis_html=[f"h{n}" for n in niveis],
        entradas_indice=len(entradas_indice),
        entradas_indice_localizadas=sum(1 for e in entradas_indice if e.encontrada_no_texto),
        avisos=avisos)

    return {"metadados": metadados, "indice_original": entradas_indice,
            "pre_textual": pre, "capitulos": capitulos, "pos_textual": pos,
            "diagnostico": diag}


# ===========================================================================
# 9. Cliente
# ===========================================================================

class GutendexClient:
    def __init__(self, api_url: str = API_URL, cache_dir: Optional[str] = ".cache_gutendex",
                 timeout: int = TIMEOUT) -> None:
        self.api_url = api_url
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.sessao = requests.Session()
        self.sessao.headers.update({"User-Agent": USER_AGENT})

    def _get_json(self, url: str, params: Optional[dict] = None) -> dict:
        resp = self.sessao.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def obter(self, referencia: Any, idioma: Optional[str] = None,
              com_conteudo: bool = True) -> Livro:
        """Aceita id (int/str numérica) ou termo de busca."""
        if isinstance(referencia, int) or str(referencia).strip().isdigit():
            return self.montar_livro(
                self._get_json(f"{self.api_url}/{int(referencia)}"), com_conteudo)
        encontrados = self.buscar(str(referencia), idioma=idioma, limite=1,
                                  com_conteudo=com_conteudo)
        if not encontrados:
            raise LookupError(f"nada encontrado para {referencia!r}")
        return encontrados[0]

    def buscar(self, termo: str = "", idioma: Optional[str] = None,
               topico: Optional[str] = None, limite: int = 5,
               com_conteudo: bool = True) -> List[Livro]:
        params: Dict[str, Any] = {}
        if termo:
            params["search"] = termo
        if idioma:
            params["languages"] = idioma
        if topico:
            params["topic"] = topico
        brutos: List[dict] = []
        url: Optional[str] = self.api_url
        while url and len(brutos) < limite:
            dados = self._get_json(url, params=params if url == self.api_url else None)
            brutos.extend(dados.get("results", []))
            url = dados.get("next")
            params = {}
        return [self.montar_livro(d, com_conteudo) for d in brutos[:limite]]

    def obter_html(self, livro_id: int, formatos: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
        cache = self.cache_dir / f"{livro_id}-h.html" if self.cache_dir else None
        if cache and cache.exists():
            return cache.read_text(encoding="utf-8"), f"cache://{cache}"
        tentativas: List[Tuple[str, bool]] = [(ZIP_URL.format(id=livro_id), True),
                                              (HTM_URL.format(id=livro_id), False)]
        for mime, url in (formatos or {}).items():
            if mime.lower().startswith("text/html"):
                tentativas.append((url, url.endswith(".zip")))
        erros: List[str] = []
        for url, eh_zip in tentativas:
            try:
                resp = self.sessao.get(url, timeout=self.timeout)
                resp.raise_for_status()
                html = extrair_html_do_zip(resp.content) if eh_zip else resp.text
                if cache:
                    cache.write_text(html, encoding="utf-8")
                return html, url
            except Exception as erro:                        # noqa: BLE001
                erros.append(f"{url} -> {erro}")
        raise RuntimeError("HTML indisponível:\n  " + "\n  ".join(erros))

    @staticmethod
    def _pessoa(d: dict) -> Autor:
        nome = (d.get("name") or "").strip()
        partes = [p.strip() for p in nome.split(",")]
        return Autor(nome=nome,
                     nome_normalizado=" ".join(reversed(partes)) if len(partes) == 2 else nome,
                     ano_nascimento=d.get("birth_year"), ano_morte=d.get("death_year"))

    def montar_livro(self, dados: dict, com_conteudo: bool = True) -> Livro:
        formatos = dict(dados.get("formats") or {})
        titulo_bruto = (dados.get("title") or "").strip()
        titulo, _, subtitulo = titulo_bruto.partition(":")
        livro_id = dados.get("id", 0)

        livro = Livro(
            id=livro_id, titulo=titulo.strip() or titulo_bruto, subtitulo=subtitulo.strip(),
            autores=[self._pessoa(a) for a in dados.get("authors", [])],
            tradutores=[self._pessoa(t) for t in dados.get("translators", [])],
            idiomas=dados.get("languages", []),
            assuntos=sorted(dados.get("subjects", [])),
            estantes=sorted(dados.get("bookshelves", [])),
            direitos="domínio público" if dados.get("copyright") is False else "verificar",
            downloads=dados.get("download_count", 0), formatos=formatos,
            url_gutenberg=f"https://www.gutenberg.org/ebooks/{livro_id}")

        if com_conteudo:
            html, url = self.obter_html(livro_id, formatos)
            r = parsear_html(html)
            for chave, valor in r["metadados"].items():
                if valor:
                    setattr(livro, chave, valor)
            livro.url_html = url
            livro.indice_original = r["indice_original"]
            livro.pre_textual = r["pre_textual"]
            livro.capitulos = r["capitulos"]
            livro.pos_textual = r["pos_textual"]
            livro.diagnostico = r["diagnostico"]
            livro.notas_rodape = coletar_notas(livro)
            livro.diagnostico.nos_sinteticos = sum(1 for n in livro.iter_nos() if n.sintetico)
            livro.diagnostico.confianca = calcular_confianca(livro.diagnostico)
            livro.estatisticas = calcular_estatisticas(livro)

        if not livro.editora:
            livro.editora = "Project Gutenberg (edição digital)"
        return livro


# ===========================================================================
# 10. CLI
# ===========================================================================

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Estrutura padronizada de alto nível para qualquer livro do Gutenberg.")
    parser.add_argument("referencia", nargs="?", default="", help="id ou termo de busca")
    parser.add_argument("--id", type=int, help="id do ebook")
    parser.add_argument("--idioma", help="filtro de idioma na busca")
    parser.add_argument("--arvore", action="store_true", help="imprime a árvore")
    parser.add_argument("--trechos", type=int, default=0, help="N parágrafos por nó na árvore")
    parser.add_argument("--json", dest="saida", help="arquivo .json de saída")
    parser.add_argument("--sem-cache", action="store_true")
    args = parser.parse_args(argv)

    referencia: Any = args.id if args.id else args.referencia
    if not referencia:
        parser.error("informe o id ou um termo de busca")

    cli = GutendexClient(cache_dir=None if args.sem_cache else ".cache_gutendex")
    try:
        livro = cli.obter(referencia, idioma=args.idioma)
    except (requests.RequestException, RuntimeError, LookupError) as erro:
        print(f"[erro] {erro}", file=sys.stderr)
        return 1

    if args.arvore or not args.saida:
        print(livro.arvore(max_paragrafos=args.trechos))
    e = livro.estatisticas
    print(f"\npré: {e.n_pre_textual} | corpo: {e.n_capitulos} cap, {e.n_subcapitulos} subcap, "
          f"{e.n_secoes} seç | pós: {e.n_pos_textual} | {e.n_paragrafos} parágrafos | "
          f"{e.n_notas_rodape} notas | confiança {livro.diagnostico.confianca:.2f}")
    for aviso in livro.diagnostico.avisos:
        print(f"  aviso: {aviso}")

    if args.saida:
        livro.para_json(args.saida)
        print(f"JSON salvo em: {args.saida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
