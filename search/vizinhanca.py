"""E7 — expansão de contexto: vizinhos por ordem_global e notas citadas.

Como E3 (rerank) fica fora do escopo deste sub-projeto, "top" aqui é direto
pós-fusão RRF, não pós-rerank (desvio documentado na spec do sub-projeto).
Sidenotes já vêm inline em `Fragmento.marcas` — não precisam de consulta extra.
O título da divisão-pai já está em `Fragmento.trilha` — idem.
"""
from __future__ import annotations

from comum.modelos import Fragmento, Passagem
from comum.postgres import conectar

_JANELA = 1

_COLUNAS = (
    "livro_id, caminho, caminho_divisao, obra_chave, ordem_global, trilha, "
    "titulo_divisao, texto, tipo, papel, voz, idioma, config_fts, autores, ano, "
    "n_palavras, pagina, ancora, confianca, divisao_sintetica, estrutura, marcas"
)


def _linha_para_fragmento(linha: tuple) -> Fragmento:
    return Fragmento(
        livro_id=linha[0], caminho=linha[1], caminho_divisao=linha[2],
        obra_chave=linha[3], ordem_global=linha[4], trilha=linha[5],
        titulo_divisao=linha[6], texto=linha[7], texto_indexado="",
        tipo=linha[8], papel=linha[9], voz=linha[10], idioma=linha[11],
        config_fts=linha[12], autores=linha[13] or [], ano=linha[14],
        n_palavras=linha[15], pagina=linha[16], ancora=linha[17],
        confianca=linha[18] or 0.0, divisao_sintetica=linha[19],
        estrutura=linha[20] or {}, marcas=linha[21] or [],
    )


def _carregar_vizinhos(cursor, livro_id: int, ordem_global: int) -> list[Fragmento]:
    cursor.execute(
        f"""
        SELECT {_COLUNAS} FROM fragmento
         WHERE livro_id = %s AND ordem_global BETWEEN %s AND %s AND ordem_global != %s
         ORDER BY ordem_global
        """,
        (livro_id, ordem_global - _JANELA, ordem_global + _JANELA, ordem_global),
    )
    return [_linha_para_fragmento(linha) for linha in cursor.fetchall()]


def _notas_do_fragmento(cursor, livro_id: int, fragmento: Fragmento) -> list[dict]:
    ids_nota = [m["valor"] for m in fragmento.marcas if m.get("tipo") == "nota"]
    if not ids_nota:
        return []
    cursor.execute(
        "SELECT id_nota, rotulo, texto FROM nota WHERE livro_id = %s AND id_nota = ANY(%s)",
        (livro_id, ids_nota),
    )
    return [{"rotulo": r[1], "texto": r[2]} for r in cursor.fetchall()]


def expandir(passagens: list[Passagem]) -> None:
    """Preenche `passagem.vizinhos` e `passagem.notas` no lugar, só para o top-3."""
    if not passagens:
        return
    with conectar() as conexao:
        with conexao.cursor() as cursor:
            for passagem in passagens[:3]:
                f = passagem.fragmento
                passagem.vizinhos = _carregar_vizinhos(cursor, f.livro_id, f.ordem_global)
                passagem.notas = _notas_do_fragmento(cursor, f.livro_id, f)
