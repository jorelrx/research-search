"""Cliente Gutendex: paginação da API, cache em disco (.cache_gutendex/), fallback ZIP→HTM."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from .html_util import extrair_html_do_zip
from .modelos import Autor, Livro
from .modelos_v5 import LivroV5
from .parser import (calcular_confianca, calcular_estatisticas, calcular_estatisticas_v5,
                     coletar_notas, coletar_notas_v5, parsear_html, parsear_html_v5)

API_URL = "https://gutendex.com/books"
ZIP_URL = "https://www.gutenberg.org/cache/epub/{id}/pg{id}-h.zip"
HTM_URL = "https://www.gutenberg.org/files/{id}/{id}-h/{id}-h.htm"
USER_AGENT = "gutendex-pro/4.0 (script de estudo; contato: seu-email@exemplo.com)"
TIMEOUT = 90


# ===========================================================================
# 9. Cliente
# ===========================================================================

class GutendexClient:
    def __init__(self, api_url: str = API_URL, cache_dir: Optional[str] = ".cache_gutendex",
                 timeout: int = TIMEOUT) -> None:
        self.api_url = api_url
        self.timeout = timeout
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.sessao = requests.Session()
        self.sessao.headers.update({"User-Agent": USER_AGENT})

    def _get_json(self, url: str, params: Optional[dict] = None) -> dict:
        resp = self.sessao.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def obter(self, referencia: Any, idioma: Optional[str] = None,
              com_conteudo: bool = True) -> Livro:
        """Aceita id (int/str numérica) ou termo de busca. Devolve o contrato V4."""
        return self._obter(referencia, self.montar_livro, idioma, com_conteudo)

    def obter_v5(self, referencia: Any, idioma: Optional[str] = None,
                 com_conteudo: bool = True) -> LivroV5:
        """Igual a `obter`, mas devolve o contrato V5 (`divisoes[]` recursivo)."""
        return self._obter(referencia, self.montar_livro_v5, idioma, com_conteudo)

    def _obter(self, referencia: Any, montar, idioma: Optional[str], com_conteudo: bool):
        if isinstance(referencia, int) or str(referencia).strip().isdigit():
            return montar(self._get_json(f"{self.api_url}/{int(referencia)}"), com_conteudo)
        dados = self._buscar_brutos(str(referencia), idioma=idioma, limite=1)
        if not dados:
            raise LookupError(f"nada encontrado para {referencia!r}")
        return montar(dados[0], com_conteudo)

    def _buscar_brutos(self, termo: str = "", idioma: Optional[str] = None,
                       topico: Optional[str] = None, limite: int = 5) -> List[dict]:
        params: Dict[str, Any] = {}
        if termo:
            params["search"] = termo
        if idioma:
            params["languages"] = idioma
        if topico:
            params["topic"] = topico
        brutos: List[dict] = []
        url: Optional[str] = self.api_url
        while url and len(brutos) < limite:
            dados = self._get_json(url, params=params if url == self.api_url else None)
            brutos.extend(dados.get("results", []))
            url = dados.get("next")
            params = {}
        return brutos[:limite]

    def buscar(self, termo: str = "", idioma: Optional[str] = None,
               topico: Optional[str] = None, limite: int = 5,
               com_conteudo: bool = True) -> List[Livro]:
        brutos = self._buscar_brutos(termo, idioma=idioma, topico=topico, limite=limite)
        return [self.montar_livro(d, com_conteudo) for d in brutos]

    def obter_html(self, livro_id: int, formatos: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
        cache = self.cache_dir / f"{livro_id}-h.html" if self.cache_dir else None
        if cache and cache.exists():
            return cache.read_text(encoding="utf-8"), f"cache://{cache}"
        tentativas: List[Tuple[str, bool]] = [(ZIP_URL.format(id=livro_id), True),
                                              (HTM_URL.format(id=livro_id), False)]
        for mime, url in (formatos or {}).items():
            if mime.lower().startswith("text/html"):
                tentativas.append((url, url.endswith(".zip")))
        erros: List[str] = []
        for url, eh_zip in tentativas:
            try:
                resp = self.sessao.get(url, timeout=self.timeout)
                resp.raise_for_status()
                html = extrair_html_do_zip(resp.content) if eh_zip else resp.text
                if cache:
                    cache.write_text(html, encoding="utf-8")
                return html, url
            except Exception as erro:                        # noqa: BLE001
                erros.append(f"{url} -> {erro}")
        raise RuntimeError("HTML indisponível:\n  " + "\n  ".join(erros))

    @staticmethod
    def _pessoa(d: dict) -> Autor:
        nome = (d.get("name") or "").strip()
        partes = [p.strip() for p in nome.split(",")]
        return Autor(nome=nome,
                     nome_normalizado=" ".join(reversed(partes)) if len(partes) == 2 else nome,
                     ano_nascimento=d.get("birth_year"), ano_morte=d.get("death_year"))

    def _novo(self, cls, dados: dict):
        """Instancia Livro/LivroV5 com os campos bibliográficos comuns da API."""
        formatos = dict(dados.get("formats") or {})
        titulo_bruto = (dados.get("title") or "").strip()
        titulo, _, subtitulo = titulo_bruto.partition(":")
        livro_id = dados.get("id", 0)
        return cls(
            id=livro_id, titulo=titulo.strip() or titulo_bruto, subtitulo=subtitulo.strip(),
            autores=[self._pessoa(a) for a in dados.get("authors", [])],
            tradutores=[self._pessoa(t) for t in dados.get("translators", [])],
            idiomas=dados.get("languages", []),
            assuntos=sorted(dados.get("subjects", [])),
            estantes=sorted(dados.get("bookshelves", [])),
            direitos="domínio público" if dados.get("copyright") is False else "verificar",
            downloads=dados.get("download_count", 0), formatos=formatos,
            url_gutenberg=f"https://www.gutenberg.org/ebooks/{livro_id}"), formatos

    def montar_livro(self, dados: dict, com_conteudo: bool = True) -> Livro:
        livro, formatos = self._novo(Livro, dados)
        if com_conteudo:
            html, url = self.obter_html(livro.id, formatos)
            r = parsear_html(html)
            for chave, valor in r["metadados"].items():
                if valor:
                    setattr(livro, chave, valor)
            livro.url_html = url
            livro.indice_original = r["indice_original"]
            livro.pre_textual = r["pre_textual"]
            livro.capitulos = r["capitulos"]
            livro.pos_textual = r["pos_textual"]
            livro.diagnostico = r["diagnostico"]
            livro.notas_rodape = coletar_notas(livro)
            livro.diagnostico.nos_sinteticos = sum(1 for n in livro.iter_nos() if n.sintetico)
            livro.diagnostico.confianca = calcular_confianca(livro.diagnostico)
            livro.estatisticas = calcular_estatisticas(livro)
        if not livro.editora:
            livro.editora = "Project Gutenberg (edição digital)"
        return livro

    def montar_livro_v5(self, dados: dict, com_conteudo: bool = True) -> LivroV5:
        livro, formatos = self._novo(LivroV5, dados)
        if com_conteudo:
            html, url = self.obter_html(livro.id, formatos)
            r = parsear_html_v5(html)
            for chave, valor in r["metadados"].items():
                if valor:
                    setattr(livro, chave, valor)
            livro.url_html = url
            livro.indice_original = r["indice_original"]
            livro.divisoes = r["divisoes"]
            livro.diagnostico = r["diagnostico"]     # confiança/sintéticos já vêm do parser V5
            livro.notas_rodape = coletar_notas_v5(livro)
            livro.estatisticas = calcular_estatisticas_v5(livro)
        if not livro.editora:
            livro.editora = "Project Gutenberg (edição digital)"
        return livro
