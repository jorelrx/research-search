# Acervo 1.1.0 — o acervo de desenvolvimento

Criado em 2026-11-21. O 1.0.1 (41 livros) continua servindo o forge-videos na
porta 8000; o 1.1.0 é onde as fases da mente de conhecimento são construídas e
medidas, na porta 8001. Anotar os 41 livros do 1.0.1 custaria ~66 h de cota
com o prompt `a3`; este subconjunto tem só o que a implementação e os testes
precisam.

Ingerido com `ANNOTATE_ON_INGEST=false`: a anotação de cada livro é decidida
à parte, porque é ela que custa cota.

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
