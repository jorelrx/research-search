// Search: passages (/search), books (/books/search), division titles
// (/divisions/search) and the Gutendex catalogue (/discover).

import {
  api, h, clear, loading, errorBox, badge, fmtInt, fmtScore, hashWith,
  fragmentHref, readOnly, confirmedMutation, toast, onChange,
} from "./lib.js";

const MODES = [
  ["passagens", "Passagens"], ["livros", "Livros"], ["divisoes", "Capítulos"], ["gutendex", "Gutendex"],
];
const STRATEGIES = ["dense", "sparse", "lexical"];

function field(label, input, hint) {
  return h("label", {}, label, input, hint ? h("span", { class: "dica" }, hint) : null);
}
function check(name, label, checked, hint) {
  return h("label", { class: "check", title: hint }, h("input", { type: "checkbox", name, checked }), label);
}

export function renderSearch(root, _args, params) {
  const mode = MODES.some(([k]) => k === params.modo) ? params.modo : "passagens";
  const tabs = h("nav", { class: "abas", "aria-label": "Tipo de busca" },
    MODES.map(([key, label]) => h("a", { href: hashWith("#/busca", { modo: key === "passagens" ? "" : key }), "aria-current": key === mode ? "page" : undefined }, label)));
  const formBox = h("div", {});
  const results = h("div", { class: "resultados", "aria-live": "polite" });
  clear(root,
    h("header", { class: "cabeca" }, h("h1", {}, "Busca"),
      h("p", { class: "cabeca-sub" }, {
        passagens: "A pergunta contra o texto dos livros. Nenhum modelo gerativo é chamado.",
        livros: "Casa com a catalogação (título, autores, assuntos), não com o que o livro discute.",
        divisoes: "Procura nos títulos de capítulos e seções.",
        gutendex: "O catálogo do Project Gutenberg, fora do acervo até alguém ingerir.",
      }[mode])),
    tabs, formBox, results);

  let controller = null;
  const run = async (fn) => {
    controller?.abort();
    controller = new AbortController();
    clear(results, loading({
      passagens: "Buscando… Pode levar alguns segundos: a busca divide o modelo com o worker.",
      livros: "Buscando…",
      divisoes: "Buscando…",
      gutendex: "Perguntando ao Gutendex… Sem cache, ele costuma levar dezenas de segundos.",
    }[mode]));
    try { await fn(controller.signal); } catch (error) { if (error.name !== "AbortError") clear(results, errorBox({ status: 0, data: { detail: error.message } })); }
  };
  const remember = (values) => history.replaceState(null, "", hashWith("#/busca", { modo: mode === "passagens" ? "" : mode, ...values }));

  const builders = { passagens: passagesForm, livros: booksForm, divisoes: divisionsForm, gutendex: discoverForm };
  const form = builders[mode](params, (values, fn) => { remember(values); run((signal) => fn(signal, results)); });
  clear(formBox, form);
  if (params.q) form.requestSubmit();
  else form.querySelector("input")?.focus();
  return () => controller?.abort();
}

function readForm(form) {
  const data = new FormData(form);
  const out = {};
  for (const [k, v] of data.entries()) out[k] = out[k] === undefined ? v : [].concat(out[k], v);
  return out;
}

// -- passages ------------------------------------------------------------------

