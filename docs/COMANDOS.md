# Referência de comandos

Uma linha por comando e por flag, nas três interfaces executáveis do acervo
semântico. Formas gerais:

```
python -m infra    <comando>
python -m research <comando> [args] [flags]
python -m search    "<pergunta>" [flags]   |   python -m search --interativo [flags]
```

Todos os comandos rodam a partir da raiz do repositório. Para o passo a passo com
explicação de cada saída, veja [`COMO_USAR.md`](COMO_USAR.md).

## `infra` — sobe/derruba/inspeciona os três bancos

| Comando/flag | O que faz |
|---|---|
| `start` | Sobe Postgres/Qdrant/Neo4j (Docker Compose), espera o healthcheck de cada um, aplica o esquema SQL, cria as coleções do Qdrant e as constraints do Neo4j. Idempotente. |
| `stop` | Derruba os containers e a rede Docker. Os dados ficam nos volumes Docker — não são apagados. |
| `status` | Reporta a saúde dos três bancos (`ok`/`FORA`) e, se todos `ok`, a contagem de livros/fragmentos no acervo. Sai com código `1` se algum serviço estiver `FORA`. |
| `reset` | **Apaga todos os dados dos três bancos, sem volta.** Pede confirmação digitando literalmente `APAGAR`; qualquer outra entrada cancela. Depois de zerar, sobe a infraestrutura de novo (vazia). |

Exemplo de saída — `python -m infra start` (primeira subida):

```
 postgres Pulling / Pulled
 neo4j Pulling / Pulled
 qdrant Pulling / Pulled
 Network research_default  Created
 Container acervo-postgres  Started
 Container acervo-qdrant  Started
 Container acervo-neo4j  Started
subindo os containers…
  qdrant: pronto
  postgres: pronto
  neo4j: pronto
aplicando o esquema do Postgres…
criando as coleções do Qdrant…
  criadas: fragmentos, divisoes, entidades
aplicando as constraints do Neo4j…
infraestrutura pronta.
```

Exemplo de saída — `python -m infra status` (acervo com livros ingeridos):

```
  ok    postgres   PostgreSQL 16.14 (Debian 16.14-1.pgdg13+1) on x86_64-pc-linux-gnu
  ok    qdrant     3 coleções
  ok    neo4j      conectado

  acervo: 3 livros · 310 fragmentos
```

Exemplo de saída — `python -m infra status` com os containers derrubados:

```
  FORA  postgres   connection timeout expired
  FORA  qdrant     [WinError 10061] Nenhuma conexão pôde ser feita porque a máquina de destino as recusou ativamente
  FORA  neo4j      Couldn't connect to localhost:7687 (resolved to ('[::1]:7687', '127.0.0.1:7687')):

  3 serviço(s) fora. rode:  python -m infra start
```

## `research` — descobre e escreve no acervo (nunca lê para responder pergunta)

| Comando | Args | Flags | O que faz |
|---|---|---|---|
| `descobrir` | `termo` (obrigatório) | | Consulta o Gutendex por `termo` em duas frentes — busca de título/autor **e** de assunto/estante — e funde os resultados por id, ordenados por popularidade (`download_count`). Imprime uma tabela e sugere o comando de ingestão dos 5 primeiros. |
| | | `--idioma XX` | Filtra os resultados por código de idioma (ex. `pt`, `en`). |
| | | `--limite N` | Quantos resultados trazer da API (padrão `10`). |
| | | `--ingerir-todos` | Depois de listar, ingere automaticamente todos os resultados encontrados. |
| | | `--forcar` | Combinado com `--ingerir-todos`, ignora a porta de cobertura mínima em cada ingestão. |
| `ingerir` | `ids` (um ou mais, obrigatório) | | Para cada id, roda os 6 passos: obtém e parseia o livro (`gutendex_pro` V5), fragmenta, grava texto no Postgres, vetoriza+grava no Qdrant, grava o grafo estrutural no Neo4j e extrai o grafo de conhecimento (spaCy+GLiNER+GLiREL, sem LLM). Para na etapa 1 se a cobertura de texto ficar abaixo de `COBERTURA_MINIMA` (padrão 90%). Imprime `balanço: N ingeridos · M falhos` ao final; sai com código `1` se `M > 0`. |
| | | `--forcar` | Ignora a porta de cobertura mínima (ingere mesmo com texto parcialmente perdido pelo parser). |
| `listar` | | | Lista os livros já no acervo: id, título, cobertura, contagem de fragmentos nos três bancos e etapa da ingestão (`concluido`, `texto`, `vetores`, `grafo`, `conhecimento` ou `sem ingestão`). Mostra `parcial` quando as contagens não fecham. |
| `enriquecer` | `ids` (um ou mais, obrigatório) | | **Opcional.** Passe de LLM sobre um livro já ingerido: monta janelas de fragmentos (~`JANELA_EXTRACAO` tokens), pede ao modelo entidades e relações, grava tudo como asserções e consolida no grafo ao final. Custa tokens. Configurado por `LLM_PROVEDOR`/`LLM_MODELO` no `.env`. |
| `consolidar` | `ids` (um ou mais, obrigatório) | | Recalcula `Entidade`/`MENCIONA`/`RELACIONA` no Neo4j a partir das asserções já gravadas no Postgres. Não chama LLM e não custa nada — rode depois de mudar `NIVEL_MODELO` ou a fórmula de peso. Já roda sozinho no fim de `ingerir` e de `enriquecer`. |
| `remover` | `ids` (um ou mais, obrigatório) | | Remove um ou mais livros do acervo — Neo4j primeiro, depois Qdrant, depois Postgres (ordem inversa da escrita, para nunca sobrar órfão). |

