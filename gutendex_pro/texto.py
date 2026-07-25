"""Análise de rótulos (numeração, ordinais, romanos) e normalização de texto."""
from __future__ import annotations

import re
import unicodedata
from typing import List, Optional, Tuple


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


RE_SO_ROMANO_OU_NUM = re.compile(r"^[IVXLCDMivxlcdm\d]+$")


# Rótulo detectado -> tipo canônico da divisão (informativo; a árvore é posicional).
TIPO_POR_PALAVRA = {
    "PART": "parte", "PARTE": "parte", "LIVRO": "livro", "BOOK": "livro",
    "LIBRO": "livro", "TOMO": "tomo", "VOLUME": "volume", "VOL": "volume",
    "CANTO": "canto", "CAPITULO": "capitulo", "CHAPTER": "capitulo",
    "CHAPITRE": "capitulo", "CAPITOLO": "capitulo", "CAP": "capitulo",
    "CARTA": "carta", "LETTER": "carta", "ATO": "ato", "ACT": "ato", "ACTE": "ato",
    "CENA": "cena", "SCENE": "cena", "ESCENA": "cena", "SECAO": "secao",
    "SECTION": "secao", "EPISODIO": "episodio",
}


def tipo_de_divisao(rotulo: str) -> str:
    """Deriva o tipo (capitulo|parte|livro|…) da primeira palavra-chave do rótulo."""
    for palavra in sem_acento(rotulo).upper().split():
        tipo = TIPO_POR_PALAVRA.get(palavra.strip(".:-"))
        if tipo:
            return tipo
    return ""