function passagesForm(params, submit) {
  const chosen = new Set((params.strategy || "").split(",").filter(Boolean));
  const form = h("form", { class: "formulario busca" },
    h("div", { class: "busca-linha" },
      h("label", { class: "cresce" }, h("span", { class: "visually-hidden" }, "Pergunta"),
        h("input", { name: "q", type: "search", value: params.q || "", placeholder: "o que é o dever?", required: true, minlength: "1" })),
      h("button", { type: "submit", class: "primario" }, "Buscar")),
    h("details", { class: "opcoes", open: Object.keys(params).some((k) => !["q", "modo"].includes(k)) },
      h("summary", {}, "Filtros e opções"),
      h("div", { class: "grade-opcoes" },
        field("Livros", h("input", { name: "book", value: params.book || "", placeholder: "11, 2680", inputmode: "numeric" }), "ids separados por vírgula"),
        field("Autor", h("input", { name: "author", value: params.author || "" })),
        field("Idioma", h("input", { name: "language", value: params.language || "", placeholder: "pt, en, de", size: "6" })),
        field("Papel", h("input", { name: "role", value: params.role || "", placeholder: "content, preface…" })),
        field("Voz", h("input", { name: "voice", value: params.voice || "", placeholder: "author, editor…" })),
        field("Quantas", h("input", { name: "top", type: "number", min: "1", max: "50", value: params.top || "", placeholder: "8" })),
        field("Palavras por trecho", h("input", { name: "excerpt", type: "number", min: "0", value: params.excerpt ?? "120" }), "0 devolve o texto inteiro")),
      h("fieldset", { class: "estrategias" }, h("legend", {}, "Estratégias (nenhuma marcada: a configuração da API)"),
        STRATEGIES.map((s) => check("strategy", s, chosen.has(s)))),
      h("div", { class: "checks" },
        check("rerank", "Reordenar com o cross-encoder", params.rerank === "true", "A primeira busca com rerank carrega o modelo (~20 s)"),
        check("explain", "Mostrar score por estratégia", params.explain === "true"),
        check("neighbours", "Incluir vizinhos", params.neighbours === "true"),
        check("notes", "Incluir notas citadas", params.notes === "true"))));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const v = readForm(form);
    const strategies = [].concat(v.strategy || []);
    const query = {
      q: v.q, strategy: strategies.join(","), top: v.top, excerpt: v.excerpt,
      language: v.language, role: v.role, voice: v.voice, author: v.author,
      book: (v.book || "").split(/[\s,;]+/).filter(Boolean),
      rerank: v.rerank ? "true" : "", explain: v.explain ? "true" : "",
      neighbours: v.neighbours ? "true" : "", notes: v.notes ? "true" : "",
    };
    submit({ ...query, book: query.book.join(",") }, async (signal, out) => {
      const r = await api("/search", { params: query, signal });
      showPassages(out, r);
    });
  });
  return form;
}

function showPassages(out, r) {
  if (r.status === 503) {
    clear(out, h("div", { class: "aviso aviso-ruim", role: "alert" },
      h("strong", {}, "Toda estratégia falhou (503)."),
      h("p", {}, "Isto é um problema de saúde do acervo, não falta de cobertura: nada foi registrado como pergunta sem resposta."),
      warnings(r.data?.warnings)));
    return;
  }
  if (!r.ok) { clear(out, errorBox(r, "GET /search")); return; }
  const d = r.data;
  const meta = h("p", { class: "contagem" }, `${fmtInt(d.passages.length)} passagens de ${fmtInt(d.candidates)} candidatas, em ${fmtInt(d.took_ms)} ms.`);
  if (!d.passages.length) {
    clear(out, meta, warnings(d.warnings), h("p", { class: "vazio" }, "Nada no acervo bate com a pergunta. Ela foi anotada em dados/unanswered_questions.txt, a lista de lacunas de cobertura."));
    return;
  }
  clear(out, meta, warnings(d.warnings), h("ol", { class: "passagens" }, d.passages.map(passage)));
}

function warnings(list) {
  if (!list?.length) return null;
  return h("div", { class: "aviso aviso-atencao" }, h("strong", {}, "Avisos das estratégias"),
    h("ul", {}, list.map((w) => h("li", {}, w))));
}

