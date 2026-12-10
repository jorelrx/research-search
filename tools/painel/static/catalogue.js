// The catalogue: book list, one book (structure, fragments, echoes,
// annotations, jobs, actions) and one fragment.

import {
  api, h, clear, loading, errorBox, kv, badge, denseBadge, stageBadge, fmtInt,
  fmtScore, fmtPct, fmtDate, fmtDuration, elapsed, readOnly, readOnlyNotice,
  confirmedMutation, toast, hashWith, fragmentHref, splitKey, stateBadge,
  JOB_KINDS, onChange, MIND_PHASES, progressBar,
} from "./lib.js";
import { stageTrack } from "./jobs.js";

// -- list ----------------------------------------------------------------------

export function renderBooks(root, _args, params) {
  const filter = { texto: params.texto || "", estado: params.estado || "" };
  const input = h("input", { type: "search", name: "texto", value: filter.texto, placeholder: "título, id, assunto ou idioma", "aria-label": "Filtrar livros" });
  const stageSelect = h("select", { name: "estado", "aria-label": "Estado da ingestão" }, h("option", { value: "" }, "todos os estados"));
  const list = h("div", {}, loading("Carregando o catálogo… (a API amostra os vetores de cada livro)"));
  const countLine = h("p", { class: "contagem" });
  clear(root,
    h("header", { class: "cabeca" }, h("h1", {}, "Catálogo"),
      h("p", { class: "cabeca-sub" }, "Todo livro gravado neste acervo, com o estado da ingestão e uma amostra dos vetores densos.")),
    h("form", { class: "filtros", onsubmit: (e) => e.preventDefault() },
      h("label", { class: "cresce" }, "Filtrar", input), h("label", {}, "Estado", stageSelect)),
    countLine, list);

  let books = [];
  function paint() {
    const needle = filter.texto.trim().toLowerCase();
    const shown = books.filter((b) => {
      if (filter.estado && b.stage !== filter.estado) return false;
      if (!needle) return true;
      return String(b.id) === needle || [b.title, ...(b.subjects || []), ...(b.languages || [])].some((t) => t.toLowerCase().includes(needle));
    });
    countLine.textContent = `${fmtInt(shown.length)} de ${fmtInt(books.length)} livros`;
    if (!shown.length) { clear(list, h("p", { class: "vazio" }, books.length ? "Nenhum livro com esse filtro." : "Este acervo ainda não tem livros. Ingira um pela busca no Gutendex ou em Ações.")); return; }
    clear(list, h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela tabela-livros" },
      h("thead", {}, h("tr", {}, ["Id", "Título", "Idiomas", "Ingestão", "Mente", "Vetores"].map((c) => h("th", { scope: "col" }, c)))),
      h("tbody", {}, shown.map((b) => h("tr", {},
        h("td", { class: "num" }, b.id),
        h("td", {}, h("a", { href: `#/livros/${b.id}`, class: "titulo-livro" }, b.title),
          b.subjects?.length ? h("p", { class: "assuntos" }, b.subjects.slice(0, 3).join("; ")) : null),
        h("td", {}, (b.languages || []).join(", ")),
        h("td", {}, stageBadge(b.stage)),
        h("td", {}, b.mind_phase ? badge(MIND_PHASES[b.mind_phase] || b.mind_phase, b.mind_phase === "projected" ? "bom" : "neutro") : "—"),
        h("td", {}, denseBadge(b.dense))))))));
  }
  function sync() {
    history.replaceState(null, "", hashWith("#/livros", filter));
    paint();
  }
  input.addEventListener("input", () => { filter.texto = input.value; sync(); });
  stageSelect.addEventListener("change", () => { filter.estado = stageSelect.value; sync(); });

  let alive = true;
  api("/books").then((r) => {
    if (!alive) return;
    if (!r.ok) { clear(list, errorBox(r, "GET /books")); return; }
    books = r.data.books;
    const stages = [...new Set(books.map((b) => b.stage).filter(Boolean))].sort();
    for (const s of stages) stageSelect.append(h("option", { value: s, selected: s === filter.estado }, s));
    paint();
  });
  return () => { alive = false; };
}

