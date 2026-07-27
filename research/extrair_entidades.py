"""Fragmento → spaCy (grupos de sentenças) → GLiNER (entidade) → GLiREL
(relação) → assercao[]. Camada 2 grátis e obrigatória: roda sempre no
`ingerir`, sem chamar LLM.

Mesmo formato de asserção que o enriquecimento por LLM (mesma tabela
`assercao`, mesmo `consolidar` noisy-OR) — só muda quem gera o voto e como.
Erro num fragmento não trava os outros: a política é "pular", igual ao LLM.
Se, porém, NENHUM fragmento passar, `extrair` levanta — falha total do passo
(modelo que não carregou, por exemplo) não pode virar "livro concluído" com a
Camada 2 vazia.

**Não é resumível**, igual ao enriquecimento por LLM: cada chamada abre um passe
novo (uma linha nova em `enriquecimento`) e reprocessa todos os fragmentos
indexáveis do zero, inclusive os que já tinham ficado 'ok'. O estado em
`enriquecimento_janela` é registro histórico, nunca é lido para pular nada. Como
o custo aqui é só CPU (sem token), repetir é barato — mas `research.consolidar`
agrega por `(provedor, modelo)` justamente para essas repetições não contarem
como corroboração independente.
"""
from __future__ import annotations

import json

from comum import config
from comum.nlp_local import gliner, glirel, spacy_de
from comum.postgres import conectar
from .consolidar import consolidar
from .resolver_entidade import resolver_entidade

_TIPOS_ENTIDADE = ["pessoa", "conceito", "lugar", "obra", "escola"]
_VERBOS_RELACAO = ["DEFINE", "CRITICA", "CITA", "INFLUENCIA", "OPOE", "EXEMPLIFICA"]
_PROVEDOR = "local"
_MODELO = "gliner_glirel"


def _carregar_fragmentos(cursor, livro_id: int) -> list[tuple]:
    cursor.execute(
        """
        SELECT caminho, texto, idioma
          FROM fragmento
         WHERE livro_id = %s AND indexavel
         ORDER BY ordem_global
        """,
        (livro_id,),
    )
    return cursor.fetchall()


def _agrupar_sentencas(doc, limite_palavras: int) -> list:
    """Sentenças contíguas até ~limite_palavras — cabe na janela de contexto do
    GLiNER/GLiREL (bem menor que um Fragmento inteiro)."""
    grupos = []
    inicio_token: int | None = None
    fim_token = 0
    palavras = 0
    for sentenca in doc.sents:
        n = len(sentenca)
        if inicio_token is not None and palavras + n > limite_palavras:
            grupos.append(doc[inicio_token:fim_token])
            inicio_token = None
            palavras = 0
        if inicio_token is None:
            inicio_token = sentenca.start
        fim_token = sentenca.end
        palavras += n
    if inicio_token is not None:
        grupos.append(doc[inicio_token:fim_token])
    return grupos


def _posicoes_token(grupo) -> list[tuple[int, int]]:
    """(início, fim) em caractere de cada token do grupo, relativo a
    `grupo.text` — mesma base de `grupo.start_char`, já que `Span.text` é
    exatamente `doc.text[grupo.start_char:grupo.end_char]`."""
    base = grupo.start_char
    return [(token.idx - base, token.idx - base + len(token.text)) for token in grupo]


def _indices_para_entidade(posicoes: list[tuple[int, int]], inicio: int, fim: int
                            ) -> tuple[int, int] | None:
    """Índices de token (início, fim — AMBOS INCLUSIVOS, convenção do parâmetro
    `ner` do GLiREL) cujo intervalo de caractere sobrepõe [inicio, fim) da
    entidade devolvida pelo GLiNER."""
    indices = [i for i, (ini_tok, fim_tok) in enumerate(posicoes)
               if fim_tok > inicio and ini_tok < fim]
    return (indices[0], indices[-1]) if indices else None


def _gravar_assercao(cursor, enriquecimento_id: int, livro_id: int, numero: int,
                      tipo: str, sujeito: str, verbo: str | None, objeto: str | None,
                      origem_caminho: str, conteudo: dict, confianca: float,
                      nivel: float) -> None:
    cursor.execute(
        """
        INSERT INTO assercao (enriquecimento_id, livro_id, janela, tipo, sujeito,
            verbo, objeto, origem_caminho, conteudo, confianca, peso)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """,
        (enriquecimento_id, livro_id, numero, tipo, sujeito, verbo, objeto,
         origem_caminho, json.dumps(conteudo, ensure_ascii=False),
         confianca, nivel * confianca),
    )


