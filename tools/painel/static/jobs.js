// Jobs: the list (polled) and one job (SSE, with polling as fallback).

import {
  api, h, clear, loading, errorBox, stateBadge, progressBar, fmtInt, fmtDate,
  fmtDuration, elapsed, JOB_KINDS, JOB_STATES, TERMINAL, eventsUrl, readOnly,
  confirmedMutation, toast, hashWith, kv, onChange,
} from "./lib.js";

const LIVE_FIELDS = ["stages", "stage", "stage_index", "done", "total", "detail", "notes"];
const RESUMABLE = new Set(["failed", "cancelled", "quota_exhausted"]);
const REDO_KINDS = new Set(["reindex", "graph_rebuild"]);
const LLM_KINDS = new Set(["annotate", "relate"]);

function kindLabel(job) {
  return JOB_KINDS[job.kind] || job.kind;
}
function bookLink(id) {
  return id ? h("a", { href: `#/livros/${id}` }, String(id)) : "—";
}

// Title and fragment count per book, for the list. `GET /books` samples the
// dense index of every book, so it is read at most once every 30 s, not on
// every 2 s poll of `/jobs`.
const BOOKS_TTL_MS = 30000;
let bookCache = { at: 0, books: new Map() };

async function booksById() {
  if (Date.now() - bookCache.at < BOOKS_TTL_MS) return bookCache.books;
  bookCache.at = Date.now();
  try {
    const r = await api("/books");
    if (r.ok) bookCache.books = new Map(r.data.books.map((b) => [b.id, b]));
  } catch { /* keep the last good map */ }
  return bookCache.books;
}

function bookCell(id, books) {
  if (!id) return "—";
  const book = books.get(id);
  if (!book) return h("span", { title: "não está no acervo" }, bookLink(id));
  return h("a", { href: `#/livros/${id}`, title: `${book.title} (${id})`, class: "livro-celula" },
    h("span", { class: "livro-titulo" }, book.title), h("span", { class: "livro-id" }, ` ${id}`));
}

function fragmentCell(id, books) {
  const n = id ? books.get(id)?.fragments : null;
  return n == null ? "—" : fmtInt(n);
}

// -- list ----------------------------------------------------------------------

