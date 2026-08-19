# Gabarito ampliado + verificação mecânica — design

> **Parcialmente superseded** por `2026-08-19-gabarito-por-livro-design.md`
> (§8 daquela spec detalha o que ficou de pé). §4 e §6.2 desta foram
> substituídos; §5 foi implementada e depois alterada; §6.1 e o objetivo de
> 200 perguntas continuam válidos, agora perseguidos um livro por vez.

**Data:** 2026-08-03
**Branch:** `feat/gabarito-ampliado` (a partir de `feat/busca-hibrida-melhorias`)
**Estado atual:** `tests/gold/queries.json` com 85 perguntas sobre 4 livros, âncoras
verificadas manualmente uma única vez, antes do arquivo ser escrito. Nada re-verifica.

---

## 1. Objetivo

Levar o gabarito de 85 para 200 perguntas, e transformar a verificação das âncoras de
evento único em rotina automática.

O erro padrão de uma proporção em torno de 0,8 cai de **±4,3pp** (n=85) para **±2,8pp**
(n=200). Isso é o que decide se as próximas mudanças de recuperação são mensuráveis.

### Por que agora

`docs/medicoes/2026-07-31-estrategias.txt` §7 registrou o diagnóstico:

> Com 85 perguntas não se detecta melhoria menor que ~4pp (3-4 perguntas). Todo botão
> testado mede abaixo disso. Ou seja: mais ajuste fino é indistinguível de sorte com o
> instrumento atual.

Tamanho de janela, sobreposição, `rerank_candidates`, estratégia `structural` e
estratégia por idioma foram todos medidos dentro do ruído. O instrumento virou o
gargalo antes das ideias.

Este trabalho é pré-requisito de dois subprojetos já desenhados em conversa e ainda sem
spec: **política de conteúdo do embedding** (o que entra no vetor além do texto) e
**ColBERT late interaction** (a terceira saída do BGE-M3, hoje descartada). Nenhum dos
dois é julgável com ±4,3pp.

### O que muda

- `tests/gold/queries.json` passa de 85 para 200 perguntas.
- Duas chaves novas por pergunta: `source` (procedência) e `anchor_books` (quais livros
  a pergunta espera).
- Uma chave nova nas 85 originais: `baseline: true`.
- Ferramenta nova `tools/verify_gold.py`, que roda solta e como teste.
- `tools/evaluate.py` passa a reportar dois placares: subconjunto-âncora e conjunto
  completo.

### O que não muda

- **As 85 perguntas atuais, textualmente.** `id`, `question` e `expect` ficam byte a
  byte como estão. É o que preserva comparabilidade com todas as medições já feitas, e
  é o que o cache de `tools/evaluate.py` usa como chave de reuso.
- A taxonomia de `kind`. Os seis tipos existentes continuam sendo os seis tipos.
- Os tipos de expectativa. `contains`, `division` e `paths`, com a mesma semântica.
- Qualquer coisa em `src/`. Este subprojeto não toca código de produção.

### O corpus é entrada, não constante — emenda de 2026-08-03

A versão original desta spec listava "o corpus" como coisa que não muda, e isso estava
errado. Foi corrigido antes da redação começar, porque a ordem importa: **decidir o
corpus vem antes de escrever as perguntas.**

Duas razões, e a segunda deixou de ser hipótese no mesmo dia.

**Redigir pergunta é o único passo que não escala com máquina.** Fazê-lo contra um
corpus que muda logo depois é fazê-lo duas vezes — a verificação de ambiguidade (§2.3)
só vale contra o corpus final, e os alvos por livro (§6.2) só fazem sentido depois de
saber quais livros existem.

**A ambiguidade chegou com 8 livros, não com 100.** `tools/verify_gold.py`, rodado
durante a ingestão do lote intermediário, encontrou duas âncoras `contains` que eram
únicas em 4 livros e deixaram de ser:

```
rt-aristophanes   o literal agora ocorre em 1656 e 57001 — Machado também cita Aristófanes
sd-filosofos      o literal agora ocorre em 54829, 55752 e 57001
```

