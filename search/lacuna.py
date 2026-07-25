"""Registro das perguntas que o acervo não respondeu.

Guarda APENAS a pergunta, sem duplicatas. É o único arquivo que search escreve.
"""
from __future__ import annotations

from comum import config


def registrar(pergunta: str) -> None:
    limpa = " ".join(pergunta.split())
    if not limpa:
        return
    config.ARQUIVO_LACUNAS.parent.mkdir(parents=True, exist_ok=True)
    existentes = set()
    if config.ARQUIVO_LACUNAS.exists():
        existentes = {
            l.strip() for l in
            config.ARQUIVO_LACUNAS.read_text(encoding="utf-8").splitlines() if l.strip()
        }
    if limpa in existentes:
        return
    with config.ARQUIVO_LACUNAS.open("a", encoding="utf-8") as arquivo:
        arquivo.write(limpa + "\n")
