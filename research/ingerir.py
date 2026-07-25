"""Orquestra o pipeline de ingestão. Cada etapa grava seu progresso antes da seguinte."""
from __future__ import annotations

from comum import config
from . import gravar_texto, gravar_vetores
from .fonte import obter_livro
from .fragmentar import fragmentar


class CoberturaInsuficiente(RuntimeError):
    """O parser perdeu conteúdo demais — livro não entra no acervo."""


def ingerir(livro_id: int, forcar: bool = False) -> dict:
    print(f"\n=== livro {livro_id} ===")
    print("1/4 obtendo e parseando…")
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

    print("2/4 fragmentando…")
    fragmentos = fragmentar(livro)
    indexaveis = sum(1 for f in fragmentos if f.indexavel)
    print(f"    {len(fragmentos)} fragmentos ({indexaveis} indexáveis)")

    print("3/4 gravando texto no Postgres…")
    gravados = gravar_texto.gravar(livro, fragmentos)
    gravar_texto.marcar_etapa(livro_id, "texto", "ok")

    print("4/4 vetorizando e gravando no Qdrant…")
    try:
        enviados = gravar_vetores.gravar(fragmentos)
        gravar_texto.marcar_etapa(livro_id, "vetores", "ok")
    except Exception as erro:                                      # noqa: BLE001
        gravar_texto.marcar_etapa(livro_id, "vetores", "erro", str(erro))
        raise

    gravar_texto.marcar_etapa(livro_id, "concluido", "ok")
    print(f"    concluído: {gravados} fragmentos · {enviados} vetores\n")
    return {"livro_id": livro_id, "titulo": livro.titulo,
            "fragmentos": gravados, "vetores": enviados}


def remover(livro_id: int) -> None:
    """Ordem inversa da escrita, para nunca sobrar vetor órfão."""
    gravar_vetores.remover(livro_id)
    gravar_texto.remover(livro_id)
