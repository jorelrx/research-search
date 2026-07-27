"""Janelas de fragmentos → LLM → assercao[] (append-only). Sem retry, sem backoff.

Livro-razão, não cache: toda afirmação que o modelo faz fica gravada para sempre,
com a assinatura de quem a fez. Erro numa janela não trava as outras — a próxima
chamada de `research enriquecer <id>` reprocessa só o que não ficou 'ok'.
"""
from __future__ import annotations

import json

from qdrant_client import models

from comum import config
from comum.bge import codificar_pergunta, ponto_id
from comum.llm import Provedor, nivel_do_modelo, obter_provedor
from comum.postgres import conectar
from comum.qdrant import cliente
from . import consolidar as modulo_consolidar
from .fragmentar import slug

_LIMIAR_SIMILARIDADE = 0.92

_ESQUEMA_EXTRACAO = {
    "type": "object",
    "properties": {
        "mencoes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nome": {"type": "string"},
                    "tipo": {"type": "string",
                             "enum": ["pessoa", "conceito", "lugar", "obra", "escola"]},
                    "origem_caminho": {"type": "string"},
                    "confianca": {"type": "number"},
                },
                "required": ["nome", "tipo", "origem_caminho", "confianca"],
                "additionalProperties": False,
            },
        },
        "relacoes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sujeito": {"type": "string"},
                    "verbo": {"type": "string",
                              "enum": ["DEFINE", "CRITICA", "CITA", "INFLUENCIA",
                                       "OPOE", "EXEMPLIFICA"]},
                    "objeto": {"type": "string"},
                    "origem_caminho": {"type": "string"},
                    "confianca": {"type": "number"},
                },
                "required": ["sujeito", "verbo", "objeto", "origem_caminho", "confianca"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["mencoes", "relacoes"],
    "additionalProperties": False,
}

_SISTEMA = (
    "Você extrai entidades e relações de um trecho de livro para um grafo de "
    "conhecimento filosófico/literário. Tipos de entidade: pessoa, conceito, lugar, "
    "obra, escola. Verbos de relação: DEFINE, CRITICA, CITA, INFLUENCIA, OPOE, "
    "EXEMPLIFICA. Toda menção e toda relação DEVEM apontar, em origem_caminho, "
    "exatamente um dos caminhos entre colchetes no texto que sustenta a afirmação — "
    "nunca invente um caminho que não apareça no texto. Se o trecho não sustenta "
    "nenhuma afirmação clara, devolva listas vazias. Responda só com o JSON do schema."
)


def _carregar_fragmentos(cursor, livro_id: int) -> list[tuple]:
    cursor.execute(
        """
        SELECT caminho, ordem_global, n_palavras, texto
          FROM fragmento
         WHERE livro_id = %s AND indexavel
         ORDER BY ordem_global
        """,
        (livro_id,),
    )
    return cursor.fetchall()


def _planejar_janelas(fragmentos: list[tuple]) -> list[list[tuple]]:
    """Contíguas, ~JANELA_EXTRACAO tokens (aproximado por palavras × 1,3)."""
    janelas: list[list[tuple]] = []
    atual: list[tuple] = []
    tokens = 0
    for fragmento in fragmentos:
        aprox = int(fragmento[2] * 1.3)
        if atual and tokens + aprox > config.JANELA_EXTRACAO:
            janelas.append(atual)
            atual, tokens = [], 0
        atual.append(fragmento)
        tokens += aprox
    if atual:
        janelas.append(atual)
    return janelas


def _mensagem(janela: list[tuple], conhecidas: list[str]) -> str:
    corpo = "\n\n".join(f"[{caminho}] {texto}" for caminho, _, _, texto in janela)
    if not conhecidas:
        return corpo
    cabecalho = ("Entidades já conhecidas neste livro (reuse o nome exato quando for "
                 "a mesma entidade): " + ", ".join(sorted(conhecidas)[:30]) + "\n\n")
    return cabecalho + corpo


