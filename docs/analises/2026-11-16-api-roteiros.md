# Análise do Acervo como cliente de pesquisa para roteiros

Data: 16/11/2026. API consultada: `http://127.0.0.1:8000`.

## Conclusão

O projeto já recupera material útil para roteiros de filosofia e desenvolvimento pessoal. A busca em português encontrou passagens pertinentes em inglês, e a combinação de busca temática, consulta literal e leitura do fragmento completo permite montar uma pesquisa verificável.

O principal investimento deve ser na confiabilidade das evidências e na organização da pesquisa. Hoje, uma lista de resultados pode conter material alheio à pergunta, comentários atribuídos ao autor da obra e recortes sem contexto suficiente. Entregar esses resultados diretamente a um redator aumenta o risco de produzir um roteiro convincente com atribuições incorretas.

Recomendo preservar o núcleo determinístico e construir um consumidor de pesquisa e redação separado. Esse consumidor deve produzir um dossiê com fontes verificadas antes de escrever o roteiro.

## Escopo e limites da verificação

- Inspeção da arquitetura, contratos, busca, fragmentação, persistência, API e consumidor em `tools/agent/`.
- 31 chamadas HTTP GET registradas no arquivo de evidências, incluindo 17 buscas de passagens. Também houve consultas exploratórias anteriores; a primeira consulta com reranqueamento foi registrada como observação resumida.
- Nenhuma ingestão, exclusão, reindexação, alteração de schema ou reinicialização de serviço foi executada. Buscas vazias podem escrever no log de perguntas sem resposta, conforme o contrato existente da API.
- Nenhum arquivo de implementação foi alterado. As alterações que já existiam no checkout foram preservadas.
- Esta é uma investigação exploratória. Não executei o harness de avaliação, não medi precisão/recall e não validei os anchors dos gabaritos contra os bancos atuais.

Evidências: [respostas HTTP e verificações locais](2026-11-16-api-roteiros-evidencias.jsonl).

## O que existe hoje

O catálogo retornou 39 livros, todos com `stage=completed` e amostra densa `ok`. Isso comprova o estado informado por amostragem, não a integridade integral dos vetores.

Há 30 livros com inglês, cinco com alemão e cinco com chinês; um livro tem dois idiomas. Nenhuma obra do catálogo está marcada como português.

A arquitetura tem fundamentos adequados:

- Postgres mantém o texto e sua estrutura; Qdrant recupera candidatos densos e esparsos.
- A fusão RRF combina rankings; o reranqueamento é opcional.
- As unidades de armazenamento e de embedding são separadas, permitindo recuperar uma janela e ler o fragmento maior.
- Existem endpoints para catálogo, capítulos, busca temática, listagem e leitura por citação.
- O núcleo não depende de uma LLM. O agente atual é um consumidor externo voltado à expansão do acervo, não à produção editorial.

## Resultados observados

| Experimento | Resultado | Implicação para o roteiro |
|---|---|---|
| Perguntar como criar hábitos e vencer a procrastinação | Os quatro primeiros resultados vieram do capítulo `HABIT` de William James, livro 57628 | Há material útil para um episódio sobre hábitos |
| Fazer uma pergunta sobre resultados do algoritmo do YouTube em 2026 | Retornou cinco passagens, sem avisos; a primeira foi um índice de Darwin, `36520:4.11.f1` | Resultados não comprovam cobertura nem sustentação da pergunta |
| Comparar Nietzsche e taoismo em uma consulta | Quatro dos oito resultados vieram de Mencken; outro era comentário editorial em uma edição de Nietzsche | Comparações precisam de pesquisas separadas e controle de atribuição |
| Separar a pergunta sobre Nietzsche e filtrar os livros 1998 e 4363 | Recuperou `1998:41.f3` e `1998:21.f2`, pertinentes à criação de valores | Restringir fontes e decompor o tema melhora a utilidade nesta amostra |
| Consultar `habit` em `/divisions/search` | Encontrou o capítulo `2.2.24` | A navegação estrutural é útil |
| Consultar `hábito` no mesmo endpoint | Nenhum resultado | A busca por título de capítulo é lexical e não traduz a pergunta |
| Usar `language=pt` na pergunta sobre hábitos | Nenhum resultado | O parâmetro filtra a fonte; não define o idioma da resposta |
| Reutilizar `Nietzsche, Friedrich Wilhelm`, nome recebido na resposta, no filtro `author` | Nenhum resultado | O contrato não oferece uma ida e volta consistente para o cliente |
| Usar `author=nietzsche-friedrich-wilhelm` | Recuperou passagens de Nietzsche | O filtro exige o slug interno, que não acompanha o nome retornado |
| Localizar literalmente uma expressão recebida de James com `strategy=lexical` | Recuperou `57628:2.2.24.f17` | A consulta literal serve para conferir uma citação já localizada |