// -- one book ------------------------------------------------------------------

const TABS = [
  ["estrutura", "Estrutura"], ["fragmentos", "Fragmentos"], ["ecos", "Ecos"],
  ["anotacoes", "Anotações"], ["processo", "Processo"], ["jobs", "Jobs"], ["acoes", "Ações"],
];

export function renderBook(root, [idText], params) {
  const id = Number(idText);
  const tab = TABS.some(([k]) => k === params.aba) ? params.aba : "estrutura";
  const head = h("div", {}, loading());
  const panel = h("div", { class: "aba-painel", role: "tabpanel" });
  const tabs = h("nav", { class: "abas", "aria-label": "Partes do livro" },
    TABS.map(([key, label]) => h("a", {
      href: hashWith(`#/livros/${id}`, { aba: key === "estrutura" ? "" : key }),
      "aria-current": key === tab ? "page" : undefined,
    }, label)));
  clear(root, h("p", { class: "migalha" }, h("a", { href: "#/livros" }, "Catálogo"), " / ", String(id)), head, tabs, panel);

  let alive = true;
  let book = null;
  api(`/books/${id}`).then((r) => {
    if (!alive) return;
    if (!r.ok) {
      clear(head, errorBox(r, `GET /books/${id}`));
      if (r.status === 404) head.append(h("p", {}, "Este livro não está gravado neste acervo. ", h("a", { href: hashWith("#/busca", { modo: "gutendex", q: String(id) }) }, "Procurar no Gutendex")));
      return;
    }
    book = r.data;
    clear(head, bookHeader(book));
  });

  const views = {
    estrutura: () => structureTab(panel, id),
    fragmentos: () => fragmentsTab(panel, id, params),
    ecos: () => echoesTab(panel, id),
    anotacoes: () => annotationsTab(panel, id),
    processo: () => processTab(panel, id),
    jobs: () => bookJobsTab(panel, id),
    acoes: () => actionsTab(panel, id),
  };
  const stopTab = views[tab]();
  return () => { alive = false; if (typeof stopTab === "function") stopTab(); };
}

function bookHeader(b) {
  return h("header", { class: "cabeca cabeca-livro" },
    h("h1", { class: "titulo-serifado" }, b.title),
    b.subtitle ? h("p", { class: "subtitulo" }, b.subtitle) : null,
    h("p", { class: "cabeca-sub" }, (b.authors || []).join(", ") || "autor não registrado",
      b.publication_year ? `, ${b.publication_year}` : ""),
    h("p", { class: "selos" }, stageBadge(b.stage), denseBadge(b.dense), (b.languages || []).map((l) => badge(l, "neutro"))),
    h("details", { class: "ficha-livro" }, h("summary", {}, "Catalogação"),
      kv([
        ["Gutenberg", b.url ? h("a", { href: b.url, rel: "noreferrer", target: "_blank" }, b.url) : "—"],
        ["Assuntos", b.subjects?.length ? h("ul", { class: "lista-simples" }, b.subjects.map((s) => h("li", {}, s))) : "—"],
        ["Estantes", b.shelves?.length ? b.shelves.join("; ") : "—"],
        ["Editores", b.editors?.length ? b.editors.join(", ") : "—"],
        ["Formatos", Object.keys(b.formats || {}).length ? Object.keys(b.formats).join(", ") : "—"],
      ]),
      (b.summaries || []).map((s) => h("p", { class: "resumo" }, s))));
}

function structureTab(panel, id) {
  clear(panel, loading());
  api(`/books/${id}/divisions`).then((r) => {
    if (!r.ok) { clear(panel, errorBox(r, "GET /divisions")); return; }
    const divisions = r.data.divisions;
    if (!divisions.length) { clear(panel, h("p", { class: "vazio" }, "Sem divisões gravadas.")); return; }
    let total = 0;
    const walk = (ds) => ds.forEach((d) => { total += 1; walk(d.children || []); });
    walk(divisions);
    clear(panel,
      h("p", { class: "contagem" }, `${fmtInt(total)} divisões. Os números são da própria divisão, sem as filhas.`),
      h("ul", { class: "arvore" }, divisions.map((d) => divisionNode(d, id))));
  });
}

