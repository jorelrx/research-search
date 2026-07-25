"""Colapso da árvore `_No` para o contrato V5: lista única `Divisao` recursiva,
profundidade livre, papel/origem/confiança por nó. Diferente do `normalizar` (V4),
que achata para os 4 níveis fixos e separa pre/corpo/pós em três listas."""
from __future__ import annotations

from typing import Dict, List, Optional

from .modelos import _No, Paragrafo, Ilustracao
from .modelos_v5 import Divisao
from .texto import analisar_titulo, classificar_papel, tipo_de_divisao


# Mesma escala do calcular_confianca (V4), mas aplicada por divisão.
BASE_CONFIANCA: Dict[str, float] = {
    "indice": 0.95, "headings": 0.85, "containers": 0.70,
    "pseudo": 0.50, "separadores": 0.40, "documento": 0.20,
}


def _no_sintetico_v5(titulo: str, blocos: List[Paragrafo], papel: str = "") -> _No:
    no = _No(rank=0, tag="", titulo_bruto=titulo, ancora="", classes=[], sintetico=True,
             papel_forcado=papel)
    no.blocos = blocos
    return no


def _tipo(rotulo: str, profundidade: int) -> str:
    tipo = tipo_de_divisao(rotulo)
    if tipo:
        return tipo
    return "capitulo" if profundidade == 0 else "secao"


def _origem(no: _No, estrategia: str, confirmado: bool) -> str:
    if no.sintetico or no.papel_forcado:
        return "sintetico"
    if confirmado:
        return "indice"
    return estrategia


def _confianca(base: float, sintetico: bool, confirmado: bool) -> float:
    conf = base
    if sintetico:
        conf -= 0.25
    if confirmado:
        conf = min(1.0, conf + 0.05)
    return round(max(0.0, min(1.0, conf)), 2)


def _construir(no: _No, numero: int, prefixo: str, profundidade: int,
               estrategia: str, avisos: List[str]) -> Divisao:
    caminho = f"{prefixo}{numero}" if not prefixo else f"{prefixo}.{numero}"
    titulo, rotulo, numero_detectado = analisar_titulo(no.titulo_bruto)
    confirmado = bool(no.titulo_indice)
    if confirmado:
        t_ind, r_ind, n_ind = analisar_titulo(no.titulo_indice)
        titulo = titulo or t_ind
        rotulo = rotulo or r_ind
        numero_detectado = numero_detectado if numero_detectado is not None else n_ind
        if not no.titulo_bruto.strip():
            titulo = t_ind or no.titulo_indice

    papel, _ = classificar_papel(titulo, no.classes, no.epub_type)
    if no.papel_forcado:
        papel = no.papel_forcado

    base = BASE_CONFIANCA.get(estrategia, 0.2)
    sintetico = no.sintetico or not titulo

    div = Divisao(
        caminho=caminho,
        tipo=_tipo(rotulo, profundidade),
        papel=papel,
        titulo=titulo or f"Divisão {numero}",
        rotulo=rotulo,
        numero_detectado=numero_detectado,
        ancora=no.ancora,
        tag_origem=no.tag,
        classes=no.classes,
        sintetico=sintetico,
        confirmado_pelo_indice=confirmado,
        origem=_origem(no, estrategia, confirmado),
        confianca=_confianca(base, sintetico, confirmado),
        profundidade=profundidade,
        ilustracoes=no.ilustracoes,
    )
    for i, p in enumerate(no.blocos, start=1):
        p.indice = i
        p.caminho = f"{caminho}.p{i}"
    div.paragrafos = no.blocos
    div.filhos = [_construir(f, i, caminho, profundidade + 1, estrategia, avisos)
                  for i, f in enumerate(no.filhos, start=1)]
    _validar_sequencia(div.filhos, avisos)
    return div


def _validar_sequencia(irmaos: List[Divisao], avisos: List[str]) -> None:
    """Buraco/duplicata na numeração de irmãos = heading possivelmente perdido pela
    segmentação. Sinaliza e penaliza a confiança dos nós afetados."""
    numeros = [d.numero_detectado for d in irmaos if d.numero_detectado is not None]
    if len(numeros) < 2:
        return
    esperado = list(range(numeros[0], numeros[0] + len(numeros)))
    if numeros != esperado:
        for d in irmaos:
            d.confianca = round(max(0.0, d.confianca - 0.1), 2)
        alvo = irmaos[0].caminho.rsplit(".", 1)[0] or "(topo)"
        avisos.append(f"numeração fora de sequência em {alvo}: {numeros} — "
                      f"possível divisão perdida na segmentação")


def normalizar_v5(preambulo: List[Paragrafo], raizes: List[_No], estrategia: str,
                  avisos: List[str]) -> List[Divisao]:
    """Devolve a lista única de divisões de topo (cada uma com sua subárvore)."""
    while len(raizes) == 1 and raizes[0].filhos and not raizes[0].blocos:
        avisos.append(f"raiz única {raizes[0].titulo_bruto[:40]!r} desembrulhada")
        preambulo = preambulo + raizes[0].blocos
        raizes = raizes[0].filhos

    if not raizes:
        avisos.append("nenhuma divisão: divisão única sintética com o texto inteiro")
        raizes = [_no_sintetico_v5("Texto integral", preambulo)]
        preambulo = []
    elif len(preambulo) >= 2:
        avisos.append(f"{len(preambulo)} parágrafos antes da primeira divisão "
                      f"viraram a folha de rosto (papel=rosto)")
        raizes = [_no_sintetico_v5("Preâmbulo", preambulo, papel="rosto")] + raizes
    elif preambulo:
        raizes[0].blocos = preambulo + raizes[0].blocos

    divisoes = [_construir(no, i, "", 0, estrategia, avisos)
                for i, no in enumerate(raizes, start=1)]

    # remove o sumário duplicado (já capturado em indice_original), como no V4
    divisoes = [d for d in divisoes if not (d.papel == "sumario" and not d.filhos)]
    for i, d in enumerate(divisoes, start=1):
        if d.caminho != str(i):
            _repropagar(d, d.caminho, str(i))
            d.caminho = str(i)
    _validar_sequencia(divisoes, avisos)
    return divisoes


def _repropagar(div: Divisao, antigo: str, novo: str) -> None:
    for p in div.paragrafos:
        p.caminho = novo + p.caminho[len(antigo):]
    for f in div.filhos:
        f_antigo = f.caminho
        f.caminho = novo + f.caminho[len(antigo):]
        _repropagar(f, f_antigo, f.caminho)