Nos dois casos o harness contaria como acerto uma passagem do livro errado, sem dizer
nada. Quatro livros novos bastaram. A §2.3 previa isso como risco de escala; ele é
risco imediato.

O corpus-alvo desta rodada é o lote intermediário — 19 livros, ~3.700 fragmentos, 4
idiomas (en, pt, es, fr) — e não os 4 originais.

### Fora de escopo

- Qualquer mudança de recuperação. Este trabalho constrói a régua, não mexe no que ela
  mede.
- Gerador de perguntas dentro do repositório. Ver §3.

---

## 2. Os três problemas

### 2.1 Resolução insuficiente

Já descrito no objetivo. É o motivo principal.

### 2.2 Âncora que apodrece em silêncio

O bloco `corpus.note` do arquivo atual diz:

> Every `contains` string was verified to occur in an indexable fragment **before this
> file was written**.

Verificação manual, uma vez. Se uma heurística de parsing mudar, se um livro for
re-fragmentado, se uma divisão trocar de título — a âncora quebra e nada avisa. A
pergunta passa a contar como erro permanente da busca, quando na verdade o gabarito é
que deixou de valer.

Esse risco cresce com o número de perguntas. Com 85 mantidas à mão dá para reconferir;
com 200 não dá.

### 2.3 Ambiguidade que só aparece em escala

Uma expectativa `contains` não nomeia livro. Com 4 livros, uma string literal
razoavelmente longa é única na prática. Com 100 livros — o alvo declarado — deixa de
ser: a mesma frase pode ocorrer em duas edições, duas traduções, dois autores citando a
mesma fonte.

Quando isso acontece, o gabarito passa a **punir uma recuperação correta**: a busca
devolve uma ocorrência legítima e o harness a conta como erro porque esperava a outra.

O mesmo vale para `division`: `(book_id, title)` deveria resolver para exatamente uma
divisão, e Dom Casmurro tem dois capítulos chamados `Olhos de ressaca`.

---

## 3. Princípio de projeto: o repositório ganha a verificação, não a geração

A redação das 115 perguntas novas é um evento único e offline. Um LLM pode rascunhá-las,
e isso não coloca LLM nenhum no caminho de execução do `acervo` — a proibição registrada
em `CLAUDE.md` é sobre ingestão e busca, não sobre ferramental de teste. O produto desse
evento é um arquivo JSON; o processo que o produziu não precisa ser reproduzível.

A verificação é o oposto: precisa rodar em CI, depois de cada ingestão, e depois de cada
mudança de parsing ou fragmentação. É ela que torna uma pergunta rascunhada por máquina
tão confiável quanto uma digitada à mão, porque a âncora — a string literal, o título de
capítulo, o path — é conferida contra o Postgres real.

Consequência prática: **não entra gerador no repositório.** Entraria uma dependência de
LLM para um trabalho que acontece uma vez, e resolveria o problema errado. O que entra é
`tools/verify_gold.py`.

---

## 4. Schema do gabarito

### 4.1 Hoje

```json
{
  "corpus": { "books": [...], "titles": {...}, "note": "...", "kinds": {...} },
  "queries": [
    { "id": "ph-curiouser", "kind": "phrase",
      "question": "Curiouser and curiouser",
      "expect": { "contains": "Curiouser and curiouser" } },
    { "id": "sd-agregado", "kind": "spelling_drift",
      "question": "o agregado que vivia na casa da família havia muitos anos",
      "expect": { "division": [55752, "O aggregado"] } }
  ]
}
```

### 4.2 Depois

Três chaves novas, todas por pergunta:

```json
{ "id": "ph-curiouser", "kind": "phrase",
  "question": "Curiouser and curiouser",
  "expect": { "contains": "Curiouser and curiouser" },
  "anchor_books": [11],
  "source": "hand",
  "baseline": true }
```

| chave | tipo | obrigatória | significado |
|---|---|---|---|
| `anchor_books` | `list[int]` | sim | livros em que a resposta é aceita. Quase sempre um |
| `source` | `"hand"` \| `"drafted"` | sim | procedência. `drafted` = rascunhado por LLM offline e verificado |
| `baseline` | `true` | só nas 85 | marca o subconjunto-âncora de comparabilidade |