function divisionNode(d, bookId) {
  const meta = [
    d.role && d.role !== "content" ? badge(d.role, "papel") : null,
    d.voice && d.voice !== "author" ? badge(`voz: ${d.voice}`, "neutro") : null,
    d.fragment_count ? h("span", { class: "arvore-num" }, `${fmtInt(d.fragment_count)} frag.`) : null,
    d.word_count ? h("span", { class: "arvore-num" }, `${fmtInt(d.word_count)} palavras`) : null,
  ];
  const line = [h("code", { class: "arvore-path" }, d.path), " ", h("span", { class: "arvore-titulo" }, d.title || h("em", {}, "sem título")), " ", meta,
    d.fragment_count ? h("a", { class: "arvore-ler", href: fragmentHref(bookId, `${d.path}.f1`) }, "ler") : null];
  if (!d.children?.length) return h("li", {}, h("div", { class: "arvore-linha" }, line));
  return h("li", {}, h("details", { open: d.depth < 1 }, h("summary", { class: "arvore-linha" }, line),
    h("ul", {}, d.children.map((c) => divisionNode(c, bookId)))));
}

function fragmentsTab(panel, id, params) {
  const limit = 20;
  let offset = Math.max(0, Number(params.desde) || 0);
  async function load() {
    clear(panel, loading());
    const r = await api("/fragments", { params: { book: id, limit, offset } });
    if (!r.ok) { clear(panel, errorBox(r, "GET /fragments")); return; }
    const { total, items } = r.data;
    const pager = h("div", { class: "paginacao" },
      h("button", { type: "button", class: "secundario", disabled: offset === 0, onclick: () => { offset = Math.max(0, offset - limit); load(); } }, "Anteriores"),
      h("span", { class: "num" }, total ? `${fmtInt(offset + 1)}–${fmtInt(Math.min(offset + limit, total))} de ${fmtInt(total)}` : "0"),
      h("button", { type: "button", class: "secundario", disabled: offset + limit >= total, onclick: () => { offset += limit; load(); } }, "Seguintes"));
    clear(panel, pager,
      items.length ? h("ol", { class: "fragmentos" }, items.map((f) => h("li", {},
        h("p", { class: "fragmento-cab" }, h("a", { href: fragmentHref(id, f.path) }, h("code", {}, f.path)), " ", h("span", { class: "migalha-texto" }, f.breadcrumb)),
        h("p", { class: "fragmento-texto" }, f.text.length > 400 ? `${f.text.slice(0, 400)}…` : f.text),
        h("p", { class: "selos" }, badge(f.role, "papel"), badge(`voz: ${f.voice}`, "neutro"), badge(f.language, "neutro"), h("span", { class: "arvore-num" }, `${fmtInt(f.word_count)} palavras`)))))
        : h("p", { class: "vazio" }, "Nenhum fragmento."),
      items.length ? pager.cloneNode(true) : null);
    // The cloned pager has no listeners; wire it the same way.
    const clones = panel.querySelectorAll(".paginacao");
    if (clones.length > 1) {
      const [prev, , next] = clones[1].children;
      prev.onclick = () => { offset = Math.max(0, offset - limit); load(); };
      next.onclick = () => { offset += limit; load(); };
    }
  }
  load();
}

