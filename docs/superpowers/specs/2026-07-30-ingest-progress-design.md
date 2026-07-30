# Progresso visível na CLI

Data: 2026-07-30 · branch `feat/ingest-progress`

> Escrito primeiro só para `acervo ingest`; estendido no mesmo dia para o resto
> da CLI — ver "Extensão ao resto do projeto" no fim.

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

## Extensão ao resto do projeto

Três mudanças de projeto que a extensão obrigou:

1. **A porta saiu de `domain/ingestion/ports.py` para
   `shared/contracts/progress.py`.** `infrastructure/provisioning/lifecycle` e
   `acervo search` também reportam progresso e não são ingestão; `shared` é a
   camada importável por todas as outras.
2. **O `Live` do rich passou a ligar por etapa, não por comando.**
   `search --interactive` e `infra reset` chamam `input()` entre etapas, e uma
   região redesenhando disputa o cursor com o prompt. `RichProgress.is_live`
   expõe isso e um teste o fixa.
3. **`lifecycle` deixou de imprimir.** Cada função aceita
   `progress: ProgressReporter | None = None`; `_wait_ready` vira barra de
   3 serviços. Nada em `infrastructure` importa `rich`.

Onde ficou cada comando:

| Comando | O que mostra |
|---|---|
| `ingest` | 6 etapas; barra por fragmento em 4 (Qdrant) e 6 (conhecimento) |
| `enrich` | barra por janela de LLM (`Enrich` conta, o comando nomeia a etapa) |
| `consolidate` | barra sobre entidades + relações |
| `remove` | uma etapa por livro (4 deleções, não vale contar) |
| `search` | spinner ao carregar BGE-M3 e por pergunta; some antes das passagens |
| `list` | barra por livro (uma contagem no Qdrant + uma no Neo4j cada) |
| `discover` | spinner na chamada ao Gutendex |
| `parse` | spinner no download + parse |
| `infra` | etapas do `docker compose`, espera 3 serviços, provisionamento |

`python -m search` (wrapper legado em português) recebe o mesmo spinner.

Ainda fora de escopo, como antes: log em arquivo, flags `--quiet`/`--verbose`.
`infrastructure/logging/logger.py` continua sendo código morto e `loguru`
continua sem uso — nenhum dos dois foi tocado.

## Painel ao vivo e sub-etapas

Uma etapa por vez não bastava: quem roda quer ver o processo inteiro. O
renderer virou um painel persistente e a porta ganhou três métodos.

- `plan(labels)` — todas as etapas anunciadas antes da primeira abrir, para as
  pendentes aparecerem apagadas em vez de surgirem do nada.
- `detail(text)` — o que a etapa aberta faz agora. Transiente; `note` continua
  sendo o que fica.
- `paused()` — para o desenho enquanto quem chamou é dono do terminal. Passou a
  ser necessário porque o painel não para mais entre etapas: `input()` no
  `search --interactive` e os blocos de resultado indo para o stdout
  (`search`, `discover`) disputariam a tela com o redesenho no stderr.

Sub-etapas, por onde o detalhe vem:

| Onde | Detalhe |
|---|---|
| `FetchBook` | download do HTML, metadados Gutendex, parse (com tamanho do HTML) |
| `StoreVectors` | fragmento sendo codificado, janelas dele, total acumulado |
| `FragmentVectorRepository` | lote i/N e pontos enviados ao Qdrant |
| `StructureGraphRepository` | as 5 escritas do grafo, como barra de 5 |
| `ExtractEntities` | fragmento, palavras, idioma, entidades distintas até agora |
| `Enrich` | janela k/N, faixa de caminhos, entidades distintas até agora |
| `BgeM3` | qual modelo carrega, em qual device |

`ChunkBook` ficou de fora: é lógica pura em memória, termina antes de valer uma
linha.

## Barras do FlagEmbedding

`pre tokenize` e `Inference Embeddings` apareciam por cima do painel a cada
fragmento com 8+ janelas. Dentro do FlagEmbedding o parâmetro é
`disable=len(sentences) < batch_size`, hardcoded — não há flag para passar, e
`TQDM_DISABLE` perde para um `disable=` explícito. `_silence_flagembedding_bars`
troca `tqdm`/`trange` no módulo `encoder_only.m3` quando o modelo carrega.
Frágil de propósito e por escrito: se o FlagEmbedding renomear esse módulo, a
função vira no-op e as barras voltam — não quebra nada, só volta a poluir.
