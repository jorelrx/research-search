"""Bibliographic metadata extraction from the header (new #pg-machine-header or
legacy <pre> header).

Port of `gutendex_pro/metadados.py`.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from bs4 import BeautifulSoup

from shared.utils.text import strip_accents

from .html_utils import RE_HEADER_FIELD, _text


def extract_header_metadata(soup: BeautifulSoup) -> Dict[str, Any]:
    fields: Dict[str, str] = {}
    block = soup.select_one("#pg-machine-header")
    lines: List[str] = []
    if block:
        lines = [_text(p).replace("\n", " ") for p in block.find_all(["p", "div", "li"])]
    else:
        header = soup.select_one("#pg-header") or soup.find("pre")
        if header:
            lines = _text(header).split("\n")
    for line in lines:
        m = RE_HEADER_FIELD.match(line)
        if m:
            fields.setdefault(strip_accents(m.group("key")).strip().lower(),
                              m.group("value").strip())

    data: Dict[str, Any] = {
        "gutenberg_release_date": fields.get("release date", ""),
        "credits": fields.get("credits", ""),
        "original_publication": fields.get("original publication", ""),
        "publisher": "", "publication_place": "", "publication_year": None,
    }
    pub_line = data["original_publication"]
    if pub_line:
        years = re.findall(r"\b(1[0-9]{3}|20[0-9]{2})\b", pub_line)
        if years:
            data["publication_year"] = int(years[-1])
        body = re.sub(r",?\s*\b(1[0-9]{3}|20[0-9]{2})\b\s*\.?$", "", pub_line).strip(" ,")
        if ":" in body:
            place, publisher = body.split(":", 1)
            data["publication_place"], data["publisher"] = place.strip(), publisher.strip(" ,")
        else:
            data["publisher"] = body
    return data
