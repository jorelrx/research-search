"""An LLM consumer of the acervo HTTP API.

Nothing here imports from `src/` — the agent speaks HTTP and nothing else,
which is the whole point: if it needed an import from `application/`, it
would not be using the API.
"""