function echoesTab(panel, id) {
  clear(panel, loading());
  api(`/books/${id}/echoes`, { params: { limit: 100 } }).then((r) => {
    if (!r.ok) {
      clear(panel, errorBox(r, "GET /echoes"));
      if (r.status === 503) panel.append(h("p", { class: "nota" }, "O Neo4j está fora. O grafo é derivado: religue o livro depois que ele voltar."));
      return;
    }
    const echoes = r.data.echoes;
    if (!echoes.length) { clear(panel, h("p", { class: "vazio" }, "Nenhum eco gravado para este livro. Talvez ele não tenha sido ligado ainda, ou seja o único do acervo.")); return; }
    clear(panel,
      h("p", { class: "contagem" }, `${fmtInt(echoes.length)} ecos com fragmentos de outros livros, do mais forte ao mais fraco.`),
      h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
        h("thead", {}, h("tr", {}, ["Score", "Neste livro", "Outro livro", "Fragmento de lá"].map((c) => h("th", { scope: "col" }, c)))),
        h("tbody", {}, echoes.map((e) => {
          const [, mine] = splitKey(e.fragment);
          const [otherBook, otherPath] = splitKey(e.other);
          return h("tr", {},
            h("td", { class: "num" }, fmtScore(e.score, 3)),
            h("td", {}, h("a", { href: fragmentHref(id, mine) }, h("code", {}, mine))),
            h("td", { class: "num" }, h("a", { href: `#/livros/${e.other_book_id}` }, e.other_book_id)),
            h("td", {}, h("a", { href: fragmentHref(otherBook, otherPath) }, h("code", {}, otherPath))));
        })))));
  });
}

const STANCES = {
  asserts: "afirma", rejects: "recusa", reports: "relata", hypothesis: "hipótese",
  reductio: "redução ao absurdo", example: "exemplo",
};
const SPEAKERS = { author: "autor", quoted: "citado", character: "personagem", editor: "editor", translator: "tradutor" };

function annotationsTab(panel, id) {
  clear(panel, loading());
  api(`/books/${id}/annotations`, { params: { limit: 200 } }).then((r) => {
    if (!r.ok) { clear(panel, errorBox(r, "GET /annotations")); return; }
    const { runs, fragments, concepts, claims } = r.data;
    if (!runs.length && !claims.length) {
      clear(panel, h("p", { class: "vazio" }, "Este livro ainda não foi anotado."));
      return;
    }
    clear(panel,
      h("section", { class: "bloco" }, h("h2", {}, "Execuções"),
        h("p", { class: "contagem" }, `Fragmentos anotados: ${fmtInt(fragments.ok)} ok, ${fmtInt(fragments.error)} com erro.`),
        h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
          h("thead", {}, h("tr", {}, ["Run", "Estado", "Modelo", "Prompt", "Fragmentos", "Conceitos", "Afirmações", "Citações recusadas", "Começou", "Duração"].map((c) => h("th", { scope: "col" }, c)))),
          h("tbody", {}, runs.map((run) => h("tr", {},
            h("td", { class: "num" }, run.id),
            h("td", {}, badge(run.status, run.status === "completed" ? "bom" : run.status === "failed" ? "ruim" : "neutro", run.error || undefined)),
            h("td", { class: "sem-quebra" }, `${run.provider} / ${run.model}`),
            h("td", {}, h("code", {}, run.prompt_version)),
            h("td", { class: "num" }, `${fmtInt(run.fragments_done)}/${fmtInt(run.fragments_total)}${run.fragments_failed ? ` (${run.fragments_failed} falhas)` : ""}`),
            h("td", { class: "num" }, fmtInt(run.concepts_kept)),
            h("td", { class: "num" }, fmtInt(run.claims_kept)),
            h("td", { class: "num" }, fmtInt(run.quotes_rejected)),
            h("td", { class: "num" }, fmtDate(run.started_at)),
            h("td", { class: "num" }, fmtDuration(elapsed(run))))))))),
      concepts.length ? h("section", { class: "bloco" }, h("h2", {}, `Conceitos (${fmtInt(concepts.length)})`),
        h("ul", { class: "conceitos" }, concepts.map((c) => h("li", {},
          h("span", {}, c.label_pt || c.label_en), c.label_pt && c.label_pt !== c.label_en ? h("span", { class: "conceito-en" }, c.label_en) : null,
          h("span", { class: "arvore-num" }, fmtInt(c.fragments)))))) : null,
      h("section", { class: "bloco" }, h("h2", {}, `Afirmações (${fmtInt(claims.length)})`),
        claims.length ? h("ol", { class: "afirmacoes" }, claims.map((c) => h("li", {},
          h("p", { class: "afirmacao-texto" }, c.text_pt),
          h("p", { class: "selos" },
            badge(STANCES[c.stance] || c.stance, `postura-${c.stance}`, c.stance),
            badge(c.speaker_name ? `${SPEAKERS[c.speaker] || c.speaker}: ${c.speaker_name}` : SPEAKERS[c.speaker] || c.speaker, "neutro", c.speaker),
            h("a", { href: fragmentHref(id, c.path) }, h("code", {}, c.path))),
          h("blockquote", { class: "citacao" }, c.quote),
          c.concepts?.length ? h("p", { class: "assuntos" }, c.concepts.join("; ")) : null)))
          : h("p", { class: "vazio" }, "Nenhuma afirmação gravada.")));
  });
}

