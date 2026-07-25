"""Provedor de LLM: um método só, `estruturar`. `search` nunca importa isto.

LM Studio e a OpenAI real falam a mesma API (Chat Completions + JSON Schema
estrito) — por isso um cliente só serve os dois, trocando base_url/chave.
"""
from __future__ import annotations

import json
from typing import Protocol

from openai import OpenAI

from . import config


class Provedor(Protocol):
    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict: ...


class _ClienteCompativel:
    def __init__(self, modelo: str, base_url: str | None, api_key: str, timeout: int):
        self._modelo = modelo
        self._cliente = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict:
        resposta = self._cliente.chat.completions.create(
            model=self._modelo,
            messages=[{"role": "system", "content": sistema},
                      {"role": "user", "content": mensagem}],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "extracao", "strict": True, "schema": esquema},
            },
            max_completion_tokens=config.TOKENS_SAIDA_MAX,
            timeout=config.LLM_TIMEOUT,
        )
        mensagem_resposta = resposta.choices[0].message
        # modelos "thinking" (locais ou raciocínio) devolvem o JSON em
        # reasoning_content quando content vem vazio
        conteudo = mensagem_resposta.content or getattr(mensagem_resposta, "reasoning_content", None)
        return json.loads(conteudo)


def obter_provedor() -> Provedor:
    """Lê `LLM_PROVEDOR` do .env. 'local' (default) fala com LM Studio; 'openai' com a API real."""
    if config.LLM_PROVEDOR == "openai":
        return _ClienteCompativel(config.LLM_MODELO, None, config.LLM_API_KEY, config.LLM_TIMEOUT)
    return _ClienteCompativel(config.LLM_MODELO, config.LLM_BASE_URL,
                               config.LLM_API_KEY, config.LLM_TIMEOUT)


def nivel_do_modelo() -> tuple[float, str]:
    """(nível, rótulo) do modelo configurado — cai em NIVEL_PADRAO se não catalogado."""
    chave = f"{config.LLM_PROVEDOR}:{config.LLM_MODELO}"
    return config.NIVEL_MODELO.get(chave, config.NIVEL_PADRAO)
