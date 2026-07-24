"""Extração de metadados bibliográficos do header (#pg-machine-header novo ou <pre> legado)."""
from __future__ import annotations

import re
from typing import Any, Dict, List

from bs4 import BeautifulSoup

from .html_util import RE_CAMPO_HEADER, _texto
from .texto import sem_acento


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
