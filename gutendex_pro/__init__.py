"""gutendex_pro — fetch e normalização de livros de domínio público (Gutendex + Project Gutenberg)."""
from .cliente import GutendexClient
from .modelos import Livro
from .parser import parsear_html

__all__ = ["GutendexClient", "Livro", "parsear_html"]
