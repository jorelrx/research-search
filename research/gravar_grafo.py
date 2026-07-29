"""BookStructure + Fragment[] → Neo4j. Camada 1: estrutural, determinística, sem LLM."""
from __future__ import annotations

from application.graph.remove_graph import RemoveGraph
from application.graph.store_graph import StoreGraph
from domain.chunking.fragment import Fragment
from domain.parsing.book_structure import BookStructure
from infrastructure.persistence.neo4j.repositories.structure_graph_repository import (
    StructureGraphRepository,
)


def gravar(livro: BookStructure, fragmentos: list[Fragment]) -> None:
    """MERGE em tudo — reingerir não duplica nó nem relação.

    Apaga Divisao/Fragmento do livro antes de escrever (ver `remover`). Sem
    isso, um reparse que muda `caminho`s de divisão (aconteceu de verdade com
    livros reingeridos após ajuste de heurística) deixaria nós órfãos do parse
    anterior — MERGE cria/atualiza pela chave nova, mas nunca apaga a antiga.
    Espelha o mesmo padrão de `research.gravar_vetores.gravar`.
    """
    store_graph = StoreGraph(StructureGraphRepository())
    store_graph(livro, fragmentos)


def remover(livro_id: int) -> None:
    """Apaga Livro/Divisao/Fragmento/Nota do livro. Autor/Assunto sobrevivem
    se outro livro ainda referencia (nunca são apagados aqui)."""
    remove_graph = RemoveGraph(StructureGraphRepository())
    remove_graph(livro_id)
