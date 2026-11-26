# Produção (1.0.1) × desenvolvimento (1.1.0), vistos pelo cliente — 2026-11-25

Tudo foi medido pela HTTP, como o forge-videos consome a API, e só com leitura.

- **Produção:** acervo `1.0.1` na porta 8000 (41 livros), servindo o forge.
- **Desenvolvimento:** acervo `1.1.0` na porta 8001 (29 livros), com a
  mente de conhecimento.

O forge usa só quatro rotas:

- `GET /health`;
- `GET /books`;
- `GET /discover`;
- `GET /search`, com `top=8`, `excerpt=160`, `rerank=false` e timeout de 30 s.

Para cada tema, um LLM escreve até 5 perguntas; outro LLM julga as passagens
que voltam e um terceiro escreve as notas. O prompt dessas notas pede
"escolas e autores presentes nas passagens, e as tensões entre eles".

## Veredito

1. **Na busca, que é o que o forge usa hoje, os dois são iguais.** O código,
   o modelo e as janelas são os mesmos. Nos 11 livros que existem nos dois
   acervos, a diferença é de uma pergunta em 70, dentro do ruído. Trocar o
   forge para o 1.1.0 não melhora nem piora a busca.
2. **O valor novo do 1.1.0 está em duas coisas que o forge ainda não usa.**
   - **Acervo curado.** Cobre os temas do forge que o 1.0.1 não cobre: o
     *Fédon* para imortalidade, as *Meditações* para "o que não controlamos",
     a *Apologia*, o *Banquete* e *Sobre a Liberdade*.
   - **A mente.** `/concepts/{id}/positions` e `/concepts/{id}/debate`
     respondem "quem sustenta o quê" e "quem discorda de quem", com citação
     literal verificada e atribuição de quem fala. É exatamente o que o
     prompt de notas do forge pede ao LLM para deduzir de oito trechos
     soltos.
3. **O 1.1.0 perde 30 livros do 1.0.1.** Entre eles:
   - a *Teodiceia* de Leibniz e *An Examination of Edwards* (35839), que
     apareceram no top-8 dos temas de livre-arbítrio e de controle;
   - *A Vontade de Poder*, *Zaratustra*, *Ecce Homo*;
   - o *Dao De Jing* (49965) e o *Chuang Tzu*;
   - os *Prolegômenos* de Kant e Darwin.

   Mudar o forge para lá hoje tiraria fontes que ele já cita.

## O que foi medido

### 1. Busca conhecida (A/B), 70 itens nos 11 livros em comum

**Como as perguntas foram montadas.** Cada item é um fragmento que existe com
texto idêntico nos dois acervos (conferido por hash via
`GET /books/{id}/fragments/{path}`), com uma afirmação do próprio autor
anotada nele. Cada item vira duas perguntas:

- **pt:** o `text_pt` da afirmação. É uma paráfrase em português, em outras
  palavras: o caso do forge, que pergunta em português.
- **en:** a `quote` em inglês, literal.

As anotações só serviram para montar as perguntas; a busca não as lê.
Pedido: `GET /search?top=30`.

| perguntas | acervo | top-1 | top-3 | recall@8 | MRR@8 | livro certo em 1º |
|---|---|---|---|---|---|---|
| pt, acervo inteiro | prod | 60% | 73% | 84% | 0,681 | 76% |
| pt, acervo inteiro | dev | 61% | 76% | 86% | 0,699 | 77% |
| pt, só os 11 livros | prod | 60% | 76% | 86% | 0,694 | 76% |
| pt, só os 11 livros | dev | 61% | 76% | 86% | 0,704 | 77% |
| en, acervo inteiro | prod | 96% | 100% | 100% | 0,976 | 99% |
| en, acervo inteiro | dev | 97% | 100% | 100% | 0,983 | 100% |

Com n = 70, a margem é de ±6 pp. O que importa não é prod × dev, é **pt × en:
36 pontos de top-1.** Esse número junta dois efeitos, a língua e a paráfrase,
e o forge sofre os dois.

### 2. Latência

