"""Fragmento[] + LivroV5 → PostgreSQL. Única porta de escrita do texto."""
from __future__ import annotations

import json

from domain.chunking.fragment import Fragment
from domain.parsing.book_structure import BookStructure, Division

from comum import config
from comum.postgres import conectar
from .fragmentar import obra_chave_de, slug, voz_de


def _gravar_livro(cursor, livro: BookStructure) -> None:
    diagnostico = livro.diagnostics
    cursor.execute(
        """
        INSERT INTO livro (id, obra_chave, titulo, subtitulo, idiomas, ano_publicacao,
                           editora, assuntos, url_gutenberg, url_html, estrategia,
                           confianca, cobertura, avisos)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (id) DO UPDATE SET
            obra_chave=EXCLUDED.obra_chave, titulo=EXCLUDED.titulo,
            subtitulo=EXCLUDED.subtitulo, idiomas=EXCLUDED.idiomas,
            ano_publicacao=EXCLUDED.ano_publicacao, editora=EXCLUDED.editora,
            assuntos=EXCLUDED.assuntos, url_gutenberg=EXCLUDED.url_gutenberg,
            url_html=EXCLUDED.url_html, estrategia=EXCLUDED.estrategia,
            confianca=EXCLUDED.confianca, cobertura=EXCLUDED.cobertura,
            avisos=EXCLUDED.avisos, ingerido_em=now()
        """,
        (livro.id, obra_chave_de(livro), livro.title, livro.subtitle,
         livro.languages, livro.publication_year, livro.publisher, livro.subjects,
         livro.url_gutenberg, livro.url_html, diagnostico.strategy,
         diagnostico.confidence, diagnostico.text_coverage,
         json.dumps(diagnostico.warnings, ensure_ascii=False)),
    )