## Prioridades de melhoria

### 1. Corrigir atribuição editorial antes de automatizar citações — P0

`GET /books/1998/fragments/93.f1?radius=0` devolveu `role=content` e `voice=author`. No HTML original em cache, a mesma passagem aparece depois de `APPENDIX` e de `NOTES ON “THUS SPAKE ZARATHUSTRA” BY ANTHONY M. LUDOVICI.`. Trata-se de comentário de Ludovici, não de uma fala de Nietzsche.

A árvore servida também apresenta a divisão `93` como conteúdo do autor. O problema ultrapassa a ausência de metadados na resposta da busca. O filtro `voice=author` não basta para garantir atribuição correta.

No código, `ChunkBook._voice_from()` transforma `role=content` em `author`. A normalização classifica cada título; a posição e a classificação local não garantem que um comentário dentro de uma seção editorial preserve sua autoria efetiva.

**Proposta:** representar o contexto editorial e o responsável pelo trecho separadamente da hierarquia posicional. Preservar a regra de profundidade estrutural; não reorganizar capítulos por palavras-chave. Expor responsável, papel editorial, fundamento da atribuição e incerteza. Testar o caso de Ludovici e outros prefácios/comentários com snapshots offline antes de qualquer alteração no corpus.

Até isso ser corrigido e validado, conferir a seção no original para toda citação atribuída diretamente a um filósofo.

### 2. Separar candidatos recuperados de evidência suficiente — P0

A pergunta fora do domínio sobre YouTube recebeu o mesmo score RRF inicial da pergunta útil sobre hábitos: `0.01639344262295082`. Quando apenas uma estratégia contribui com peso 1 e o primeiro posto, o valor é `1 / (60 + 1)`; ele descreve posição, não confiança na resposta.

`DenseStrategy` não aplica um limiar de relevância. `SearchAcervo` também não decide se as passagens sustentam a pergunta. A configuração `ANSWER_THRESHOLD` existe, mas não está ligada à decisão da busca inspecionada. Ativá-la diretamente sobre o score RRF seria inadequado.

**Proposta para a API:** explicitar candidatos, ausência de resultados e degradação, preservando scores brutos e seus significados. Avaliar limiares por estratégia, idioma e corpus, com negativos reais. Um limiar isolado não prova sustentação semântica.

**Proposta para o consumidor:** registrar por afirmação se há suporte direto, parcial ou ausente. Não transformar proximidade temática em evidência. Separar falta de cobertura de falha de infraestrutura. Não interpretar ausência lexical como prova de que o tema não existe.

### 3. Atualizar a base de avaliação para o catálogo atual — P0

Carreguei os gabaritos exclusivamente por `tools.gold.load_by_book()` e `covered()`: são 233 perguntas em 20 livros. Apenas o livro **55201** está tanto nesses gabaritos quanto no catálogo atual de 39 livros. Há 38 livros atuais sem cobertura por arquivo de gabarito e 19 livros dos gabaritos fora do catálogo consultado.

Essa comparação mede disponibilidade de casos, não qualidade da busca. Nem mesmo as expectativas do livro em comum foram revalidadas contra os bancos atuais.

**Proposta:** preservar os gabaritos históricos e criar cobertura verificável para o corpus atual. Incluir perguntas em português contra fontes em outros idiomas, comparações entre autores, citação literal, comentários editoriais e perguntas sem resposta. Acrescentar avaliação de utilidade editorial: cobertura dos subtemas, diversidade de fontes, correção de atribuição e suporte das afirmações.

Antes de publicar resultados, validar os anchors e executar o harness pertinente em corpus compatível. Não apagar ou resetar o acervo para acomodar testes.

### 4. Tornar identificadores e capacidades utilizáveis pelo cliente — P1

