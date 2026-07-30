"""Use case: fragment windows -> LLM -> assertion[] (append-only). No retry, no backoff.

Ledger, not cache: every claim the model makes is recorded forever, signed
with who made it. An error in one window does not stop the others: the
window is left with status 'erro' in `enrichment_batch` and the following
ones continue.

**Not resumable.** Every call opens a new pass (a new row in `enrichment`)
and reprocesses the WHOLE book from scratch, including windows that already
succeeded in a previous pass — the state recorded in `enrichment_batch` is a
historical record, never read to decide what to skip. Rerunning after a
partial error costs the whole book again in tokens, and the previous pass's
assertions stay put (append-only). That is intentional for a ledger, but
`Consolidate` needs to know: see the note on aggregating by `(provider,
model)` in `domain.knowledge.consolidation`, which exists precisely so pass
repeats never become false corroboration.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from domain.knowledge.assertion import Assertion
from domain.knowledge.ports import AssertionRepository
from domain.llm.ports import CompletionModel
from shared.contracts.progress import NullProgress, ProgressReporter
from .consolidate import Consolidate
from .resolve_entity import ResolveEntity

_EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "mencoes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "nome": {"type": "string"},
                    "tipo": {"type": "string",
                             "enum": ["pessoa", "conceito", "lugar", "obra", "escola"]},
                    "origem_caminho": {"type": "string"},
                    "confianca": {"type": "number"},
                },
                "required": ["nome", "tipo", "origem_caminho", "confianca"],
                "additionalProperties": False,
            },
        },
        "relacoes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sujeito": {"type": "string"},
                    "verbo": {"type": "string",
                              "enum": ["DEFINE", "CRITICA", "CITA", "INFLUENCIA",
                                       "OPOE", "EXEMPLIFICA"]},
                    "objeto": {"type": "string"},
                    "origem_caminho": {"type": "string"},
                    "confianca": {"type": "number"},
                },
                "required": ["sujeito", "verbo", "objeto", "origem_caminho", "confianca"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["mencoes", "relacoes"],
    "additionalProperties": False,
}

_SYSTEM = (
    "Você extrai entidades e relações de um trecho de livro para um grafo de "
    "conhecimento filosófico/literário. Tipos de entidade: pessoa, conceito, lugar, "
    "obra, escola. Verbos de relação: DEFINE, CRITICA, CITA, INFLUENCIA, OPOE, "
    "EXEMPLIFICA. Toda menção e toda relação DEVEM apontar, em origem_caminho, "
    "exatamente um dos caminhos entre colchetes no texto que sustenta a afirmação — "
    "nunca invente um caminho que não apareça no texto. Se o trecho não sustenta "
    "nenhuma afirmação clara, devolva listas vazias. Responda só com o JSON do schema."
)


def _plan_windows(fragments: list[tuple[str, int, int, str]], token_budget: int
                   ) -> list[list[tuple[str, int, int, str]]]:
    """Contiguous, ~token_budget tokens (approximated as words * 1.3)."""
    windows: list[list[tuple[str, int, int, str]]] = []
    current: list[tuple[str, int, int, str]] = []
    tokens = 0
    for fragment in fragments:
        approx = int(fragment[2] * 1.3)
        if current and tokens + approx > token_budget:
            windows.append(current)
            current, tokens = [], 0
        current.append(fragment)
        tokens += approx
    if current:
        windows.append(current)
    return windows


def _message(window: list[tuple[str, int, int, str]], known: list[str]) -> str:
    body = "\n\n".join(f"[{path}] {text}" for path, _, _, text in window)
    if not known:
        return body
    header = ("Entidades já conhecidas neste livro (reuse o nome exato quando for "
               "a mesma entidade): " + ", ".join(sorted(known)[:30]) + "\n\n")
    return header + body


def _normalise_path(value: object) -> str:
    """`[2.f1]` -> `2.f1`.

    The prompt presents each fragment as `[path] text`, and the model copies
    the path WITH the brackets. Without stripping them here, every
    mention/relation was discarded by the validation against
    `valid_paths` (which holds the bare path) and the ledger stayed empty,
    silently.
    """
    return str(value or "").strip().strip("[]").strip()


@dataclass
class Enrich:
    completion_model: CompletionModel
    resolve_entity: ResolveEntity
    assertions: AssertionRepository
    consolidate: Consolidate
    provider: str
    model: str
    tier: float
    tier_label: str
    token_budget: int
    # Reports inside the stage its caller opened — never opens one itself.
    progress: ProgressReporter = field(default_factory=NullProgress)

    def __call__(self, book_id: int) -> dict:
        ok, failed, total_windows = 0, 0, 0

        fragments = self.assertions.fragments_with_order(book_id)
        windows = _plan_windows(fragments, self.token_budget)
        total_windows = len(windows)
        # Only the planner knows how many LLM calls this book costs.
        self.progress.set_total(total_windows)

        enrichment_id = self.assertions.start_pass(
            book_id, self.provider, self.model, self.tier, self.tier_label)

        for number, window in enumerate(windows, start=1):
            self.assertions.register_batch(enrichment_id, number, window[0][0], window[-1][0])

        cache: dict[str, str] = {}
        names_by_key: dict[str, str] = {}
        for number, window in enumerate(windows, start=1):
            self.progress.detail(
                f"{self.provider}:{self.model} · window {number}/{total_windows} · "
                f"{window[0][0]}…{window[-1][0]} · "
                f"{len(names_by_key)} distinct entities so far")
            try:
                # No per-window rollback: append-only ledger — whatever was
                # already saved before the error in this window stays saved.
                self._process_window(enrichment_id, book_id, number, window,
                                      cache, names_by_key)
                self.assertions.mark_batch(enrichment_id, number, "ok")
                ok += 1
            except Exception as error:                                 # noqa: BLE001
                self.assertions.mark_batch(enrichment_id, number, "error", str(error))
                failed += 1
            self.progress.advance()

        self.assertions.finish_pass(enrichment_id, ok, failed)

        if failed:
            self.progress.note(f"to retry (reprocesses the WHOLE book, in a new "
                                f"pass): acervo enrich {book_id}")

        self.consolidate([book_id])
        return {"book_id": book_id, "windows": total_windows, "ok": ok, "error": failed}

    def _process_window(self, enrichment_id: int, book_id: int, number: int,
                         window: list[tuple[str, int, int, str]],
                         cache: dict[str, str], names_by_key: dict[str, str]) -> None:
        valid_paths = {f[0] for f in window}
        known = list(names_by_key.values())
        result = self.completion_model.complete_structured(
            _SYSTEM, _message(window, known), _EXTRACTION_SCHEMA
        )

        for mention in result.get("mencoes", []):
            mention["origem_caminho"] = _normalise_path(mention.get("origem_caminho"))
            if mention["origem_caminho"] not in valid_paths:
                continue
            key = self.resolve_entity(mention["nome"], mention["tipo"], cache, names_by_key)
            if not key:
                continue
            self.assertions.save(enrichment_id, book_id, number, Assertion(
                type="mention", subject=key, predicate=None, object=None,
                source_path=mention["origem_caminho"],
                confidence=float(mention["confianca"]),
                weight=self.tier * float(mention["confianca"]), content=mention,
            ))

        for relation in result.get("relacoes", []):
            relation["origem_caminho"] = _normalise_path(relation.get("origem_caminho"))
            if relation["origem_caminho"] not in valid_paths:
                continue
            subject_key = self.resolve_entity(relation["sujeito"], "conceito", cache, names_by_key)
            object_key = self.resolve_entity(relation["objeto"], "conceito", cache, names_by_key)
            if not subject_key or not object_key:
                continue
            # ensures both endpoints also become an Entity node at
            # consolidation (same shape as real mentions, with
            # origem_caminho/confianca, so consolidation and future
            # consumers treat both cases the same)
            self.assertions.save(enrichment_id, book_id, number, Assertion(
                type="mention", subject=subject_key, predicate=None, object=None,
                source_path=relation["origem_caminho"],
                confidence=float(relation["confianca"]),
                weight=self.tier * float(relation["confianca"]),
                content={"nome": relation["sujeito"], "tipo": "conceito",
                          "origem_caminho": relation["origem_caminho"],
                          "confianca": relation["confianca"]},
            ))
            self.assertions.save(enrichment_id, book_id, number, Assertion(
                type="mention", subject=object_key, predicate=None, object=None,
                source_path=relation["origem_caminho"],
                confidence=float(relation["confianca"]),
                weight=self.tier * float(relation["confianca"]),
                content={"nome": relation["objeto"], "tipo": "conceito",
                          "origem_caminho": relation["origem_caminho"],
                          "confianca": relation["confianca"]},
            ))
            self.assertions.save(enrichment_id, book_id, number, Assertion(
                type="relation", subject=subject_key, predicate=relation["verbo"],
                object=object_key, source_path=relation["origem_caminho"],
                confidence=float(relation["confianca"]),
                weight=self.tier * float(relation["confianca"]), content=relation,
            ))
