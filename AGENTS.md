# AGENTS.md

## Projeto

O **Acervo semântico** baixa livros do Gutendex/Project Gutenberg, normaliza seu
HTML, fragmenta o texto e oferece recuperação pela API `acervo-api`.
Postgres é a fonte de verdade textual; Qdrant guarda vetores densos e esparsos.
O núcleo de ingestão e busca não usa LLM. `tools/agent/` é um consumidor opcional
com modelo local via LM Studio, separado do núcleo.

A CLI `acervo` cuida apenas de `infra {start|stop|status|reset}`. Operações do
acervo usam HTTP; não adicionar novamente comandos de ingestão/busca à CLI.
O estado corrente e os detalhes operacionais estão em `CLAUDE.md`,
`docs/COMANDOS.md`, `docs/COMO_USAR.md` e `docs/confiabilidade.md`.

## Arquitetura e convenções

- `src/domain/`: contratos, funções puras e portas `Protocol`; somente stdlib.
- `src/application/`: casos de uso; importa domínio e `shared`, nunca infraestrutura
  ou apresentação. Bibliotecas externas de persistência/HTTP/ML ficam nos adaptadores.
- `src/infrastructure/`: implementações concretas das portas, parsing, bancos,
  modelos, configuração e provisionamento.
- `src/presentation/`: API, CLI e formatação. `presentation/container.py` é o
  composition root dos casos de uso; não voltar a usar o caminho antigo
  `presentation/cli/container.py`.
- `src/shared/`: contratos transversais, exceções e utilitários; não importa camadas.

Ler o `ports.py` do conceito antes de alterar um adaptador. Respeitar
`tests/test_dependency_rule.py` e `tests/test_port_conformance.py`.
Identificadores, comentários, docstrings e help da CLI em inglês; documentação
em prosa em português. Dependências apenas em `pyproject.toml`;
`requirements.txt` referencia seus extras, sem manter outra lista.

## Comandos

```bash
pip install -r requirements.txt
acervo infra status
acervo-api
python -m pytest -q
python tools/snapshot.py
```

Exemplos HTTP: `GET /discover?q=plato`, `POST /books/11/ingest`,
`GET /jobs/{id}`, `GET /search?q=justice`, `DELETE /books/{id}`.
A API usa `127.0.0.1:8000` por padrão e não tem autenticação.

## Integridade e persistência

O schema relacional atual é `5.0`. Os serviços estão fixados em
`postgres:18.6` e `qdrant/qdrant:v1.19.0`; conferir sempre `docker-compose.yml`.
Os dados usam bind mounts em `dados/postgres` e `dados/qdrant`.
Não executar reset, remoção ou reindexação do acervo real como parte de testes.
Mudança de versão de schema é recusada pelo provisionamento; reset apaga dados
outrora persistidos e não substitui uma migração em ambientes que precisam preservá-los.

A ingestão tem cinco etapas: fetch/parse, fragmentação, texto para Postgres,
vetores para Qdrant, vetor de catálogo. O caso de uso é dono de `begin_stage` /
`end_stage`; operações internas só contam via `set_total` / `advance`.
`NullProgress` é o padrão; `rich` e transporte HTTP ficam na apresentação.

- Preparar os fragmentos antes de substituir o texto. Livro, catálogo, estrutura,
  fragmentos, notas e estado textual pertencem à mesma unidade de trabalho.
- `reingest=true` força substituição/recodificação, sem excluir previamente o livro
  e sem ignorar cobertura. `allow_low_coverage=true` é a opção independente para
  aceitar cobertura abaixo de `MIN_COVERAGE` (0.90 por padrão).
- A identidade da ingestão inclui a política de fragmentação e de janelas.
- Nunca reutilizar vetores apenas por contagem: verificar fingerprint das entradas,
  modelo e metadados, além de índices contíguos das janelas.
- Pontos legados sem fingerprint são recodificados na próxima ingestão solicitada.
  Vetores densos zerados são erro; não interpretar contagem de pontos como saúde.
- Postgres e Qdrant têm consistência eventual. Uma falha vetorial depois do commit
  textual não desfaz o texto; manter o estado apto à retomada.
- A busca só lê o acervo; sua única escrita permitida é o log de perguntas sem resposta.

## Testes e avaliação

`python -m pytest` exclui `live` por padrão. Marcar explicitamente testes que
usam bancos, API real ou modelos reais, inclusive verificações só de leitura.
Nunca sondar serviços durante a coleta dos testes. Os testes isolados usam
colaboradores simulados e não devem abrir conexões em background.
`python -m pytest -m live` seleciona integração: usar uma instância de teste,
pois há testes que gravam e removem registros.

O parser preserva a hierarquia posicional e registra inferências nos diagnósticos.
Antes/depois de heurísticas, comparar snapshots offline. O corpus publicado fica
em `tests/snapshots/manifest.json`; referências ausentes devem falhar. Só usar
`tools/snapshot.py --update` em mudanças intencionais, após revisar o diff.

Os gabaritos ficam em `tests/gold/books/<id>.json`, lidos exclusivamente por
`tools/gold.py`. Não inventar literais: copiar do corpus e verificar os anchors.
Avaliações exigem pelo menos uma pergunta; arquivos recuperados do histórico
não comprovam, por si, que os anchors ainda correspondem aos bancos atuais.

```bash
python tools/verify_gold.py
python tools/evaluate.py --refresh
python tools/experiment_windows.py
```

Esses três comandos exigem serviços e corpus reais. O último usa coleções
isoladas. Não publicar métricas sem executar o harness pertinente. O cache de
rankings considera conteúdo, ingestão, configuração e código; alterações externas
no índice ou nos pesos exigem `--refresh`.

## Graphify

Quando o usuário digitar `/graphify`, ler a skill instalada antes de qualquer
operação desse fluxo. Reutilizar um grafo existente quando adequado; não tratar
arestas inferidas como prova de comportamento do código.
