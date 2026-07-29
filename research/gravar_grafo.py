"""LivroV5 + Fragmento[] → Neo4j. Camada 1: estrutural, determinística, sem LLM."""
from __future__ import annotations

from domain.parsing.book_structure import BookStructure, Division

from comum.modelos import Fragmento
from comum.neo4j import driver
from comum.texto import slug
from .fragmentar import obra_chave_de


def _gravar_livro_autores_assuntos(tx, livro: BookStructure) -> None:
    tx.run(
        "MERGE (l:Livro {id: $id}) "
        "SET l.titulo = $titulo, l.obra_chave = $obra_chave, l.ano = $ano, "
        "    l.idiomas = $idiomas",
        id=livro.id, titulo=livro.title, obra_chave=obra_chave_de(livro),
        ano=livro.publication_year, idiomas=livro.languages,
    )
    for pessoa in livro.authors:
        tx.run(
            "MERGE (a:Autor {slug: $slug}) "
            "SET a.nome = $nome, a.ano_nascimento = $nasc, a.ano_morte = $morte "
            "WITH a MATCH (l:Livro {id: $id}) "
            "MERGE (a)-[:ESCREVEU]->(l)",
            slug=slug(pessoa.name), nome=pessoa.name,
            nasc=pessoa.birth_year, morte=pessoa.death_year, id=livro.id,
        )
    for pessoa in livro.translators:
        tx.run(
            "MERGE (a:Autor {slug: $slug}) "
            "SET a.nome = $nome, a.ano_nascimento = $nasc, a.ano_morte = $morte "
            "WITH a MATCH (l:Livro {id: $id}) "
            "MERGE (a)-[:TRADUZIU]->(l)",
            slug=slug(pessoa.name), nome=pessoa.name,
            nasc=pessoa.birth_year, morte=pessoa.death_year, id=livro.id,
        )
    for assunto in livro.subjects:
        tx.run(
            "MERGE (s:Assunto {nome: $nome}) "
            "WITH s MATCH (l:Livro {id: $id}) "
            "MERGE (l)-[:TRATA_DE]->(s)",
            nome=assunto, id=livro.id,
        )


def _gravar_divisoes(tx, livro: BookStructure) -> None:
    def descer(divisao: Division, pai: Division | None) -> None:
        chave = f"{livro.id}:{divisao.path}"
        tx.run(
            "MERGE (d:Divisao {chave: $chave}) "
            "SET d.livro_id = $livro_id, d.caminho = $caminho, d.titulo = $titulo, "
            "    d.tipo = $tipo, d.papel = $papel, d.profundidade = $profundidade",
            chave=chave, livro_id=livro.id, caminho=divisao.path,
            titulo=divisao.title or divisao.label, tipo=divisao.type,
            papel=divisao.role, profundidade=divisao.depth,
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
                pai=f"{livro.id}:{pai.path}", chave=chave,
            )
        for filha in divisao.divisions:
            descer(filha, divisao)

    for raiz in livro.divisions:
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


def _gravar_notas(tx, livro: BookStructure) -> None:
    for nota in livro.footnotes:
        id_nota = nota.id or nota.anchor or nota.path
        chave = f"{livro.id}:{id_nota}"
        tx.run(
            "MERGE (n:Nota {chave: $chave}) SET n.rotulo = $rotulo",
            chave=chave, rotulo=nota.label,
        )
        for caminho_ref in nota.references:
            tx.run(
                "MATCH (f:Fragmento {chave: $f_chave}) "
                "MERGE (n:Nota {chave: $n_chave}) "
                "MERGE (f)-[:CITA]->(n)",
                f_chave=f"{livro.id}:{caminho_ref}", n_chave=chave,
            )


def gravar(livro: BookStructure, fragmentos: list[Fragmento]) -> None:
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
