# Acervo 1.1.0

Criado em 2026-11-21 como acervo de desenvolvimento (29 livros curados, porta
8001). Foi produção de 2026-11-28 a 2026-11-30, ficou guardado enquanto a 1.1.1
servia, e **voltou a servir na porta 8000 em 2026-12-01**, com o crescimento
desligado: o gutenberg.org entrou em manutenção (503) e o gutendex.com parou de
responder, então a 1.1.1 foi pausada (ver `docs/medicoes/crescimento-1.1.1.md`,
entrada de 2026-12-01).

```powershell
$env:ACERVO_VERSION='1.1.0'; $env:API_PORT='8000'; & C:\dev\research\.venv\Scripts\acervo-api.exe
```

**Estado em 2026-12-03: 78 livros**, todos com ingestão `completed`, vetores de
fragmento e de catálogo no Qdrant e ecos no Neo4j. São os 29 curados mais 49
ingeridos do cache local (`.cache_gutendex/`) em 2026-12-01, sem rede.

## Como chegou a 78

- **29 curados** (2026-11-22): ver "Os 29 curados" abaixo.
- **+54 do cache** (2026-12-01): todo livro com HTML e metadado em
  `.cache_gutendex/` que a 1.1.0 ainda não tinha, ingerido com a anotação na
  etapa 7. O 49228 (Brentano) foi recusado pelo portão de cobertura (83,3%).
- **−5 duplicados** (2026-12-03), removidos por `DELETE /books/{id}`:
  22453 (o audiolivro do Bennett: o HTML é a lista de faixas), 6920 (mesma
  tradução de Long que o 15877), 1497 (mesmo Jowett que o 55201), 34967 e
  36520 (os volumes da 1ª edição do *Descent of Man*, que o 2300 traz
  inteiro). Ficou a edição maior de cada par.
- **Fora de propósito:** 12 HTMLs do cache sem o JSON do Gutendex (150, 1228,
  1342, 1636, 1661, 1672, 1750, 13846, 19719, 19942, 24401, 43098) não foram
  ingeridos: o usuário decidiu não usar o metadado do catálogo offline. O
  24401 continua com gabarito em `tests/gold/books/` sem estar no acervo.

**Mesma obra em mais de uma edição ou idioma, mantidas de propósito** (o
original ao lado da tradução serve à busca entre idiomas, mas os ecos mais
fortes de cada um apontam para o par): Kant 4280 (en) / 6342 (1781) / 6343
(1787); Laozi 216 (Legge) / 7337 (zh) / 49965 (Linnell, en+zh); Nietzsche 1998
/ 7205 (*Zaratustra*); Steiner 53493 / 55761; Marco Aurélio 2680 / 15877
(Long) / 55317 (Chrystal). 52914/52915 e 57628/57634 são volumes, não cópias.

**Chineses sub-fragmentados:** 7337 (1 fragmento), 25696 (1), 7341 (4) e 24059
(22). O chunker conta palavras por espaço, e texto sem espaço vira um bloco só.

## Anotação

Prompt `a3`, provider `codex`. Contado em `fragment_annotation` em 2026-12-03
(elegível = indexável, ≥ 40 palavras, papel anotável):

- **Completos (30):** os 16 de filosofia curados — 56852, 60333, 4363, 55761,
  4280, 57628, 55201, 37358, 35958, 57634, 216, 2680, 1600, 1656, 1658, 34901 —
  e 14 do cache — 59, 871, 935, 6343, 10661, 11634, 15877, 23639, 24059,
  25696, 40409, 45109, 49316, 57342.
- **Parciais (8):** 2300 (490/681), 6698 (70/382), 9184 (129/425), 9904
  (418/423), 27511 (159/178), 30202 (15/206), 49965 (9/87), 59709 (148/291).
- **Sem anotação, por decisão (13):** a ficção curada, que serve só ao
  gabarito da busca — 11, 12, 84, 2000, 4650, 8698, 16425, 22622, 54829,
  55682, 55752, 57001, 67740.