export function renderJobs(root, _args, params) {
  const filters = {
    state: params.estado || "", kind: params.tipo || "",
    book_id: params.livro || "", limit: params.limite || "50",
  };
  const form = h("form", { class: "filtros", onsubmit: (e) => e.preventDefault() },
    h("label", {}, "Estado", h("select", { name: "state" },
      h("option", { value: "" }, "todos"),
      Object.entries(JOB_STATES).map(([v, l]) => h("option", { value: v, selected: filters.state === v }, l)))),
    h("label", {}, "Tipo", h("select", { name: "kind" },
      h("option", { value: "" }, "todos"),
      Object.entries(JOB_KINDS).map(([v, l]) => h("option", { value: v, selected: filters.kind === v }, l)))),
    h("label", {}, "Livro", h("input", { name: "book_id", type: "number", min: "1", value: filters.book_id, placeholder: "id", inputmode: "numeric" })),
    h("label", {}, "Quantos", h("select", { name: "limit" },
      ["20", "50", "100", "200"].map((n) => h("option", { value: n, selected: filters.limit === n }, n)))));
  form.addEventListener("change", () => {
    const data = Object.fromEntries(new FormData(form));
    Object.assign(filters, data);
    history.replaceState(null, "", hashWith("#/jobs", { estado: data.state, tipo: data.kind, livro: data.book_id, limite: data.limit === "50" ? "" : data.limit }));
    draw();
  });

  const live = h("div", { class: "jobs-vivos" });
  const table = h("div", {}, loading());
  const stamp = h("p", { class: "rodape-nota" });
  clear(root,
    h("header", { class: "cabeca" }, h("h1", {}, "Jobs"),
      h("p", { class: "cabeca-sub" }, "Um worker, um job por vez. Os mais recentes primeiro; atualiza a cada 2 s.")),
    form, live, table, stamp);

  let alive = true;
  let controller = null;
  let drawn = null;   // the jobs the table shows, to skip identical redraws
  async function draw() {
    controller?.abort();
    controller = new AbortController();
    let result;
    try {
      result = await api("/jobs", { params: filters, signal: controller.signal });
    } catch { return; }
    const books = await booksById();
    if (!alive) return;
    if (!result.ok) { drawn = null; clear(table, errorBox(result, "GET /jobs")); clear(live); return; }
    const jobs = result.data.jobs;
    // Rebuilding the table every 2 s swallows a click whose press and release
    // straddle the rebuild: leave it alone when nothing changed.
    const signature = JSON.stringify(jobs);
    stamp.textContent = `Atualizado às ${new Date().toLocaleTimeString("pt-BR")}.`;
    if (signature === drawn) return;
    drawn = signature;
    const running = jobs.filter((j) => j.state === "running");
    clear(live, running.map(liveCard));
    if (!jobs.length) {
      clear(table, h("p", { class: "vazio" }, "Nenhum job com esses filtros."));
    } else {
      const counts = {};
      for (const j of jobs) counts[j.state] = (counts[j.state] || 0) + 1;
      clear(table,
        h("p", { class: "contagem" }, Object.entries(counts).map(([s, n]) => h("span", {}, stateBadge(s), ` ${fmtInt(n)}`))),
        h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
          h("thead", {}, h("tr", {}, ["Estado", "Tipo", "Livro", "Fragmentos", "Etapa", "Criado", "Duração", "Job"].map((c) => h("th", { scope: "col" }, c)))),
          h("tbody", {}, jobs.map((job) => h("tr", { class: `linha-${job.state} linha-clicavel`, onclick: openJob(job.id) },
            h("td", {}, stateBadge(job.state), job.cancel_requested && !TERMINAL.has(job.state) ? h("span", { class: "nota-curta" }, " cancelando") : null),
            h("td", {}, h("a", { href: `#/jobs/${job.id}` }, kindLabel(job))),
            h("td", {}, bookCell(job.book_id, books)),
            h("td", { class: "num" }, fragmentCell(job.book_id, books)),
            h("td", { class: "etapa-celula" }, job.state === "running"
              ? [h("span", {}, job.stage || "começando"), progressBar(job.done, job.total, { label: job.stage })]
              : job.state === "failed" || job.state === "quota_exhausted" ? h("span", { class: "erro-curto", title: job.error }, job.error || job.stage)
              : job.stage || "—"),
            h("td", { class: "num" }, fmtDate(job.created_at)),
            h("td", { class: "num" }, fmtDuration(elapsed(job))),
            h("td", {}, h("a", { href: `#/jobs/${job.id}`, class: "id" }, job.id))))))));
    }
  }
  draw();
  const timer = setInterval(draw, 2000);
  return () => { alive = false; clearInterval(timer); controller?.abort(); };
}

// The whole row opens the job: its id sits in the last column, often scrolled
// out of view. A click on a link inside the row (the book) keeps its own
// target, and a click that ends a text selection selects instead.
function openJob(id) {
  return (event) => {
    if (event.target.closest("a, button") || String(window.getSelection())) return;
    location.hash = `#/jobs/${id}`;
  };
}

function liveCard(job) {
  return h("a", { class: "vivo", href: `#/jobs/${job.id}` },
    h("p", { class: "vivo-titulo" }, h("span", { class: "ponto ponto-vivo", "aria-hidden": "true" }),
      `${kindLabel(job)}${job.book_id ? ` do livro ${job.book_id}` : ""}`),
    h("p", { class: "vivo-etapa" }, job.stage || "começando",
      job.total ? h("span", { class: "num" }, ` ${fmtInt(job.done)} de ${fmtInt(job.total)}`) : null),
    progressBar(job.done, job.total, { label: job.stage }),
    job.detail ? h("p", { class: "saida" }, job.detail) : null,
    h("p", { class: "vivo-tempo" }, `rodando há ${fmtDuration(elapsed(job))}`));
}

// -- one job -------------------------------------------------------------------

/** Each planned stage as done / current / failed / pending. */
export function stageStates(job) {
  const stages = job.stages || [];
  let current = job.stage_index;
  if ((current === null || current === undefined) && job.stage) current = stages.indexOf(job.stage);
  return stages.map((label, i) => {
    if (job.state === "completed") return { label, status: "feita" };
    if (current === null || current === undefined || current < 0) return { label, status: "pendente" };
    if (i < current) return { label, status: "feita" };
    if (i > current) return { label, status: job.state === "running" || job.state === "queued" ? "pendente" : "nao-alcancada" };
    if (job.state === "failed") return { label, status: "falhou" };
    if (job.state === "cancelled") return { label, status: "cancelada" };
    if (job.state === "quota_exhausted") return { label, status: "cota" };
    return { label, status: "atual" };
  });
}

