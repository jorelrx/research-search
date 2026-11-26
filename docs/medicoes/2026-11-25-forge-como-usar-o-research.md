# Como o forge-videos deveria usar o research — estudo de 2026-11-25

A pergunta deste estudo: o que a API do research oferece hoje, qual uso dela
traz a melhor passagem para cada tema do canal, e como isso vira um roteiro
mais rico. Não é sobre como o forge usa a API hoje; é sobre como deveria usá-la.

Tudo foi medido pela HTTP, só com leitura, contra o acervo `1.1.0` (8001),
que é o que tem todas as rotas.

## Resumo

1. **A regra que o forge já tem é a certa, e vale muito.** O `queries.md`
   pede a busca escrita no idioma do livro, como uma afirmação que o próprio
   livro poderia conter. Nos 20 temas do canal, essa forma acha o trecho
   certo em 1º lugar em **55%** dos casos, contra **10%** com a pergunta do
   espectador em português. Nunca mande o tema em português para `/search`,
   nem misturado: fundir a pergunta pt com a en **piora** (55% → 30%).
2. **Passe `book=` quando a busca mira um livro.** O `queries.md` já manda
   cada busca mirar um ou dois livros, mas o `Acervo.buscar` não passa o
   filtro. Com ele: trecho certo em 1º 55% → 60%, no top-8 85% → 90%, e o
   livro certo em 1º 85% → **100%**.
3. **A mente acha o que a busca perde.** Ir pelo conceito (`/concepts/search`,
   depois `/concepts/{id}/positions`) acha o trecho certo em 12 dos 20 temas;
   somado à busca, em **18 dos 20**. A procrastinação, que nenhuma
   configuração de busca encontrou, aparece pelo conceito "Obstructed will".
4. **O debate ainda não serve aos temas do canal.** Livre-arbítrio tem 34
   relações; morte, raiva, hábito, amor, justiça e caverna têm 0 ou 1. As
   relações nascem de ecos entre livros de autores diferentes, e os temas do
   canal moram em clássicos de um livro só (Platão, Marco Aurélio). As
   posições por pensador servem já; o debate precisa de outra fonte para
   esses temas (ver R6).
5. **O rerank é a melhor alavanca de qualidade, e hoje não pode ser
   usado.** Sobre a busca em inglês, leva o trecho certo em 1º de 55% para
   **75%** (MRR 0,63 → 0,80). Mas custa ~69 s por pedido, acima dos 30 s de
   timeout do forge. Consertar a latência dele (R7) é o maior ganho de
   qualidade disponível sem mudar o acervo.
6. **O que não ajuda:**
   - `strategy` com `sparse`: empata ou piora;
   - `language=en`: nada muda;
   - o rerank sobre a pergunta em português: continua em 10%; ele reordena,
     mas não acha o que a busca não trouxe;
   - o cosseno do denso como filtro de confiança: as faixas se sobrepõem
     demais.

## 1. O que a API oferece, por necessidade do roteiro

| o roteiro precisa de | rota e parâmetros | o forge usa hoje? |
|---|---|---|
| saber o que há para falar de um tema | `GET /books` (catálogo com idiomas), `GET /books/search?q=` | só `/books` |
| a passagem que sustenta uma afirmação | `GET /search?q=&book=&author=&top=&excerpt=0` | sem `book`/`author`; `excerpt=160` |
| o texto inteiro e o que vem antes e depois | `GET /books/{id}/fragments/{path}?radius=1` | não |
| as notas de rodapé citadas | `GET /search?...&notes=true` | não |
| o capítulo onde a passagem está | `breadcrumb` da passagem; `GET /books/{id}/divisions` | o breadcrumb vai, mas não é usado |
| quem sustenta cada posição sobre um conceito | `GET /concepts/search?q=`, `GET /concepts/{id}/positions` | não |
| quem discorda de quem, com as duas citações | `GET /concepts/{id}/debate`, `GET /books/{id}/relations` | não |
| que outros livros conversam com este | `GET /books/{id}/echoes` | não |
| o que o acervo não tem | `GET /discover?q=` | sim, só para relatar |
| por que uma passagem subiu | `GET /search?...&explain=true` (score por estratégia) | não |

## 2. Medição: 20 temas do canal

**Os temas.** Cada um nasce de uma dor que o espectador digitaria: medo da
morte, raiva dos outros, viver em função da opinião alheia, procrastinar,
hábito, fé, amor, justiça sem testemunha, a caverna, a multidão, o tempo
vivido, a escolha livre… Cada tema tem um livro-alvo no 1.1.0.

