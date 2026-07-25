"""Contratos trafegados entre research e search. Sem lógica, só forma."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class Fragmento:
    """Unidade de busca. Produzida por research, consumida por search."""
    livro_id: int
    caminho: str                       # "2.1.p3" — chave universal nos bancos
    obra_chave: str                    # "a-republica|platao"
    ordem_global: int

    texto: str                         # puro, grafia original — é o que se cita
    texto_indexado: str                # trilha + texto — é o que vira vetor
    estrutura: dict[str, Any] = field(default_factory=dict)
    marcas: list[dict[str, Any]] = field(default_factory=list)

    trilha: str = ""
    caminho_divisao: str = ""
    titulo_divisao: str = ""
    ancora: str = ""

    tipo: str = "paragrafo"
    papel: str = "conteudo"
    voz: str = "autor"
    idioma: str = "en"
    config_fts: str = "simple"
    autores: list[str] = field(default_factory=list)
    ano: int | None = None

    n_palavras: int = 0
    pagina: str | None = None
    confianca: float = 0.0
    divisao_sintetica: bool = False
    indexavel: bool = True

    @property
    def chave(self) -> str:
        return f"{self.livro_id}:{self.caminho}"


@dataclass
class Filtros:
    """Restrições vindas das flags do CLI. Nenhuma é inferida da pergunta."""
    livros: list[int] = field(default_factory=list)
    autores: list[str] = field(default_factory=list)
    idioma: str | None = None
    papel: str | None = None
    voz: str | None = None

    def vazio(self) -> bool:
        return not (self.livros or self.autores or self.idioma or self.papel or self.voz)


@dataclass
class Resultado:
    """O que uma estratégia devolve. Todas devolvem exatamente isto."""
    livro_id: int
    caminho: str
    score: float
    estrategia: str

    @property
    def chave(self) -> str:
        return f"{self.livro_id}:{self.caminho}"


@dataclass
class Passagem:
    """Resultado já hidratado com o texto e a procedência, pronto para exibir."""
    fragmento: Fragmento
    score: float
    estrategias: list[str] = field(default_factory=list)
    scores_por_estrategia: dict[str, float] = field(default_factory=dict)
    titulo_livro: str = ""
    autores_nomes: list[str] = field(default_factory=list)
    url: str = ""
    notas: list[dict[str, str]] = field(default_factory=list)
    vizinhos: list[Fragmento] = field(default_factory=list)