`source` e `baseline` são deliberadamente **campos separados**, e não um só. Eles
respondem perguntas diferentes: `source` é auditoria de procedência, e uma pergunta
nova pode perfeitamente ser `hand`; `baseline` é pertencimento ao conjunto original de
85, e é imutável. Conflar os dois quebraria assim que você escrevesse a primeira
pergunta nova à mão.

`anchor_books` é redundante para `division` e `paths`, que já carregam `book_id`. É
obrigatória mesmo assim, porque é a única forma de o verificador checar `contains`
contra um livro esperado, e porque um campo presente sempre é mais barato de consumir
que um campo condicional.

### 4.3 Migração das 85

Mecânica, feita uma vez por script descartável:

- `baseline: true` em todas as 85.
- `source: "hand"` em todas as 85.
- `anchor_books` derivado: de `expect.division[0]` e `expect.paths[*]` diretamente; para
  as 45 `contains`, buscando em qual livro a string ocorre e conferindo que é um só.

Se alguma `contains` das 85 ocorrer em mais de um livro, isso é um achado — registrar em
`docs/medicoes/` e resolver caso a caso, não silenciar.

---

## 5. `tools/verify_gold.py`

### 5.1 Verificações

| # | verificação | falha quando |
|---|---|---|
| 1 | `id` único | dois registros com o mesmo `id` |
| 2 | `kind` conhecido | fora dos seis tipos declarados em `corpus.kinds` |
| 3 | `expect` com exatamente uma chave | zero ou duas |
| 4 | campos obrigatórios presentes | falta `anchor_books` ou `source` |
| 5 | `contains` ocorre | a string não está em nenhum `fragment.text` indexável |
| 6 | `contains` não é ambígua | ocorre em livro fora de `anchor_books` |
| 7 | `division` resolve | `(book_id, title)` não bate com nenhuma divisão |
| 8 | `paths` existem | path ausente de `fragment`, ou com `indexable = false` |
| 9 | `corpus.books` bate | o Postgres tem livros a mais ou a menos que o bloco declara |
| 10 | `division` não é frouxa | `(book_id, title)` bate com mais de uma divisão — **aviso** |

Verificações 5 e 6 normalizam aspas tipográficas antes de comparar — o corpus imprime
`We’re`, teclado produz `We're`. É a mesma normalização que `tools/evaluate.py` já
aplica em `_normalise`, e deve ser importada dela, não reescrita.

As verificações 9 e 10 são aviso, não erro. A 9 porque rodar o verificador contra um
acervo maior é legítimo e vai acontecer no passo 4 da sequência.

A 10 porque uma expectativa `division` que resolve para duas divisões **não está
quebrada, está frouxa**. `satisfies()` casa `division_title` por string, então um acerto
em qualquer uma das duas conta. Isso já acontece hoje: Dom Casmurro tem dois capítulos
chamados `Olhos de ressaca`, e as perguntas `nt-olhos-ressaca` e `xn-olhos-ressaca`
apontam para esse título. Ambas aceitam dois alvos.

É defensável — os dois capítulos tratam do mesmo assunto — mas hoje é invisível. O
aviso torna visível quantos alvos cada expectativa realmente aceita, sem mudar o que o
harness conta como acerto.

### 5.2 Saída

Relatório em duas partes.

**Falhas**, uma linha por problema, com `id` e o que quebrou:

```
sd-agregado        division  (55752, 'O aggregado') não resolve — 0 divisões
ph-curiouser       contains  ocorre em 2 livros: 11, 99999 — anchor_books diz [11]
```

**Balanço**, tabelas de contagem por `kind` e por livro, com os alvos de §6 ao lado.
O balanço nunca falha o comando — é informativo, porque o alvo é meta de redação, não
invariante.

Código de saída: `0` se nenhuma falha, `1` caso contrário.

### 5.3 Integração com pytest

`tests/test_gold_integrity.py` faz duas coisas separadas:

- **Sempre**, sem banco: verificações 1 a 4. São estruturais, leem só o JSON.
- **Com banco disponível**: verificações 5 a 9, via `pytest.mark.skipif` quando não há
  conexão.