const MIND_ORDER = ["pending", "annotated", "related", "projected"];

function mindTrack(phase) {
  const current = MIND_ORDER.indexOf(phase);
  return h("ol", { class: "trilha trilha-curta" }, MIND_ORDER.map((p, i) => {
    const status = current < 0 ? "pendente" : i < current || (i === current && p === "projected") ? "feita" : i === current ? "atual" : "pendente";
    const word = { feita: "concluída", atual: "fase atual", pendente: "pendente" }[status];
    return h("li", { class: `trilha-${status}` },
      h("span", { class: "trilha-marca", "aria-hidden": "true" }),
      h("div", { class: "trilha-corpo" }, h("p", { class: "trilha-rotulo" }, MIND_PHASES[p], h("span", { class: "visually-hidden" }, ` (${word})`))));
  }));
}

function processTab(panel, id) {
  clear(panel, loading());
  let alive = true;
  api(`/books/${id}/process`).then((r) => {
    if (!alive) return;
    if (!r.ok) { clear(panel, errorBox(r, "GET /books/{id}/process")); return; }
    const { ingestion, mind, annotation, relations, analyses } = r.data;
    const eligible = annotation.eligible;
    clear(panel,
      h("section", { class: "bloco" }, h("h2", {}, "Ingestão"),
        ingestion ? [
          h("p", {}, "Job ", h("a", { href: `#/jobs/${ingestion.job_id}`, class: "id" }, ingestion.job_id), " ", stateBadge(ingestion.state),
            ingestion.finished_at ? h("span", { class: "arvore-num" }, ` terminou em ${fmtDate(ingestion.finished_at)}`) : null),
          ingestion.error ? h("p", { class: "erro-curto", title: ingestion.error }, ingestion.error) : null,
          stageTrack(ingestion),
        ] : h("p", { class: "vazio" }, "Nenhum job de ingestão encontrado para este livro.")),
      h("section", { class: "bloco" }, h("h2", {}, "Mente"),
        mind ? [mindTrack(mind.phase), mind.updated_at ? h("p", { class: "nota" }, `Fase gravada em ${fmtDate(mind.updated_at)}.`) : null]
          : h("p", { class: "vazio" }, "Este livro não tem fase de mente: não veio do crescimento."),
        h("h3", { class: "processo-sub" }, "Anotação"),
        kv([
          ["Fragmentos elegíveis", fmtInt(eligible)],
          ["Anotados (ok)", fmtInt(annotation.ok)],
          ["Com erro", fmtInt(annotation.error)],
          ["Pendentes", fmtInt(annotation.pending)],
        ]),
        eligible ? progressBar(annotation.ok, eligible, { label: "fragmentos anotados" }) : null,
        h("h3", { class: "processo-sub" }, "Relações"),
        relations.pairs
          ? kv([["Pares julgados", fmtInt(relations.pairs)], ["Ok", fmtInt(relations.ok)], ["Com falha", fmtInt(relations.failed)]])
          : h("p", { class: "vazio" }, "Nenhum par de afirmações julgado ainda.")),
      h("section", { class: "bloco" }, h("h2", {}, "Análises que tocam este livro"),
        analyses.length ? h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
          h("thead", {}, h("tr", {}, ["Lacuna", "Fase", "Quando"].map((c) => h("th", { scope: "col" }, c)))),
          h("tbody", {}, analyses.map((a) => h("tr", {},
            h("td", {}, h("a", { href: `#/lacunas/${a.gap_id}` }, `#${a.gap_id}`)),
            h("td", {}, { baseline: "base", after_ingest: "depois da ingestão", after_mind: "depois da mente" }[a.stage] || a.stage),
            h("td", { class: "num" }, fmtDate(a.created_at)))))))
          : h("p", { class: "vazio" }, "Nenhuma análise de lacuna olhou este livro.")));
  });
  return () => { alive = false; };
}

