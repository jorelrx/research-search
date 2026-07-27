"""spaCy, GLiNER, GLiREL — carregados uma vez por processo e reaproveitados.

Mesmo padrão de `comum/bge.py`: o custo de carregar fica pago uma vez só,
mesmo processando muitos livros/fragmentos em sequência.
"""
from __future__ import annotations

from . import config

_spacy_pt = None
_spacy_en = None
_gliner = None
_glirel = None


def spacy_de(idioma: str):
    """spaCy do idioma do fragmento. `pt` tem modelo próprio; qualquer outro
    código cai no modelo em inglês — mesma convenção de degradação de
    `config.config_fts_de` (idioma não mapeado não é erro, é aproximação)."""
    global _spacy_pt, _spacy_en
    import spacy

    if (idioma or "").lower()[:2] == "pt":
        if _spacy_pt is None:
            _spacy_pt = spacy.load(config.SPACY_MODELO_PT)
        return _spacy_pt
    if _spacy_en is None:
        _spacy_en = spacy.load(config.SPACY_MODELO_EN)
    return _spacy_en


def gliner():
    """GLiNER zero-shot NER, carregado sob demanda."""
    global _gliner
    if _gliner is None:
        from gliner import GLiNER

        _gliner = GLiNER.from_pretrained(config.GLINER_MODELO)
    return _gliner


def glirel():
    """GLiREL zero-shot relation extraction, carregado sob demanda.

    `glirel==1.2.1` quebra com `huggingface_hub>=1.0`: `.from_pretrained()` não
    repassa mais `proxies`/`resume_download` pro hook `_from_pretrained`, que o
    glirel ainda exige sem default (bug de compatibilidade entre as libs,
    verificado na Tarefa 1). Contorno: cair pra `_from_pretrained` direto só
    quando esse `TypeError` específico aparecer — se uma versão futura do
    glirel corrigir isso, o caminho normal volta a ser usado sem mudança
    nenhuma aqui.
    """
    global _glirel
    if _glirel is None:
        from glirel import GLiREL

        try:
            _glirel = GLiREL.from_pretrained(config.GLIREL_MODELO)
        except TypeError as erro:
            if "resume_download" not in str(erro) and "proxies" not in str(erro):
                raise
            _glirel = GLiREL._from_pretrained(
                model_id=config.GLIREL_MODELO, revision=None, cache_dir=None,
                force_download=False, proxies=None, resume_download=False,
                local_files_only=False, token=None,
            )
    return _glirel
