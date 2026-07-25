"""Configuração central: lê o .env e expõe constantes tipadas.

Único módulo autorizado a ler variáveis de ambiente. Todo o resto importa daqui,
para que trocar um valor seja uma alteração num lugar só.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

RAIZ = Path(__file__).resolve().parent.parent


def _texto(chave: str, padrao: str) -> str:
    return os.getenv(chave, padrao)


def _inteiro(chave: str, padrao: int) -> int:
    return int(os.getenv(chave, str(padrao)))


def _real(chave: str, padrao: float) -> float:
    return float(os.getenv(chave, str(padrao)))


# ---- bancos ---------------------------------------------------------------
POSTGRES_DSN = _texto("POSTGRES_DSN", "postgresql://acervo:acervo@localhost:5432/acervo")
QDRANT_URL = _texto("QDRANT_URL", "http://localhost:6333")
NEO4J_URI = _texto("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USUARIO = _texto("NEO4J_USUARIO", "neo4j")
NEO4J_SENHA = _texto("NEO4J_SENHA", "acervo123")

# ---- modelos --------------------------------------------------------------
MODELO_EMBEDDING = _texto("MODELO_EMBEDDING", "BAAI/bge-m3")
MODELO_RERANKER = _texto("MODELO_RERANKER", "BAAI/bge-reranker-v2-m3")
DIRETORIO_MODELOS = Path(_texto("DIRETORIO_MODELOS", "./dados/modelos")).resolve()
DISPOSITIVO = _texto("DISPOSITIVO", "auto")
DIMENSAO_DENSA = 1024

# ---- fragmentação ---------------------------------------------------------
FRAGMENTO_ALVO = _inteiro("FRAGMENTO_ALVO", 350)
FRAGMENTO_TETO = _inteiro("FRAGMENTO_TETO", 700)
FRAGMENTO_MINIMO = _inteiro("FRAGMENTO_MINIMO", 25)
COBERTURA_MINIMA = _real("COBERTURA_MINIMA", 0.90)
VERSAO_FRAGMENTADOR = "1.0"

# ---- busca ----------------------------------------------------------------
LIMIAR_RESPOSTA = _real("LIMIAR_RESPOSTA", 0.35)
TOP_PADRAO = _inteiro("TOP_PADRAO", 8)
TIMEOUT_ESTRATEGIA = _inteiro("TIMEOUT_ESTRATEGIA", 5)
RRF_K = 60
PESOS = {"densa": 1.0, "esparsa": 1.0, "lexical": 0.8, "grafo": 0.7, "estrutural": 0.5}

# ---- caminhos -------------------------------------------------------------
DIRETORIO_DADOS = RAIZ / "dados"
ARQUIVO_LACUNAS = DIRETORIO_DADOS / "perguntas_sem_resposta.txt"

# ---- coleções Qdrant ------------------------------------------------------
COLECAO_FRAGMENTOS = "fragmentos"
COLECAO_DIVISOES = "divisoes"
COLECAO_ENTIDADES = "entidades"

_DICIONARIOS = {
    "pt": "portuguese", "en": "english", "es": "spanish",
    "fr": "french", "de": "german", "it": "italian",
}


def config_fts_de(idioma: str) -> str:
    """Dicionário de full-text search do Postgres para um código de idioma.

    Idioma não mapeado cai em 'simple' — que não faz stemming, mas também não
    erra. Latim e grego caem aqui de propósito.
    """
    return _DICIONARIOS.get((idioma or "").lower()[:2], "simple")


# ---- LLM (enriquecimento) --------------------------------------------------
LLM_PROVEDOR = _texto("LLM_PROVEDOR", "local")
LLM_MODELO = _texto("LLM_MODELO", "qwen/qwen3.5-9b")
LLM_BASE_URL = _texto("LLM_BASE_URL", "http://localhost:1234/v1")
LLM_API_KEY = _texto("LLM_API_KEY", "lm-studio")
LLM_TIMEOUT = _inteiro("LLM_TIMEOUT", 120)
JANELA_EXTRACAO = _inteiro("JANELA_EXTRACAO", 3000)
TOKENS_SAIDA_MAX = _inteiro("TOKENS_SAIDA_MAX", 1500)

NIVEL_MODELO: dict[str, tuple[float, str]] = {
    "local:qwen/qwen3.5-9b": (0.40, "baixo"),
    "openai:gpt-4o-mini":    (0.60, "medio"),
    "openai:gpt-4o":         (0.85, "alto"),
}
NIVEL_PADRAO: tuple[float, str] = (0.50, "medio")
