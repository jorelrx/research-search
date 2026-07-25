"""Pergunta → representações consultáveis. Sem LLM, tudo determinístico."""
from __future__ import annotations

from dataclasses import dataclass, field

from qdrant_client import models

from comum.bge import codificar_pergunta
from comum.modelos import Filtros


@dataclass
class Consulta:
    texto: str
    denso: list[float] = field(default_factory=list)
    esparso: dict[int, float] = field(default_factory=dict)


def preparar(pergunta: str) -> Consulta:
    """Um forward pass do BGE-M3 produz denso e esparso de uma vez."""
    denso, esparso = codificar_pergunta(pergunta)
    return Consulta(texto=pergunta, denso=denso, esparso=esparso)


def filtro_qdrant(filtros: Filtros) -> models.Filter | None:
    """Filtro de payload — aplicado ANTES da busca vetorial, não depois."""
    condicoes: list[models.FieldCondition] = []
    if filtros.livros:
        condicoes.append(models.FieldCondition(
            key="livro_id", match=models.MatchAny(any=filtros.livros)))
    if filtros.autores:
        condicoes.append(models.FieldCondition(
            key="autores", match=models.MatchAny(any=filtros.autores)))
    if filtros.idioma:
        condicoes.append(models.FieldCondition(
            key="idioma", match=models.MatchValue(value=filtros.idioma)))
    if filtros.papel:
        condicoes.append(models.FieldCondition(
            key="papel", match=models.MatchValue(value=filtros.papel)))
    if filtros.voz:
        condicoes.append(models.FieldCondition(
            key="voz", match=models.MatchValue(value=filtros.voz)))
    return models.Filter(must=condicoes) if condicoes else None