| | prod | dev |
|---|---|---|
| `/search`, p50 / p95 | 0,44 / 0,57 s | 0,44 / 0,59 s |
| primeira busca da sessão (fria) | **31,9 s** | 11,4 s |
| `/search?rerank=true`, já aquecido | **58–73 s** | **58–64 s** |
| `/books/search` | 0,2 s | 0,2 s |
| `/concepts/*` | — | 0,01–0,2 s |

### 3. Cenários do forge, cada um em pt e em en, top-8

**Procrastinar.** Os dois acervos falham.
- Em português, voltam trechos de James sobre atenção e tempo de reação.
- Em inglês, voltam *Through the Looking-Glass*, *Ecce Homo* e *Pendennis*.
- A seção certa, James, "THE OBSTRUCTED WILL" (57634), só aparece quando a
  pergunta usa o vocabulário dele ("obstructed will").
- No dev, o conceito "Procrastination" existe, mas com 2 afirmações num livro
  só.

**O que está sob nosso controle.** O dev é melhor.
- Ele traz a introdução das *Meditações*, a distinção estoica entre o que
  está em nosso poder e o que não está. O prod não tem livro estoico.
- Em inglês, os dois caem no livre-arbítrio (Edwards e Tappan): o tema
  estoico se perde na palavra "power".

**Livre-arbítrio.** Os dois vão bem, com Tappan, Cohen, Steiner e James. O
prod ainda traz 35839 (Edwards) e a *Teodiceia*.

**A alma é imortal?** O dev é muito melhor.
- O *Fédon* ocupa 6 das 8 posições, nas duas línguas.
- O prod devolve a *Teodiceia*, *Flowers of Freethought* e uma tabela de
  categorias de Kant.

**É possível medir uma sensação?** Empate em inglês. Em português, o dev põe
em 1º lugar um trecho de *Memórias Póstumas de Brás Cubas* ("O muro"). O
`explain` mostra que ele veio só da estratégia léxica: um livro em português
casando o vocabulário da pergunta. É o caso "palavra certa, livro errado" que
o CLAUDE.md já descreve. O `rerank=true` corrige o resultado (põe Bergson em
1º), mas leva ~60 s.

### 4. A mente (só no dev)

**Livre-arbítrio** (conceito 17):
- **Posições:** 22 grupos (Cohen 25 afirmações, Tappan 20, Steiner 12,
  Bergson 8, Kant 7, Epicteto, Martineau, Hamerling, Nietzsche…).
- **Debate:** 34 relações.
- O conteúdo é o que um roteiro precisaria.

**Lei de Weber:** 9 grupos (James, Wundt, Bergson, Fechner, Merkel, König e
Brodhun) e 7 relações, entre elas "Bergson se opõe a Fechner".

**Imortalidade:**
- O conceito 5083 tem 9 grupos e nenhuma relação.
- O *Fédon* nem aparece ali. As 78 afirmações dele estão em outro conceito,
  830 "Immortality of the Soul", ao lado de dezenas de conceitos vizinhos
  ("Survival of the Soul", "Pre-existence of the Soul"…).

**No acervo todo:**
- 8.580 dos 9.398 conceitos (91%) aparecem num livro só.
- Só 79 conceitos têm algum debate.

## Pontos positivos

1. **Nenhuma regressão de busca** entre as versões, medida pelo cliente.
2. **Contrato estável.** `/search` e `/books` respondem com a mesma forma: o
   forge funcionaria apontado para a 8001 sem mudar uma linha.
3. **O acervo curado cobre melhor os temas de filosofia clássica do forge**
   (imortalidade, controle estoico, Sócrates).
4. **As posições por pensador são a peça mais valiosa do projeto.**
   - A `voice` da passagem é por divisão, então uma passagem de Bergson que
     relata o determinista sai como `author`.
   - A afirmação diz quem de fato sustenta a posição (`speaker`,
     `speaker_name`), com citação literal conferida.
   - Isso tira do roteiro o erro clássico de atribuir a um autor a tese que
     ele refuta.
5. **O debate é verificado.** As relações vêm com as duas citações literais,
   uma nota em português e 40/40 na auditoria humana. As rotas são rápidas
   (≤ 0,2 s) e não dependem do Neo4j.