O nome de autor retornado não funciona diretamente como filtro; o slug funciona. Além disso, `/books` retornou `authors=[]` nos 39 livros, embora os detalhes de livros e a busca tragam autores. O handler da listagem não preenche esse campo.

Há também divergência entre checkout e processo ativo: o código local implementa `notes=true`, mas o OpenAPI servido não anuncia o parâmetro e as respostas observadas não possuem `notes`, mesmo quando solicitado. Isso é consistente com um processo executando outra revisão; não identifiquei sua revisão exata e não o reiniciei.

**Proposta:** retornar autores com identificador explícito e nome, preencher a listagem e documentar a semântica do filtro. Expor versão de build, capacidades e identidades de modelo/schema sem segredos. O consumidor deve consultar o contrato ativo antes de usar recursos opcionais.

### 5. Permitir leitura por capítulo e contexto identificável — P1

É possível descobrir `HABIT`, divisão `2.2.24`, mas `/search` e `/fragments` não oferecem filtro por divisão. A listagem do livro 57628 informa 553 fragmentos; ler um capítulo exige paginação e seleção no cliente ou consultas por caminhos já conhecidos.

`neighbours=true` trouxe contexto apenas para os três primeiros resultados; o quarto e o quinto receberam listas vazias. Os vizinhos são strings sem seus próprios identificadores, papéis ou divisão. Já a leitura por citação com `radius=2` devolveu cinco textos em `neighbours`, incluindo o próprio fragmento central: `FragmentRepository.neighbours()` inclui o centro e o endpoint não o remove, ao contrário de `Neighborhood.expand()`.

**Proposta:** filtro por divisão com tratamento explícito dos descendentes; vizinhos como objetos com `book_id`, `path`, posição, divisão, papel, idioma e responsável. Remover a duplicação do centro ou nomear claramente a janela completa. Expor se houve expansão e limitar sua extensão por quantidade de texto. Respeitar fronteiras editoriais ao montar o contexto.

### 6. Entregar o trecho que motivou o match — P1

O `excerpt` atual retorna as primeiras palavras do fragmento. Na consulta literal `non-action`, o fragmento `216:5.f11` foi encontrado, mas o recorte começa no fim de uma seção anterior. A expressão está depois, na passagem numerada 48. O fragmento agrega partes de várias seções.

**Proposta:** preservar o identificador/offset da janela recuperada e oferecer um recorte centrado na ocorrência ou na janela vencedora, mantendo o texto completo acessível. Não alterar a identidade do fragmento apenas para melhorar a apresentação.

### 7. Diversificar depois de garantir pertinência — P1

A comparação Nietzsche/taoismo concentrou metade dos resultados em Mencken. A deduplicação atual usa obra mais os primeiros 120 caracteres do texto: remove repetições específicas, mas não controla domínio de uma obra ou capítulo sobre o resultado.

**Proposta:** no consumidor, reservar buscas e um orçamento de evidências por subtema/fonte. Depois, testar agrupamento ou seleção por relevância e diversidade. Permitir leitura concentrada quando a intenção for estudar um capítulo. Não impor diversidade às custas de passagens realmente pertinentes, nem tratar edições/volumes como fontes independentes automaticamente.

### 8. Medir e limitar o custo do reranqueamento — P1

A primeira busca em português sobre hábitos com `rerank=true` levou **79.319 ms** no cliente. O maior score retornado entre as três passagens exibidas foi aproximadamente `0.00789`; a resposta avisou que todos os scores ficaram abaixo de `0.05` e manteve a ordem da fusão. São observações de uma consulta, não uma avaliação geral do modelo.

Uma tentativa posterior de comparar inglês e uma pergunta negativa excedeu o prazo de 120 segundos do recurso de execução; não há resultados preservados dessa comparação. Ela não permite concluir qual das consultas terminou ou avaliar seu ranking.

**Proposta:** manter reranqueamento opcional; medir carregamento, inferência e espera separadamente; comparar idiomas em ensaio controlado; calibrar o piso com positivos e negativos. Avaliar shortlist menor e orçamento de tempo com fallback explícito. As notas do projeto já reconhecem que `STRATEGY_TIMEOUT` não limita o processamento completo.

A documentação oficial apresenta o modelo como multilíngue e sua saída como score de relevância, opcionalmente transformado por sigmoid. Isso não o transforma em probabilidade calibrada de verdade ou de suporte a uma afirmação.