def _gravar_autores(cursor, livro: BookStructure) -> None:
    cursor.execute("DELETE FROM livro_autor WHERE livro_id = %s", (livro.id,))
    for papel, pessoas in (("autor", livro.authors), ("tradutor", livro.translators)):
        for pessoa in pessoas:
            chave = slug(pessoa.name)
            if not chave:
                continue
            cursor.execute(
                """INSERT INTO autor (slug, nome, ano_nascimento, ano_morte)
                   VALUES (%s,%s,%s,%s) ON CONFLICT (slug) DO NOTHING""",
                (chave, pessoa.name, pessoa.birth_year, pessoa.death_year),
            )
            cursor.execute(
                """INSERT INTO livro_autor (livro_id, slug, papel)
                   VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                (livro.id, chave, papel),
            )


def _gravar_divisoes(cursor, livro: BookStructure, fragmentos: list[Fragment]) -> None:
    cursor.execute("DELETE FROM divisao WHERE livro_id = %s", (livro.id,))
    tem_tradutor = bool(livro.translators)
    faixas: dict[str, list[int]] = {}
    contagens: dict[str, list[int]] = {}
    for fragmento in fragmentos:
        faixa = faixas.setdefault(fragmento.division_path, [fragmento.global_order] * 2)
        faixa[0] = min(faixa[0], fragmento.global_order)
        faixa[1] = max(faixa[1], fragmento.global_order)
        contagem = contagens.setdefault(fragmento.division_path, [0, 0])
        contagem[0] += 1
        contagem[1] += fragmento.word_count

    def descer(divisao: Division, pai: str | None, ordem: int) -> None:
        titulo = divisao.title or divisao.label or ""
        inicio, fim = faixas.get(divisao.path, (None, None))
        n_frag, n_pal = contagens.get(divisao.path, (0, 0))
        cursor.execute(
            """
            INSERT INTO divisao (livro_id, caminho, caminho_pai, ordem, profundidade,
                tipo, papel, voz, titulo, rotulo, numero_detectado, ancora, origem,
                sintetico, confianca, ordem_global_inicio, ordem_global_fim,
                n_fragmentos, n_palavras, tsv_titulo)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    to_tsvector(%s::regconfig, unaccent(%s)))
            """,
            (livro.id, divisao.path, pai, ordem, divisao.depth,
             divisao.type, divisao.role, voz_de(divisao.role, tem_tradutor),
             titulo, divisao.label, divisao.detected_number, divisao.anchor,
             divisao.origin, divisao.synthetic, divisao.confidence,
             inicio, fim, n_frag, n_pal,
             config.config_fts_de((livro.languages or ["en"])[0]), titulo),
        )
        for indice, filha in enumerate(divisao.divisions, start=1):
            descer(filha, divisao.path, indice)

    for indice, raiz in enumerate(livro.divisions, start=1):
        descer(raiz, None, indice)


def _gravar_fragmentos(cursor, fragmentos: list[Fragment]) -> int:
    if not fragmentos:
        return 0
    cursor.execute("DELETE FROM fragmento WHERE livro_id = %s", (fragmentos[0].book_id,))
    for fragmento in fragmentos:
        cursor.execute(
            """
            INSERT INTO fragmento (livro_id, caminho, caminho_divisao, obra_chave,
                ordem_global, trilha, titulo_divisao, texto, texto_indexado, tipo,
                papel, voz, idioma, config_fts, autores, ano, n_palavras, pagina,
                ancora, confianca, divisao_sintetica, indexavel, estrutura, marcas, tsv)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                    %s,%s, to_tsvector(%s::regconfig, unaccent(%s)))
            """,
            (fragmento.book_id, fragmento.path, fragmento.division_path,
             fragmento.work_key, fragmento.global_order, fragmento.breadcrumb,
             fragmento.division_title, fragmento.text, fragmento.indexed_text,
             fragmento.type, fragmento.role, fragmento.voice, fragmento.language,
             fragmento.fts_config, fragmento.authors, fragmento.year,
             fragmento.word_count, fragmento.page, fragmento.anchor,
             fragmento.confidence, fragmento.synthetic_division, fragmento.indexable,
             json.dumps(fragmento.structure, ensure_ascii=False),
             json.dumps(fragmento.marks, ensure_ascii=False),
             fragmento.fts_config, fragmento.text),
        )
    return len(fragmentos)


def _gravar_notas(cursor, livro: BookStructure) -> None:
    cursor.execute("DELETE FROM nota WHERE livro_id = %s", (livro.id,))
    for nota in livro.footnotes:
        cursor.execute(
            """INSERT INTO nota (livro_id, id_nota, rotulo, texto, referencias)
               VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (livro.id, nota.id or nota.anchor or nota.path, nota.label,
             nota.text, nota.references),
        )


def gravar(livro: BookStructure, fragmentos: list[Fragment]) -> int:
    """Grava livro, autores, divisões, fragmentos e notas numa transação só."""
    with conectar() as conexao:
        with conexao.cursor() as cursor:
            _gravar_livro(cursor, livro)
            _gravar_autores(cursor, livro)
            _gravar_divisoes(cursor, livro, fragmentos)
            total = _gravar_fragmentos(cursor, fragmentos)
            _gravar_notas(cursor, livro)
    return total


def remover(livro_id: int) -> None:
    """ON DELETE CASCADE limpa divisão, fragmento, nota, ingestão e enriquecimento."""
    with conectar() as conexao:
        conexao.execute("DELETE FROM livro WHERE id = %s", (livro_id,))


def marcar_etapa(livro_id: int, etapa: str, estado: str, erro: str | None = None) -> None:
    with conectar() as conexao:
        conexao.execute(
            """
            INSERT INTO ingestao (livro_id, etapa, estado, erro,
                                  versao_fragmentador, versao_modelo)
            VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT (livro_id) DO UPDATE SET
                etapa=EXCLUDED.etapa, estado=EXCLUDED.estado, erro=EXCLUDED.erro,
                versao_fragmentador=EXCLUDED.versao_fragmentador,
                versao_modelo=EXCLUDED.versao_modelo, atualizado_em=now()
            """,
            (livro_id, etapa, estado, erro,
             config.VERSAO_FRAGMENTADOR, config.MODELO_EMBEDDING),
        )
