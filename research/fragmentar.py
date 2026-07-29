"""LivroV5 → Fragmento[]. Função pura: sem banco, sem rede, sem efeito colateral.

Regras (spec §5) — unidade de ARMAZENAMENTO (Fragmento, o que fica no Postgres):
- alvo 250-450 palavras, teto duro 700, corte em fronteira de parágrafo;
- sem sobreposição — a vizinhança é resolvida na consulta (E7), não no índice;
- fragmento nunca cruza fronteira de divisão;
- bloco de verso nunca é partido;
- < 25 palavras funde no seguinte da mesma divisão; sem seguinte, indexavel=False;
- grafia NÃO é modernizada (a busca esparsa depende de "elle", "sciencia").

Este módulo também tem `trechos_de()`, que fatia cada fragmento em unidades de
RECUPERAÇÃO (o que vira ponto no Qdrant) — e essas SIM se sobrepõem de
propósito (`TRECHO_SOBREPOSICAO_FRASES`), ao contrário do fragmento acima: a
sobreposição garante que qualquer par de sentenças vizinhas caia junto em pelo
menos um trecho, mesmo perto do corte. A regra "sem sobreposição" é do
fragmento; o trecho é uma fatia derivada dele, não um novo fragmento.
"""
from __future__ import annotations

import re

from domain.parsing.book_structure import BookStructure, Division
from domain.parsing.paragraph import Paragraph

from comum import config
from comum.modelos import Fragmento
from comum.texto import slug

# papéis (agora em inglês — ver domain/parsing/label_rules.py::ROLES) cujo texto
# é do aparato editorial, não do autor da obra (todos os papéis não-"content"
# que classify_role produz, em domain/parsing/label_rules.py)
_PAPEIS_APARATO = {
    "preface", "introduction", "notes", "appendix",
    "glossary", "index", "bibliography",
    "dedication", "epigraph", "acknowledgements", "prologue", "epilogue",
    "afterword", "errata", "biography", "table_of_contents", "list_of_illustrations",
    "transcriber_note",
}


def obra_chave_de(livro: BookStructure) -> str:
    """Identidade da OBRA, não da edição — colapsa duplicatas na busca."""
    autor = slug(livro.authors[0].name) if livro.authors else "anonimo"
    return f"{slug(livro.title)}|{autor}"


def voz_de(papel: str, tem_tradutor: bool) -> str:
    """Quem fala neste trecho.

    Na República do Jowett, Analysis e Introduction são do tradutor — atribuir
    a Platão seria erro grave. Regra determinística por papel.
    """
    if papel == "content":
        return "autor"
    if papel == "title_page":
        return "editor"
    if papel in _PAPEIS_APARATO:
        return "tradutor" if tem_tradutor else "editor"
    return "desconhecido"


def _pagina_de(paragrafos: list[Paragraph]) -> str | None:
    """Primeira marca de página canônica encontrada (Stephanus, fólio)."""
    for paragrafo in paragrafos:
        for marca in paragrafo.marks:
            if marca.type == "page":
                return marca.value
    return None


def _estrutura_de(paragrafos: list[Paragraph]) -> dict:
    """Payload estruturado consolidado do grupo (versos, itens, células)."""
    estrutura: dict[str, list] = {}
    for paragrafo in paragrafos:
        if paragrafo.lines:
            estrutura.setdefault("linhas", []).extend(paragrafo.lines)
        if paragrafo.items:
            estrutura.setdefault("itens", []).extend(paragrafo.items)
        if paragrafo.cells:
            estrutura.setdefault("celulas", []).extend(paragrafo.cells)
    return estrutura


def _marcas_de(paragrafos: list[Paragraph]) -> list[dict]:
    """Marcas com offset recalculado para o texto concatenado do fragmento.

    O deslocamento começa sempre em 0: `texto` é recomposto do zero a cada
    fragmento (só com os parágrafos daquele grupo), então o offset tem que ser
    relativo ao próprio fragmento — nunca à divisão inteira.
    """
    marcas: list[dict] = []
    deslocamento = 0
    for paragrafo in paragrafos:
        for marca in paragrafo.marks:
            marcas.append({
                "offset_palavra": deslocamento + marca.word_offset,
                "tipo": marca.type,
                "valor": marca.value,
            })
        deslocamento += paragrafo.word_count
    return marcas


def _agrupar(paragrafos: list[Paragraph]) -> list[list[Paragraph]]:
    """Agrupa parágrafos em blocos de ~FRAGMENTO_ALVO palavras.

    Verso, pre e tabela nunca são partidos: viram grupo próprio mesmo que
    estourem o teto — a forma visual é o significado.
    """
    grupos: list[list[Paragraph]] = []
    atual: list[Paragraph] = []
    palavras = 0

    for paragrafo in paragrafos:
        if paragrafo.type in ("verse", "pre", "table"):
            if atual:
                grupos.append(atual)
                atual, palavras = [], 0
            grupos.append([paragrafo])
            continue

        if atual and palavras + paragrafo.word_count > config.FRAGMENTO_TETO:
            grupos.append(atual)
            atual, palavras = [], 0

        atual.append(paragrafo)
        palavras += paragrafo.word_count

        if palavras >= config.FRAGMENTO_ALVO:
            grupos.append(atual)
            atual, palavras = [], 0

    if atual:
        grupos.append(atual)
    return grupos


