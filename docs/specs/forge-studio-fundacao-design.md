# Forge Studio — Fundação: Acervo + Curador + Caçador de Temas + Aperfeiçoamento

Data: 2026-08-19
Status: design (aprovado em brainstorming, pendente de revisão do usuário)

## Propósito

Fundação do "estúdio de criação de vídeos de filosofia" — um sistema onde agentes
(gatilho/cron) expandem e exploram um acervo de livros reais para alimentar um
backlog de pautas **comprovadamente sustentáveis por citações reais**.

Esta spec cobre SÓ a fundação (fases 0–1 do plano geral):
- Acervo como fonte da verdade
- Agente Curador (ingestão por gatilho)
- Agente Caçador de Temas (proposta determinística + título por LLM)
- Loop interno de aperfeiçoamento (mapa de afinidade)

Fora do escopo desta spec (fases posteriores): roteiro, TTS/narração, edição de
vídeo, publicação YouTube, e o loop externo do Analista de Performance (que depende
de métricas do YouTube após a publicação).

## Decisões já tomadas (brainstorming)

1. **Fusão de fontes:** acervo (research) é primário para citações ancoradas no
   Gutenberg; SEP + LibriVox (já em knowledge_cache do forge) são complemento
   (contexto histórico e voz real).
2. **Coordenação híbrida:** Curador + Caçador rodam em background (cron) alimentando
   um backlog de pautas; produção (pesquisa→publicação) é fluxo orquestrado, disparado
   por pauta do backlog.
3. **Caçador híbrido:** proposta de pauta é DETERMINÍSTICA (cruzamento livro × lentes
   fixas + sondagem do acervo). LLM é usado SÓ para transformar o ângulo validado em
   título chamativo de YouTube (hook de clique). A raiz da pauta nunca passa por LLM.
4. (Assumido) Voz de narração = clone da voz do dono (`ref.wav` no forge). Pertence à
   fase de narração, não a esta spec.

## Componentes

### A. Acervo (fonte da verdade) — já existe em C:/dev/research

Exposições usadas pela fundação (CLI `acervo`):
- `acervo list`            → catálogo: id, título, autor, cobertura, stage
- `acervo discover "<q>"`  → candidatos Gutendex (id, título, autor, lang, downloads)
- `acervo ingest <id>`     → 4 etapas; pula se stage=completed (idempotente)
- `acervo search "Q" --json` → passagens: top-1 score, book_title, authors, url (âncora)
- `acervo search --interactive` → carrega BGE-M3 1x, aceita várias perguntas no loop
  (15–25s load, ~10s/query). É a ferramenta de SONDAGEM do Caçador.

Complemento (em C:/dev/forge-videos/output/knowledge_cache): SEP (*.html) e LibriVox.

Métricas conhecidas do acervo (CLAUDE.md): top-1 ≈ 81%, top-3 89→92%, recall@8
93→95%, MRR 0.854→0.864. Conjunto-ouro cobre 4 de 20 livros — a sondagem do Caçador é
o validador vivo melhor que o gold estático.

### B. Curador (agente de ingestão por gatilho)

Nunca ingere por conta própria. Gatilhos:
- G1 (gap de público): Caçador MODO 2 sinaliza "público quer X, acervo devolveu baixo".
- G2 (fraqueza de cobertura): Caçador MODO 1 quer pauta sobre Y, nenhum livro responde.

Fluxo do Curador:
1. `acervo discover "X"` → candidatos ordenados por download_count (proxy de autoridade).
2. Filtra: idioma = pt se pauta for pt (senão en); já ingerido → skip; download_count
   alto preferencial.
3. `acervo ingest <id>` (4 etapas: fetch/parse → fragment → Postgres → Qdrant).
4. Ingestion também da SEP sobre X (survey confiável) quando aplicável.
5. Verifica `acervo list` = completed; senão → log de falha.

Guardas: não ingere com coverage < 90% (ingest já recusa sem --reingest); não duplica
(idempotência do research); se Gutenberg não tiver o livro → registra lacuna, pode cair
para SEP/web, NUNCA inventa.

### C. Caçador de Temas

