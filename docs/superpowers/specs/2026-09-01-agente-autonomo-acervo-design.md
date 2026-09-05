# Agente autônomo do acervo — design

**Data:** 2026-09-01
**Estado:** aprovado, aguardando plano de implementação
**Worktree:** `.claude/worktrees/teste-geral`, branch `worktree-teste-geral`, base `bdd3d22` (`origin/main`)

## 1. O que está sendo testado

Se uma LLM local consegue dirigir sozinha a API do acervo e gerenciar o ciclo
inteiro de aprimoramento da base de conhecimento — gerar o próprio currículo de
perguntas, descobrir livros, ingerir, verificar que a ingestão de fato fechou a
lacuna, e remover o que entrou ruim — num nicho de **filosofia e desenvolvimento
pessoal**, em **vários idiomas**, rodando continuamente até o usuário encerrar.

O que se mede não é a qualidade da busca (isso é o `tools/evaluate.py`), e sim se
a autonomia se sustenta: o agente converge para uma base melhor, ou gira em
falso?

### Não-objetivos

- Não é um recurso de produto. É um teste, mas com código versionado e testado.
- Não muda nada em `src/`. O acervo continua sem LLM nenhuma; a LLM é
  **consumidora** da API, do lado de fora.
- Não substitui o gabarito nem o harness de avaliação.

## 2. Modelo e runtime

`qwen3.8-9b-distill` servido pelo **LM Studio** em `http://localhost:1234/v1`,
endpoint OpenAI-compatible. Sondado em 2026-09-01: devolve `finish_reason:
"tool_calls"` com argumentos JSON válidos no primeiro turno, e separa o
raciocínio em `reasoning_content`.

Cliente: SDK `openai` apontado para esse `base_url`. Nenhum provedor remoto é
chamado; o teste roda inteiramente na máquina.

## 3. Infraestrutura: dois acervos lado a lado

O acervo do repositório principal (20 livros ingeridos, base do gabarito) **não
pode ser destruído**. O worktree sobe os próprios bancos, zerados, com nomes,
portas e bind mounts próprios.

