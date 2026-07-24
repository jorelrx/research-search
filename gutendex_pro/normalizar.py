"""Colapso da árvore para o contrato fixo Capítulo→Subcapítulo→Seção→Parágrafo e split pre/corpo/pos."""
from __future__ import annotations

from typing import Any, List, Tuple

from .modelos import _No, _Base, Secao, Subcapitulo, Capitulo, Paragrafo, NOMES_NIVEL
from .texto import analisar_titulo, classificar_papel


def _preencher(destino: _Base, no: _No, numero: int, caminho: str, rotulo_nivel: str) -> None:
    titulo, rotulo, numero_detectado = analisar_titulo(no.titulo_bruto)
    if no.titulo_indice:
        t_ind, r_ind, n_ind = analisar_titulo(no.titulo_indice)
        titulo = titulo or t_ind
        rotulo = rotulo or r_ind
        numero_detectado = numero_detectado if numero_detectado is not None else n_ind
        if not no.titulo_bruto.strip():
            titulo = t_ind or no.titulo_indice
        destino.confirmado_pelo_indice = True
    destino.numero = numero
    destino.caminho = caminho
    destino.titulo = titulo or f"{rotulo_nivel} {numero}"
    destino.rotulo = rotulo
    destino.numero_detectado = numero_detectado
    destino.ancora = no.ancora
    destino.tag_origem = no.tag
    destino.classes = no.classes
    destino.sintetico = no.sintetico or not titulo
    destino.ilustracoes = no.ilustracoes
    for i, p in enumerate(no.blocos, start=1):
        p.indice = i
        p.caminho = f"{caminho}.p{i}"
    destino.paragrafos = no.blocos


def _para_secao(no: _No, numero: int, prefixo: str, profundidade: int = 2) -> Secao:
    caminho = f"{prefixo}.{numero}"
    secao = Secao()
    _preencher(secao, no, numero, caminho, NOMES_NIVEL[min(profundidade, 3)])
    secao.subsecoes = [_para_secao(f, i, caminho, profundidade + 1)
                       for i, f in enumerate(no.filhos, start=1)]
    return secao


def _para_subcapitulo(no: _No, numero: int, prefixo: str) -> Subcapitulo:
    caminho = f"{prefixo}.{numero}"
    sub = Subcapitulo()
    _preencher(sub, no, numero, caminho, NOMES_NIVEL[1])
    sub.secoes = [_para_secao(f, i, caminho) for i, f in enumerate(no.filhos, start=1)]
    return sub


def _para_capitulo(no: _No, numero: int, prefixo_papel: str = "") -> Capitulo:
    caminho = f"{prefixo_papel}{numero}"
    cap = Capitulo()
    _preencher(cap, no, numero, caminho, NOMES_NIVEL[0])
    cap.papel, _ = classificar_papel(cap.titulo, cap.classes, no.epub_type)
    if no.papel_forcado:
        cap.papel = no.papel_forcado
    cap.subcapitulos = [_para_subcapitulo(f, i, caminho)
                        for i, f in enumerate(no.filhos, start=1)]
    return cap


def _no_sintetico(titulo: str, blocos: List[Paragrafo], papel: str = "") -> _No:
    no = _No(rank=0, tag="", titulo_bruto=titulo, ancora="", classes=[], sintetico=True,
             papel_forcado=papel)
    no.blocos = blocos
    return no


def normalizar(preambulo: List[Paragrafo], raizes: List[_No],
               avisos: List[str]) -> Tuple[List[Capitulo], List[Capitulo], List[Capitulo]]:
    """Devolve (pre_textual, capitulos, pos_textual)."""
    while len(raizes) == 1 and raizes[0].filhos and not raizes[0].blocos:
        avisos.append(f"raiz única {raizes[0].titulo_bruto[:40]!r} desembrulhada")
        preambulo = preambulo + raizes[0].blocos
        raizes = raizes[0].filhos

    if not raizes:
        avisos.append("nenhuma divisão: capítulo único sintético com o texto inteiro")
        raizes = [_no_sintetico("Texto integral", preambulo)]
        preambulo = []
    elif len(preambulo) >= 2:
        avisos.append(f"{len(preambulo)} parágrafos antes da primeira divisão "
                      f"viraram a folha de rosto (pré-textual)")
        raizes = [_no_sintetico("Preâmbulo", preambulo, papel="rosto")] + raizes
    elif preambulo:
        raizes[0].blocos = preambulo + raizes[0].blocos

    provisorios = [_para_capitulo(no, i) for i, no in enumerate(raizes, start=1)]

    # remove o sumário duplicado (já capturado em indice_original)
    provisorios = [c for c in provisorios
                   if not (c.papel == "sumario" and not c.subcapitulos)]

    # separa pré/corpo/pós pela posição relativa ao miolo
    indices_conteudo = [i for i, c in enumerate(provisorios) if c.papel == "conteudo"]
    if not indices_conteudo:
        return [], provisorios, []
    primeiro, ultimo = indices_conteudo[0], indices_conteudo[-1]

    pre = [c for i, c in enumerate(provisorios) if i < primeiro and c.papel != "conteudo"]
    pos = [c for i, c in enumerate(provisorios) if i > ultimo and c.papel != "conteudo"]
    corpo = [c for i, c in enumerate(provisorios)
             if c not in pre and c not in pos]

    def renumerar(caps: List[Capitulo], prefixo: str) -> None:
        for i, cap in enumerate(caps, start=1):
            antigo = cap.caminho
            cap.caminho = f"{prefixo}{i}"
            cap.numero = i
            _repropagar(cap, antigo, cap.caminho)

    def _repropagar(no: Any, antigo: str, novo: str) -> None:
        for p in no.paragrafos:
            p.caminho = novo + p.caminho[len(antigo):]
        filhos = (getattr(no, "subcapitulos", None) or getattr(no, "secoes", None)
                  or getattr(no, "subsecoes", None) or [])
        for f in filhos:
            f_antigo = f.caminho
            f.caminho = novo + f.caminho[len(antigo):]
            _repropagar(f, f_antigo, f.caminho)

    renumerar(pre, "pre.")
    renumerar(corpo, "")
    renumerar(pos, "pos.")
    if pre or pos:
        avisos.append(f"{len(pre)} divisões pré-textuais e {len(pos)} pós-textuais "
                      f"separadas do corpo")
    return pre, corpo, pos
