"""LivroV5 + Fragmento[] → Neo4j. Camada 1: estrutural, determinística, sem LLM."""
from __future__ import annotations

from gutendex_pro.modelos_v5 import Divisao, LivroV5

from comum.modelos import Fragmento
from comum.neo4j import driver
from comum.texto import slug
from .fragmentar import obra_chave_de


def _gravar_livro_autores_assuntos(tx, livro: LivroV5) -> None:
    tx.run(
        "MERGE (l:Livro {id: $id}) "
        "SET l.titulo = $titulo, l.obra_chave = $obra_chave, l.ano = $ano, "
        "    l.idiomas = $idiomas",
        id=livro.id, titulo=livro.titulo, obra_chave=obra_chave_de(livro),
        ano=livro.ano_publicacao, idiomas=livro.idiomas,
    )
    for pessoa in livro.autores:
        tx.run(
            "MERGE (a:Autor {slug: $slug}) "
            "SET a.nome = $nome, a.ano_nascimento = $nasc, a.ano_morte = $morte "
            "WITH a MATCH (l:Livro {id: $id}) "
            "MERGE (a)-[:ESCREVEU]->(l)",
            slug=slug(pessoa.nome), nome=pessoa.nome,
            nasc=pessoa.ano_nascimento, morte=pessoa.ano_morte, id=livro.id,
        )
    for pessoa in livro.tradutores:
        tx.run(
            "MERGE (a:Autor {slug: $slug}) "
            "SET a.nome = $nome, a.ano_nascimento = $nasc, a.ano_morte = $morte "
            "WITH a MATCH (l:Livro {id: $id}) "
            "MERGE (a)-[:TRADUZIU]->(l)",
            slug=slug(pessoa.nome), nome=pessoa.nome,
            nasc=pessoa.ano_nascimento, morte=pessoa.ano_morte, id=livro.id,
        )
    for assunto in livro.assuntos:
        tx.run(
            "MERGE (s:Assunto {nome: $nome}) "
            "WITH s MATCH (l:Livro {id: $id}) "
            "MERGE (l)-[:TRATA_DE]->(s)",
            nome=assunto, id=livro.id,
        )


def _gravar_divisoes(tx, livro: LivroV5) -> None:
    def descer(divisao: Divisao, pai: Divisao | None) -> None:
        chave = f"{livro.id}:{divisao.caminho}"
        tx.run(
            "MERGE (d:Divisao {chave: $chave}) "
            "SET d.livro_id = $livro_id, d.caminho = $caminho, d.titulo = $titulo, "
            "    d.tipo = $tipo, d.papel = $papel, d.profundidade = $profundidade",
            chave=chave, livro_id=livro.id, caminho=divisao.caminho,
            titulo=divisao.titulo or divisao.rotulo, tipo=divisao.tipo,
            papel=divisao.papel, profundidade=divisao.profundidade,
        )
        if pai is None:
            tx.run(
                "MATCH (l:Livro {id: $id}), (d:Divisao {chave: $chave}) "
                "MERGE (l)-[:TEM_DIVISAO]->(d)",
                id=livro.id, chave=chave,
            )
        else:
            tx.run(
                "MATCH (p:Divisao {chave: $pai}), (d:Divisao {chave: $chave}) "
                "MERGE (p)-[:TEM_FILHA]->(d)",
                pai=f"{livro.id}:{pai.caminho}", chave=chave,
            )
        for filha in divisao.filhos:
            descer(filha, divisao)

    for raiz in livro.divisoes:
        descer(raiz, None)


def _gravar_fragmentos(tx, fragmentos: list[Fragmento]) -> None:
    anterior: str | None = None
    for fragmento in fragmentos:
        tx.run(
            "MERGE (f:Fragmento {chave: $chave}) "
            "SET f.livro_id = $livro_id, f.caminho = $caminho, "
            "    f.ordem_global = $ordem_global "
            "WITH f MATCH (d:Divisao {chave: $div_chave}) "
            "MERGE (d)-[:CONTEM]->(f)",
            chave=fragmento.chave, livro_id=fragmento.livro_id,
            caminho=fragmento.caminho, ordem_global=fragmento.ordem_global,
            div_chave=f"{fragmento.livro_id}:{fragmento.caminho_divisao}",
        )
        if anterior is not None:
            tx.run(
                "MATCH (a:Fragmento {chave: $anterior}), (b:Fragmento {chave: $atual}) "
                "MERGE (a)-[:PROXIMO]->(b)",
                anterior=anterior, atual=fragmento.chave,
            )
        anterior = fragmento.chave


def _gravar_notas(tx, livro: LivroV5) -> None:
    for nota in livro.notas_rodape:
        id_nota = nota.id or nota.ancora or nota.caminho
        chave = f"{livro.id}:{id_nota}"
        tx.run(
            "MERGE (n:Nota {chave: $chave}) SET n.rotulo = $rotulo",
            chave=chave, rotulo=nota.rotulo,
        )
        for caminho_ref in nota.referencias:
            tx.run(
                "MATCH (f:Fragmento {chave: $f_chave}) "
                "MERGE (n:Nota {chave: $n_chave}) "
                "MERGE (f)-[:CITA]->(n)",
                f_chave=f"{livro.id}:{caminho_ref}", n_chave=chave,
            )


def gravar(livro: LivroV5, fragmentos: list[Fragmento]) -> None:
    """MERGE em tudo — reingerir não duplica nó nem relação.

    Apaga Divisao/Fragmento do livro antes de escrever (ver `remover`). Sem
    isso, um reparse que muda `caminho`s de divisão (aconteceu de verdade com
    livros reingeridos após ajuste de heurística) deixaria nós órfãos do parse
    anterior — MERGE cria/atualiza pela chave nova, mas nunca apaga a antiga.
    Espelha o mesmo padrão de `research.gravar_vetores.gravar`.
    """
    remover(livro.id)
    with driver().session() as sessao:
        sessao.execute_write(_gravar_livro_autores_assuntos, livro)
        sessao.execute_write(_gravar_divisoes, livro)
        sessao.execute_write(_gravar_fragmentos, fragmentos)
        sessao.execute_write(_gravar_notas, livro)


def remover(livro_id: int) -> None:
    """Apaga Livro/Divisao/Fragmento/Nota do livro. Autor/Assunto sobrevivem
    se outro livro ainda referencia (nunca são apagados aqui)."""
    with driver().session() as sessao:
        sessao.run("MATCH (f:Fragmento {livro_id: $id}) DETACH DELETE f", id=livro_id)
        sessao.run("MATCH (d:Divisao {livro_id: $id}) DETACH DELETE d", id=livro_id)
        sessao.run(
            "MATCH (n:Nota) WHERE n.chave STARTS WITH $prefixo DETACH DELETE n",
            prefixo=f"{livro_id}:",
        )
        sessao.run("MATCH (l:Livro {id: $id}) DETACH DELETE l", id=livro_id)
