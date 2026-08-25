"""What a book looks like to the embedder.

The fragment-level twin of this module is `domain/chunking/embedding_input.py`,
which prefixes a window with its breadcrumb. Here there is no text to prefix:
the book itself is only ever seen as its catalogue entry, so the entry has to
carry everything a question might reach for.

The author's name is part of the embedded text deliberately. It is the reason
`/books/search?q=plato` returns The Republic without anyone passing an author
filter — the name is inside the vector, not merely beside it in a payload.
"""
from __future__ import annotations


def book_embedding_text(title: str, subtitle: str, authors: list[str],
                        subjects: list[str]) -> str:
    """Title (with subtitle), authors, subjects — one line each, in that order.

    Empty parts are dropped rather than emitted blank: a dangling separator
    with nothing after it is noise the embedder would have to interpret.
    """
    lines: list[str] = []

    heading = title.strip()
    if subtitle.strip():
        heading = f"{heading}: {subtitle.strip()}" if heading else subtitle.strip()
    if heading:
        lines.append(heading)

    names = [name.strip() for name in authors if name and name.strip()]
    if names:
        lines.append(", ".join(names))

    topics = [subject.strip() for subject in subjects if subject and subject.strip()]
    if topics:
        lines.append("; ".join(topics))

    return "\n".join(lines)
