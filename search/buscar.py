"""Fan-out determinístico: dispara as estratégias em paralelo e funde.

Degradação graciosa: estratégia que estoura o timeout ou falha devolve lista
vazia e a busca segue com as outras. Só falha de vez se todas falharem.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as TempoEsgotado

from comum import config
from comum.modelos import Filtros, Fragmento, Passagem
from comum.postgres import conectar
from . import vizinhanca
from .estrategias import densa, esparsa, grafo
from .fusao import fundir
from .preparar import preparar

ESTRATEGIAS = {densa.NOME: densa, esparsa.NOME: esparsa, grafo.NOME: grafo}


def _rodar_estrategias(consulta, filtros: Filtros) -> tuple[dict, list[str]]:
    listas, avisos = {}, []
    with ThreadPoolExecutor(max_workers=len(ESTRATEGIAS)) as executor:
        tarefas = {
            nome: executor.submit(modulo.executar, consulta, filtros,
                                  config.LIMITE_ESTRATEGIA)
            for nome, modulo in ESTRATEGIAS.items()
        }
        for nome, tarefa in tarefas.items():
            try:
                listas[nome] = tarefa.result(timeout=config.TIMEOUT_ESTRATEGIA)
            except TempoEsgotado:
                listas[nome] = []
                avisos.append(f"{nome}: tempo esgotado")
            except Exception as erro:                              # noqa: BLE001
                listas[nome] = []
                avisos.append(f"{nome}: {erro}")
    return listas, avisos


def _hidratar(chaves: list[str]) -> dict[str, tuple[Fragmento, str, list[str], str]]:
    """Busca no Postgres o texto e a procedência dos candidatos, em uma consulta."""
    if not chaves:
        return {}
    pares = [(int(c.split(":", 1)[0]), c.split(":", 1)[1]) for c in chaves]
    with conectar() as conexao:
        linhas = conexao.execute(
            """
            SELECT f.livro_id, f.caminho, f.caminho_divisao, f.obra_chave,
                   f.ordem_global, f.trilha, f.titulo_divisao, f.texto, f.tipo,
                   f.papel, f.voz, f.idioma, f.config_fts, f.autores, f.ano,
                   f.n_palavras, f.pagina, f.ancora, f.confianca,
                   f.divisao_sintetica, f.estrutura, f.marcas,
                   l.titulo, l.url_gutenberg,
                   array_agg(a.nome) FILTER (WHERE a.nome IS NOT NULL) AS nomes
              FROM fragmento f
              JOIN livro l ON l.id = f.livro_id
              LEFT JOIN livro_autor la ON la.livro_id = f.livro_id AND la.papel='autor'
              LEFT JOIN autor a ON a.slug = la.slug
             WHERE (f.livro_id, f.caminho) IN (SELECT * FROM unnest(%s::int[], %s::text[]))
             GROUP BY f.livro_id, f.caminho, l.titulo, l.url_gutenberg
            """,
            ([p[0] for p in pares], [p[1] for p in pares]),
        ).fetchall()

    mapa = {}
    for linha in linhas:
        fragmento = Fragmento(
            livro_id=linha[0], caminho=linha[1], caminho_divisao=linha[2],
            obra_chave=linha[3], ordem_global=linha[4], trilha=linha[5],
            titulo_divisao=linha[6], texto=linha[7], texto_indexado="",
            tipo=linha[8], papel=linha[9], voz=linha[10], idioma=linha[11],
            config_fts=linha[12], autores=linha[13] or [], ano=linha[14],
            n_palavras=linha[15], pagina=linha[16], ancora=linha[17],
            confianca=linha[18] or 0.0, divisao_sintetica=linha[19],
            estrutura=linha[20] or {}, marcas=linha[21] or [],
        )
        mapa[fragmento.chave] = (fragmento, linha[22], list(linha[24] or []), linha[23])
    return mapa


def buscar(pergunta: str, filtros: Filtros, top: int = None) -> tuple[list[Passagem], int, list[str]]:
    """Devolve (passagens, nº de candidatos considerados, avisos)."""
    top = top or config.TOP_PADRAO
    consulta = preparar(pergunta)
    listas, avisos = _rodar_estrategias(consulta, filtros)

    fundidos = fundir(listas, corte=max(top * 4, 40))
    candidatos = len({r.chave for lista in listas.values() for r in lista})

    mapa = _hidratar([chave for chave, _, _ in fundidos])

    passagens: list[Passagem] = []
    obras_vistas: set[str] = set()
    for chave, score, detalhe in fundidos:
        if chave not in mapa:
            continue
        fragmento, titulo_livro, nomes, url = mapa[chave]
        # colapso por obra: mantém a primeira (melhor) ocorrência de cada obra+trecho
        assinatura = f"{fragmento.obra_chave}|{fragmento.texto[:120]}"
        if assinatura in obras_vistas:
            continue
        obras_vistas.add(assinatura)
        passagens.append(Passagem(
            fragmento=fragmento, score=score,
            estrategias=sorted(detalhe.keys()), scores_por_estrategia=detalhe,
            titulo_livro=titulo_livro, autores_nomes=nomes,
            url=f"{url}#{fragmento.ancora}" if fragmento.ancora else url,
        ))
        if len(passagens) >= top:
            break
    vizinhanca.expandir(passagens)
    return passagens, candidatos, avisos
