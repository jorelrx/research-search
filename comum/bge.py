"""BGE-M3: denso e esparso no mesmo forward pass.

O modelo é carregado uma vez por processo (leva 15-25 s em CPU). Por isso
`search --interativo` existe: paga o carregamento uma vez só.
"""
from __future__ import annotations

import sys
import uuid

from . import config

_modelo = None
NAMESPACE = uuid.NAMESPACE_URL


def _dispositivo() -> str:
    if config.DISPOSITIVO != "auto":
        return config.DISPOSITIVO
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:                                              # noqa: BLE001
        return "cpu"


def modelo():
    """Carrega o BGE-M3 sob demanda e reaproveita."""
    global _modelo
    if _modelo is None:
        from FlagEmbedding import BGEM3FlagModel

        config.DIRETORIO_MODELOS.mkdir(parents=True, exist_ok=True)
        print(f"carregando {config.MODELO_EMBEDDING} em {_dispositivo()}…",
              file=sys.stderr)
        _modelo = BGEM3FlagModel(
            config.MODELO_EMBEDDING,
            use_fp16=_dispositivo() == "cuda",
            cache_dir=str(config.DIRETORIO_MODELOS),
            devices=_dispositivo(),
        )
    return _modelo


def _converter_esparso(pesos: dict) -> dict[int, float]:
    """FlagEmbedding devolve {token_id_str: peso}; o Qdrant quer {int: float}."""
    return {int(token): float(peso) for token, peso in pesos.items() if float(peso) > 0}


def codificar_documentos(textos: list[str]) -> tuple[list[list[float]], list[dict[int, float]]]:
    """Codifica em lote. Devolve (densos, esparsos) na mesma ordem da entrada."""
    if not textos:
        return [], []
    saida = modelo().encode(
        # 8192 é o nativo do BGE-M3. O trecho fica muito abaixo disso, então o
        # teto nunca morde — é rede de segurança, não ajuste de desempenho. O
        # custo de computação é pelo comprimento real da entrada, não pelo teto.
        # Com 1024 (o valor anterior) treze fragmentos deste acervo eram cortados
        # em silêncio, incluindo a Analogia do Sol em 55201/3.f78.
        textos, batch_size=8, max_length=8192,
        return_dense=True, return_sparse=True, return_colbert_vecs=False,
    )
    densos = [vetor.tolist() for vetor in saida["dense_vecs"]]
    esparsos = [_converter_esparso(pesos) for pesos in saida["lexical_weights"]]
    return densos, esparsos


def codificar_pergunta(texto: str) -> tuple[list[float], dict[int, float]]:
    densos, esparsos = codificar_documentos([texto])
    return densos[0], esparsos[0]


def ponto_id(chave: str) -> str:
    """'1656:2.1.f3' → UUID determinístico. Reingerir sobrescreve, nunca duplica."""
    return str(uuid.uuid5(NAMESPACE, chave))