Exemplo de saída — `python -m research descobrir "plato"`:

```
      id  título                                        autor                        idi   downloads
    1656  Apology                                       Plato                        en       25,641
    1658  Phaedo                                        Plato                        en       22,798
   55201  The Republic of Plato                         Plato                        en       22,538
    1600  Symposium                                     Plato                        en       20,996
    1636  Phaedrus                                      Plato                        en       19,348
   ...

 ingerir:  python -m research ingerir 1656 1658 55201 1600 1636
```

Exemplo de saída — `python -m research ingerir 1656`:

```
=== livro 1656 ===
1/6 obtendo e parseando…
    Apology · cobertura 100.0% · confiança 0.88
2/6 fragmentando…
    34 fragmentos (34 indexáveis)
3/6 gravando texto no Postgres…
4/6 vetorizando e gravando no Qdrant…
  vetores: 32/34
  vetores: 34/34
5/6 gravando grafo estrutural no Neo4j…
6/6 extraindo conhecimento (spaCy+GLiNER+GLiREL, sem LLM)…
    conhecimento (grátis) 1656 · local:gliner_glirel · 34 fragmentos · 34 ok · 0 erro
    concluído: 34 fragmentos · 34 vetores

balanço: 1 ingeridos · 0 falhos
```

As etapas 5 e 6 povoam o Neo4j: a **5** escreve a Camada 1 (grafo estrutural — nós
`Livro`/`Divisao`/`Fragmento` e suas arestas) e a **6** escreve a Camada 2 (grafo de
conhecimento — `Entidade`, `MENCIONA`, `RELACIONA`). As duas são **obrigatórias**: não
há flag para pular. A etapa 6 depende dos modelos de idioma do spaCy
(`python -m spacy download pt_core_news_sm en_core_web_sm`); sem eles ela falha em
todos os fragmentos e a ingestão do livro é abortada com erro.

Quando a cobertura fica abaixo de `COBERTURA_MINIMA` e `--forcar` não foi passado, a
etapa 1 imprime até 5 avisos do parser e levanta `CoberturaInsuficiente`; `research
ingerir` captura isso como qualquer outra falha e imprime `FALHOU: cobertura NN.N%
abaixo de 90%. use --forcar para ignorar.` antes do `balanço:` final, contando esse id
entre os falhos.

Exemplo de saída — `python -m research listar`:

```
      id  título                                      cob     pg    idx     qd    neo  etapa
      11  Alice's Adventures in Wonderland          99.6%     92     91     91     92  concluido
    1656  Apology                                  100.0%     34     34     34     34  concluido
    2680  Meditations                               99.8%    184    184    184    184  concluido
```

As quatro contagens são o teste de consistência entre bancos: `pg` é o total de
fragmentos no Postgres, `idx` são só os **indexáveis**, `qd` são os pontos no Qdrant e
`neo` são os nós `Fragmento` no Neo4j.

> A coluna `qd` (pontos no Qdrant) é maior que `idx` (fragmentos indexáveis) por
> construção: o índice guarda um ponto por **trecho** de ~150 palavras, e um
> fragmento tem vários. Ver `docs/superpowers/specs/2026-07-28-recuperacao-small-to-big-design.md`.

O esperado é `qd >= idx` e `pg == neo` — o Qdrant só recebe fragmentos indexáveis
(e vários pontos por fragmento), enquanto o Neo4j recebe todos os fragmentos (um nó
cada). Quando a etapa está `concluido` mas `qd < idx` ou `pg != neo`, a coluna vira
`parcial`; reingerir o livro (`python -m research ingerir <id>`) costuma resolver.

### Enriquecimento por LLM e consolidação

O grafo de conhecimento (`Entidade`, `MENCIONA`, `RELACIONA`) é povoado de graça na
etapa 6 de `ingerir`. `enriquecer` é um passe **opcional e adicional**, que paga tokens
para um LLM ler o mesmo livro e votar de novo:

```bash
python -m research enriquecer 1656      # passe de LLM (custa tokens)
python -m research consolidar 1656      # recalcula os pesos (de graça)
```

Os dois caminhos gravam na mesma tabela `assercao` — nenhum sobrescreve o outro, é um
livro-razão append-only. `consolidar` combina os votos por **noisy-OR**: agrega
primeiro dentro de cada `(provedor, modelo)`, pegando o voto mais forte daquele modelo,
e só então combina modelos **distintos**. Por isso rodar o mesmo modelo várias vezes
não aumenta o peso de nada — só um segundo modelo concordando aumenta. As propriedades
`peso`, `concordancia` (quantos modelos distintos) e `modelos` de cada nó `Entidade`
registram esse cálculo.