A divisão importa porque `tests/` roda em máquina sem Docker de pé, e um teste que
falha por ausência de infraestrutura ensina a ignorar o resultado.

---

## 6. As 115 perguntas novas

### 6.1 Alvo por `kind`

| kind | hoje | alvo | delta | motivo |
|---|---:|---:|---:|---|
| `phrase` | 18 | 35 | +17 | proporcional |
| `phrase_stopword` | 11 | 25 | +14 | proporcional |
| `rare_term` | 13 | 28 | +15 | proporcional |
| `spelling_drift` | 5 | 25 | **+20** | com n=5, uma pergunta vale 20pp — não mede nada |
| `thematic_native` | 24 | 50 | +26 | proporcional |
| `thematic_cross` | 14 | 37 | **+23** | é onde os erros do padrão se concentram |
| **total** | **85** | **200** | **+115** | |

`spelling_drift` é o crescimento mais desproporcional e o mais justificado. É a categoria
que `2026-07-31-ablacao-4-livros.txt` §7 identificou como fraqueza nova, o melhor
resultado medido foi 3/5, e com cinco perguntas não há como distinguir 3/5 de 2/5 ou 4/5.

`spelling_drift` só existe nos dois livros portugueses de grafia de época — 22622 e
55752. As 25 se dividem entre eles.

### 6.2 Cobertura por livro

Com 19 livros e 200 perguntas, um mínimo por livro não é a forma certa — daria ~10 por
livro e gastaria metade do conjunto em cobertura rasa. O que o gabarito precisa cobrir
são **regimes**, não volumes:

| eixo | por quê | livros que exercitam |
|---|---|---|
| divisão pequena, título rico | onde o breadcrumb discrimina | 55752, 54829, 55682 (1,3–1,4 frags/div) |
| divisão gigante, título raso | onde ele não discrimina | 1658 (41,0), 1600 (31,3), 2000 (20,7) |
| verso | `ChunkBook` nunca parte bloco de verso | 8698 Cesário Verde |
| contos | fronteira de divisão por peça, não por capítulo | 57001, 1661 |
| quase-duplicata de autor | mesmo autor e era | Machado ×4, Platão ×3 |
| quase-duplicata de tradutor | mesmo tradutor (Jowett) | 1656, 1600, 1658 |
| grafia de época | `spelling_drift` só existe aqui | 22622, 55752, 54829, 55682, 16425, 24401 |
| cross-lingual próximo | ES↔PT, lexicalmente vizinhos | 2000 contra os PT |
| cross-lingual distante | EN↔PT | os já cobertos |

As quase-duplicatas são o eixo mais importante e o mais novo. Uma pergunta sobre Alice
que precisa não casar com Through the Looking-Glass, ou sobre o Apology que precisa não
casar com Phaedo *do mesmo tradutor*, é o teste mais duro do modo de falha "livro
errado" — e nenhuma das 85 atuais o exerce, porque quando foram escritas não havia par.

`thematic_cross` continua definida pela relação entre o idioma da pergunta e o do livro,
não pelo idioma em si.

### 6.3 Regras de redação

**Uma regra dura.** Perguntas `thematic_native` e `thematic_cross` **não podem reutilizar
o vocabulário da passagem-alvo**. É exatamente a diferença entre `thematic` e `phrase`,
e violá-la transforma uma pergunta temática num teste de correspondência literal
disfarçado. Ver §7.2 para por que isso é o risco central do trabalho.

**Duas regras de higiene.** Toda `contains` tem que ser copiada do corpus, não digitada
de memória — grafia de época inclusa. Toda `division` tem que nomear um capítulo que
existe, com o título exato.

**Escolha de tipo de expectativa.** `contains` quando a resposta é uma string literal
verificável. `division` quando é um capítulo, porque sobrevive a re-fragmentação.
`paths` só onde a divisão é grosseira demais para discriminar — hoje, o Apology, cujas
duas divisões cobrem o livro inteiro.

### 6.4 Fluxo

1. Rascunhar offline, por `kind` e por livro, contra os alvos de §6.1.
2. Rodar `tools/verify_gold.py`.
3. Corrigir ou descartar o que falhar. Descartar é barato; uma âncora duvidosa custa
   caro depois.