function bookJobsTab(panel, id) {
  let alive = true;
  async function load() {
    const r = await api("/jobs", { params: { book_id: id, limit: 50 } });
    if (!alive) return;
    if (!r.ok) { clear(panel, errorBox(r, "GET /jobs")); return; }
    const jobs = r.data.jobs;
    clear(panel, jobs.length ? h("ul", { class: "jobs-livro" }, jobs.map((j) => h("li", {},
      stateBadge(j.state), " ", h("a", { href: `#/jobs/${j.id}` }, JOB_KINDS[j.kind] || j.kind), " ",
      h("span", { class: "arvore-num" }, `${fmtDate(j.created_at)} · ${fmtDuration(elapsed(j))}`),
      j.error ? h("p", { class: "erro-curto" }, j.error) : null)))
      : h("p", { class: "vazio" }, "Nenhum job para este livro."));
  }
  clear(panel, loading());
  load();
  const timer = setInterval(load, 3000);
  return () => { alive = false; clearInterval(timer); };
}

function actionsTab(panel, id) {
  function draw() {
    if (readOnly()) { clear(panel, readOnlyNotice()); return; }
    const goJob = (result, what) => {
      if (result?.ok) { toast(`${what}: job ${result.data.job_id} na fila.`, "bom"); location.hash = `#/jobs/${result.data.job_id}`; }
    };
    const reingest = h("input", { type: "checkbox" });
    const lowCoverage = h("input", { type: "checkbox" });
    const force = h("input", { type: "checkbox" });
    const paths = h("textarea", { rows: "2", placeholder: "5.36.f1, 5.37.f2 (vazio: o livro inteiro)" });
    const actions = [
      ["Ingerir", "Baixa, parseia e grava de novo. Um livro já concluído nas mesmas versões é pulado, a menos que reingerir esteja marcado.",
        [h("label", { class: "check" }, reingest, "Reingerir mesmo se já concluído"), h("label", { class: "check" }, lowCoverage, "Aceitar cobertura de texto baixa")],
        async () => {
          const body = { reingest: reingest.checked, allow_low_coverage: lowCoverage.checked };
          goJob(await confirmedMutation({ method: "POST", path: `/books/${id}/ingest`, body, title: `Ingerir o livro ${id}?`, message: "Sete etapas: texto, fragmentos, vetores, vetor de catálogo, grafo e anotação.", ok: "Ingerir" }), "Ingestão");
        }],
      ["Reindexar", "Reconstrói os vetores a partir do texto no Postgres, sem rede. Apaga os vetores do livro antes de reescrever.", null,
        async () => goJob(await confirmedMutation({ method: "POST", path: `/books/${id}/reindex`, title: `Reindexar o livro ${id}?`, message: "Os vetores do livro são apagados e recodificados; a busca neste livro fica incompleta até o job terminar.", ok: "Reindexar" }), "Reindexação")],
      ["Religar no grafo", "Recalcula os ecos deste livro com os outros no Neo4j.", null,
        async () => goJob(await confirmedMutation({ method: "POST", path: `/books/${id}/link`, title: `Religar o livro ${id} no grafo?`, message: "Substitui o lado deste livro em cada eco.", ok: "Religar" }), "Ligação")],
      ["Anotar", "Conceitos e afirmações por LLM, só com citação literal conferida. Gasta cota do provedor.",
        [h("label", { class: "check" }, force, "Reanotar mesmo o que já foi feito (force)"), h("label", {}, "Só estes fragmentos", paths)],
        async () => {
          const list = paths.value.split(/[\s,;]+/).map((p) => p.trim()).filter(Boolean);
          const body = { force: force.checked, ...(list.length ? { paths: list } : {}) };
          goJob(await confirmedMutation({ method: "POST", path: `/books/${id}/annotate`, body, title: `Anotar o livro ${id}?`, message: list.length ? `${list.length} fragmento(s) escolhido(s).` : "Todos os fragmentos elegíveis ainda não anotados nesta versão do prompt.", ok: "Anotar" }), "Anotação");
        }],
    ];
    clear(panel,
      h("ul", { class: "acoes" }, actions.map(([title, text, extra, run]) => h("li", {},
        h("div", {}, h("h3", {}, title), h("p", {}, text), extra),
        h("button", { type: "button", class: "secundario", onclick: run }, `${title}…`))),
      h("li", { class: "acao-perigo" },
        h("div", {}, h("h3", {}, "Remover do acervo"), h("p", {}, "Apaga o livro do Postgres e do Qdrant na hora, sem job. Não há como desfazer: só ingerindo de novo.")),
        h("button", { type: "button", class: "perigo", onclick: async () => {
          const result = await confirmedMutation({
            method: "DELETE", path: `/books/${id}`, title: `Remover o livro ${id}?`,
            message: ["Texto, fragmentos, notas e vetores deste livro são apagados agora.", "Não há como desfazer."],
            ok: "Remover", typed: String(id), danger: true,
          });
          if (result?.ok) { toast(`Livro ${id} removido.`, "bom"); location.hash = "#/livros"; }
        } }, "Remover…"))));
  }
  draw();
  let wasReadOnly = readOnly();
  return onChange(() => { if (readOnly() !== wasReadOnly) { wasReadOnly = readOnly(); draw(); } });
}