> `enriquecer` **não é resumível**: cada chamada abre um passe novo e reprocessa o
> livro inteiro do zero, inclusive as janelas que já tinham dado certo antes. Depois de
> uma falha parcial, rodar de novo custa o livro inteiro em tokens.

## `search` — só lê do acervo, nunca escreve (exceto o registro de lacunas)

| Comando/argumento | Flags | O que faz |
|---|---|---|
| `"<pergunta>"` (posicional) | | Roda a busca e imprime as passagens encontradas. Obrigatório, a menos que `--interativo` seja usado. |
| | `--interativo` | Carrega o modelo BGE-M3 uma vez (15–25 s em CPU) e aceita várias perguntas seguidas em loop (`Ctrl+C` para sair). Evita pagar o carregamento a cada pergunta. |
| | `--livro N` (repetível) | Filtra por id de livro. |
| | `--autor NOME` (repetível) | Filtra por nome de autor. |
| | `--idioma XX` | Filtra por idioma. |
| | `--papel PAPEL` | Filtra pelo `papel` semântico da divisão (`conteudo`, `prefacio`, `introducao`, …). |
| | `--voz VOZ` | Filtra por quem "fala" no fragmento (`autor`, `tradutor`, `editor`…). |
| | `--top N` | Quantas passagens retornar (padrão: `TOP_PADRAO` do `.env`, `8`). |
| | `--trecho N` | Palavras exibidas por passagem (padrão `120`; `0` = texto do fragmento inteiro). |
| | `--explicar` | Mostra, por passagem, o score bruto de cada estratégia que a encontrou. |
| | `--json` | Imprime o resultado no contrato JSON estável em vez do texto formatado (nada em `stdout` além do JSON — seguro para `| python -m json.tool` ou pipes). |

Exemplo de saída — `python -m search "what is justice?"`:

```
"what is justice?"          8 passagens · 100 candidatos · 10873 ms

┌ 1 ─ score 0.032 ─ densa+esparsa ───────────────────────────
│ Apology › APOLOGY
│ Apology · Plato
│ caminho 3.f18 · voz autor · confiança 0.90
│
│ But, setting aside the question of public opinion, there seems to be
│ something wrong in asking a favour of a judge, and thus procuring an
│ acquittal, instead of informing and convincing him. For his duty is,
│ not to make a present of justice, but to give judgment...
└ https://www.gutenberg.org/ebooks/1656#chap02
```

Exemplo de saída — `python -m search "what is justice?" --explicar --top 3` (trecho de um bloco):

```
┌ 1 ─ score 0.033 ─ densa+esparsa ───────────────────────────
│ Meditations › THE ELEVENTH BOOK
│ Meditations · Marcus Aurelius, Emperor of Rome
│ caminho 15.f4 · voz autor · confiança 0.85
│
│ IX. It is not possible that any nature should be inferior unto art...
│
│   densa       score bruto 0.5007
│   esparsa     score bruto 0.2105
└ https://www.gutenberg.org/ebooks/2680#link2H_4_0370
```

Exemplo de saída — `python -m search "virtue and habit" --json | python -m json.tool` (início do documento):

```json
{
    "pergunta": "virtue and habit",
    "candidatos": 101,
    "milissegundos": 10558,
    "avisos": [],
    "passagens": [
        {
            "score": 0.03177805800756621,
            "estrategias": ["densa", "esparsa"],
            "scores_por_estrategia": {"densa": 0.44354984, "esparsa": 0.20469588},
            "titulo_livro": "Apology",
            "autores": ["Plato"],
            "url": "https://www.gutenberg.org/ebooks/1656#chap02",
            "fragmento": {
                "livro_id": 1656,
                "caminho": "3.f18",
                "obra_chave": "apology|plato",
                "...": "..."
            }
        }
    ]
}
```

Exemplo de saída — acervo vazio ou sem ingestão concluída:

```
acervo vazio — nenhum livro ingerido.
rode:  python -m research descobrir "<termo>"
```

## Avaliação da busca (`tools/avaliar_busca.py`)

Mede auto-recuperação densa: uma frase tirada do meio de um fragmento deve
trazer o próprio fragmento. É a régua para saber se uma mudança no índice
melhorou ou piorou o recall.

```bash
python tools/avaliar_busca.py --linha-base       # mede a coleção de produção
python tools/avaliar_busca.py --varrer           # compara recortes candidatos
python tools/avaliar_busca.py --varrer --amostra 0   # varredura no acervo inteiro (lento)
```

Nenhum dos modos escreve no acervo. A varredura usa uma coleção Qdrant
temporária (`avaliacao_temporaria`), apagada ao fim.

Os números da varredura só se comparam entre si — ela indexa uma amostra menor
que o acervo, então não batem com `--linha-base`.