**A âncora.** Cada tema tem uma expressão literal, conferida por código em
`GET /fragments`, que fica no trecho que responde. Exemplos: "undisturbed
even by dreams" na *Apologia*, "fly-wheel" no *Hábito* do James, "what his
neighbour hath said" nas *Meditações*. Índices e sumários estão fora.

**Duas formas de cada pergunta:**
- **pt:** a pergunta do espectador, como o tema chega ao forge;
- **en:** uma afirmação que o livro poderia conter, em inglês moderno, como o
  `queries.md` pede, sem copiar a âncora.

**As métricas:**
- **trecho:** o fragmento com a âncora aparece no top-1, top-3 ou top-8;
- **capítulo:** alguma passagem do capítulo da âncora no top-8;
- **livro@1:** o 1º resultado é do livro-alvo.

| uso da API | trecho@1 | @3 | @8 | MRR | capítulo@8 | livro@1 |
|---|---|---|---|---|---|---|
| pt, padrão (`dense,lexical`) | 10% | 35% | 45% | 0,22 | 80% | 45% |
| pt, `book=<alvo>` | 30% | 55% | 85% | 0,47 | 95% | 100% |
| pt, `dense,sparse,lexical` | 0% | 15% | 40% | 0,11 | 65% | 10% |
| pt, só `lexical` ou só `sparse` | 0% | 0% | 0% | 0 | 0% | 0% |
| **en, padrão (`dense,lexical`)** | **55%** | 65% | 85% | 0,63 | 90% | 85% |
| en, só `dense` | 55% | 65% | 85% | 0,63 | 90% | 85% |
| en, `dense,sparse,lexical` | 60% | 65% | 80% | 0,65 | 90% | 85% |
| en, só `sparse` | 40% | 55% | 70% | 0,50 | 75% | 80% |
| en, só `lexical` | 10% | 10% | 10% | 0,10 | 10% | 10% |
| **en, `book=<alvo>`** | **60%** | **75%** | **90%** | **0,69** | 95% | **100%** |
| en, `language=en` | 55% | 65% | 85% | 0,63 | 90% | 85% |
| pt+en fundidos no cliente (RRF) | 30% | 55% | 80% | 0,46 | 90% | 65% |
| pt, padrão + `rerank=true` | 10% | 40% | 45% | 0,23 | 80% | 45% |
| **en, padrão + `rerank=true`** | **75%** | **80%** | **90%** | **0,80** | 90% | 90% |
| **rota por conceito** (positions) | — | — | **60%** (12/20) | — | — | — |
| **en `book=` + rota por conceito** | — | — | **90%** (18/20) | — | — | — |

Com n = 20, a margem é de ±11 pp. Diferenças de 5 pontos são uma pergunta;
as de 45 pontos não são ruído.

**Leituras:**

- **Capítulo@8 é bem maior que trecho@8** (90% contra 85% em en, 80% contra
  45% em pt). Mesmo quando erra o trecho, a busca costuma cair no capítulo
  certo. Ler a vizinhança vale a pena: `radius=1` recupera mais um tema (17 →
  18 de 20 no top-8).
- **Os três temas que a busca em inglês perde** têm a mesma causa: a
  pergunta não fala a língua do livro.
  - *Meditações* (opinião do vizinho): o acervo tem a tradução de Casaubon,
    em inglês do século XVII ("what his neighbour hath said"), e a busca em
    inglês moderno tem o pior cosseno do teste (0,50).
  - *Apologia* (saber que não sabe): Jowett escreve "I neither know nor
    think that I know"; a pergunta dizia "his wisdom is worth nothing".
  - James (procrastinar): o capítulo se chama "The obstructed will"; a
    pergunta dizia "inner resistance".

  O conceito resolve o terceiro caso. Os dois primeiros pedem que o forge
  saiba qual tradução está no acervo (ver R5).
- **O cosseno do denso não é filtro.** O trecho certo tem mediana 0,624;
  outro trecho do mesmo livro, 0,617; outro livro, 0,586. As faixas se
  sobrepõem. Só no extremo o sinal vale: o único top-1 abaixo de 0,55 estava
  errado. O juiz por LLM do forge continua necessário.

## 3. A receita de busca recomendada

Ordem de um tema, do mapa ao roteiro.