### 9. Validar entradas e evitar processamento desnecessário — P2

`top=-1` recebeu 200 e retornou vazio para uma pergunta que tem resultados. `top=0` devolveu oito resultados. Uma pergunta formada apenas por espaços também recebeu 200 vazio. Isso pode fazer erros do consumidor parecerem lacunas no acervo.

**Proposta:** validar `top` positivo e com teto; normalizar/rejeitar perguntas vazias; definir limites de tamanho e orçamento de resposta.

Mesmo com `strategy=lexical`, a implementação atual chama `PrepareQuery` e produz embeddings. A expansão de contexto também acontece mesmo quando o cliente não a pede. Separar preparação textual/vetorial e tornar a expansão uma escolha efetiva pode reduzir custo; medir antes/depois e preservar o contrato das estratégias.

## Como pesquisar roteiros com os recursos atuais

1. **Definir a pergunta e os subtemas.** Exemplo: hábitos, ação concreta, criação de valores e ação sem excesso. Uma consulta por subtema é mais controlável do que pedir o episódio inteiro na busca.
2. **Inspecionar o catálogo atual.** Usar `/books` e `/books/search`, distinguindo assunto catalográfico de evidência textual. Hoje não há obras de Marco Aurélio ou Epicteto listadas; uma busca por estoicismo trouxe outros autores. Não apresentar isso como pesquisa direta nesses estoicos.
3. **Buscar em português sem `language=pt` quando a fonte puder estar em outro idioma.** Acrescentar versões no idioma da fonte para pesquisas lexicais, especialmente títulos de capítulos. Não há evidência suficiente nesta investigação para afirmar que traduzir todas as consultas melhora o ranking.
4. **Restringir livros quando o autor/importância da fonte fizer parte da pergunta.** Preferir `book` neste momento; o filtro de autor exige slug. Para comparações, pesquisar cada tradição separadamente.
5. **Localizar capítulos e ler o fragmento completo.** Usar `excerpt=0` ou o endpoint de citação com `radius`. Conferir também a seção original quando houver risco editorial.
6. **Verificar uma citação pelo texto literal.** Preservar o original, o caminho e a identificação da edição. Uma tradução para português deve ser marcada como tradução, não como frase literal da edição consultada.
7. **Montar uma matriz de afirmações e evidências.** Separar o que a fonte diz, a interpretação do redator, analogias e exemplos inventados. Lacunas ficam explícitas antes de redigir.
8. **Escrever e revisar o roteiro.** Cada atribuição factual deve apontar para evidências já conferidas. A comparação entre tradições é uma interpretação editorial, a menos que as fontes sustentem diretamente a relação.

Chamadas utilizáveis no PowerShell, com o servidor atual:

```powershell
curl.exe --get "http://127.0.0.1:8000/search" --data-urlencode "q=Como criar bons hábitos e vencer a procrastinação?" --data "book=57628" --data "top=5" --data "explain=true"
curl.exe --get "http://127.0.0.1:8000/divisions/search" --data-urlencode "q=habit" --data "book=57628"
curl.exe "http://127.0.0.1:8000/books/57628/fragments/2.2.24.f18?radius=2"
curl.exe --get "http://127.0.0.1:8000/search" --data-urlencode "q=non-action" --data "book=216" --data "strategy=lexical" --data "excerpt=0"
curl.exe --get "http://127.0.0.1:8000/search" --data-urlencode "q=Como superar a si mesmo e criar seus próprios valores?" --data "book=1998" --data "book=4363" --data "role=content" --data "voice=author" --data "excerpt=0"
```

Os filtros de papel e voz ajudam a seleção, mas ainda exigem a conferência de atribuição descrita acima. O comando com `radius=2` contém atualmente o texto central também na lista de contexto.

## Exemplo de dossiê para um episódio

Pauta proposta: **“Mudar exige esforço — mas todo esforço ajuda?”**. O título e a conexão entre autores são elaboração editorial; não são conclusões literais compartilhadas pelas obras.

