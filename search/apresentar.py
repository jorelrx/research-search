"""Apresentação no terminal. search NÃO usa LLM — isto é o resultado final."""
from __future__ import annotations

from comum.modelos import Passagem


def _cortar(texto: str, palavras: int) -> str:
    if palavras <= 0:
        return texto
    partes = texto.split()
    return " ".join(partes[:palavras]) + ("…" if len(partes) > palavras else "")


def imprimir(pergunta: str, passagens: list[Passagem], candidatos: int,
             milissegundos: int, trecho: int = 120, explicar: bool = False,
             avisos: list[str] | None = None) -> None:
    print(f'\n"{pergunta}"'
          f"          {len(passagens)} passagens · {candidatos} candidatos "
          f"· {milissegundos} ms\n")
    for aviso in avisos or []:
        print(f"  ! {aviso}")

    for posicao, passagem in enumerate(passagens, start=1):
        f = passagem.fragmento
        autores = ", ".join(passagem.autores_nomes) or "—"
        estrategias = "+".join(passagem.estrategias)
        print(f"┌ {posicao} ─ score {passagem.score:.3f} ─ {estrategias} "
              + "─" * max(0, 40 - len(estrategias)))
        print(f"│ {f.trilha}")
        print(f"│ {passagem.titulo_livro} · {autores}")
        detalhes = [f"caminho {f.caminho}"]
        if f.pagina:
            detalhes.append(f"página {f.pagina}")
        detalhes += [f"voz {f.voz}", f"confiança {f.confianca:.2f}"]
        if f.divisao_sintetica:
            detalhes.append("título sintético")
        print(f"│ {' · '.join(detalhes)}")
        print("│")
        for linha in _cortar(f.texto, trecho).splitlines():
            print(f"│ {linha}")
        if explicar:
            print("│")
            for estrategia, score in sorted(passagem.scores_por_estrategia.items()):
                print(f"│   {estrategia:11s} score bruto {score:.4f}")
        if passagem.notas:
            for nota in passagem.notas:
                print(f"│ nota [{nota['rotulo']}]: {_cortar(nota['texto'], 30)}")
        if passagem.vizinhos:
            print(f"│ {len(passagem.vizinhos)} fragmento(s) vizinho(s) — ver --json")
        print(f"└ {passagem.url}\n")