Proposta sempre carrega PROVA de sustentação. Dois modos.

MODO 1 — a partir do acervo (determinístico):
1. `acervo list` → (livro, autor, divisões/TOC).
2. Cruzamento com LISTA DE LENTES fixa (curada 1x, sem LLM):
   [ansiedade, FOMO, redes sociais, morte, amor, liberdade, trabalho, vício,
    propósito, ego, medo, felicidade, política, dinheiro, solidão, identidade,
    virtude, paciência, ódio, …].
3. Monta perguntas: para cada livro L × lente V → "o que <autor> diz sobre <V>?".
4. SONDAGEM EM LOTE: 1x `acervo search --interactive`, todas as perguntas numa sessão
   (paga o load 1x). Coleta (livro, lente, top_1_score).
5. Filtra por score: top-1 alto → (livro, lente) = pauta SÓLIDA; baixo → descarta.
6. Ângulo legível: "Estoicismo para ansiedade" (Meditações, score 0.9).
7. LLM (só aqui) → título chamativo de YouTube a partir do ângulo validado.

MODO 2 — a partir do público (sinal de demanda, sem LLM paga):
- Fontes: YouTube autocomplete (suggestqueries.google.com/complete/search?q=…),
  Reddit (reddit.com/r/stoicism+askphilosophy/search.json?q=…). Tendências de canais
  grandes como fase opcional.
- Para cada sinal popular T: `acervo search "T"`.
  - alto → pauta tem DEMANDA + ACERVO (prioridade máxima).
  - baixo → GAP: manda gatilho G1 ao Curador ingerir livro sobre T.

SAÍDA → backlog:
```
proposta = {
  título_sugerido,           # LLM (hook de clique)
  ângulo,                    # determinístico
  livros_que_sustentam: [{id, título, top_1_score}],   # PROVA
  sinal_de_demanda: [fontes],                          # se houver (MODO 2)
  confiança: alta | média,
  status: proposta
}
```

### D. Aperfeiçoamento

Loop interno (não depende de público):
- Cada ingestão do Curador aumenta o espaço (livro × lente) que o Caçador sonda.
- Acumula (livro, lente, top_1_score) → MAPA DE AFINIDADE do estúdio:
  República ≈ justiça/estado/FOMO; Meditações ≈ ansiedade/controle/ego; etc.
  É conhecimento do estúdio, não da LLM.

Loop externo (fase posterior, Analista de Performance):
- Vídeo publicado → após 7–14 dias, Analista devolve veredito.
- PLAYBOOK de ângulos (estoicismo aplicado funciona / Fichte não) → Caçador pesa o
  ranking do backlog por histórico. Fica FORA desta spec.

### E. Backlog (memória compartilhada)

Store simples (JSON ou SQLite). Campos:
```
pauta = {
  proposta:   { ângulo, livros_que_sustentam[], sinal_demanda[], confiança },
  status:     proposta → aprovada → em_produção → publicada → avaliada,
  veredito:   SUCESSO | MEDIANO | FRACASSO,          # Analista (loop externo, fora da spec)
  diagnóstico: "perdeu em 3:40" / "CTR baixo",
  aprendizado: "ângulos de estoicismo aplicado funcionam",   # → Caçador
  afinidade:  { livro_id: [lentes com score alto] }          # loop interno
}
```

## Guardas

| Risco | Guarda |
|-------|--------|
| Pauta sem livro (alucinação de tema) | `livros_que_sustentam` vazio → `bloqueada_por_acervo` |
| Curador ingere lixo | só por gatilho + download_count canônico + skip se completed |
| Sondagem cara (BGE-M3) | tudo em 1 sessão `--interactive` |
| Acervo estagna | Curador fecha gaps do MODO 2 |
| Caçador repetitivo | mapa de afinidade + playbook externo diversificam |

## Fora de escopo (explícito)

Roteirista, Revisor de Fidelidade, Narrador (TTS/OmniVoice), Editor de Vídeo,
Publicador (YouTube), Analista de Performance, loop externo de aperfeiçoamento.
Cada um vira spec própria na fase de produção.