- **Sem anotação, pendentes (27):** 1695, 1998, 2017, 2274, 3207, 3296, 3800,
  6342, 7205, 7337, 7341, 7514, 8438, 17147, 18269, 23145, 35839, 52109,
  52190, 52821, 52914, 52915, 53493, 55317, 64488, 70091, 77186.

Os pendentes e o resto dos parciais somam ~6.900 fragmentos. A etapa 7 parou
pela cota do Codex (HTTP 429, a última em 2026-12-03 00:58 UTC); relançar
`POST /books/{id}/annotate` (ou `POST /admin/annotations/backfill`) retoma pelo
`text_sha`, sem repetir o que já foi feito.

## A mente (Fase 3)

**Primeira rodada, 2026-11-25** (16 livros de filosofia; ver
`docs/medicoes/2026-11-25-resolucao-de-conceitos.txt` e
`docs/medicoes/2026-11-25-relacoes.txt`): 3.522 fragmentos `ok`, 22.632
afirmações; conceitos de 10.092 para 9.398 (239 fusões por vetor, 455 pelo
juiz, 1.959 ligações); 711 pares de eco julgados com o `r3`, 268 relações;
mente projetada no Neo4j; auditoria humana 40/40.

**Segunda rodada, enfileirada em 2026-12-03** para os livros do cache: antes
dela, 18.748 conceitos no Postgres contra 9.398 vetores de rótulo no Qdrant, 26
livros com afirmações e nenhum `relation_run`, e o grafo com conceitos de
2026-11-26. Jobs, na ordem da fila: `resolve_concepts` (7160a6b0d852),
`relate_backfill` (a4f631a5ff4f), `project_mind` (e9de46a17068). Os livros
ainda sem anotação ficam de fora; depois de anotá-los, rodar os três de novo
(resolver e relacionar retomam pelo que já está gravado).

## Os 29 curados