def _normalizar_caminho(valor: object) -> str:
    """`[2.f1]` → `2.f1`.

    O prompt apresenta cada fragmento como `[caminho] texto`, e o modelo copia o
    caminho **com** os colchetes. Sem tirá-los aqui, toda menção/relação era
    descartada pela validação contra `caminhos_validos` (que guarda o caminho
    puro) e o livro-razão ficava vazio, silenciosamente.
    """
    return str(valor or "").strip().strip("[]").strip()


def _resolver_entidade(nome: str, tipo: str, cache: dict[str, str],
                        nomes_por_chave: dict[str, str]) -> str:
    """Normalização → similaridade densa (>0,92, mesmo tipo) → nova entidade.

    `tipo` de uma entidade vista pela primeira vez só como ponta de relação
    (sem menção própria na mesma janela) fica aproximado — limitação aceita
    neste sub-projeto, ver spec §8.

    `nomes_por_chave` (chave → nome canônico) é atualizado a cada chave
    criada/reutilizada, para que `_mensagem` injete no prompt nomes legíveis
    em vez das chaves internas normalizadas (ver finding do task-3-report.md).
    """
    normalizado = slug(nome)
    if not normalizado:
        return ""
    if normalizado in cache:
        chave = cache[normalizado]
        nomes_por_chave.setdefault(chave, nome)
        return chave

    denso, _ = codificar_pergunta(nome)
    achados = cliente().query_points(
        collection_name=config.COLECAO_ENTIDADES, query=denso, using="denso",
        query_filter=models.Filter(must=[
            models.FieldCondition(key="tipo", match=models.MatchValue(value=tipo))
        ]),
        limit=1, with_payload=True,
    ).points
    if achados and achados[0].score > _LIMIAR_SIMILARIDADE:
        chave = achados[0].payload["chave"]
        cache[normalizado] = chave
        nomes_por_chave[chave] = achados[0].payload.get("nome_canonico", nome)
        return chave

    chave = f"entidade:{normalizado}"
    cliente().upsert(
        collection_name=config.COLECAO_ENTIDADES,
        points=[models.PointStruct(
            id=ponto_id(chave), vector={"denso": denso},
            payload={"chave": chave, "nome_canonico": nome, "tipo": tipo},
        )],
        wait=True,
    )
    cache[normalizado] = chave
    nomes_por_chave[chave] = nome
    return chave


