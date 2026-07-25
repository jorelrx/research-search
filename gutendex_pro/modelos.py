"""Dataclasses do contrato de saída (schema JSON) e nós internos de parsing."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

@dataclass
class Autor:
    nome: str
    nome_normalizado: str = ""
    ano_nascimento: Optional[int] = None
    ano_morte: Optional[int] = None

@dataclass
class Ilustracao:
    src: str
    alt: str = ""

@dataclass
class Marca:
    """Evento pontual ancorado ao texto de um parágrafo (chamada de nota, número de
    página impressa, sidenote/nota de margem). Um mecanismo só para tudo que fica
    'preso' a uma posição do texto sem ser o texto corrido."""
    offset_palavra: int               # nº de palavras do texto antes da marca
    tipo: str                         # nota|pagina|sidenote
    valor: str                        # id da nota, número da página, ou texto do sidenote

@dataclass
class NotaRodape:
    texto: str
    id: str = ""                      # âncora da nota (ex.: "Footnote_A_2")
    rotulo: str = ""                  # "[A]", "1", ...
    referencias: List[str] = field(default_factory=list)  # caminhos que a citam
    caminho: str = ""                 # caminho do parágrafo onde a nota estava (origem)
    ancora: str = ""

@dataclass
class Paragrafo:
    indice: int
    caminho: str
    texto: str                        # texto plano (sempre presente, pronto p/ busca)
    tipo: str = "texto"               # texto|citacao|verso|nota|lista|tabela|pre
    tag: str = "p"
    classes: List[str] = field(default_factory=list)
    ancora: str = ""
    n_palavras: int = 0
    n_caracteres: int = 0
    # payload estruturado, preenchido conforme o tipo (senão fica vazio):
    linhas: List[str] = field(default_factory=list)        # verso/pre: uma linha por elemento
    itens: List[str] = field(default_factory=list)         # lista: um item por li/dt+dd
    celulas: List[List[str]] = field(default_factory=list)  # tabela: linha × célula
    marcas: List["Marca"] = field(default_factory=list)     # notas/páginas/sidenotes no texto

@dataclass
class _Base:
    numero: int = 0                   # posição entre irmãos (sempre preenchido)
    caminho: str = ""
    titulo: str = ""
    rotulo: str = ""                  # "CAPÍTULO I", quando detectado
    numero_detectado: Optional[int] = None
    papel: str = "conteudo"
    ancora: str = ""
    tag_origem: str = ""
    classes: List[str] = field(default_factory=list)
    sintetico: bool = False
    confirmado_pelo_indice: bool = False
    paragrafos: List[Paragrafo] = field(default_factory=list)
    ilustracoes: List[Ilustracao] = field(default_factory=list)

@dataclass
class Secao(_Base):
    subsecoes: List["Secao"] = field(default_factory=list)

    def iter_nos(self) -> Iterable["Secao"]:
        yield self
        for s in self.subsecoes:
            yield from s.iter_nos()

@dataclass
class Subcapitulo(_Base):
    secoes: List[Secao] = field(default_factory=list)

@dataclass
class Capitulo(_Base):
    subcapitulos: List[Subcapitulo] = field(default_factory=list)

@dataclass
class EntradaIndice:
    titulo: str
    ancora: str = ""
    nivel: int = 1
    encontrada_no_texto: bool = False

@dataclass
class Diagnostico:
    estrategia: str = ""
    confianca: float = 0.0
    niveis_html: List[str] = field(default_factory=list)
    entradas_indice: int = 0
    entradas_indice_localizadas: int = 0
    nos_sinteticos: int = 0
    palavras_miolo: int = 0           # palavras visíveis no corpo (sem boilerplate/TOC)
    palavras_capturadas: int = 0      # palavras que chegaram à árvore de saída
    cobertura_texto: float = 0.0      # capturadas / miolo — abaixo de ~0.9 sinaliza perda
    avisos: List[str] = field(default_factory=list)

@dataclass
class Estatisticas:
    n_pre_textual: int = 0
    n_capitulos: int = 0
    n_subcapitulos: int = 0
    n_secoes: int = 0
    n_pos_textual: int = 0
    n_paragrafos: int = 0
    n_ilustracoes: int = 0
    n_notas_rodape: int = 0
    n_palavras: int = 0
    n_caracteres: int = 0

@dataclass
class Livro:
    id: int
    titulo: str
    subtitulo: str = ""
    autores: List[Autor] = field(default_factory=list)
    tradutores: List[Autor] = field(default_factory=list)
    editora: str = ""
    local_publicacao: str = ""
    ano_publicacao: Optional[int] = None
    publicacao_original: str = ""
    data_lancamento_gutenberg: str = ""
    creditos: str = ""
    direitos: str = ""
    idiomas: List[str] = field(default_factory=list)
    assuntos: List[str] = field(default_factory=list)
    estantes: List[str] = field(default_factory=list)
    downloads: int = 0
    formatos: Dict[str, str] = field(default_factory=dict)
    url_html: str = ""
    url_gutenberg: str = ""
    indice_original: List[EntradaIndice] = field(default_factory=list)
    pre_textual: List[Capitulo] = field(default_factory=list)
    capitulos: List[Capitulo] = field(default_factory=list)
    pos_textual: List[Capitulo] = field(default_factory=list)
    notas_rodape: List[NotaRodape] = field(default_factory=list)
    diagnostico: Diagnostico = field(default_factory=Diagnostico)
    estatisticas: Estatisticas = field(default_factory=Estatisticas)

    # ---- navegação --------------------------------------------------------
    def _todos_topo(self) -> List[Capitulo]:
        return self.pre_textual + self.capitulos + self.pos_textual

    def iter_nos(self) -> Iterable[_Base]:
        for cap in self._todos_topo():
            yield cap
            for sub in cap.subcapitulos:
                yield sub
                for sec in sub.secoes:
                    yield from sec.iter_nos()

    def iter_paragrafos(self) -> Iterable[Paragrafo]:
        for no in self.iter_nos():
            yield from no.paragrafos

    def texto_completo(self) -> str:
        return "\n\n".join(p.texto for p in self.iter_paragrafos())

    def buscar(self, caminho_ou_ancora: str) -> Optional[_Base]:
        for no in self.iter_nos():
            if caminho_ou_ancora in (no.caminho, no.ancora):
                return no
        return None

    def para_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def para_json(self, caminho: Optional[str] = None, indent: int = 2) -> str:
        texto = json.dumps(self.para_dict(), ensure_ascii=False, indent=indent)
        if caminho:
            Path(caminho).write_text(texto, encoding="utf-8")
        return texto

    def arvore(self, max_paragrafos: int = 0) -> str:
        d = self.diagnostico
        linhas = [self.titulo + (f": {self.subtitulo}" if self.subtitulo else ""),
                  f"  [estratégia: {d.estrategia} | confiança: {d.confianca:.2f} | "
                  f"índice: {d.entradas_indice_localizadas}/{d.entradas_indice}]"]

        def desenhar(no: _Base, recuo: int, marca: str) -> None:
            extras = []
            if no.papel != "conteudo":
                extras.append(no.papel)
            if no.confirmado_pelo_indice:
                extras.append("✓índice")
            if no.sintetico:
                extras.append("sintético")
            sufixo = f"  ({len(no.paragrafos)}p)" if no.paragrafos else ""
            sufixo += f"  [{', '.join(extras)}]" if extras else ""
            sufixo += f"  #{no.ancora}" if no.ancora else ""
            linhas.append("  " * recuo + f"{no.caminho} {marca} {no.titulo}" + sufixo)
            for p in no.paragrafos[:max_paragrafos]:
                linhas.append("  " * (recuo + 1) + f"· {p.texto[:70]}")

        def bloco(nome: str, caps: List[Capitulo]) -> None:
            if not caps:
                return
            linhas.append(f"  == {nome} ==")
            for cap in caps:
                desenhar(cap, 1, "▣")
                for sub in cap.subcapitulos:
                    desenhar(sub, 2, "●")
                    for sec in sub.secoes:
                        def descer(no: Secao, recuo: int) -> None:
                            desenhar(no, recuo, "○" if recuo == 3 else "·")
                            for filho in no.subsecoes:
                                descer(filho, recuo + 1)
                        descer(sec, 3)

        bloco("pré-textual", self.pre_textual)
        bloco("corpo", self.capitulos)
        bloco("pós-textual", self.pos_textual)
        return "\n".join(linhas)

@dataclass
class _No:
    rank: int
    tag: str
    titulo_bruto: str
    ancora: str
    classes: List[str]
    sintetico: bool
    epub_type: str = ""
    titulo_indice: str = ""           # título vindo do índice, quando houver
    papel_forcado: str = ""           # papel imposto (ex.: "rosto" p/ folha de rosto)
    blocos: List[Paragrafo] = field(default_factory=list)
    ilustracoes: List[Ilustracao] = field(default_factory=list)
    filhos: List["_No"] = field(default_factory=list)

NOMES_NIVEL = ["Capítulo", "Subcapítulo", "Seção", "Subseção"]