| grupo | livros | para quê |
|---|---|---|
| gabarito de anotação | 4280, 4363, 55201, 55761, 56852, 57628, 60333 | `tools/evaluate_annotations.py` e os testes `live` das âncoras do gabarito (`tests/gold/annotations/`) |
| gabarito de busca | 11, 12, 84, 1600, 1656, 1658, 2000, 2680, 4650, 8698, 16425, 22622, 34901, 54829, 55201, 55682, 55752, 57001, 67740 | `tools/evaluate.py` e `tools/verify_gold.py` (`tests/gold/books/`); o 24401 do gabarito não está no acervo |
| temas de controle do forge | 57634 (James, vol. 2: o capítulo da vontade, *obstructed will*), 216 (*Tao Teh King*), 2680 (Marco Aurélio) | "procrastinar" e "o que não controlamos", os temas que a Fase 4 compara nos dois caminhos do forge |
| pares para a Fase 3 | 37358 (*Determinism or Free-Will?*), 35958 (*A Review of Edwards's "Inquiry into the Freedom of the Will"*) | livre-arbítrio discutido por vários autores (com Bergson, James e Steiner): pares `ECHOES` entre livros para `RelateClaims`; 35958 e 37358 são os livros em que o religamento do grafo foi medido |

55201 está nos dois gabaritos. Os testes `live` que nomeiam livro pedem 2680
(`test_api_live`) e 2680/55752 (`test_job_repository`), ambos na lista.

## Os 49 do cache

| livro | título | autor | idioma |
|---|---|---|---|
| 59 | Discourse on the Method | Descartes | en |
| 871 | The Golden Sayings of Epictetus | Epicteto | en |
| 935 | Self Help | Samuel Smiles | en |
| 1695 | The Man Who Was Thursday | Chesterton | en |
| 1998 | Thus Spake Zarathustra | Nietzsche | en |
| 2017 | Dhammapada | — | en |
| 2274 | How to Live on 24 Hours a Day | Arnold Bennett | en |
| 2300 | The Descent of Man | Darwin | en |
| 3207 | Leviathan | Hobbes | en |
| 3296 | The Confessions of St. Augustine | Agostinho | en |
| 3800 | Ethics | Spinoza | en |
| 6342 | Kritik der reinen Vernunft (1781) | Kant | de |
| 6343 | Kritik der reinen Vernunft (1787) | Kant | de |
| 6698 | Phänomenologie des Geistes | Hegel | de |
| 7205 | Also sprach Zarathustra | Nietzsche | de |
| 7337 | 道德經 | Laozi | zh |
| 7341 | 列子 | Liezi | zh |
| 7514 | A Guide to Stoicism | St. George Stock | en |
| 8438 | The Nicomachean Ethics | Aristóteles | en |
| 9184 | The Spirit of St. Francis de Sales | Jean-Pierre Camus | en |
| 9904 | The History of Pendennis, vol. 2 | Thackeray | en |
| 10661 | Discourses of Epictetus with the Encheiridion | Epicteto | en |
| 11634 | Human Nature in Politics | Graham Wallas | en |
| 15877 | Thoughts of Marcus Aurelius Antoninus | Marco Aurélio (Long) | en |
| 17147 | Theodicy | Leibniz | en |
| 18269 | Pascal's Pensées | Pascal | en |
| 23145 | A Illustre Casa de Ramires | Eça de Queirós | pt |
| 23639 | Plutarch's Morals | Plutarco | en |
| 24059 | 淮南子 | Liu An | zh |
| 25696 | 抱朴子 | Ge Hong | zh |
| 27511 | The Free Range | Francis W. Sullivan | en |
| 30202 | Flowers of Freethought (First Series) | G. W. Foote | en |
| 35839 | An Examination of President Edwards' Inquiry | Albert T. Bledsoe | en |
| 40409 | Os Maias | Eça de Queirós | pt |
| 45109 | The Enchiridion | Epicteto | en |
| 49316 | The Philosophy of Friedrich Nietzsche | Mencken | en |
| 49965 | Dao De Jing (Linnell) | Laozi | en, zh |
| 52109 | Viettelijän päiväkirja | Kierkegaard | fi |
| 52190 | Ecce Homo | Nietzsche | en |
| 52821 | Prolegomena to Any Future Metaphysics | Kant | en |
| 52914 | The Will to Power, livros I e II | Nietzsche | en |
| 52915 | The Will to Power, livros III e IV | Nietzsche | en |
| 53493 | Die Philosophie der Freiheit | Steiner | de |
| 55317 | The Meditations (Chrystal) | Marco Aurélio | en |
| 57342 | Lives and Opinions of Eminent Philosophers | Diógenes Laércio | en |
| 59709 | Chuang Tzu | Zhuangzi | en |
| 64488 | Roman Stoicism | E. Vernon Arnold | en |
| 70091 | Six Metaphysical Meditations | Descartes | en |
| 77186 | The Passing of the Phantoms | Charles J. Patten | en |

## Recriar

Os 78, com o Gutenberg de volta (o cache cobre todos hoje):

```bash
for b in 11 12 59 84 216 871 935 1600 1656 1658 1695 1998 2000 2017 2274 \
         2300 2680 3207 3296 3800 4280 4363 4650 6342 6343 6698 7205 7337 \
         7341 7514 8438 8698 9184 9904 10661 11634 15877 16425 17147 18269 \
         22622 23145 23639 24059 25696 27511 30202 34901 35839 35958 37358 \
         40409 45109 49316 49965 52109 52190 52821 52914 52915 53493 54829 \
         55201 55317 55682 55752 55761 56852 57001 57342 57628 57634 59709 \
         60333 64488 67740 70091 77186; do
  curl -s -X POST 127.0.0.1:8000/books/$b/ingest -H 'content-type: application/json' -d '{}'
done
```

Sem anotar na ingestão (a anotação decidida à parte, porque é ela que custa
cota):

```powershell
$env:ANNOTATE_ON_INGEST='false'; $env:ACERVO_VERSION='1.1.0'; $env:API_PORT='8000'; & C:\dev\research\.venv\Scripts\acervo-api.exe
```