def _fundir_curtos(grupos: list[list[Paragraph]]) -> list[list[Paragraph]]:
    """Grupo com menos de FRAGMENTO_MINIMO palavras funde no seguinte."""
    if len(grupos) < 2:
        return grupos
    fundidos: list[list[Paragraph]] = []
    pendente: list[Paragraph] = []
    for grupo in grupos:
        candidato = pendente + grupo
        palavras = sum(p.word_count for p in candidato)
        if palavras < config.FRAGMENTO_MINIMO:
            pendente = candidato
            continue
        fundidos.append(candidato)
        pendente = []
    if pendente:
        if fundidos:
            fundidos[-1].extend(pendente)
        else:
            fundidos.append(pendente)
    return fundidos


def fragmentar(livro: BookStructure) -> list[Fragmento]:
    """Percorre a árvore em ordem de leitura e devolve os fragmentos numerados."""
    obra = obra_chave_de(livro)
    tem_tradutor = bool(livro.translators)
    autores = [slug(a.name) for a in livro.authors]
    idioma = (livro.languages or ["en"])[0]
    fts = config.config_fts_de(idioma)

    fragmentos: list[Fragmento] = []
    ordem = 0

    def descer(divisao: Division, ancestrais: list[str]) -> None:
        nonlocal ordem
        titulo = divisao.title or divisao.label or divisao.type
        trilha_partes = [livro.title, *ancestrais, titulo]
        trilha = " › ".join(p for p in trilha_partes if p)
        voz = voz_de(divisao.role, tem_tradutor)

        grupos = _fundir_curtos(_agrupar(divisao.paragraphs))
        indice = 0
        for grupo in grupos:
            texto = "\n\n".join(p.text for p in grupo if p.text).strip()
            n_palavras = sum(p.word_count for p in grupo)
            if not texto:
                continue
            indice += 1
            caminho = f"{divisao.path}.f{indice}"
            fragmentos.append(Fragmento(
                livro_id=livro.id,
                caminho=caminho,
                obra_chave=obra,
                ordem_global=ordem,
                texto=texto,
                texto_indexado=f"{trilha}\n\n{texto}",
                estrutura=_estrutura_de(grupo),
                marcas=_marcas_de(grupo),
                trilha=trilha,
                caminho_divisao=divisao.path,
                titulo_divisao=titulo,
                ancora=divisao.anchor,
                tipo=grupo[0].type,
                papel=divisao.role,
                voz=voz,
                idioma=idioma,
                config_fts=fts,
                autores=autores,
                ano=livro.publication_year,
                n_palavras=n_palavras,
                pagina=_pagina_de(grupo),
                confianca=divisao.confidence,
                divisao_sintetica=divisao.synthetic,
                indexavel=n_palavras >= config.FRAGMENTO_MINIMO,
            ))
            ordem += 1

        for filha in divisao.divisions:
            descer(filha, [*ancestrais, titulo])

    for raiz in livro.divisions:
        descer(raiz, [])
    return fragmentos


def _sentencas(texto: str) -> list[str]:
    """Fronteira de sentença: .!? seguido de espaço.

    Heurística deliberadamente simples. Abreviação ("Mr. Smith") gera uma
    fronteira a mais — o custo é um trecho ligeiramente menor, nunca texto
    perdido, porque nenhum caractere é descartado no caminho.
    """
    partes = re.split(r"(?<=[.!?])\s+", texto.strip())
    return [parte for parte in partes if parte]


def trechos_de(texto: str, alvo: int | None = None,
               sobreposicao: int | None = None) -> list[str]:
    """Fatia o texto de um fragmento em janelas de ~`alvo` palavras.

    Unidade de RECUPERAÇÃO, não de armazenamento: o trecho existe só para ir
    ao modelo de embedding. O texto continua guardado uma vez só, em
    `Fragmento.texto`.

    Corta sempre em fronteira de sentença. As últimas `sobreposicao` sentenças
    de cada janela reabrem a seguinte, para que qualquer par de sentenças
    vizinhas esteja junto em pelo menos um trecho — uma ideia que se completa
    ao longo do corte não fica partida entre dois vetores.

    Sentença que sozinha excede o alvo vira trecho próprio, inteira: cortá-la
    no meio destruiria justamente o que o trecho existe para preservar.

    `alvo` e `sobreposicao` omitidos valem os de `comum/config.py`. Existem
    como parâmetro para que o avaliador compare recortes candidatos sem mutar
    a configuração global do processo.
    """
    alvo = config.TRECHO_ALVO if alvo is None else alvo
    sobreposicao = (config.TRECHO_SOBREPOSICAO_FRASES
                    if sobreposicao is None else sobreposicao)

    sentencas = _sentencas(texto)
    if not sentencas:
        return []

    tamanhos = [len(sentenca.split()) for sentenca in sentencas]
    trechos: list[str] = []
    inicio = 0
    total = len(sentencas)

    while inicio < total:
        fim = inicio
        palavras = 0
        # a primeira sentença entra sempre, mesmo que sozinha estoure o alvo
        while fim < total and (fim == inicio or palavras + tamanhos[fim] <= alvo):
            palavras += tamanhos[fim]
            fim += 1

        trechos.append(" ".join(sentencas[inicio:fim]))
        if fim >= total:
            break
        # +1 garante progresso mesmo quando a sobreposição pediria regressão
        inicio = max(fim - sobreposicao, inicio + 1)

    return trechos
