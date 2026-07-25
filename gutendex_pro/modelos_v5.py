"""Contrato V5: árvore recursiva única (`Divisao`) — profundidade livre, papel e
confiança por nó. Reaproveita `Paragrafo`/`Ilustracao`/`Marca`/`NotaRodape`/`Diagnostico`
do contrato V4; só a forma da árvore muda.

Diferenças em relação ao V4:
- uma lista `divisoes[]` recursiva em vez de pre_textual/capitulos/pos_textual +
  Capítulo/Subcapítulo/Seção fixos. pré/corpo/pós saem do campo `papel` de cada nó;
- `tipo` (capitulo|parte|livro|poema|carta|…) inferido do rótulo, quando confiável;
- `origem` (proveniência) e `confianca` **por divisão**, não só global.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .modelos import (Autor, Diagnostico, Estatisticas, Ilustracao, NotaRodape,
                      Paragrafo)


@dataclass
class Divisao:
    caminho: str = ""
    tipo: str = "divisao"             # volume|parte|livro|capitulo|secao|poema|carta|…
    papel: str = "conteudo"           # conteudo|rosto|prefacio|apendice|notas|…
    titulo: str = ""
    rotulo: str = ""                  # "CAPÍTULO I", quando detectado
    numero_detectado: Optional[int] = None
    ancora: str = ""
    tag_origem: str = ""
    classes: List[str] = field(default_factory=list)
    sintetico: bool = False
    confirmado_pelo_indice: bool = False
    origem: str = ""                  # heading|indice|container|pseudo|separador|sintetico
    confianca: float = 0.0            # confiança específica desta divisão
    profundidade: int = 0             # 0 = topo (só informativo; a árvore é livre)
    paragrafos: List[Paragrafo] = field(default_factory=list)
    ilustracoes: List[Ilustracao] = field(default_factory=list)
    filhos: List["Divisao"] = field(default_factory=list)

    def iter_divisoes(self) -> Iterable["Divisao"]:
        yield self
        for f in self.filhos:
            yield from f.iter_divisoes()

    def iter_paragrafos(self) -> Iterable[Paragrafo]:
        for d in self.iter_divisoes():
            yield from d.paragrafos


@dataclass
class LivroV5:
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
    schema_versao: str = "5.0"
    indice_original: List[Any] = field(default_factory=list)
    divisoes: List[Divisao] = field(default_factory=list)     # árvore única, ordem do livro
    notas_rodape: List[NotaRodape] = field(default_factory=list)
    diagnostico: Diagnostico = field(default_factory=Diagnostico)
    estatisticas: Estatisticas = field(default_factory=Estatisticas)

    # ---- navegação --------------------------------------------------------
    def iter_divisoes(self) -> Iterable[Divisao]:
        for d in self.divisoes:
            yield from d.iter_divisoes()

    def iter_paragrafos(self) -> Iterable[Paragrafo]:
        for d in self.iter_divisoes():
            yield from d.paragrafos

    def por_papel(self, *papeis: str) -> List[Divisao]:
        """Divisões de topo com um dos papéis dados (ex.: reconstruir o 'corpo')."""
        return [d for d in self.divisoes if d.papel in papeis]

    def buscar(self, caminho_ou_ancora: str) -> Optional[Divisao]:
        for d in self.iter_divisoes():
            if caminho_ou_ancora in (d.caminho, d.ancora):
                return d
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
                  f"cobertura: {d.cobertura_texto:.0%}]"]

        def desenhar(no: Divisao) -> None:
            extras = [no.tipo]
            if no.papel != "conteudo":
                extras.append(no.papel)
            if no.confirmado_pelo_indice:
                extras.append("✓índice")
            if no.sintetico:
                extras.append("sintético")
            sufixo = f"  ({len(no.paragrafos)}p)" if no.paragrafos else ""
            sufixo += f"  [{', '.join(extras)}]"
            sufixo += f"  conf={no.confianca:.2f}"
            linhas.append("  " * (no.profundidade + 1) + f"{no.caminho} • {no.titulo}" + sufixo)
            for p in no.paragrafos[:max_paragrafos]:
                linhas.append("  " * (no.profundidade + 2) + f"· {p.texto[:70]}")
            for f in no.filhos:
                desenhar(f)

        for raiz in self.divisoes:
            desenhar(raiz)
        return "\n".join(linhas)
