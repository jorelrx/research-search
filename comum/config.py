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

# ---- recorte em trechos (unidade de RECUPERAÇÃO, não de armazenamento) -----
# O fragmento continua sendo o que se guarda, exibe e cita; o trecho é só a
# janela que vai ao modelo de embedding. Medido neste acervo, fragmento de
# 350-600 palavras satura o espaço vetorial e deixa de discriminar — ver
# docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md §2.
# Valores escolhidos pela varredura de 2026-07-28 — ver
# docs/medicoes/2026-07-28-calibracao-trechos.txt
TRECHO_ALVO = _inteiro("TRECHO_ALVO", 150)
# Repetir a última sentença do trecho anterior garante que qualquer par de
# sentenças vizinhas esteja junto em pelo menos um trecho. 0 desliga.
TRECHO_SOBREPOSICAO_FRASES = _inteiro("TRECHO_SOBREPOSICAO_FRASES", 1)

# ---- busca ----------------------------------------------------------------
LIMIAR_RESPOSTA = _real("LIMIAR_RESPOSTA", 0.35)
TOP_PADRAO = _inteiro("TOP_PADRAO", 8)
# Quantos resultados cada estratégia devolve antes da fusão. Com um ponto por
# TRECHO, vários resultados colapsam no mesmo fragmento pai — 60 trechos viram
# bem menos pais distintos. O valor cobre essa perda de profundidade.
LIMITE_ESTRATEGIA = _inteiro("LIMITE_ESTRATEGIA", 150)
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
# Em modelos de raciocínio (gpt-5*, o*) este teto cobre raciocínio + resposta:
# baixo demais e o raciocínio consome tudo, devolvendo content='' com
# finish_reason='length'. 16000 dá folga para uma janela de 3000 tokens.
TOKENS_SAIDA_MAX = _inteiro("TOKENS_SAIDA_MAX", 16000)
# 'minimal'|'low'|'medium'|'high' — só a OpenAI real usa; vazio desliga o envio
# do parâmetro (LM Studio e modelos sem raciocínio rejeitam parâmetro estranho).
LLM_ESFORCO_RACIOCINIO = _texto("LLM_ESFORCO_RACIOCINIO", "low")

NIVEL_MODELO: dict[str, tuple[float, str]] = {
    "local:qwen/qwen3.5-9b": (0.40, "baixo"),
    "openai:gpt-4o-mini":    (0.60, "medio"),
    "openai:gpt-4o":         (0.85, "alto"),
}
NIVEL_PADRAO: tuple[float, str] = (0.50, "medio")

# ---- extração grátis (Camada 2, obrigatória no ingest, sem LLM) ------------
# IDs de checkpoint abaixo são o melhor palpite no momento do design — confirmar
# no Hugging Face Hub (huggingface.co/urchade, huggingface.co/jackboyla) no
# Passo 4 desta tarefa, antes de seguir para as tarefas seguintes.
GLINER_MODELO = _texto("GLINER_MODELO", "urchade/gliner_multi")
GLIREL_MODELO = _texto("GLIREL_MODELO", "jackboyla/glirel-large-v0")
SPACY_MODELO_PT = _texto("SPACY_MODELO_PT", "pt_core_news_sm")
SPACY_MODELO_EN = _texto("SPACY_MODELO_EN", "en_core_web_sm")

GLINER_LIMITE_PALAVRAS = _inteiro("GLINER_LIMITE_PALAVRAS", 250)
GLINER_LIMIAR = _real("GLINER_LIMIAR", 0.5)
GLIREL_LIMIAR = _real("GLIREL_LIMIAR", 0.3)
GLIREL_TOP_K = _inteiro("GLIREL_TOP_K", 1)

NIVEL_MODELO["local:gliner_glirel"] = (0.35, "baixo")