function passage(p) {
  return h("li", { class: "passagem" },
    h("div", { class: "passagem-cab" },
      h("div", {},
        h("p", { class: "passagem-livro" }, h("a", { href: `#/livros/${p.book_id}` }, p.book_title),
          p.authors?.length ? h("span", { class: "passagem-autor" }, ` ${p.authors.join(", ")}`) : null),
        h("p", { class: "migalha-texto" }, p.breadcrumb)),
      h("p", { class: "score num", title: "Score da fusão (RRF)" }, fmtScore(p.score),
        p.rerank_score !== null && p.rerank_score !== undefined ? h("span", { class: "score-rerank", title: "Score do reranker" }, `rerank ${fmtScore(p.rerank_score, 3)}`) : null)),
    h("p", { class: "passagem-texto" }, p.text),
    h("p", { class: "selos" },
      h("a", { href: fragmentHref(p.book_id, p.path) }, h("code", {}, `${p.book_id}:${p.path}`)),
      badge(`voz: ${p.voice}`, "neutro"), badge(p.role, "papel"), badge(p.language, "neutro"),
      p.url ? h("a", { href: p.url, rel: "noreferrer", target: "_blank", class: "externo" }, "no Gutenberg") : null),
    p.strategies ? h("p", { class: "estrategias-score" }, Object.entries(p.strategies).map(([k, v]) => h("span", {}, `${k} ${fmtScore(v, 3)}`))) : null,
    p.neighbours?.length ? h("details", { class: "bruto" }, h("summary", {}, `Vizinhos (${p.neighbours.length})`),
      p.neighbours.map((t) => h("p", { class: "leitura-menor" }, t))) : null,
    p.notes?.length ? h("details", { class: "bruto" }, h("summary", {}, `Notas citadas (${p.notes.length})`),
      p.notes.map((n) => h("p", { class: "leitura-menor" }, Object.values(n).join(" — ")))) : null);
}

// -- books -----------------------------------------------------------------------

function booksForm(params, submit) {
  const form = h("form", { class: "formulario busca" },
    h("div", { class: "busca-linha" },
      h("label", { class: "cresce" }, h("span", { class: "visually-hidden" }, "Assunto"), h("input", { name: "q", type: "search", value: params.q || "", placeholder: "estoicismo", required: true })),
      h("button", { type: "submit", class: "primario" }, "Buscar")),
    h("div", { class: "grade-opcoes" },
      field("Idioma", h("input", { name: "language", value: params.language || "", size: "6" })),
      field("Autor", h("input", { name: "author", value: params.author || "" })),
      field("Quantos", h("input", { name: "limit", type: "number", min: "1", max: "100", value: params.limit || "20" }))));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const v = readForm(form);
    submit(v, async (signal, out) => {
      const r = await api("/books/search", { params: v, signal });
      if (!r.ok) { clear(out, errorBox(r, "GET /books/search")); return; }
      const books = r.data.books;
      clear(out, books.length ? h("ol", { class: "lista-livros" }, books.map((b) => h("li", {},
        h("p", {}, h("a", { href: `#/livros/${b.book_id}`, class: "titulo-livro" }, b.title), h("span", { class: "score num" }, fmtScore(b.score, 3))),
        h("p", { class: "cabeca-sub" }, (b.authors || []).join(", "), b.languages?.length ? `, ${b.languages.join(", ")}` : ""),
        b.subjects?.length ? h("p", { class: "assuntos" }, b.subjects.join("; ")) : null)))
        : h("p", { class: "vazio" }, "Nenhum livro catalogado assim. Tente a busca por passagens: ela lê o texto."));
    });
  });
  return form;
}

// -- divisions -------------------------------------------------------------------