def _processar_fragmento(cursor, enriquecimento_id: int, livro_id: int, numero: int,
                          caminho: str, texto: str, idioma: str,
                          cache_entidades: dict[str, str],
                          nomes_por_chave: dict[str, str], nivel: float) -> None:
    doc = spacy_de(idioma)(texto)

    for grupo in _agrupar_sentencas(doc, config.GLINER_LIMITE_PALAVRAS):
        texto_grupo = grupo.text
        entidades = gliner().predict_entities(
            texto_grupo, _TIPOS_ENTIDADE, threshold=config.GLINER_LIMIAR
        )
        if not entidades:
            continue

        posicoes = _posicoes_token(grupo)
        ner: list[list] = []
        chaves_por_span: dict[tuple[int, int], str] = {}
        for entidade in entidades:
            indices = _indices_para_entidade(posicoes, entidade["start"], entidade["end"])
            if indices is None:
                continue
            chave = resolver_entidade(entidade["text"], entidade["label"],
                                       cache_entidades, nomes_por_chave)
            if not chave:
                continue
            ner.append([indices[0], indices[1], entidade["label"], entidade["text"]])
            chaves_por_span[indices] = chave
            _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "mencao",
                              chave, None, None, caminho,
                              {"nome": entidade["text"], "tipo": entidade["label"]},
                              float(entidade["score"]), nivel)

        if len(ner) < 2:
            continue
        tokens = [token.text for token in grupo]
        relacoes = glirel().predict_relations(
            tokens, _VERBOS_RELACAO, threshold=config.GLIREL_LIMIAR,
            ner=ner, top_k=config.GLIREL_TOP_K,
        )
        for relacao in relacoes:
            # head_pos/tail_pos vêm com fim EXCLUSIVO (slice); chaves_por_span
            # foi indexado com fim INCLUSIVO — subtrai 1 pra casar (ver nota
            # de convenção de índice no início desta tarefa).
            posicao_sujeito = (relacao["head_pos"][0], relacao["head_pos"][-1] - 1)
            posicao_objeto = (relacao["tail_pos"][0], relacao["tail_pos"][-1] - 1)
            chave_sujeito = chaves_por_span.get(posicao_sujeito)
            chave_objeto = chaves_por_span.get(posicao_objeto)
            if not chave_sujeito or not chave_objeto:
                continue
            _gravar_assercao(cursor, enriquecimento_id, livro_id, numero, "relacao",
                              chave_sujeito, relacao["label"], chave_objeto,
                              caminho, relacao, float(relacao["score"]), nivel)


def extrair(livro_id: int) -> dict:
    nivel, rotulo = config.NIVEL_MODELO.get(f"{_PROVEDOR}:{_MODELO}", config.NIVEL_PADRAO)
    ok, erro_n = 0, 0

    with conectar() as conexao:
        with conexao.cursor() as cursor:
            fragmentos = _carregar_fragmentos(cursor, livro_id)

            cursor.execute(
                """
                INSERT INTO enriquecimento (livro_id, provedor, modelo, nivel, rotulo_nivel)
                VALUES (%s,%s,%s,%s,%s) RETURNING id
                """,
                (livro_id, _PROVEDOR, _MODELO, nivel, rotulo),
            )
            enriquecimento_id = cursor.fetchone()[0]

            cache_entidades: dict[str, str] = {}
            nomes_por_chave: dict[str, str] = {}
            for numero, (caminho, texto, idioma) in enumerate(fragmentos, start=1):
                cursor.execute(
                    """
                    INSERT INTO enriquecimento_janela
                        (enriquecimento_id, janela, caminho_inicio, caminho_fim, estado)
                    VALUES (%s,%s,%s,%s,'pendente')
                    """,
                    (enriquecimento_id, numero, caminho, caminho),
                )
                try:
                    _processar_fragmento(cursor, enriquecimento_id, livro_id, numero,
                                          caminho, texto, idioma,
                                          cache_entidades, nomes_por_chave, nivel)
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

    print(f"    conhecimento (grátis) {livro_id} · {_PROVEDOR}:{_MODELO} · "
          f"{len(fragmentos)} fragmentos · {ok} ok · {erro_n} erro")

    # Falha TOTAL não é "concluído com zero resultado": se havia fragmento para
    # processar e nenhum passou, o defeito é do passo inteiro (modelo spaCy que
    # não carregou, GLiNER sem peso baixado, banco fora) e não de um fragmento
    # difícil. Sem este raise, `ingerir` marcava a etapa 'conhecimento' como ok e
    # o livro como 'concluido' com a Camada 2 vazia, sem nenhum sinal. Livro sem
    # fragmento indexável (`fragmentos` vazio) continua sendo sucesso legítimo.
    if fragmentos and ok == 0:
        raise RuntimeError(
            f"extração de conhecimento falhou em todos os {len(fragmentos)} "
            f"fragmentos do livro {livro_id} ({erro_n} erros). Verifique se os "
            f"modelos estão instalados (python -m spacy download pt_core_news_sm "
            f"en_core_web_sm) e consulte enriquecimento_janela.erro para o "
            f"motivo exato de cada fragmento."
        )

    consolidar([livro_id])
    return {"livro_id": livro_id, "fragmentos": len(fragmentos), "ok": ok, "erro": erro_n}