**1. Mapear o território** (rápido, sem LLM do lado do research).
- O LLM do forge escreve 3 a 6 palavras-chave do tema em inglês ("fear of
  death", "death", "immortality"). Para cada uma, `GET
  /concepts/search?q=…&limit=3`.
- Para os 2–3 conceitos com mais livros, `GET /concepts/{id}/positions`.
- Isso devolve quais pensadores falam disso, em que livros, com que posição
  (`stance`) e com que citação literal, já com o caminho do fragmento.
- Os caminhos entram no conjunto de passagens candidatas, e os pensadores
  orientam as buscas do passo 2.

**2. Buscar por ângulo, mirando o livro.** É o `queries.md` de hoje, com
duas mudanças.
- Cada busca sai com o `book_id` que mira, e o cliente passa `book=` (a rota
  aceita vários).
- O vocabulário vem do passo 1. Os rótulos e as citações dos conceitos são
  as palavras do livro: "obstructed will", não "inner resistance".
- Pedir `top=8`, `dense,lexical` (o padrão). `rerank=true` quando a
  latência dele for de segundos (+20 pp no top-1); até lá, `rerank=false`.
- Uma busca sem `book=` por tema, para não ficar preso só aos livros
  previstos.

**3. Ler a passagem inteira.**
- Para cada passagem que sobreviver ao juiz: `GET
  /books/{id}/fragments/{path}?radius=1`. Devolve o texto inteiro e os
  vizinhos, no lugar do `excerpt=160`, que corta pela metade fragmentos de
  250–450 palavras.
- O juiz pode continuar lendo o trecho curto; as notas de pesquisa e o
  roteiro devem ler o inteiro.

**4. Saber quem fala.**
- Para cada passagem aceita, as afirmações do fragmento (hoje só
  indiretamente, pelas posições; ver R2): `speaker`, `speaker_name` e
  `stance`.
- As notas de pesquisa passam a dizer "Bergson relata, para refutar, a
  posição do determinista", não "Bergson diz".
- É a defesa contra o erro que o `review.md` caça ("atribuições falsas
  comuns").

**5. Montar a tensão.**
- `GET /concepts/{id}/debate` dá as relações (`opposes`, `refines`,
  `answers`, `agrees`) com as duas citações. Serve para Tensão e Virada.
- `GET /books/{id}/echoes` dá pontes para o Filósofo e a Prova ("James chega
  pelo laboratório aonde Bergson chega pela introspecção").
- Onde o debate é vazio (a maioria dos temas do canal, hoje), a tensão sai
  das posições: posições com `stance` diferentes sobre o mesmo conceito
  (`asserts` contra `rejects`).

**6. Verificar sem refazer a pesquisa.**
- Cada item de `verificar` do revisor vira uma busca dirigida: `GET
  /search?q=<a afirmação em inglês>&book=<livro citado>&top=3`.
- A atribuição se confere contra as posições do conceito.
- Hoje cada item manda o roteiro inteiro para "uma nova rodada de pesquisa,
  que custa caro".

**7. Relatar lacunas.** `/discover`, como hoje, só para o relatório.

## 4. Do material às nove seções

| seção | o que pede | de onde sai no research |
|---|---|---|
| Gancho | a dor, uma cena | nada (pode ficar sem referência) |
| Estake | por que importa | `positions`: quantos pensadores trataram disso, e em que séculos |
| Tensão | a objeção, o conflito | `debate` com `opposes`; sem debate, posições com `stance` opostos |
| Virada | a distinção que muda o olhar | `debate` com `refines`/`answers`; afirmações `reductio` (o autor assume a tese para derrubá-la) |
| Filósofo | o pensador, na voz dele | `positions` do autor central e `fragments?radius=1` para o trecho longo; `breadcrumb` para dizer em que capítulo |
| Prova | a citação | a `quote` da afirmação: literal, conferida, curta (3–25 palavras), no idioma do livro, pronta para `citacoes_literais` com tradução |
| Espelho | a pergunta ao espectador | `echoes`: o mesmo problema em outro livro, outra época |
| Aplicação | a prática | afirmações `asserts` do autor com verbo de prática (as *Meditações* são quase só isso) |
| Fecho | o loop fechado | — |

**A Prova é onde a mente rende mais.** Uma afirmação traz:
- a citação literal (conferida por código contra o fragmento);
- quem fala;
- o que a passagem faz com aquilo;
- uma paráfrase em português;
- o caminho.

É o formato que `citacoes_literais` pede, e sem o risco de o LLM copiar mal
uma frase de um trecho de 160 palavras.

## 5. Mudanças no forge, em ordem de retorno

1. **`Acervo.buscar` com `book`, `author` e `excerpt`.**
   - O `queries.md` devolve, para cada busca, o `book_id` que mira, e o
     cliente o passa. Medido: livro certo em 1º 85% → 100%.
   - Custo: um campo no prompt e dois parâmetros no cliente.
2. **Manter a regra do idioma do livro, e torná-la verificável.** O
   `queries.md` e o `tema_candidatos.md` já pedem a busca no idioma dos
   livros. Medido: pt 10% contra en 55% no top-1, a maior diferença do
   estudo. Vale um teste no forge que reprove uma busca em português contra
   um livro em inglês, porque um LLM que esquece a regra derruba a pesquisa
   em silêncio.
3. **Uma etapa de mapa antes das buscas** (passo 1 acima), com
   `/concepts/search` e `/positions`. Medido: com as buscas, 18/20 temas com
   o trecho certo no top-8; e os pensadores e as palavras do livro chegam
   antes de o LLM escrever as buscas.
4. **Ler o fragmento inteiro com `radius=1`** para as passagens aceitas,
   antes das notas de pesquisa.
5. **Quem fala, nas notas de pesquisa e na revisão.** As afirmações do
   fragmento viram uma linha por passagem: "speaker: quoted (Fechner), stance:
   reports".
6. **A tensão vinda do `debate`**, e não deduzida pelo LLM, quando existir.
7. **O `verificar` dirigido** (passo 6 acima), no lugar de uma rodada nova de
   pesquisa.
8. **Busca de aquecimento no início do run**, e `rerank=true` assim que o
   research resolver a latência (R7). É o maior ganho medido no top-1.

## 6. Mudanças no research que destravam o forge

- **R1 — Uma rota de tema.** Juntar os passos 1 e 5 num pedido (busca
  semântica nos vetores de rótulo que já existem em `concepts_<versão>`,
  posições e debate).
- **R2 — As afirmações do fragmento em `GET
  /books/{id}/fragments/{path}`** (`speaker`, `stance`, `quote`, conceitos).
  Hoje a atribuição por passagem só se monta de trás para frente, pelas
  posições de cada conceito.
- **R3 — `GET /fragments?division=<path>`** para ler um capítulo inteiro.
  Hoje é preciso paginar o livro e filtrar pelo breadcrumb.
- **R4 — `/concepts/search` com o rótulo em português, igualdade antes de
  prefixo, e nomes de pessoas unificados.** Ver o estudo prod × dev do mesmo
  dia.
- **R5 — A tradução e o ano no catálogo.** `/books` devolve título, autores,
  idiomas e assuntos, mas não que as *Meditações* são o Casaubon de 1634 nem
  que Platão é o Jowett. Com isso o `queries.md` pode escrever no registro da
  tradução, que é onde a busca em inglês moderno perdeu.
- **R6 — Debate para os clássicos de um livro só.**
  - Relacionar personagens dentro do mesmo diálogo (Sócrates contra
    Trasímaco na *República*, Aristófanes contra Diotima no *Banquete*).
  - Relacionar afirmações de conceitos ligados.

  Hoje a regra "livros sem autor em comum" deixa o *Banquete* sem nenhum
  debate.
- **R7 — Rerank em segundos, a prioridade de qualidade.**
  - Medido aqui: top-1 de 55% para 75% sobre a busca em inglês, ao custo de
    66–69 s por pedido (mediana).
  - Descobrir onde vão esses segundos: CPU contra GPU, fp32, `max_length`,
    16 pares em série.
  - Meta: menos de 3 s.
- **R8 — Os livros que só o prod tem**, para os temas do canal: Leibniz,
  Nietzsche (*A Vontade de Poder*, *Zaratustra*), *Dao De Jing*, Chuang Tzu.

## 7. Limites desta medição

- **Amostra pequena.** São 20 temas, escritos por mim, cada um com um
  livro-alvo. Medem o caso "o forge sabe que livro quer", não a descoberta
  de um livro inesperado.
- **Âncoras largas.** "Abraham", "Individuality" e "den" aparecem em vários
  fragmentos, e qualquer um deles conta. O resultado fica um pouco generoso
  para esses temas.
- **Afirmações escritas por quem conhece os livros.** As afirmações em
  inglês foram escritas por alguém que conhece o livro; um LLM do forge sem o
  passo 1 escreveria pior.
- **Rota por conceito.** As palavras-chave também foram escritas à mão.
- **Só o 1.1.0.** O prod (1.0.1) não tem a mente nem metade destes livros.

## Reproduzir

Os scripts estão no scratchpad da sessão e só leem a API:

- `themes.py`: os 20 temas;
- `anchors.py`: resolve as âncoras por `/fragments`;
- `measure.py`: as configurações; com `--rerank`, o rerank;
- `concept_route.py`: a rota por conceito.
