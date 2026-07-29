"""Exceptions shared across layers."""
from __future__ import annotations


class AcervoError(Exception):
    """Base for every error this system raises on purpose."""


class InsufficientCoverage(AcervoError):
    """The parser lost too much content — the book does not enter the acervo."""


class SourceNotFound(AcervoError):
    """No book matched the given id or search term."""
