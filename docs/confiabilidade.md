# Confiabilidade e verificação

O núcleo do Acervo não usa LLM no caminho de leitura: a busca nunca chama
modelo. A LLM só entra em jobs, na anotação (etapa `7/7 annotate` da
ingestão, não fatal, e `POST /books/{id}/annotate`), e só grava o que tem
citação literal conferida por código. O agente em
`tools/agent/` é um consumidor opcional com modelo local, fora desse núcleo.

## Substituição e retomada

`reingest=true` prepara o livro e seus fragmentos antes de escrever. A etapa de
Postgres substitui livro, catálogo, estrutura, fragmentos, notas e marcador de
retomada na mesma transação. Uma falha na preparação ou nessa transação preserva
o texto anterior. Uma substituição sem fragmentos indexáveis é recusada.

Aceitar baixa cobertura exige `allow_low_coverage=true`, independentemente de
`reingest`. Jobs antigos contendo apenas `reingest=true` voltam a respeitar o
limite de cobertura. Essa separação é uma mudança intencional do contrato.

A versão de fragmentação inclui `FRAGMENT_TARGET`, `FRAGMENT_CEILING`,
`FRAGMENT_MINIMUM`, `WINDOW_TARGET` e `WINDOW_OVERLAP_SENTENCES`. Na próxima
ingestão solicitada, a versão antiga não será considerada concluída para a nova
política. Nenhuma reingestão é disparada automaticamente na inicialização.

O fingerprint dos vetores inclui as entradas reais enviadas ao modelo, sua
identidade configurada e os metadados pesquisáveis. Contagem, geração e índices
das janelas precisam conferir para haver reutilização. Pontos antigos sem
fingerprint serão recodificados na próxima ingestão solicitada; não é necessário
resetar bancos ou alterar o schema. Substituir pesos sob o mesmo identificador
do modelo exige reindexação explícita.

Postgres e Qdrant continuam com consistência eventual. Uma falha após o commit
textual pode deixar vetores pendentes; consulte o job e retome a ingestão. Esta
mudança não implementa uma troca atômica entre os dois bancos nem garante uma
versão anterior consultável durante toda a reconstrução vetorial.

## Busca

`STRATEGY_TIMEOUT` limita a espera conjunta pelas estratégias. Resultados rápidos
continuam disponíveis quando outra estratégia atrasa. O executor é compartilhado
e limitado a oito tarefas admitidas (executando ou aguardando). Sem capacidade,
a estratégia retorna vazia com aviso; novas buscas não acumulam tarefas na fila.
Uma tarefa que só começa após o prazo é descartada antes de consultar o banco.
Qdrant recebe timeout por consulta e Postgres usa `statement_timeout` local à
transação. Uma chamada já em execução termina no limite do próprio adaptador.
Esse prazo não inclui carregar modelos, gerar embeddings, hidratar ou reranquear.

`notes=true` expõe as notas citadas nas três primeiras passagens. O valor padrão
é `false`; a expansão mantém o limite atual de top-3, sem ampliar consultas.

## Testes e avaliação

```bash
python -m pytest -q                 # isolados; live excluídos por padrão
python tools/snapshot.py            # manifesto de referências históricas
python -m pytest -m live            # serviços reais, em instância de teste
```

Em 15/11/2026 foram recuperados, sem regeneração, os gabaritos e 17 snapshots
do pai do commit `0393798`. `tests/snapshots/manifest.json` delimita o corpus de
regressão: baixar outro HTML não aprova uma nova referência. `--ids` permite uma
verificação específica; `--update` continua reservado a mudanças intencionais e
atualiza o manifesto. Uma referência ou HTML necessário ausente causa falha.

O carregador acusa diretório de gabarito ausente. Avaliação, verificação e
experimento de janelas recusam conjuntos sem perguntas antes de consultar bancos
ou carregar modelos. Um diretório vazio continua utilizável pelos utilitários
de autoria que não executam avaliações.

O cache de rankings considera conteúdo e metadados dos fragmentos, estado de
ingestão, configuração e código em `src/`. Mudanças invalidam a captura anterior.
`--refresh` ainda é necessário após alterações externas no índice ou troca de
pesos sob o mesmo identificador, que o fingerprint textual não consegue observar.

As dependências são declaradas em `pyproject.toml`, com extras `test` e `agent`.
Isso remove listas divergentes; não constitui um lock completo de dependências
transitivas. A rotina de CI executa testes isolados e os snapshots publicados.

## Verificação em 15/11/2026

- Suíte isolada completa: **873 passaram**, **62 testes live excluídos**.
- Qdrant em memória: reuso, mudança de texto/modelo e exclusão paginada validados
  pelo adaptador real, sem acessar o servidor ou os dados do acervo.
- **17 snapshots conferem**; os 38 arquivos históricos recuperados (gabaritos e
  snapshots) são idênticos byte a byte ao conteúdo no Git antes de `0393798`.
- Gabarito recuperado: 233 perguntas em 20 livros. Isso comprova restauração e
  formato; seus anchors não foram revalidados contra os bancos atuais.
- Pacote wheel construído com `schema.sql` incluído; `git diff --check` limpo.
- Revisão independente concluída; o problema encontrado de fila ilimitada foi
  corrigido e coberto por regressão.

Nenhuma ingestão, reindexação ou alteração de schema foi executada no acervo
real. Testes com serviços reais, benchmarks de recuperação e execução remota
no CI permanecem fora desta verificação local.