const STAGE_WORD = {
  feita: "concluída", atual: "em andamento", pendente: "pendente",
  falhou: "falhou aqui", cancelada: "cancelada aqui", cota: "parou por cota aqui", "nao-alcancada": "não alcançada",
};

export function stageTrack(job) {
  const rows = stageStates(job);
  if (!rows.length) {
    return h("p", { class: "vazio" }, job.state === "queued"
      ? "Ainda na fila: as etapas aparecem quando o worker pegar este job."
      : "Este job não anunciou etapas.");
  }
  return h("ol", { class: "trilha" }, rows.map((row) => h("li", { class: `trilha-${row.status}` },
    h("span", { class: "trilha-marca", "aria-hidden": "true" }),
    h("div", { class: "trilha-corpo" },
      h("p", { class: "trilha-rotulo" }, row.label, h("span", { class: "visually-hidden" }, ` (${STAGE_WORD[row.status]})`)),
      row.status === "atual" ? [
        h("p", { class: "trilha-contagem num" }, job.total ? `${fmtInt(job.done)} de ${fmtInt(job.total)} · ${Math.floor((job.done / job.total) * 100)}%` : job.done ? `${fmtInt(job.done)} feitos` : "sem total ainda"),
        progressBar(job.done, job.total, { label: row.label }),
        job.detail ? h("p", { class: "saida" }, job.detail) : null,
      ] : (row.status === "falhou" || row.status === "cota") && job.error ? h("p", { class: "erro-curto" }, job.error) : null))));
}

function resultView(result) {
  if (!result || typeof result !== "object") return null;
  const entries = Object.entries(result);
  const simple = entries.filter(([, v]) => v === null || typeof v !== "object");
  const nested = entries.filter(([, v]) => v !== null && typeof v === "object");
  return h("div", {},
    kv(simple.map(([k, v]) => [k, typeof v !== "number" || /(^|_)ids?$/.test(k) ? String(v)
      : Number.isInteger(v) ? fmtInt(v) : v.toLocaleString("pt-BR", { maximumFractionDigits: 4 })])),
    nested.map(([k, v]) => h("details", { class: "bruto", open: Array.isArray(v) && v.length > 0 && v.length < 10 },
      h("summary", {}, `${k} (${Array.isArray(v) ? v.length : Object.keys(v).length})`),
      h("pre", {}, JSON.stringify(v, null, 2)))));
}

