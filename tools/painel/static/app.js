// The shell: API switcher, navigation, router, and the two small views
// (health, admin actions). Jobs, catalogue and search live in their own modules.

import {
  PRESETS, state, onChange, refreshHealth, setUpstream, validUpstream, version,
  readOnly, readOnlyNotice, api, h, clear, kv, badge, loading, errorBox,
  confirmedMutation, toast, parseHashQuery, fmtInt, stateBadge, JOB_KINDS,
  progressBar, elapsed, fmtDuration,
} from "./lib.js";
import { renderJobs, renderJob } from "./jobs.js";
import { renderBooks, renderBook, renderFragment } from "./catalogue.js";
import { renderSearch } from "./search.js";
import { renderGaps, renderGap } from "./gaps.js";

const main = document.getElementById("conteudo");
let cleanup = null;

// -- theme -------------------------------------------------------------------

const THEMES = ["auto", "light", "dark"];
const THEME_LABEL = { auto: "automático", light: "claro", dark: "escuro" };
function applyTheme(theme) {
  if (theme === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  document.getElementById("theme-toggle").textContent = `Tema: ${THEME_LABEL[theme]}`;
}
let theme = "auto";
try { theme = localStorage.getItem("painel.theme") || "auto"; } catch { /* ignore */ }
applyTheme(theme);
document.getElementById("theme-toggle").addEventListener("click", () => {
  theme = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
  try { localStorage.setItem("painel.theme", theme); } catch { /* ignore */ }
  applyTheme(theme);
});

// -- API switcher ("ficha") ---------------------------------------------------

const select = document.getElementById("upstream-select");
const customForm = document.getElementById("upstream-custom");
const customInput = document.getElementById("upstream-custom-input");

function fillSelect() {
  const known = PRESETS.some((p) => p.url === state.upstream);
  clear(select,
    PRESETS.map((p) => h("option", { value: p.url, selected: p.url === state.upstream }, p.label)),
    known ? null : h("option", { value: state.upstream, selected: true }, state.upstream.replace(/^https?:\/\//, "")),
    h("option", { value: "__custom" }, "Outro endereço…"));
}
select.addEventListener("change", () => {
  if (select.value === "__custom") {
    customForm.hidden = false;
    customInput.value = "";
    customInput.focus();
    return;
  }
  customForm.hidden = true;
  setUpstream(select.value);
});
customForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const url = validUpstream(customInput.value);
  if (!url) {
    customInput.setCustomValidity("Use http://127.0.0.1:PORTA ou http://localhost:PORTA");
    customInput.reportValidity();
    return;
  }
  customInput.setCustomValidity("");
  customForm.hidden = true;
  setUpstream(url);
  fillSelect();
});
customInput.addEventListener("input", () => customInput.setCustomValidity(""));

function renderFicha() {
  const body = document.getElementById("ficha-corpo");
  const ficha = document.getElementById("ficha");
  const v = version();
  ficha.classList.toggle("ficha-carimbada", readOnly());
  ficha.classList.toggle("ficha-fora", !state.health && state.checkedAt !== null);
  if (!state.health) {
    clear(body,
      h("p", { class: "ficha-versao ficha-versao-vazia" }, state.checkedAt ? "sem resposta" : "…"),
      state.healthError ? h("p", { class: "ficha-linha" }, state.healthError) : null);
    return;
  }
  const worker = state.health.worker;
  clear(body,
    h("p", { class: "ficha-versao" }, h("span", { class: "visually-hidden" }, "acervo "), v),
    h("p", { class: "ficha-linha" }, state.health.acervo.database),
    h("p", { class: "ficha-linha" },
      h("span", { class: `ponto ${worker === "running" ? "ponto-vivo" : "ponto-parado"}`, "aria-hidden": "true" }),
      worker === "running" ? "worker rodando" : `worker: ${worker}`),
    readOnly() ? h("p", { class: "carimbo", title: "Nenhum controle que altera o acervo aparece nesta API" }, "somente leitura") : null);
}

async function refreshRunning() {
  const r = await api("/jobs", { params: { state: "running", limit: 10 } });
  const el = document.getElementById("nav-running");
  const n = r.ok ? r.data.jobs.length : 0;
  el.textContent = n ? String(n) : "";
  el.title = n ? `${n} rodando` : "";
}

onChange((reason) => {
  renderFicha();
  if (reason === "upstream") { fillSelect(); route(); }
  if (reason === "health") refreshRunning();
});
fillSelect();
renderFicha();
refreshHealth();
setInterval(() => { refreshHealth(); }, 15000);

// -- router ------------------------------------------------------------------

const ROUTES = [
  [/^\/?$/, "saude", () => renderHealth],
  [/^\/jobs$/, "jobs", () => renderJobs],
  [/^\/jobs\/([^/]+)$/, "jobs", () => renderJob],
  [/^\/livros$/, "livros", () => renderBooks],
  [/^\/livros\/(\d+)$/, "livros", () => renderBook],
  [/^\/livros\/(\d+)\/f\/(.+)$/, "livros", () => renderFragment],
  [/^\/lacunas$/, "lacunas", () => renderGaps],
  [/^\/lacunas\/(\d+)$/, "lacunas", () => renderGap],
  [/^\/busca$/, "busca", () => renderSearch],
  [/^\/acoes$/, "acoes", () => renderActions],
];

function route() {
  if (cleanup) { try { cleanup(); } catch { /* ignore */ } cleanup = null; }
  const raw = location.hash.replace(/^#/, "") || "/";
  const [path, qs] = raw.split("?");
  const params = parseHashQuery(qs);
  for (const [pattern, nav, view] of ROUTES) {
    const match = path.match(pattern);
    if (!match) continue;
    for (const a of document.querySelectorAll("[data-nav]")) {
      if (a.dataset.nav === nav) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    }
    const args = match.slice(1).map(decodeURIComponent);
    clear(main);
    cleanup = view()(main, args, params) || null;
    return;
  }
  clear(main, h("h1", {}, "Página não encontrada"), h("p", {}, h("a", { href: "#/" }, "Voltar para a saúde da API")));
}
window.addEventListener("hashchange", () => {
  route();
  main.focus({ preventScroll: true });
});
route();

// -- health ------------------------------------------------------------------

function service(name, entry) {
  if (!entry) return h("div", { class: "servico" }, h("h3", {}, name), h("p", {}, "—"));
  return h("div", { class: `servico ${entry.ok ? "servico-ok" : "servico-fora"}` },
    h("h3", {}, h("span", { class: `ponto ${entry.ok ? "ponto-vivo" : "ponto-ruim"}`, "aria-hidden": "true" }), name),
    h("p", { class: "servico-estado" }, entry.ok ? "no ar" : "fora"),
    h("p", { class: "servico-detalhe" }, entry.detail || ""));
}

function denseVerdict(v) {
  if (v === "ok") return badge("ok", "bom");
  if (v === "empty") return badge("vazia", "neutro");
  if (v === "DEAD") return badge("MORTA: todos zerados", "ruim");
  if (!v) return badge("—", "neutro");
  return badge(`${v} zerados`, "ruim");
}

function renderHealth(root) {
  const header = h("header", { class: "cabeca" },
    h("h1", {}, "Saúde da API"),
    h("p", { class: "cabeca-sub" }, "O que esta API serve e se ela responde agora."));
  const body = h("div", {}, loading());
  clear(root, header, body);

  let alive = true;
  async function draw() {
    await refreshHealth();
    if (!alive) return;
    const health = state.health;
    if (!health) {
      clear(body, errorBox({ status: state.healthStatus === 0 ? 502 : state.healthStatus, data: { detail: state.healthError } }, "GET /health"));
      return;
    }
    const [running, queued] = await Promise.all([
      api("/jobs", { params: { state: "running", limit: 5 } }),
      api("/jobs", { params: { state: "queued", limit: 200 } }),
    ]);
    if (!alive) return;
    const runningJobs = running.ok ? running.data.jobs : [];
    const queuedCount = queued.ok ? queued.data.jobs.length : null;
    const dense = health.dense || {};

    clear(body,
      state.healthStatus === 503 ? h("div", { class: "aviso aviso-ruim", role: "alert" },
        h("strong", {}, "A API responde 503."), " Postgres ou Qdrant está fora: a busca não funciona até os dois voltarem.") : null,
      h("section", { class: "bloco" },
        h("h2", {}, "Acervo"),
        kv([
          ["Versão", h("strong", {}, health.acervo.version)],
          ["Database", h("code", {}, health.acervo.database)],
          ["Coleção de fragmentos", h("code", {}, health.acervo.collections?.fragments)],
          ["Coleção de livros", h("code", {}, health.acervo.collections?.books)],
          ["Escrita pelo painel", readOnly() ? badge("bloqueada", "carimbo") : badge("permitida, com confirmação", "neutro")],
        ])),
      h("section", { class: "bloco" },
        h("h2", {}, "Bancos"),
        h("div", { class: "servicos" },
          service("Postgres", health.postgres),
          service("Qdrant", health.qdrant),
          service("Neo4j", health.neo4j)),
        health.neo4j && !health.neo4j.ok ? h("p", { class: "nota" }, "O grafo é derivado: com o Neo4j fora a busca continua respondendo, só os ecos e a ligação param.") : null),
      h("section", { class: "bloco bloco-duplo" },
        h("div", {},
          h("h2", {}, "Modelos e worker"),
          kv([
            ["Embedder (BGE-M3)", health.models?.embedder],
            ["Reranker", health.models?.reranker === "deferred" ? "carrega na primeira busca com rerank" : health.models?.reranker],
            ["Worker", health.worker === "running" ? h("span", {}, h("span", { class: "ponto ponto-vivo", "aria-hidden": "true" }), "rodando") : health.worker],
          ]),
          String(health.worker || "").startsWith("standby") ? h("p", { class: "nota" }, "Em standby, os jobs desta API são executados pelo processo que segura o worker lock; o progresso ao vivo (SSE) não aparece aqui, só o estado consultado no Postgres.") : null),
        h("div", {},
          h("h2", {}, "Integridade dos vetores densos"),
          dense.error ? errorBox({ status: 500, data: { detail: dense.error } }, "A amostra") :
            kv([
              ["Fragmentos (amostra de 256)", denseVerdict(dense.fragments)],
              ["Livros (amostra de 256)", denseVerdict(dense.books)],
            ]),
          h("p", { class: "nota" }, "Um vetor zerado não levanta erro: a busca responde a passagem errada com confiança. Esta é uma amostra, não a varredura completa."))),
      h("section", { class: "bloco" },
        h("h2", {}, "Agora"),
        runningJobs.length === 0
          ? h("p", {}, "Nenhum job rodando.", queuedCount ? ` ${fmtInt(queuedCount)}${queuedCount === 200 ? "+" : ""} na fila.` : "")
          : h("ul", { class: "agora" }, runningJobs.map((job) => h("li", {},
            h("a", { href: `#/jobs/${job.id}` }, `${JOB_KINDS[job.kind] || job.kind}${job.book_id ? ` do livro ${job.book_id}` : ""}`),
            " ", stateBadge(job.state),
            h("p", { class: "agora-etapa" }, job.stage || "começando", job.total ? ` · ${fmtInt(job.done)} de ${fmtInt(job.total)}` : "", ` · ${fmtDuration(elapsed(job))}`),
            progressBar(job.done, job.total, { label: job.stage })))),
        runningJobs.length && queuedCount ? h("p", {}, `${fmtInt(queuedCount)}${queuedCount === 200 ? "+" : ""} na fila. `, h("a", { href: "#/jobs" }, "Ver todos os jobs")) : null),
      h("p", { class: "rodape-nota" }, `Lido às ${state.checkedAt?.toLocaleTimeString("pt-BR") ?? "—"}; atualiza a cada 10 s.`));
  }
  draw();
  const timer = setInterval(draw, 10000);
  return () => { alive = false; clearInterval(timer); };
}

// -- admin actions -------------------------------------------------------------

function renderActions(root) {
  const header = h("header", { class: "cabeca" },
    h("h1", {}, "Ações"),
    h("p", { class: "cabeca-sub" }, "Jobs que alteram o acervo inteiro, e ingestão por número do Gutenberg."));
  const body = h("div", {});
  clear(root, header, body);

  function draw() {
    if (readOnly()) { clear(body, readOnlyNotice()); return; }
    const ingestForm = h("form", { class: "formulario", onsubmit: async (event) => {
      event.preventDefault();
      const data = new FormData(event.target);
      const id = Number(data.get("book_id"));
      if (!Number.isInteger(id) || id <= 0) { toast("Informe um número de livro válido.", "ruim"); return; }
      const payload = { reingest: data.get("reingest") === "on", allow_low_coverage: data.get("allow_low_coverage") === "on" };
      const result = await confirmedMutation({
        method: "POST", path: `/books/${id}/ingest`, body: payload,
        title: `Ingerir o livro ${id}?`,
        message: ["Baixa do Gutenberg, parseia, fragmenta, grava texto, vetores, grafo e anotação. Um livro já concluído nas mesmas versões é pulado, a menos que reingerir esteja marcado.",
          payload.allow_low_coverage ? "Cobertura baixa será aceita." : null].filter(Boolean),
        ok: "Ingerir",
      });
      if (result?.ok) { toast(`Job ${result.data.job_id} na fila.`, "bom"); location.hash = `#/jobs/${result.data.job_id}`; }
    } },
      h("label", {}, "Número no Gutenberg", h("input", { name: "book_id", type: "number", min: "1", required: true, inputmode: "numeric" })),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "reingest" }), "Reingerir mesmo se já concluído"),
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "allow_low_coverage" }), "Aceitar cobertura de texto baixa"),
      h("button", { type: "submit", class: "primario" }, "Ingerir…"));

    const admin = [
      {
        title: "Recriar o grafo", path: "/admin/graph/rebuild",
        text: "Apaga o subgrafo inteiro desta versão no Neo4j e religa todos os livros, um por vez. Um rebuild cancelado deixa o grafo parcial até o próximo.",
        ok: "Recriar o grafo",
      },
      {
        title: "Anotar o acervo", path: "/admin/annotations/backfill",
        text: "Anota por LLM todo livro com fragmentos pendentes na versão atual do prompt. Gasta cota do provedor; para quando a cota acaba, e relançar retoma de onde parou.",
        ok: "Anotar o acervo",
      },
    ];
    const vectorsAll = h("input", { type: "checkbox", id: "bv-all" });
    clear(body,
      h("section", { class: "bloco" }, h("h2", {}, "Ingerir um livro"), ingestForm),
      h("section", { class: "bloco" }, h("h2", {}, "Para o acervo inteiro"),
        h("ul", { class: "acoes" },
          admin.map((a) => h("li", {},
            h("div", {}, h("h3", {}, a.title), h("p", {}, a.text), h("code", {}, `POST ${a.path}`)),
            h("button", { type: "button", class: "secundario", onclick: async () => {
              const result = await confirmedMutation({ method: "POST", path: a.path, title: `${a.title}?`, message: a.text, ok: a.ok });
              if (result?.ok) { toast(`Job ${result.data.job_id} na fila.`, "bom"); location.hash = `#/jobs/${result.data.job_id}`; }
            } }, `${a.ok}…`))),
          h("li", {},
            h("div", {}, h("h3", {}, "Vetores de catálogo faltando"),
              h("p", {}, "Codifica o vetor da coleção de livros (título, autores, assuntos) para quem não tem. Marcado, recodifica todos."),
              h("label", { class: "check", for: "bv-all" }, vectorsAll, "Recodificar todos (all=true)"),
              h("code", {}, "POST /admin/book-vectors/backfill")),
            h("button", { type: "button", class: "secundario", onclick: async () => {
              const all = vectorsAll.checked;
              const result = await confirmedMutation({
                method: "POST", path: "/admin/book-vectors/backfill", params: all ? { all: "true" } : undefined,
                title: all ? "Recodificar o vetor de catálogo de todos os livros?" : "Codificar os vetores de catálogo que faltam?",
                message: "Um embed por livro, sub-segundo cada.", ok: "Codificar",
              });
              if (result?.ok) { toast(`Job ${result.data.job_id} na fila.`, "bom"); location.hash = `#/jobs/${result.data.job_id}`; }
            } }, "Codificar…")))));
  }
  draw();
  // Redraw only when writability flips: a redraw on every health poll would
  // wipe what the person is typing.
  let wasReadOnly = readOnly();
  return onChange((reason) => {
    if (readOnly() !== wasReadOnly || reason === "upstream") { wasReadOnly = readOnly(); draw(); }
  });
}