6. **`/health` mostra a integridade do índice denso**, e os dois acervos
   estão `ok`.

## Pontos negativos (encontrados como cliente)

Ordenados pelo efeito no forge.

1. **O rerank é inutilizável: 58–73 s por pedido**, já aquecido, nos dois
   processos. O CLAUDE.md fala em ~3× a latência. Com o timeout de 30 s do
   forge, `rerank=true` vira `AcervoIndisponivel`. Isso é grave porque o
   rerank é a única coisa que corrigiu o caso "Brás Cubas" e os erros de
   ortografia antiga.
2. **A primeira busca, a frio, levou 31,9 s no prod**: acima dos 30 s do
   forge. Depois de um tempo ocioso, a primeira pesquisa de um vídeo pode
   falhar como "acervo indisponível". (Visto uma vez; vale reproduzir.)
3. **Perguntas em português acertam 60% no top-1, contra 96% em inglês.** O
   forge escreve em português. No dev, os 9 livros em português (ficção)
   ainda trazem ruído léxico para essas perguntas.
4. **O `score` não diz confiança.** O RRF devolve só a posição: toda passagem
   vinda de uma única estratégia vale 1/61 = 0,016. O `_fundir` do forge
   ordena por esse número passagens de perguntas diferentes e não tem como
   descartar uma busca ruim. A similaridade de verdade (cosseno do denso) só
   sai com `explain=true`.
5. **`/concepts/search` ignora o rótulo em português.**
   - "procrastinação" devolve **Finitude**, por um alias mal resolvido, e
     não o conceito "Procrastinação" que existe.
   - "vontade" devolve **Desejo** antes de **Vontade**.
   - "sensação" devolve **Livre-arbítrio**, por prefixo de um alias.

   A chave é só o `label_en` e os aliases, mas a API mostra `label_pt` ao
   cliente.
6. **Conceitos duplicados e fragmentados.**
   - "Will" (1556) e "Volition" (389) são os dois "Vontade".
   - "Immortality" (5083) e "Immortality of the Soul" (830) ficam separados.
   - 91% dos conceitos estão num livro só.

   As posições de um tema ficam espalhadas, e o debate só conta relações
   entre afirmações do **mesmo** conceito.
7. **Os nomes de quem fala não estão unificados.** Isso parte uma mesma
   pessoa em grupos diferentes:
   - "Friedrich Nietzsche" (607 afirmações) e "Friedrich Wilhelm Nietzsche"
     (168);
   - "Jonathan Edwards" (236) e "Edwards" (20);
   - Fechner em 5 formas;
   - "Sócrates" e "Socrates".
8. **O debate é escasso.**
   - 268 relações ao todo; a imortalidade e a procrastinação não têm nenhuma.
   - As relações exigem livros de autores diferentes, então Platão contra
     Platão (*Fédon*, *Banquete*, *Apologia*) fica de fora de propósito.
   - Também exigem eco ≥ 0,65 e conceito comum.
9. **A busca de catálogo erra o tema**, porque o vetor é só do catálogo, por
   desenho:
   - em português, "estoicismo" devolve *Candide* antes das *Meditações*;
   - no prod, devolve a *Teodiceia* e o *抱朴子*.
10. **`/divisions/search?q=will` devolve vazio**: "will" é stopword do inglês.
    O vazio vem sem aviso.
11. **O 1.1.0 tem 29 livros, não 30.** O 24401 falhou duas vezes com `503`
    do Gutendex.
12. **O forge lê só metade de cada passagem.** O `excerpt=160` corta
    fragmentos de 250–450 palavras: o juiz e as notas veem cerca de metade.
    É uma escolha do cliente, mas é onde a resposta muitas vezes fica (o fim
    do parágrafo).

## Como agregar o maior valor

Em ordem de retorno por esforço. Nenhuma das propostas põe LLM na busca.

### 1. Uma rota de tema que já entrega o debate

Com um único pedido de texto livre, o forge receberia os conceitos do tema
(busca **semântica**: os vetores dos rótulos já existem em
`concepts_<versão>` no Qdrant) e, para cada um, as posições por pensador e as
relações, com citação literal e caminho. Algo como
`GET /themes?q=a vontade é livre?`.

