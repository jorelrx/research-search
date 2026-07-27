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


class RespostaVazia(RuntimeError):
    """O modelo não devolveu JSON — quase sempre o teto de tokens estourou."""


class _ClienteCompativel:
    def __init__(self, modelo: str, base_url: str | None, api_key: str, timeout: int,
                 esforco: str = ""):
        self._modelo = modelo
        self._esforco = esforco
        self._cliente = OpenAI(base_url=base_url, api_key=api_key, timeout=timeout)

    def estruturar(self, sistema: str, mensagem: str, esquema: dict) -> dict:
        extras = {"reasoning_effort": self._esforco} if self._esforco else {}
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
            **extras,
        )
        escolha = resposta.choices[0]
        # modelos "thinking" (locais ou raciocínio) devolvem o JSON em
        # reasoning_content quando content vem vazio
        conteudo = escolha.message.content or getattr(
            escolha.message, "reasoning_content", None)
        if not conteudo:
            # Sem isto o erro chega como "the JSON object must be str… not NoneType",
            # que esconde a causa real (raciocínio comeu TOKENS_SAIDA_MAX inteiro).
            uso = resposta.usage
            detalhe = getattr(getattr(uso, "completion_tokens_details", None),
                              "reasoning_tokens", None)
            raise RespostaVazia(
                f"resposta sem conteúdo (finish_reason={escolha.finish_reason}, "
                f"tokens_saida={getattr(uso, 'completion_tokens', '?')}, "
                f"tokens_raciocinio={detalhe}) — aumente TOKENS_SAIDA_MAX ou "
                f"reduza LLM_ESFORCO_RACIOCINIO/JANELA_EXTRACAO"
            )
        return json.loads(conteudo)


def obter_provedor() -> Provedor:
    """Lê `LLM_PROVEDOR` do .env. 'local' (default) fala com LM Studio; 'openai' com a API real."""
    if config.LLM_PROVEDOR == "openai":
        return _ClienteCompativel(config.LLM_MODELO, None, config.LLM_API_KEY,
                                   config.LLM_TIMEOUT, config.LLM_ESFORCO_RACIOCINIO)
    return _ClienteCompativel(config.LLM_MODELO, config.LLM_BASE_URL,
                               config.LLM_API_KEY, config.LLM_TIMEOUT)


def nivel_do_modelo() -> tuple[float, str]:
    """(nível, rótulo) do modelo configurado — cai em NIVEL_PADRAO se não catalogado."""
    chave = f"{config.LLM_PROVEDOR}:{config.LLM_MODELO}"
    return config.NIVEL_MODELO.get(chave, config.NIVEL_PADRAO)