4. Repetir até sair limpo.
5. Ler as `thematic_*` à mão, procurando violação da regra dura de §6.3. Esta etapa é
   humana e não tem substituto automático.

---

## 7. As duas defesas metodológicas

### 7.1 `anchor_books` contra ambiguidade

Já descrito em §5.1, verificação 6. O ponto a registrar é o **quando**: rodar
`verify_gold.py` de novo depois da ingestão grande é o que transforma o problema 2.3 de
descoberta por acidente em número no relatório.

### 7.2 Subconjunto-âncora contra inflação — e este é o risco central

Se as perguntas rascunhadas forem paráfrases leves da passagem-alvo, a busca densa
acerta todas trivialmente. O placar sobe, a recuperação não mudou, e **toda comparação
com as medições existentes se rompe em silêncio**. O gabarito teria ficado mais fácil,
não maior.

É o modo de falha mais perigoso deste trabalho porque se disfarça de sucesso.

Defesa: as 85 originais ficam textualmente intactas e marcadas com `baseline: true`, e
`tools/evaluate.py` passa a imprimir **dois placares** em toda tabela OVERALL:

```
config              top-1   top-3  recall@8     MRR
dense+lexical         81%     89%       93%   0.854   (baseline n=85)
dense+lexical          ??      ??        ??      ???   (completo  n=200)
```

A linha `baseline` é a medição real de `2026-07-31-ablacao-4-livros.txt`; a linha
`completo` fica em aberto de propósito, porque inventar um número aqui seria exatamente
o tipo de dado sem procedência que este subprojeto existe para evitar.

A leitura é direta:

- os dois se movem juntos → a mudança de recuperação é real
- só o completo se move → as perguntas novas são mais fáceis, e o número não vale
- só o baseline se move → a mudança ajuda o subconjunto antigo e não generaliza

**Precondição, e ela não é opcional:** os dois números só isolam dificuldade se forem
medidos **no mesmo corpus**. Adicionar livro adiciona distrator, e isso derruba o placar
das mesmas 85 perguntas sem que nada da busca tenha mudado — de 2 para 4 livros,
`dense+lexical` caiu de 88% para 81% em top-1 sem nenhuma alteração de código.

Portanto toda troca de corpus abre uma **geração nova de comparabilidade**. Dentro de
uma geração, o par `baseline`/`completo` responde "as perguntas novas são mais fáceis?".
Entre gerações, ele não responde nada, e a única leitura honesta é remedir a
configuração de referência no corpus novo antes de comparar qualquer coisa.

É por isso que o corpus foi promovido a entrada da spec: sem fixá-lo primeiro, esta
defesa não defende.

É o mesmo raciocínio que levou a impressão digital do corpus para dentro do cache do
harness: um instrumento precisa detectar quando ele próprio mudou.

O placar `baseline` continua comparável com toda medição em `docs/medicoes/`, o que
significa que ampliar o gabarito **não descarta o histórico**.

---

## 8. Impacto em `tools/evaluate.py`

Menor do que parece, porque o harness já foi construído prevendo crescimento.

**O cache não é invalidado.** `reusable()` compara a impressão digital do corpus e,
por entrada, o `id` e o texto da pergunta. Como as 85 não mudam de texto e o corpus não
muda, as 85 capturas existentes são reaproveitadas e só as 115 novas são consultadas. A
docstring da função já dizia isso: *"Per entry rather than all-or-nothing, so adding a
question to the gold set costs one capture, not forty-eight."*

**O que muda:**

- `metrics()` passa a ser chamada duas vezes por configuração — uma sobre o subconjunto
  `baseline`, uma sobre o total.
- `report()` imprime as duas linhas na tabela OVERALL, rotuladas com o `n`.
- `satisfies()` passa a exigir `anchor_books` também para `contains` — ver abaixo.
- A tabela TOP-1 BY QUERY KIND continua sobre o conjunto completo. Quebrá-la em dois
  produziria doze colunas e nenhuma clareza; o `kind` já é a decomposição relevante ali.
- A tabela DEGRADATION continua sobre o conjunto completo. Um acerto perdido é um acerto
  perdido, independente de quando a pergunta entrou.