| | principal | worktree |
|---|---|---|
| containers | `acervo-postgres` / `acervo-qdrant` | `acervo-teste-postgres` / `acervo-teste-qdrant` |
| Postgres | 5432 | **5433** |
| Qdrant | 6333 | **6334** |
| bind mount | `C:\dev\research\dados\` | `<worktree>\dados\` |
| API | `127.0.0.1:8000` | `127.0.0.1:8001` |

`.env` do worktree:

```
POSTGRES_DSN=postgresql://acervo:acervo@localhost:5433/acervo
QDRANT_URL=http://localhost:6334
MODELS_DIR=C:/dev/research/dados/modelos
```

`MODELS_DIR` aponta para o cache do repositório principal de propósito: o BGE-M3
são ~2GB e o Windows não faz symlink no cache do `huggingface_hub`, então sem
isso o worktree baixa uma segunda cópia.

Os dois acervos rodam simultaneamente. Nenhum comando deste design toca em
`acervo infra reset` do repositório principal.

## 4. Fronteiras

`tools/agent/` — fora das quatro camadas, como `tools/evaluate.py`. O agente
conhece **apenas HTTP**; nunca importa de `src/`. Essa é a fronteira que torna o
teste honesto: se o agente precisasse de um import de `application/`, ele não
estaria usando a API.

| módulo | responsabilidade | depende de |
|---|---|---|
| `acervo.py` | cliente HTTP da API | stdlib |
| `llm.py` | chat com o LM Studio, loop de tool call, timeout, retry | `openai` |
| `toolbox.py` | schemas das tools e execução com invariantes | `acervo.py`, `state.py` |
| `state.py` | estado durável em SQLite | stdlib |
| `episode.py` | monta o digest, roda um episódio, grava o resultado | os acima |
| `__main__.py` | daemon, sinal de parada, subcomando `report` | `episode.py` |

`acervo.py` parte do `agent_client.py` do commit `d0888a2` (98 linhas, stdlib
pura, já cobre `search`, `search_books`, `search_divisions`, `discover`,
`list_books`, `get_book`, `get_fragment`, `ingest`, `get_job`) e acrescenta
`parse_book`, `reindex`, `delete_book`, `list_jobs`. O `BASE` vira parâmetro em
vez de constante, para apontar a 8001.

`openai` entra em `requirements.txt`. Não viola a regra de dependências:
`tests/test_dependency_rule.py` proíbe terceiros dentro de `domain/`, e
`tests/test_stores.py` guarda `src/` inteiro — `tools/` está fora dos dois.

## 5. Superfície de tools e invariantes

Catorze tools. Os invariantes vivem em `toolbox.py`, em Python — **nunca em
prompt**. Um modelo de 9B derivando produz um erro de ferramenta que ele lê e
corrige, não uma escrita indevida no acervo.

| tool | invariante |
|---|---|
| `search(q, ...)` | leitura livre. 503 chega como erro nomeado, não como "nada encontrado" |
| `search_books(q)` | leitura livre |
| `search_divisions(q)` | leitura livre |
| `list_books()` | leitura livre |
| `get_book(id)` | leitura livre |
| `get_fragment(id, path, radius)` | leitura livre |
| `discover(q)` | ids retornados entram na `allowlist` da sessão. Candidatos cujo HTML já está em `.cache_gutendex/` vêm marcados `cached` e ordenados na frente |
| `parse_book(id)` | só id da `allowlist`. Dry-run: devolve `text_coverage` **antes** de ingerir |
| `ingest(id, reingest)` | id **tem que** estar na `allowlist`, e o livro **não** pode já estar no acervo. Id alucinado vira erro de tool, não requisição |
| `reindex(id)` | só livro que o agente ingeriu |
| `delete_book(id)` | só livro que o agente ingeriu **e** que reprovou: coverage abaixo do portão, ou `dense` em `DEAD`/`corrupt` no `GET /books/{id}` |
| `job_status(id)` | leitura livre |
| `record(question, language, verdict, note)` | grava currículo e veredito no `state.db`. Um **segundo** veredito sobre a mesma pergunta é recusado enquanto um job de ingest/reindex do próprio agente não terminou |
| `end_episode(note)` | recusado enquanto a pergunta do episódio não for `answered` nem esgotar 10 ciclos de ingestão. Fecha o episódio e escreve a nota que semeia o próximo |

O ciclo de vida do episódio mudou em 2026-09-05: um episódio é **uma pergunta
levada até o fim**. Ver
`docs/superpowers/specs/2026-09-05-episodio-por-pergunta-design.md`.

Duas consequências de desenho que importam:

- `ingest` devolve 202 e um `job_id`. A tool retorna esse id e **para** — esperar
  é decisão do agente, via `job_status`. O loop não espera por ele.
- `parse_book` existir antes de `ingest` é o que permite rejeitar um livro ruim
  sem sujar o acervo primeiro. O portão de coverage da API recusaria a ingestão
  de qualquer forma, mas aí o agente já teria gasto a decisão; com o dry-run ele
  **vê** o número e escolhe.

## 6. Estado durável

SQLite em `dados/agent/state.db`. Só o agente escreve, sempre via tools.

| tabela | colunas |
|---|---|
| `question` | `id`, `text`, `language`, `kind`, `created_at` |
| `probe` | `id`, `question_id`, `at`, `top1_book`, `top1_path`, `verdict`, `note` |
| `book` | `id`, `title`, `discovered_by`, `parsed_coverage`, `ingested_at`, `verdict`, `removed_at` |
| `allowlist` | `book_id`, `query`, `discovered_at` |
| `decision` | `id`, `episode_id`, `at`, `tool`, `args_json`, `result_summary` |
| `episode` | `id`, `started_at`, `ended_at`, `cycles`, `closing_note` |

`question.kind` é texto livre escrito pelo agente — o rótulo que ele mesmo dá ao
tipo de pergunta. Deliberadamente **não** é o enum do gabarito
(`phrase`, `rare_term`, …): aquele descreve como a pergunta foi construída a
partir do corpus, e aqui o corpus ainda não existe quando a pergunta é escrita.

`probe.verdict` ∈ `answered` | `weak` | `empty` — é o **julgamento do agente**
sobre a própria busca, não uma métrica calculada. É o que fecha o ciclo de
verificação: ingeriu, re-buscou a mesma pergunta, e disse se fechou.

`decision` é o que responde depois "ele gerenciou mesmo, ou girou em falso?".
Sem essa tabela um loop de dois dias não deixa nada legível.

## 7. Ciclo episódico

Um episódio é uma **conversa nova** com o modelo, semeada por um digest de
tamanho fixo montado de `state.db`:

- contagens: livros ingeridos, perguntas abertas e fechadas, cobertura por idioma
- as 10 perguntas mais antigas ainda sem `verdict: answered`, com o último
  veredito de cada
- as últimas 10 linhas de `decision`, resumidas
- o `closing_note` do episódio anterior

O `closing_note` é a continuidade: o agente conversa com ele mesmo entre
episódios. Como cada episódio parte de um digest de tamanho fixo, o contexto
nunca cresce, e o loop roda dias num modelo de 9B sem estourar a janela.

Um episódio fecha quando o agente chama `end_episode(note)` ou ao bater o teto de
**40 tool calls**.

## 8. Parada e erro

**Parada** — quem encerra é o usuário: `Ctrl+C` (SIGINT) ou criar o arquivo
`dados/agent/STOP`. Nos dois casos o daemon termina a tool call em andamento,
fecha o episódio com nota, e grava o `job_id` de qualquer ingestão ainda rodando.
A próxima subida retoma o polling desse job. Ingestão nunca é morta no meio — o
`DELETE /jobs/{id}` existe, mas parar o agente não é motivo para cancelar
trabalho já pago.

| falha | resposta |
|---|---|
| LM Studio fora ou em timeout | backoff exponencial no daemon; não queima ciclo |
| `/search` devolve 503 | erro nomeado ao agente (acervo doente ≠ lacuna de cobertura). Três seguidos pausam o loop e viram retry lento |
| job `failed` | o agente vê o estado e decide: reindex, delete, ou desistir |
| argumentos malformados do modelo | validação contra o schema devolve a mensagem de erro ao modelo. Três seguidos fecham o episódio |

A distinção 503-vs-vazio é a única que o agente não conseguiria fazer sozinho: as
duas situações têm o mesmo `passages: []`. A API já as separa no handler; o
`toolbox` só precisa não achatar de volta.

## 9. Testes

- **Unitário, sem rede** — invariantes do `toolbox`, com cliente de acervo falso:
  `ingest` de id fora da `allowlist` recusa; `delete_book` de livro que o agente
  não ingeriu recusa; `delete_book` de livro **saudável** recusa.
- **Unitário** — round-trip do `state.py` e montagem do digest.
- **Unitário** — parsing de tool call contra uma fixture: a resposta real do LM
  Studio gravada na sondagem de 2026-09-01.
- **Integração, opt-in** — um episódio contra a API viva do worktree, com LLM
  stub tocando uma sequência roteirizada de tool calls.

Nenhum teste chama o LM Studio.

## 10. Relatório

`python -m tools.agent report` — livros ingeridos e removidos, tamanho do
currículo, taxa de perguntas com `verdict: answered`, recorte por idioma, e
contagem de decisões por tool. É o que transforma o teste em resposta em vez de
log.

## 11. Documentação a atualizar

`CLAUDE.md` afirma "**No LLM is involved anywhere**". A afirmação continua
verdadeira para o acervo e precisa continuar sendo lida assim — mas passa a
existir um consumidor LLM em `tools/agent/`. A frase ganha a distinção explícita
entre o acervo (sem LLM) e os consumidores (um deles, agora, com).
