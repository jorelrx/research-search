"""Saída --json: contrato estável para API, front-end e geração de resposta (fase 2)."""
from __future__ import annotations

import json
from dataclasses import asdict

from comum.modelos import Passagem


def como_json(pergunta: str, passagens: list[Passagem], candidatos: int,
              milissegundos: int, avisos: list[str] | None = None) -> str:
    return json.dumps({
        "pergunta": pergunta,
        "candidatos": candidatos,
        "milissegundos": milissegundos,
        "avisos": avisos or [],
        "passagens": [
            {
                "score": p.score,
                "estrategias": p.estrategias,
                "scores_por_estrategia": p.scores_por_estrategia,
                "titulo_livro": p.titulo_livro,
                "autores": p.autores_nomes,
                "url": p.url,
                "fragmento": asdict(p.fragmento),
                "notas": p.notas,
                "vizinhos": [asdict(v) for v in p.vizinhos],
            }
            for p in passagens
        ],
    }, ensure_ascii=False, indent=2)
