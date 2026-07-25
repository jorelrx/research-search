"""Ciclo de vida da infraestrutura: docker compose, espera e provisionamento."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path

from comum import config, neo4j, postgres, qdrant
from .colecoes import criar_colecoes

AQUI = Path(__file__).resolve().parent
ESPERA_MAXIMA = 180


def _compose(*argumentos: str) -> None:
    subprocess.run(
        ["docker", "compose", *argumentos], cwd=config.RAIZ, check=True
    )


def subir() -> None:
    print("subindo os containers…")
    _compose("up", "-d")
    _esperar()
    provisionar()


def derrubar() -> None:
    print("derrubando os containers (dados preservados)…")
    _compose("down")


def zerar() -> None:
    print("APAGANDO containers e volumes…")
    _compose("down", "-v")


def _esperar() -> None:
    """Espera os três responderem, até ESPERA_MAXIMA segundos."""
    limite = time.time() + ESPERA_MAXIMA
    pendentes = {"postgres": postgres, "qdrant": qdrant, "neo4j": neo4j}
    while pendentes and time.time() < limite:
        for nome, modulo in list(pendentes.items()):
            ok, _ = modulo.disponivel()
            if ok:
                print(f"  {nome}: pronto")
                del pendentes[nome]
        if pendentes:
            time.sleep(3)
    if pendentes:
        raise TimeoutError(f"não ficaram prontos em {ESPERA_MAXIMA}s: {', '.join(pendentes)}")


def provisionar() -> None:
    print("aplicando o esquema do Postgres…")
    sql = (AQUI / "esquema.sql").read_text(encoding="utf-8")
    with postgres.conectar() as conexao:
        conexao.execute(sql)

    print("criando as coleções do Qdrant…")
    criadas = criar_colecoes()
    print(f"  criadas: {', '.join(criadas) if criadas else 'nenhuma (já existiam)'}")

    print("aplicando as constraints do Neo4j…")
    cypher = (AQUI / "constraints.cypher").read_text(encoding="utf-8")
    with neo4j.driver().session() as sessao:
        for comando in [c.strip() for c in cypher.split(";") if c.strip()]:
            sessao.run(comando).consume()

    print("infraestrutura pronta.")


def situacao() -> list[tuple[str, bool, str]]:
    return [
        ("postgres", *postgres.disponivel()),
        ("qdrant", *qdrant.disponivel()),
        ("neo4j", *neo4j.disponivel()),
    ]
