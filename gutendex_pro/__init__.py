"""gutendex_pro — fetch e normalização de livros de domínio público (Gutendex + Project Gutenberg).

Duas formas de saída, chamáveis separadamente:
- `parsear_html`     → contrato V4 (pre_textual/capitulos/pos_textual, 4 níveis fixos);
- `parsear_html_v5`  → contrato V5 (lista única `divisoes[]` recursiva, papel/confiança por nó).
"""
from .cliente import GutendexClient
from .modelos import Livro
from .modelos_v5 import Divisao, LivroV5
from .parser import parsear_html, parsear_html_v5

__all__ = ["GutendexClient", "Livro", "LivroV5", "Divisao",
           "parsear_html", "parsear_html_v5"]
