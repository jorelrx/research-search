# Acervo 1.1.0 — o acervo de desenvolvimento

Criado em 2026-11-21. O 1.0.1 (41 livros) continua servindo o forge-videos na
porta 8000; o 1.1.0 é onde as fases da mente de conhecimento são construídas e
medidas, na porta 8001. Anotar os 41 livros do 1.0.1 custaria ~66 h de cota
com o prompt `a3`; este subconjunto tem só o que a implementação e os testes
precisam.

Ingerido com `ANNOTATE_ON_INGEST=false`: a anotação de cada livro é decidida
à parte, porque é ela que custa cota.

**Anotados com o prompt `a3`** (enfileirados em 2026-11-22, um
`POST /books/{id}/annotate` por livro, cerca de 3.600 fragmentos e 24 h de
cota): os 16 livros de filosofia — 56852, 60333, 4363, 55761, 4280, 57628,
55201 (gabarito de anotação), 37358, 35958 (pares de livre-arbítrio), 57634,
216, 2680 (temas de controle), 1600, 1656, 1658 (Platão) e 34901 (Mill). Os
13 de ficção ficam sem anotação: servem só ao gabarito da busca. É o ponto de
partida do plano da Fase 3 (`docs/superpowers/plans/2026-11-22-mente-fase-3-relacoes.md`).

**Estado em 2026-11-25** (contado em `fragment_annotation`): 11 livros
anotados por inteiro — 56852, 60333, 4363, 55761, 4280, 57628, 55201, 37358,
35958, 57634 e 216, 3.039 fragmentos `ok`, 19.704 afirmações e 8.889
conceitos. A cota do Codex acabou às 02:40 UTC (HTTP 429) com o 2680 em 18
fragmentos, e os jobs de 2680, 1600, 1656, 1658 e 34901 terminaram `failed`.
Relançá-los retoma pelo `text_sha`, sem repetir o que já foi feito.

**Fase 3, ainda não rodada aqui:** nenhuma fusão de conceitos (`concept_merge`
vazia), nenhuma relação (`claim_relation` vazia) e a mente não foi projetada
no grafo. As tabelas, o tipo de job e as constraints do Neo4j já estão
aplicados. A ordem, quando a anotação terminar e a API da 8001 for
reiniciada com o código novo: `POST /admin/concepts/resolve` (depois da
prévia com o juiz lida por uma pessoa), `POST /books/37358/relate` e
`POST /books/35958/relate` para calibrar `RELATE_MIN_ECHO`,
`POST /admin/relations/backfill`, `POST /admin/mind/project` e a auditoria
(`tools/audit_relations.py`).

Para anotar de novo depois de recriar:

```bash
for b in 56852 60333 4363 55761 4280 57628 55201 37358 35958 57634 216 2680 \
         1600 1656 1658 34901; do
  curl -s -X POST 127.0.0.1:8001/books/$b/annotate -H 'content-type: application/json' -d '{}'
done
```

## Os 30 livros

| grupo | livros | para quê |
|---|---|---|
| gabarito de anotação | 4280, 4363, 55201, 55761, 56852, 57628, 60333 | `tools/evaluate_annotations.py` e os testes `live` das âncoras do gabarito (`tests/gold/annotations/`) |
| gabarito de busca | 11, 12, 84, 1600, 1656, 1658, 2000, 2680, 4650, 8698, 16425, 22622, 24401, 34901, 54829, 55201, 55682, 55752, 57001, 67740 | `tools/evaluate.py` e `tools/verify_gold.py` com cobertura inteira (`tests/gold/books/`): toda mudança na busca da Fase 4 é medida contra a tabela de degradação |
| temas de controle do forge | 57634 (James, vol. 2: o capítulo da vontade, *obstructed will*), 216 (*Tao Teh King*), 2680 (Marco Aurélio) | "procrastinar" e "o que não controlamos", os temas que a Fase 4 compara nos dois caminhos do forge |
| pares para a Fase 3 | 37358 (*Determinism or Free-Will?*), 35958 (*A Review of Edwards's "Inquiry into the Freedom of the Will"*) | livre-arbítrio discutido por vários autores (com Bergson, James e Steiner): pares `ECHOES` entre livros para `RelateClaims`; 35958 e 37358 são os livros em que o religamento do grafo foi medido |

55201 está nos dois gabaritos. Os testes `live` que nomeiam livro pedem 2680
(`test_api_live`) e 2680/55752 (`test_job_repository`), ambos na lista.

## Recriar

```bash
for b in 4280 4363 55201 55761 56852 57628 60333 57634 216 37358 35958 2680 \
         11 12 84 1600 1656 1658 2000 4650 8698 16425 22622 24401 34901 \
         54829 55682 55752 57001 67740; do
  curl -s -X POST 127.0.0.1:8001/books/$b/ingest -H 'content-type: application/json' -d '{}'
done
```

Com a API de desenvolvimento rodando sem anotação na ingestão:

```powershell
$env:ANNOTATE_ON_INGEST='false'; acervo-api
```
