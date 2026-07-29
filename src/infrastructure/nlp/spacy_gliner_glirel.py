"""spaCy, GLiNER, GLiREL — loaded once per process and reused.

Same pattern as `infrastructure/embeddings/bge_m3.py`: the load cost is paid
once, even when processing many books/fragments in sequence.
"""
from __future__ import annotations

from infrastructure.config.settings import settings

_spacy_pt = None
_spacy_en = None
_gliner = None
_glirel = None


def spacy_for(language: str):
    """spaCy for the fragment's language. `pt` has its own model; any other
    code falls back to the English model — same degradation convention as
    `ChunkBook._fts_config_from` (an unmapped language is not an error, it's
    an approximation)."""
    global _spacy_pt, _spacy_en
    import spacy

    if (language or "").lower()[:2] == "pt":
        if _spacy_pt is None:
            _spacy_pt = spacy.load(settings().spacy_model_pt)
        return _spacy_pt
    if _spacy_en is None:
        _spacy_en = spacy.load(settings().spacy_model_en)
    return _spacy_en


def gliner():
    """GLiNER zero-shot NER, loaded on demand."""
    global _gliner
    if _gliner is None:
        from gliner import GLiNER

        _gliner = GLiNER.from_pretrained(settings().gliner_model)
    return _gliner


def glirel():
    """GLiREL zero-shot relation extraction, loaded on demand.

    `glirel==1.2.1` breaks with `huggingface_hub>=1.0`: `.from_pretrained()` no
    longer forwards `proxies`/`resume_download` to the `_from_pretrained` hook,
    which glirel still requires with no default (a compatibility bug between
    the two libraries, verified in Task 1 of the original acervo-fundacao
    plan). Workaround: fall back to `_from_pretrained` directly only when this
    specific `TypeError` shows up — if a future glirel version fixes this, the
    normal path resumes with no change here.
    """
    global _glirel
    if _glirel is None:
        from glirel import GLiREL

        try:
            _glirel = GLiREL.from_pretrained(settings().glirel_model)
        except TypeError as error:
            if "resume_download" not in str(error) and "proxies" not in str(error):
                raise
            _glirel = GLiREL._from_pretrained(
                model_id=settings().glirel_model, revision=None, cache_dir=None,
                force_download=False, proxies=None, resume_download=False,
                local_files_only=False, token=None,
            )
    return _glirel