function divisionsForm(params, submit) {
  const form = h("form", { class: "formulario busca" },
    h("div", { class: "busca-linha" },
      h("label", { class: "cresce" }, h("span", { class: "visually-hidden" }, "Título"), h("input", { name: "q", type: "search", value: params.q || "", placeholder: "prefácio", required: true })),
      h("button", { type: "submit", class: "primario" }, "Buscar")),
    h("div", { class: "grade-opcoes" },
      field("Livro", h("input", { name: "book", type: "number", min: "1", value: params.book || "" })),
      field("Quantos", h("input", { name: "limit", type: "number", min: "1", max: "100", value: params.limit || "20" }))));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const v = readForm(form);
    submit(v, async (signal, out) => {
      const r = await api("/divisions/search", { params: v, signal });
      if (!r.ok) { clear(out, errorBox(r, "GET /divisions/search")); return; }
      const ds = r.data.divisions;
      clear(out, ds.length ? h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
        h("thead", {}, h("tr", {}, ["Rank", "Título", "Livro", "Caminho"].map((c) => h("th", { scope: "col" }, c)))),
        h("tbody", {}, ds.map((d) => h("tr", {},
          h("td", { class: "num" }, fmtScore(d.rank, 3)),
          h("td", {}, d.title),
          h("td", {}, h("a", { href: `#/livros/${d.book_id}` }, d.book_title)),
          h("td", {}, h("a", { href: `#/livros/${d.book_id}`, title: "Estrutura do livro" }, h("code", {}, d.path))))))))
        : h("p", { class: "vazio" }, "Nenhum título de divisão bate."));
    });
  });
  return form;
}

// -- Gutendex --------------------------------------------------------------------

function discoverForm(params, submit) {
  const form = h("form", { class: "formulario busca" },
    h("div", { class: "busca-linha" },
      h("label", { class: "cresce" }, h("span", { class: "visually-hidden" }, "Termo"), h("input", { name: "q", type: "search", value: params.q || "", placeholder: "Nietzsche", required: true })),
      h("button", { type: "submit", class: "primario" }, "Procurar")),
    h("div", { class: "checks" }, check("refresh", "Perguntar de novo ao Gutendex em vez do cache", params.refresh === "true")));
  let last = null;
  async function show(signal, out, v) {
    const r = await api("/discover", { params: { q: v.q, refresh: v.refresh ? "true" : "" }, signal });
    if (!r.ok) { clear(out, errorBox(r, "GET /discover")); return; }
    last = { out, r };
    paint();
  }
  function paint() {
    if (!last) return;
    const { out, r } = last;
    const { candidates, fronts } = r.data;
    clear(out,
      Object.keys(fronts || {}).length ? h("p", { class: "contagem" }, Object.entries(fronts).map(([k, f]) => `${k}: ${fmtInt(f.count)} no Gutendex${f.next ? " (há mais páginas)" : ""}`).join("; ")) : null,
      candidates.length ? h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
        h("thead", {}, h("tr", {}, ["Id", "Título", "Autores", "Idiomas", "Downloads", ""].map((c) => h("th", { scope: "col" }, c)))),
        h("tbody", {}, candidates.map((c) => h("tr", {},
          h("td", { class: "num" }, c.id),
          h("td", {}, c.ingested ? h("a", { href: `#/livros/${c.id}` }, c.title) : c.title),
          h("td", {}, (c.authors || []).join("; ")),
          h("td", {}, (c.languages || []).join(", ")),
          h("td", { class: "num" }, fmtInt(c.download_count)),
          h("td", {}, c.ingested ? badge("no acervo", "bom") : readOnly() ? null : h("button", { type: "button", class: "secundario pequeno", onclick: async () => {
            const result = await confirmedMutation({
              method: "POST", path: `/books/${c.id}/ingest`, body: { reingest: false, allow_low_coverage: false },
              title: `Ingerir ${c.title}?`, message: `Livro ${c.id} do Gutenberg: baixa, parseia e grava no acervo.`, ok: "Ingerir",
            });
            if (result?.ok) { toast(`Job ${result.data.job_id} na fila.`, "bom"); location.hash = `#/jobs/${result.data.job_id}`; }
          } }, "Ingerir…")))))))
        : h("p", { class: "vazio" }, "O Gutendex não devolveu nada para esse termo."));
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const v = readForm(form);
    submit({ q: v.q, refresh: v.refresh ? "true" : "" }, (signal, out) => show(signal, out, v));
  });
  // Redraw when writability may have changed (the ingest buttons); the
  // listener drops itself once this form leaves the page.
  const off = onChange((reason) => {
    if (!form.isConnected) { off(); return; }
    if (reason === "health") paint();
  });
  return form;
}
