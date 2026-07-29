"""Temporary bridge: English attribute names -> the Portuguese schema still in place.

Deleted in the final task, when the schema itself is translated. Until then every
SQL string is built through `table()` and `column()` so that the flip is a
one-file change.
"""
from __future__ import annotations

TABLES = {
    "book": "livro", "author": "autor", "book_author": "livro_autor",
    "division": "divisao", "fragment": "fragmento", "note": "nota",
    "ingestion": "ingestao", "enrichment": "enriquecimento",
    "enrichment_batch": "enriquecimento_janela", "assertion": "assercao",
    "schema_version": "versao_esquema",
}

COLUMNS = {
    "book_id": "livro_id", "work_key": "obra_chave", "title": "titulo",
    "subtitle": "subtitulo", "languages": "idiomas",
    "publication_year": "ano_publicacao", "publisher": "editora",
    "subjects": "assuntos", "gutenberg_url": "url_gutenberg",
    "html_url": "url_html", "strategy": "estrategia", "confidence": "confianca",
    "coverage": "cobertura", "warnings": "avisos", "ingested_at": "ingerido_em",
    "name": "nome", "birth_year": "ano_nascimento", "death_year": "ano_morte",
    "contribution": "papel", "path": "caminho", "parent_path": "caminho_pai",
    "order": "ordem", "depth": "profundidade", "type": "tipo", "role": "papel",
    "voice": "voz", "label": "rotulo", "detected_number": "numero_detectado",
    "anchor": "ancora", "origin": "origem", "synthetic": "sintetico",
    "summary": "resumo", "summary_level": "resumo_nivel",
    "global_order_start": "ordem_global_inicio", "global_order_end": "ordem_global_fim",
    "fragment_count": "n_fragmentos", "word_count": "n_palavras",
    "title_tsv": "tsv_titulo", "division_path": "caminho_divisao",
    "global_order": "ordem_global", "breadcrumb": "trilha",
    "division_title": "titulo_divisao", "text": "texto",
    "indexed_text": "texto_indexado", "language": "idioma",
    "fts_config": "config_fts", "authors": "autores", "year": "ano",
    "page": "pagina", "synthetic_division": "divisao_sintetica",
    "indexable": "indexavel", "structure": "estrutura", "marks": "marcas",
    "note_id": "id_nota", "references": "referencias", "stage": "etapa",
    "status": "estado", "error": "erro", "chunker_version": "versao_fragmentador",
    "model_version": "versao_modelo", "updated_at": "atualizado_em",
    "provider": "provedor", "model": "modelo", "tier": "nivel",
    "tier_label": "rotulo_nivel", "started_at": "iniciado_em",
    "finished_at": "concluido_em", "batches_ok": "janelas_ok",
    "batches_failed": "janelas_erro", "enrichment_id": "enriquecimento_id",
    "batch": "janela", "start_path": "caminho_inicio", "end_path": "caminho_fim",
    "subject": "sujeito", "predicate": "verbo", "object": "objeto",
    "source_path": "origem_caminho", "content": "conteudo", "weight": "peso",
    "created_at": "criado_em", "version": "versao", "applied_at": "aplicado_em",
}


GRAPH_LABELS = {
    "Book": "Livro", "Author": "Autor", "Division": "Divisao",
    "Fragment": "Fragmento", "Note": "Nota", "Subject": "Assunto",
    "Entity": "Entidade",
}

GRAPH_PROPERTIES = {
    "id": "id", "title": "titulo", "work_key": "obra_chave", "year": "ano",
    "languages": "idiomas", "slug": "slug", "name": "nome",
    "birth_year": "ano_nascimento", "death_year": "ano_morte",
    "key": "chave", "book_id": "livro_id", "path": "caminho",
    "type": "tipo", "role": "papel", "depth": "profundidade",
    "global_order": "ordem_global", "label": "rotulo",
    "canonical_name": "nome_canonico", "aliases": "aliases", "weight": "peso",
    "agreement": "concordancia", "max_tier": "nivel_max", "models": "modelos",
    "predicate": "verbo", "origins": "origens",
}

GRAPH_RELATIONSHIPS = {
    "WROTE": "ESCREVEU", "TRANSLATED": "TRADUZIU", "ABOUT": "TRATA_DE",
    "HAS_DIVISION": "TEM_DIVISAO", "HAS_CHILD": "TEM_FILHA",
    "CONTAINS": "CONTEM", "NEXT": "PROXIMO", "CITES": "CITA",
    "MENTIONS": "MENCIONA", "RELATES": "RELACIONA",
}


def table(name: str) -> str:
    return TABLES.get(name, name)


def column(name: str) -> str:
    return COLUMNS.get(name, name)


def graph_label(name: str) -> str:
    return GRAPH_LABELS.get(name, name)


def graph_property(name: str) -> str:
    return GRAPH_PROPERTIES.get(name, name)


def graph_relationship(name: str) -> str:
    return GRAPH_RELATIONSHIPS.get(name, name)
