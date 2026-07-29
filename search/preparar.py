"""Pergunta → representações consultáveis. Sem LLM, tudo determinístico."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from qdrant_client import models

from infrastructure.embeddings.bge_m3 import encode_query as codificar_pergunta
from comum.modelos import Filtros

_STOPWORDS = {
    "a", "o", "os", "as", "de", "da", "do", "das", "dos", "e", "em", "um", "uma",
    "para", "por", "com", "que", "se", "não", "é", "são", "the", "an", "of", "in",
    "on", "at", "to", "and", "is", "are", "for", "with", "that", "this", "it",
    "as", "by", "or", "be", "was", "were",
}


@dataclass
class Consulta:
    texto: str
    denso: list[float] = field(default_factory=list)
    esparso: dict[int, float] = field(default_factory=dict)
    ngramas: list[str] = field(default_factory=list)


def _ngramas(texto: str, tamanho_max: int = 3) -> list[str]:
    """1 a 3 palavras, sem stopword — candidatos a nome de entidade (E5).

    Preserva a CAIXA original (só a comparação com stopword é rebaixada). Quem
    casa por nome (`search.estrategias.grafo._casar_por_nome`) normaliza com
    `slug()`, que já rebaixa a caixa — para esse caminho tanto faz. Já o
    fallback por similaridade compara o vetor BGE-M3 do n-grama contra o vetor
    do NOME da entidade, gravado com a caixa original ("Aristophanes"): medido
    neste acervo, rebaixar a caixa custa de 0,05 a 0,40 de similaridade e chega
    a trocar o vizinho mais próximo por outra entidade ("Aristofanes" acha
    `entidade:aristophanes` com 0,94, mas "aristofanes" acha `entidade:aeschines`
    com 0,53), o que sozinho já mantinha o fallback abaixo do limiar.
    """
    palavras = [p for p in re.findall(r"[\wÀ-ÿ]+", texto) if p.lower() not in _STOPWORDS]
    ngramas = []
    for tamanho in range(1, tamanho_max + 1):
        for inicio in range(len(palavras) - tamanho + 1):
            ngramas.append(" ".join(palavras[inicio:inicio + tamanho]))
    return ngramas


def preparar(pergunta: str) -> Consulta:
    """Um forward pass do BGE-M3 produz denso e esparso de uma vez."""
    denso, esparso = codificar_pergunta(pergunta)
    return Consulta(texto=pergunta, denso=denso, esparso=esparso,
                     ngramas=_ngramas(pergunta))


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
