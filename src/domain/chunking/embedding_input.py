"""What the embedder sees for one retrieval window. Pure function, stdlib only.

A window is a slice from the middle of a chapter, and on its own it says
nothing about which book it came from. Prefixing the fragment's breadcrumb
gives the vector the documentary identity the prose omits — the deterministic
counterpart of contextual retrieval, with structural metadata standing in for
the generated summary this project has no LLM to produce.

Two callers must agree on this, or a measurement stops describing production:
`application.vector_store.StoreVectors` builds the real index, and
`tools/experiment_windows.py` builds the throwaway ones the window-size harness
compares against it.
"""
from __future__ import annotations

# Blank line rather than a separator character: the breadcrumb already carries
# its own ' › ' between segments, and a second kind of delimiter would only add
# a token that means nothing to the model.
_SEPARATOR = "\n\n"


def embedding_text(breadcrumb: str, window_text: str) -> str:
    """The window as the model receives it, prefixed by where it comes from.

    An empty breadcrumb yields the window untouched — a leading separator would
    be a token spent on the absence of context.
    """
    if not breadcrumb or not breadcrumb.strip():
        return window_text
    return f"{breadcrumb.strip()}{_SEPARATOR}{window_text}"
