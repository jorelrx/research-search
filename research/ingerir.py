"""Orquestra o pipeline de ingestão. Cada etapa grava seu progresso antes da seguinte."""
from __future__ import annotations

from comum import config
from . import extrair_entidades, gravar_grafo, gravar_texto, gravar_vetores
from .fonte import obter_livro
from application.chunking.chunk_book import ChunkBook
from domain.chunking.chunking_policy import ChunkingPolicy
from comum import config


class CoberturaInsuficiente(RuntimeError):
    """O parser perdeu conteúdo demais — livro não entra no acervo."""


def ingerir(livro_id: int, forcar: bool = False) -> dict:
    print(f"\n=== livro {livro_id} ===")
    print("1/6 obtendo e parseando…")
    livro = obter_livro(livro_id)

    cobertura = livro.diagnostico.cobertura_texto
    print(f"    {livro.titulo} · cobertura {cobertura:.1%} · "
          f"confiança {livro.diagnostico.confianca:.2f}")
    if cobertura < config.COBERTURA_MINIMA and not forcar:
        for aviso in livro.diagnostico.avisos[:5]:
            print(f"    aviso: {aviso}")
        raise CoberturaInsuficiente(
            f"cobertura {cobertura:.1%} abaixo de {config.COBERTURA_MINIMA:.0%}. "
            f"use --forcar para ignorar."
        )

    print("2/6 fragmentando…")
    chunker = ChunkBook(ChunkingPolicy(
        target=config.FRAGMENTO_ALVO,
        ceiling=config.FRAGMENTO_TETO,
        minimum=config.FRAGMENTO_MINIMO,
    ))
    fragmentos = chunker(livro)
    indexaveis = sum(1 for f in fragmentos if f.indexable)
    print(f"    {len(fragmentos)} fragmentos ({indexaveis} indexáveis)")

    print("3/6 gravando texto no Postgres…")
    gravados = gravar_texto.gravar(livro, fragmentos)
    gravar_texto.marcar_etapa(livro_id, "texto", "ok")

    print("4/6 vetorizando e gravando no Qdrant…")
    try:
        enviados = gravar_vetores.gravar(fragmentos)
        gravar_texto.marcar_etapa(livro_id, "vetores", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "vetores", "erro", str(erro))
        raise

    print("5/6 gravando grafo estrutural no Neo4j…")
    try:
        gravar_grafo.gravar(livro, fragmentos)
        gravar_texto.marcar_etapa(livro_id, "grafo", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "grafo", "erro", str(erro))
        raise

    print("6/6 extraindo conhecimento (spaCy+GLiNER+GLiREL, sem LLM)…")
    try:
        extrair_entidades.extrair(livro_id)
        gravar_texto.marcar_etapa(livro_id, "conhecimento", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "conhecimento", "erro", str(erro))
        raise

    gravar_texto.marcar_etapa(livro_id, "concluido", "ok")
    print(f"    concluído: {gravados} fragmentos · {enviados} vetores\n")
    return {"livro_id": livro_id, "titulo": livro.titulo,
            "fragmentos": gravados, "vetores": enviados}


def remover(livro_id: int) -> None:
    """Ordem inversa da escrita, para nunca sobrar órfão: Neo4j → Qdrant → Postgres."""
    gravar_grafo.remover(livro_id)
    gravar_vetores.remover(livro_id)
    gravar_texto.remover(livro_id)