| Bloco | Material conferido | Uso possível | Limite |
|---|---|---|---|
| Hábitos liberam atenção para outras atividades | William James, `57628:2.2.24.f16` | Apresentar a função da automatização no argumento do autor | Contextualizar como texto clássico; não afirmar validação científica atual |
| Intenção precisa tornar-se ação | William James, `57628:2.2.24.f18` | Explorar a diferença entre resolver mudar e agir | O início do fragmento contém outra citação; separar suas vozes do comentário de James |
| Valores envolvem criação humana | Nietzsche, `1998:21.f2` | Formular uma pergunta sobre valores herdados e escolhidos | Não reduzir o argumento a uma técnica genérica de produtividade |
| Ação sem imposição de um resultado | Laozi, `216:5.f11`, passagem numerada 48 | Introduzir a perspectiva de não ação da tradução consultada | O fragmento contém várias passagens numeradas; citar a seção correta e identificar a tradução |

Uma estrutura possível é: pergunta inicial; hábitos segundo James; diferença entre intenção e ação; contraste com Laozi; questão sobre valores em Nietzsche; exercício reflexivo identificado como proposta do narrador. As fontes não autorizam concluir que os três autores ensinam a mesma doutrina.

## Consumidor recomendado

Criar um consumidor separado, por exemplo em `tools/scriptwriter/`, que use exclusivamente HTTP para acessar o acervo. O nome é uma sugestão; nenhum módulo foi implementado.

O produto de uma rodada de pesquisa deveria conter:

- Pergunta, público, duração pretendida, subtemas e consultas executadas.
- Trechos originais, contexto identificado e classificação editorial conferida.
- Referências com livro, edição/tradutor quando disponíveis, caminho, URL do documento, seção e hash do texto consultado.
- Matriz de afirmações com fontes, grau de suporte revisado e lacunas.
- Esboço, roteiro e lista final de fontes.

A URL atual de busca usa a página de catálogo do Gutenberg, eventualmente com um anchor. Para citações, preferir distinguir a página catalográfica da URL do HTML de leitura e validar o anchor nesse documento. Nos exemplos de James e Laozi, os fragmentos consultados vieram sem anchor. O par livro/caminho permite leitura local agora, mas não garante a mesma passagem após reingestão com outra política; guardar versão/hash e validar a citação ao reutilizá-la.

A LLM pode planejar consultas, traduzir, sintetizar e redigir nesse consumidor. O núcleo continua responsável por ingestão, recuperação e proveniência. O agente de expansão atual não precisa receber responsabilidades editoriais nem permissões adicionais para esse fluxo.

## Ordem de execução sugerida

1. Atribuição editorial, identificação de capacidades do processo ativo e contrato de autores.
2. Gabaritos compatíveis com o catálogo e negativos de cobertura; verificação de anchors antes de medir.
3. Metadados de citação, recortes relevantes, leitura por divisão e contexto identificado.
4. Consumidor que gera dossiês e só depois roteiros, inicialmente com revisão humana.
5. Ensaios de diversidade, reranqueamento e custo com os casos editoriais já definidos.

Não há evidência nesta análise para justificar troca imediata do embedding, alteração dos pesos, reindexação geral ou introdução de uma base de grafos. Essas opções exigem uma falha mensurável que os recursos atuais não consigam resolver.

## Verificação e referências

Foram executados os testes isolados de regras de dependência, conformidade de portas, prazo das estratégias e apresentação de notas: **22 passaram em 2,22 segundos**. Isso verifica esses contratos locais, não a qualidade do corpus nem a revisão do servidor ativo. Uma execução anterior combinada com `test_api_search.py` foi interrompida sem resultado; não está contabilizada como aprovada. A navegação e as buscas descritas foram exercitadas por HTTP real.

Pontos de código inspecionados:

- `src/application/retrieval/search_acervo.py`, `neighborhood.py` e `prepare_query.py`.
- `src/domain/retrieval/rrf.py` e `src/application/chunking/chunk_book.py`.
- `src/presentation/api/routers/{search,books,discovery,fragments}.py` e seus schemas.
- Adaptadores de busca, hidratação, fragmentos e reranqueamento.
- `tools/agent/acervo.py`, `tools/gold.py` e documentação operacional.

Referências técnicas externas consultadas:

- [Qdrant: Hybrid Queries](https://qdrant.tech/documentation/search/hybrid-queries/) — RRF combina posições dos rankings, não probabilidades de resposta correta.
- [BAAI: bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3) — entradas pergunta/passagem e transformação dos scores por sigmoid.

As recomendações de organização editorial e a priorização são inferências desta análise, apoiadas nos comportamentos registrados; não são resultados de um benchmark comparativo.