export function renderJob(root, [jobId]) {
  const body = h("div", {}, loading());
  clear(root, h("p", { class: "migalha" }, h("a", { href: "#/jobs" }, "Jobs"), " / ", h("span", { class: "id" }, jobId)), body);

  let job = null;
  let alive = true;
  let source = null;
  let pollTimer = null;
  let tickTimer = null;
  let mode = "conectando";
  let lastFrame = null;
  let queuePosition = null;

  function stop() {
    source?.close(); source = null;
    clearInterval(pollTimer); pollTimer = null;
  }

  async function poll() {
    const r = await api(`/jobs/${encodeURIComponent(jobId)}`);
    if (!alive) return;
    if (!r.ok) {
      if (!job) clear(body, errorBox(r, `GET /jobs/${jobId}`));
      return;
    }
    // Postgres lags the live registry by up to a second: keep the fresher
    // live fields while the job is running, take everything once it ends.
    const fresh = r.data;
    if (job && !TERMINAL.has(fresh.state) && lastFrame && Date.now() - lastFrame < 3000) {
      for (const key of LIVE_FIELDS) fresh[key] = job[key];
    }
    job = fresh;
    if (job.state === "queued") {
      const q = await api("/jobs", { params: { state: "queued", limit: 200 } });
      if (q.ok) {
        const ordered = q.data.jobs.slice().sort((a, b) => String(a.created_at).localeCompare(String(b.created_at)));
        const i = ordered.findIndex((j) => j.id === jobId);
        queuePosition = i >= 0 ? i + 1 : null;
      }
    }
    if (TERMINAL.has(job.state)) { mode = "encerrado"; stop(); }
    draw();
  }

  function connect() {
    if (!("EventSource" in window)) { fallback(); return; }
    source = new EventSource(eventsUrl(jobId));
    source.addEventListener("open", () => { mode = "sse"; draw(); });
    source.addEventListener("progress", (event) => {
      lastFrame = Date.now();
      mode = "sse";
      const frame = JSON.parse(event.data);
      if (!job) return;
      for (const key of LIVE_FIELDS) if (key in frame) job[key] = frame[key];
      if (job.state === "queued") job.state = "running";
      draw();
    });
    source.addEventListener("heartbeat", () => { lastFrame = lastFrame || Date.now(); });
    source.addEventListener("state", (event) => {
      job = JSON.parse(event.data);
      mode = "encerrado";
      stop();
      draw();
    });
    source.addEventListener("error", () => {
      if (!alive || mode === "encerrado") return;
      source?.close(); source = null;
      fallback();
    });
  }
  function fallback() {
    mode = "consulta";
    clearInterval(pollTimer);
    pollTimer = setInterval(poll, 1000);
    draw();
  }

  function liveLine() {
    const text = {
      conectando: "Conectando ao fluxo ao vivo…",
      sse: "Ao vivo pelo fluxo de eventos (SSE).",
      consulta: "Sem fluxo ao vivo: consultando a cada 1 s.",
      encerrado: "Job encerrado.",
    }[mode];
    return h("p", { class: `ao-vivo ao-vivo-${mode}` },
      mode === "sse" ? h("span", { class: "ponto ponto-vivo", "aria-hidden": "true" }) : null, text);
  }

  function cancelButton() {
    if (!job || TERMINAL.has(job.state) || readOnly()) return null;
    if (job.cancel_requested) return h("p", { class: "nota" }, "Cancelamento pedido: o job para no próximo fragmento.");
    return h("button", { type: "button", class: "secundario perigo-texto", dataset: { focusKey: "cancel" }, onclick: async () => {
      const queued = job.state === "queued";
      const result = await confirmedMutation({
        method: "DELETE", path: `/jobs/${jobId}`,
        title: `Cancelar o job ${jobId}?`,
        message: queued
          ? "Está na fila: é encerrado agora, nada chegou a rodar."
          : "Está rodando: o pedido sobe na hora, e o job para no próximo fragmento. O trabalho feito até ali fica (a ingestão é retomável).",
        ok: "Cancelar o job", danger: true,
      });
      if (result?.ok) { toast(queued ? "Job cancelado." : "Cancelamento pedido.", "bom"); poll(); }
    } }, "Cancelar job…");
  }

  // A stopped job goes back in the queue with its own id and resumes from
  // what it wrote (POST /jobs/{id}/resume). reindex and graph_rebuild wipe
  // before rebuilding, so for them it is a redo, and the button says so.
  function resumeButton() {
    if (!job || !RESUMABLE.has(job.state) || readOnly()) return null;
    // A job launched to redo everything (`force`, `reingest`, `all`) redoes
    // it again when resumed: say so, and say when that is LLM work paid twice.
    const params = job.params || {};
    const forced = Boolean(params.force || params.reingest || params.all);
    const paid = Boolean(params.force) && LLM_KINDS.has(job.kind);
    const redo = REDO_KINDS.has(job.kind) || forced;
    return h("button", { type: "button", class: "secundario", dataset: { focusKey: "resume" }, onclick: async () => {
      const result = await confirmedMutation({
        method: "POST", path: `/jobs/${jobId}/resume`,
        title: `${redo ? "Refazer" : "Retomar"} o job ${jobId}?`,
        message: paid
          ? "Este job foi lançado com force: retomá-lo refaz do início e paga de novo a LLM por tudo o que a execução anterior já fez. Para continuar de onde parou, lance o mesmo pedido sem force."
          : forced
            ? "Este job foi lançado para refazer tudo (reingest/all): retomá-lo refaz do início, com o mesmo id."
            : redo
              ? "Este job apaga antes de reconstruir: refaz do início, com o mesmo id."
              : "Volta à fila com o mesmo id e continua de onde parou: o que já foi gravado não é refeito.",
        ok: redo ? "Refazer o job" : "Retomar o job",
      });
      if (result?.ok) {
        toast("Job de volta à fila.", "bom");
        // The terminal state closed the stream: follow the job again.
        mode = "conectando";
        lastFrame = null;
        await poll();
        if (!alive || TERMINAL.has(job.state)) return;
        // As on first load: frames carry no `state`, and a standby process
        // sends only heartbeats, so the slow poll keeps the state honest.
        clearInterval(pollTimer);
        pollTimer = setInterval(poll, 5000);
        if (!source) connect();
      }
    } }, redo ? "Refazer job…" : "Retomar job…");
  }

  // SSE frames can arrive many times a second: coalesce redraws into one
  // per animation frame, and keep open <details> and focus across them.
  let scheduled = false;
  function draw() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => { scheduled = false; paint(); });
  }
  function paint() {
    if (!job || !alive) return;
    const open = new Set([...body.querySelectorAll("details[open] > summary")].map((s) => s.textContent.split(" (")[0]));
    const closed = new Set([...body.querySelectorAll("details:not([open]) > summary")].map((s) => s.textContent.split(" (")[0]));
    const focusKey = document.activeElement?.dataset?.focusKey;
    const ms = elapsed(job);
    clear(body,
      h("header", { class: "cabeca cabeca-job" },
        h("div", {},
          h("h1", {}, `${kindLabel(job)}${job.book_id ? ` do livro ${job.book_id}` : ""}`),
          h("p", { class: "cabeca-sub" }, stateBadge(job.state),
            job.state === "queued" && queuePosition ? ` · ${queuePosition}º da fila` : "",
            ms !== null ? [` · ${job.finished_at ? "levou" : "há"} `, h("span", { class: "tempo-decorrido num" }, fmtDuration(ms))] : "")),
        cancelButton(), resumeButton()),
      liveLine(),
      h("section", { class: "bloco" }, h("h2", {}, "Etapas"), stageTrack(job)),
      job.state === "quota_exhausted" && job.result?.quota_resets_at
        ? h("p", { class: "nota-curta" }, `Parado por cota: renova em ${job.result.quota_resets_at}. Retome o job depois disso.`) : null,
      job.error ? h("section", { class: "bloco" }, h("h2", {}, job.state === "quota_exhausted" ? "Parado por cota" : "Erro"), h("pre", { class: "erro-bloco" }, job.error)) : null,
      job.result ? h("section", { class: "bloco" }, h("h2", {}, "Resultado"), resultView(job.result)) : null,
      job.notes?.length ? h("section", { class: "bloco" }, h("h2", {}, "Notas"),
        h("ul", { class: "notas" }, job.notes.map((n) => h("li", {}, n)))) : null,
      h("section", { class: "bloco" }, h("h2", {}, "Registro"),
        kv([
          ["Id", h("code", {}, job.id)],
          ["Tipo", h("code", {}, job.kind)],
          ["Livro", bookLink(job.book_id)],
          ["Criado", fmtDate(job.created_at)],
          ["Começou", fmtDate(job.started_at)],
          ["Terminou", fmtDate(job.finished_at)],
          ["Cancelamento pedido", job.cancel_requested ? "sim" : "não"],
        ]),
        h("details", { class: "bruto" }, h("summary", {}, "JSON do job"), h("pre", {}, JSON.stringify(job, null, 2)))));
    for (const summary of body.querySelectorAll("details > summary")) {
      const key = summary.textContent.split(" (")[0];
      if (open.has(key)) summary.parentElement.open = true;
      else if (closed.has(key)) summary.parentElement.open = false;
    }
    if (focusKey) body.querySelector(`[data-focus-key="${focusKey}"]`)?.focus();
  }

  (async () => {
    await poll();
    if (!alive || !job) return;
    if (!TERMINAL.has(job.state)) {
      // The SSE frames carry progress but not `state`, and a standby process
      // only sends heartbeats: a slow poll keeps the state honest either way.
      pollTimer = setInterval(poll, 5000);
      connect();
    }
    tickTimer = setInterval(() => {
      if (!job || job.finished_at || !job.started_at) return;
      const span = body.querySelector(".tempo-decorrido");
      if (span) span.textContent = fmtDuration(elapsed(job));
    }, 1000);
  })();

  const off = onChange((reason) => { if (reason === "health") draw(); });
  return () => { alive = false; stop(); clearInterval(tickTimer); off(); };
}
