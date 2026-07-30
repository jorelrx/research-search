# Progresso visível no `acervo ingest`

Data: 2026-07-30 · branch `feat/ingest-progress`

## Problema

`IngestBook` imprime uma linha por etapa (`1/6 …` a `6/6 …`) via
`report: Callable[[str], None] = print`. As duas etapas caras — 4 (vetorização
BGE-M3) e 6 (extração de conhecimento spaCy+GLiNER+GLiREL) — rodam por minutos
sem nenhum sinal: quem chama `acervo ingest` não sabe se o processo avançou,
travou ou vai demorar mais dez minutos. `infrastructure/logging/logger.py`
existe mas é código morto (ninguém chama `get_logger`), e `loguru` está no
`requirements.txt` sem nenhum uso.

## Escopo

Dentro:

- barra de progresso por fragmento nas etapas 4 e 6;
- as 6 etapas do `ingest` renderizadas por `rich`, com sumário por etapa.

Fora (decidido explicitamente, não é omissão):

- log persistido em arquivo;
- medição de tempo por etapa;
- flags `--quiet` / `--verbose`;
- barra externa "livro 2/3" quando há vários IDs;
- progresso em `enrich` e `consolidate`.

O `logger.py` morto e o `loguru` não usado ficam como estão — mexer neles é
outro assunto.

## Contrato

`application/` não pode importar `rich` (regra de dependência, verificada por
`tests/test_dependency_rule.py`). A porta nova mora em
`domain/ingestion/ports.py` (o pacote hoje só tem `ingestion_stage.py`):

```python
class ProgressReporter(Protocol):
    def begin_stage(self, label: str, total: int | None = None) -> None: ...
    def set_total(self, total: int) -> None: ...
    def advance(self, amount: int = 1) -> None: ...
    def end_stage(self, summary: str = "") -> None: ...
    def note(self, text: str) -> None: ...
```

`set_total` existe porque `ExtractEntities` só descobre quantos fragmentos vai
processar depois de chamar `assertions.fragments_for_book(book_id)` — quem abre
a etapa 6 (`IngestBook`) não sabe o total de antemão. Sem ele, a etapa 6 seria
um spinner sem porcentagem nem tempo restante.

`NullProgress` (todos os métodos no-op) fica em `domain/ingestion/progress.py` e
é o default de todo campo `progress`, para que testes e chamadas fora da CLI não
precisem passar nada.

## Responsabilidades

- **`IngestBook` é o dono do ciclo de vida das etapas.** Chama `begin_stage` /
  `end_stage` para as 6, porque é o único que conhece a numeração `n/6`. As
  chamadas atuais a `self.report(...)` viram `begin_stage` / `note` /
  `end_stage`; o campo `report` sai.
- **`StoreVectors` e `ExtractEntities` recebem o mesmo `progress` e só chamam
  `set_total()` + `advance()`.** Nunca abrem nem fecham etapa — continuam
  utilizáveis fora do `ingest`, com `NullProgress` por default. A linha
  `self.report("    free knowledge …")` de `ExtractEntities` sai; o campo
  `report` sai junto.
- Os sumários vêm do valor de retorno que já existe: `StoreVectors` devolve o
  número de pontos, `ExtractEntities` devolve `{fragments, ok, error}`.

### Ressalva conhecida na etapa 4

`StoreVectors` codifica fragmento a fragmento num laço, mas `upsert_fragments`
é uma única chamada batelada no fim. A barra avança durante a codificação,
chega a 100% e fica parada durante o upload para o Qdrant. Aceito: a
codificação BGE-M3 domina o tempo da etapa. Nenhuma API foi inventada para
cobrir esse intervalo.

## Renderização

`presentation/progress/rich_reporter.py` — renderização de terminal é
`presentation`, mesma camada de `formatters/console.py`. `Console(stderr=True)`,
para não sujar o stdout. Quando `console.is_terminal` é falso (saída
redirecionada, CI), o reporter imprime uma linha simples por etapa em vez de
redesenhar barras.

`RichProgress` expõe `__enter__` / `__exit__` — fora do `Protocol`, é detalhe de
`presentation` — para que a região `Live` do rich feche antes de um traceback
subir. `commands/ingest.py` envolve o laço de livros:

```python
with RichProgress() as progress:
    container = build(progress=progress)
    for book_id in args.ids:
        ...
```

`build()` ganha `progress: ProgressReporter | None = None`, default
`NullProgress`. Nenhum outro comando muda.

`rich` entra no `requirements.txt`.

## Testes

- `tests/test_progress.py`: `NullProgress` aceita a sequência inteira sem
  efeito; um reporter espião registra a ordem das chamadas de um `IngestBook`
  com adaptadores falsos (6 `begin_stage`, 6 `end_stage`, `advance` por
  fragmento nas etapas 4 e 6); `set_total` chamado pela etapa 6.
- `tests/test_dependency_rule.py` já cobre o resto: pega automaticamente
  qualquer `import rich` que vaze para `domain/` ou `application/`.