// -- one fragment --------------------------------------------------------------

export function renderFragment(root, [idText, path], params) {
  const id = Number(idText);
  const radius = Math.min(5, Math.max(0, Number(params.raio ?? 1)));
  const body = h("div", {}, loading());
  clear(root, h("p", { class: "migalha" }, h("a", { href: "#/livros" }, "Catálogo"), " / ",
    h("a", { href: `#/livros/${id}` }, String(id)), " / ", h("code", {}, path)), body);

  let alive = true;
  api(`/books/${id}/fragments/${encodeURIComponent(path)}`, { params: { radius } }).then((r) => {
    if (!alive) return;
    if (!r.ok) { clear(body, errorBox(r, "GET /fragments/{path}")); return; }
    const f = r.data;
    const citation = `${f.book_id}:${f.path}`;
    clear(body,
      h("header", { class: "cabeca" },
        h("p", { class: "migalha-texto" }, f.breadcrumb),
        h("h1", { class: "titulo-fragmento" }, h("code", {}, f.path)),
        h("p", { class: "selos" }, badge(f.role, "papel"), badge(`voz: ${f.voice}`, "neutro"), badge(f.language, "neutro"),
          h("span", { class: "arvore-num" }, `${fmtInt(f.word_count)} palavras`),
          f.anchor ? h("span", { class: "arvore-num" }, `âncora ${f.anchor}`) : null,
          h("button", { type: "button", class: "link-button", onclick: async (e) => {
            try { await navigator.clipboard.writeText(citation); e.target.textContent = "Citação copiada"; } catch { e.target.textContent = citation; }
          } }, "Copiar citação"))),
      h("article", { class: "leitura" }, f.text.split(/\n{2,}/).map((p) => h("p", {}, p))),
      h("section", { class: "bloco" },
        h("h2", {}, "Vizinhos"),
        h("p", { class: "raio" }, "Raio: ", [0, 1, 2, 3, 5].map((n) => n === radius
          ? h("strong", {}, String(n))
          : h("a", { href: hashWith(`${fragmentHref(id, path)}`, { raio: n }) }, String(n))).flatMap((el, i) => (i ? [" ", el] : [el]))),
        f.neighbours?.length
          ? h("ol", { class: "vizinhos" }, f.neighbours.map((t) => h("li", { class: "leitura leitura-menor" }, t)))
          : h("p", { class: "vazio" }, radius ? "Sem vizinhos." : "Raio 0: só o próprio fragmento.")));
  });
  return () => { alive = false; };
}

export { fmtPct };