def _gravar_assercao(cursor, enriquecimento_id: int, livro_id: int, janela: int,
                      tipo: str, sujeito: str, verbo: str | None, objeto: str | None,
                      origem_caminho: str, conteudo: dict, confianca: float,
                      nivel: float) -> None:
    cursor.execute(
        """
        INSERT INTO assercao (enriquecimento_id, livro_id, janela, tipo, sujeito,
            verbo, objeto, origem_caminho, conteudo, confianca, peso)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (enriquecimento_id, livro_id, janela, tipo, sujeito, verbo, objeto,
         origem_caminho, json.dumps(conteudo, ensure_ascii=False),
         confianca, nivel * confianca),
    )


def _processar_janela(cursor, enriquecimento_id: int, livro_id: int, numero: int,
                       janela: list[tuple], cache_entidades: dict[str, str],
                       nomes_por_chave: dict[str, str],
                       nivel: float, provedor: Provedor) -> None:
    caminhos_validos = {f[0] for f in janela}
    conhecidas = list(nomes_por_chave.values())
    resultado = provedor.estruturar(
        _SISTEMA, _mensagem(janela, conhecidas), _ESQUEMA_EXTRACAO
    )

    for mencao in resultado.get("mencoes", []):
        mencao["origem_caminho"] = _normalizar_caminho(mencao.get("origem_caminho"))
        if mencao["origem_caminho"] not in caminhos_validos:
            continue
        chave = _resolver_entidade(mencao["nome"], mencao["tipo"], cache_entidades,
                                    nomes_por_chave)
        if not chave:
            continue
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                          chave, None, None, mencao["origem_caminho"],
                          mencao, float(mencao["confianca"]), nivel)

    for relacao in resultado.get("relacoes", []):
        relacao["origem_caminho"] = _normalizar_caminho(relacao.get("origem_caminho"))
        if relacao["origem_caminho"] not in caminhos_validos:
            continue
        chave_sujeito = _resolver_entidade(relacao["sujeito"], "conceito", cache_entidades,
                                            nomes_por_chave)
        chave_objeto = _resolver_entidade(relacao["objeto"], "conceito", cache_entidades,
                                           nomes_por_chave)
        if not chave_sujeito or not chave_objeto:
            continue
        # garante que as duas pontas também viram nó Entidade na consolidação
        # (mesmo shape das menções reais, com origem_caminho/confianca, para a
        # consolidação e futuros consumidores tratarem os dois casos igual)
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                          chave_sujeito, None, None, relacao["origem_caminho"],
                          {"nome": relacao["sujeito"], "tipo": "conceito",
                           "origem_caminho": relacao["origem_caminho"],
                           "confianca": relacao["confianca"]},
                          float(relacao["confianca"]), nivel)
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                          chave_objeto, None, None, relacao["origem_caminho"],
                          {"nome": relacao["objeto"], "tipo": "conceito",
                           "origem_caminho": relacao["origem_caminho"],
                           "confianca": relacao["confianca"]},
                          float(relacao["confianca"]), nivel)
        _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "relacao",
                          chave_sujeito, relacao["verbo"], chave_objeto,
                          relacao["origem_caminho"], relacao,
                          float(relacao["confianca"]), nivel)


def enriquecer(livro_id: int) -> dict:
    nivel, rotulo = nivel_do_modelo()
    provedor = obter_provedor()
    ok, erro_n, total_janelas = 0, 0, 0

    with conectar() as conexao:
        with conexao.cursor() as cursor:
            fragmentos = _carregar_fragmentos(cursor, livro_id)
            janelas = _planejar_janelas(fragmentos)
            total_janelas = len(janelas)

            cursor.execute(
                """
                INSERT INTO enriquecimento (livro_id, provedor, modelo, nivel, rotulo_nivel)
                VALUES (%s,%s,%s,%s,%s) RETURNING id
                """,
                (livro_id, config.LLM_PROVEDOR, config.LLM_MODELO, nivel, rotulo),
            )
            enriquecimento_id = cursor.fetchone()[0]

            for numero, janela in enumerate(janelas, start=1):
                cursor.execute(
                    """
                    INSERT INTO enriquecimento_janela
                        (enriquecimento_id, janela, caminho_inicio, caminho_fim, estado)
                    VALUES (%s,%s,%s,%s,'pendente')
                    """,
                    (enriquecimento_id, numero, janela[0][0], janela[-1][0]),
                )

            cache_entidades: dict[str, str] = {}
            nomes_por_chave: dict[str, str] = {}
            for numero, janela in enumerate(janelas, start=1):
                print(f"    janela {numero}/{total_janelas}…")
                try:
                    # Sem rollback por janela: livro-razão append-only — o que já
                    # foi gravado antes do erro nesta janela permanece gravado.
                    _processar_janela(cursor, enriquecimento_id, livro_id, numero,
                                       janela, cache_entidades, nomes_por_chave,
                                       nivel, provedor)
                    cursor.execute(
                        "UPDATE enriquecimento_janela SET estado='ok', atualizado_em=now() "
                        "WHERE enriquecimento_id=%s AND janela=%s",
                        (enriquecimento_id, numero),
                    )
                    ok += 1
                except Exception as erro:                          # noqa: BLE001
                    cursor.execute(
                        "UPDATE enriquecimento_janela SET estado='erro', erro=%s, "
                        "atualizado_em=now() WHERE enriquecimento_id=%s AND janela=%s",
                        (str(erro)[:500], enriquecimento_id, numero),
                    )
                    erro_n += 1

            cursor.execute(
                "UPDATE enriquecimento SET concluido_em=now(), janelas_ok=%s, "
                "janelas_erro=%s WHERE id=%s",
                (ok, erro_n, enriquecimento_id),
            )

    print(f"    enriquecimento {livro_id} · {config.LLM_PROVEDOR}:{config.LLM_MODELO} · "
          f"{total_janelas} janelas · {ok} ok · {erro_n} erro")
    if erro_n:
        print(f"    para tentar de novo:  python -m research enriquecer {livro_id}")

    modulo_consolidar.consolidar([livro_id])
    return {"livro_id": livro_id, "janelas": total_janelas, "ok": ok, "erro": erro_n}