- O prompt de notas do forge pede "autores e tensões entre eles"; hoje um LLM
  deduz isso de 8 trechos de 160 palavras.
- Com a rota, as tensões chegam prontas, verificadas, e cada uma é citável
  pelo `path`.
- É onde a Fase 3 vira valor para o forge, e responde à comparação "dois
  caminhos do forge" prevista para a Fase 4.

### 2. As afirmações como índice de busca

As 22.632 afirmações já são paráfrases em português, ancoradas por código
num fragmento.

- **Como funciona:** indexá-las (denso, ou o `text_pt` no léxico) como
  unidades que apontam para o fragmento ataca o problema 3 (pt 60% contra en
  96%) pela raiz, porque a pergunta do forge é justamente uma paráfrase em
  português.
- **Regra D1:** respeitada. A busca não chama modelo, e o texto indexado já
  passou pela verificação literal.
- **Como medir:** dá para medir com este mesmo A/B (`ab_search.py`) e com a
  tabela de degradação do `tools/evaluate.py`.
- **Cuidado:** o A/B tem viés a favor dessa ideia, porque as perguntas pt
  dele são exatamente `text_pt`. A medida que vale é o gabarito à mão, com
  `thematic_native` e `thematic_cross`.

### 3. Consertos baratos que o cliente sente

- **`/concepts/search` com `label_pt`.** Incluir a chave do `label_pt` na
  igualdade, e igualdade de rótulo antes de alias. Conserta "procrastinação"
  e "vontade".
- **Unificar quem fala.** Reaproveitar a ideia da resolução de conceitos para
  pessoas: `author_name()` mais um mapa de aliases ("Edwards" → "Jonathan
  Edwards", "Wilhelm"). As posições deixam de se partir.
- **Aquecer a busca no lifespan.** Uma busca de aquecimento na subida, para
  que a primeira busca não estoure os 30 s do forge.
- **Expor a confiança.** Devolver o cosseno denso sempre (ou um campo
  `confidence`), para o forge poder descartar uma busca fraca em vez de
  confiar no RRF.
- **Avisar quando a stopword esvazia a consulta.** Em `/divisions/search`,
  um `warnings` dizendo que a pergunta virou vazia.

### 4. Rerank em segundos, não em minutos

Medir onde vão os 60 s (CPU? fp32? `max_length`? 16 pares em série?).

- **Meta:** < 3 s.
- **Por quê:** é a única alavanca medida que corrige o português com palavra
  certa no livro errado e a ortografia antiga.
- **Se não der:** reduzir `rerank_candidates` ou usar um reranker menor.

### 5. Juntar os acervos antes de migrar o forge

O 1.1.0 é melhor nos temas clássicos e pior em amplitude. Antes de o forge
apontar para ele:

- ingerir os livros de filosofia que só o prod tem, com prioridade para os
  que apareceram nos temas: 17147 (*Teodiceia*), 35839, 52914/52915 (*A
  Vontade de Poder*), 1998, 49965, 59709 e 52821;
- anotar só esses livros, com custo de cota estimado antes;
- relançar o 24401.

### 6. Um debate mais denso

- Relacionar também afirmações de conceitos ligados por `broader`/`narrower`
  (os 1.959 `concept_link` já existem). Hoje só conta o mesmo conceito.
- Para os conceitos de tema do forge, aceitar ecos abaixo de 0,65.
- Considerar Platão contra Platão quando quem fala é personagem (Sócrates
  contra Símias no *Fédon*). Hoje a regra "sem autor em comum" corta todo o
  debate interno dos diálogos.

## Reproduzir

Os scripts estão no scratchpad da sessão e só leem as APIs. As perguntas do
A/B são montadas a partir do Postgres do 1.1.0.

- `ab_search.py`: o A/B de busca conhecida. A semente fixa (20261125) sorteia
  7 itens por livro.
- `scenarios.py`: os cenários do forge, `/books/search`, `/divisions/search`
  e `/concepts/search`.