**Custo de captura:** 115 perguntas × as estratégias configuradas, uma vez. Em CPU, é
minutos, não horas — é uma consulta por pergunta, não uma re-indexação.

### 8.1 `satisfies()` e o livro esperado

Hoje `satisfies()` trata `contains` como cego a livro:

```python
if "contains" in expect:
    return _normalise(expect["contains"]) in _normalise(fragment.text)
```

Com 4 livros isso é inócuo. Com 100, uma frase que ocorre em dois livros faz o harness
contar como acerto uma passagem do livro errado — o inverso do problema 2.3, e igualmente
silencioso.

A correção é acrescentar a checagem de `fragment.book_id in expect_anchor_books`, como
os ramos `division` e `paths` já fazem implicitamente ao carregarem `book_id`.

**Condição para fazer a mudança:** a verificação 6 tem que confirmar antes que nenhuma
das 45 `contains` existentes ocorre fora do seu `anchor_books`. Se confirmar, a mudança
é **provadamente um no-op hoje** e correta amanhã, e o histórico de medições continua
comparável. Se não confirmar, é achado a registrar em `docs/medicoes/` e resolver caso a
caso — não silenciar, e não fazer a mudança às cegas.

A ordem importa: verificar primeiro, mudar depois.

---

## 9. Testes

| teste | o que garante |
|---|---|
| `tests/test_gold_integrity.py` (estrutural) | verificações 1–4, sem banco |
| `tests/test_gold_integrity.py` (com banco) | verificações 5–9, com `skipif` |
| `tests/test_gold_integrity.py::test_baseline_intact` | as 85 `baseline` têm `id`, `question` e `expect` idênticos a um snapshot congelado |
| teste do próprio verificador | um gabarito sintético com uma falha plantada de cada tipo faz `verify_gold` reportá-la |

`test_baseline_intact` merece existir separado: ele é a garantia de §7.2, e sem ele nada
impede uma edição bem-intencionada de reescrever uma das 85 e quebrar a comparabilidade
com todo o histórico de medições.

O snapshot congelado é um arquivo novo, `tests/gold/baseline-85.json`, contendo só os
três campos comparados das 85 originais.

---

## 10. Riscos e decisões não tomadas

**Risco: as perguntas novas são mais fáceis.** Mitigado por §7.2, que o torna visível.
Não é eliminável — só detectável.

**Risco: `verify_gold.py` exige banco de pé.** Mitigado pela divisão de §5.3. As
verificações estruturais, que pegam a maioria dos erros de redação, rodam sem infra.

**Risco: 200 ainda é pouco.** ±2,8pp não detecta ganho de 2pp. Se alguma medição futura
encostar nessa borda, ampliar de novo — e o caminho estará construído, porque o
verificador e o relatório duplo não dependem do número.

**Decisão não tomada: gabarito por subconjunto de corpus.** Quando o acervo for a 100
livros, faria sentido ter perguntas específicas dos livros novos, e um recorte que meça
só o corpus antigo. Não desenhado aqui porque depende de quais livros entram, o que
ainda não está decidido. `anchor_books` deixa a porta aberta — o recorte seria uma
consulta sobre esse campo, não uma mudança de schema.

**Decisão não tomada: indexar notas de rodapé.** O inventário que motivou este trabalho
encontrou que as notas não vão para o Qdrant e só entram na expansão de vizinhança
pós-busca. Uma pergunta cuja resposta está numa nota não é achável pela busca vetorial,
e o gabarito não tem nenhuma que teste isso. Registrado como lacuna conhecida; corrigir
seria mudança de recuperação, que §1 põe fora de escopo.

**Decisão não tomada: normalização ortográfica histórica.** `docs/medicoes/2026-07-31-
ablacao-4-livros.txt` §7 separou `spelling_drift` em duas classes e resolveu só a de
acento. A classe de consoante (`aggregado`/`agregado`, `theoria`/`teoria`) continua fora
de alcance. Com `spelling_drift` indo de 5 para 25 perguntas, essa decisão passa a ser
mensurável — mas é trabalho de outro subprojeto.
