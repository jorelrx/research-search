// Shared plumbing: which API is selected, calling it through the proxy,
// whether it may be written to, and small DOM helpers.

export const READ_ONLY_VERSIONS = ["1.0.1"];
export const PRESETS = [
  { url: "http://127.0.0.1:8000", label: "127.0.0.1:8000" },
  { url: "http://127.0.0.1:8001", label: "127.0.0.1:8001" },
];
const STORAGE_KEY = "painel.upstream";
const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]", "::1"]);

function load(key, fallback) {
  try { return localStorage.getItem(key) ?? fallback; } catch { return fallback; }
}
function save(key, value) {
  try { localStorage.setItem(key, value); } catch { /* private window */ }
}

export const state = {
  upstream: load(STORAGE_KEY, PRESETS[1].url),
  health: null,          // last /health payload, or null
  healthStatus: 0,       // its HTTP status (0 = unreachable)
  healthError: "",
  checkedAt: null,
};
const listeners = new Set();
export function onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }
function emit(reason) { for (const fn of listeners) fn(reason); }

export function version() { return state.health?.acervo?.version ?? null; }

/** Writable only when the version is known and not a read-only one. Unknown
 *  fails closed: no version, no mutation. */
export function readOnly() {
  const v = version();
  return v === null || READ_ONLY_VERSIONS.includes(v);
}
export function readOnlyReason() {
  const v = version();
  if (v === null) return "A versão do acervo não foi lida, então nada pode ser alterado daqui.";
  if (READ_ONLY_VERSIONS.includes(v)) return `O acervo ${v} é o que o forge-videos lê. O painel só consulta esta API.`;
  return "";
}

export function validUpstream(raw) {
  try {
    const u = new URL(raw.trim());
    if (!["http:", "https:"].includes(u.protocol)) return null;
    if (!LOOPBACK.has(u.hostname)) return null;
    if (u.username || u.password || (u.pathname !== "/" && u.pathname !== "") || u.search || u.hash) return null;
    return `${u.protocol}//${u.host}`;
  } catch { return null; }
}

export function setUpstream(url) {
  state.upstream = url;
  state.health = null;
  state.healthStatus = 0;
  save(STORAGE_KEY, url);
  emit("upstream");
  refreshHealth();
}

function query(params) {
  const q = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => q.append(key, v));
    else q.append(key, String(value));
  }
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** Call the selected API through the proxy. Never throws for an HTTP error:
 *  returns {status, ok, data}. status 0 means the proxy itself was unreachable. */
export async function api(path, { method = "GET", params, body, signal, upstream } = {}) {
  const headers = { "X-Acervo-Upstream": upstream || state.upstream, Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let response;
  try {
    response = await fetch(`/api${path}${query(params)}`, {
      method, headers, signal, body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (error.name === "AbortError") throw error;
    return { status: 0, ok: false, data: { detail: `painel inalcançável: ${error.message}` } };
  }
  let data = null;
  const text = await response.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
  return { status: response.status, ok: response.ok, data };
}

/** The SSE URL for a job, with the upstream in the query (EventSource cannot
 *  set headers). */
export function eventsUrl(jobId) {
  return `/api/jobs/${encodeURIComponent(jobId)}/events?__upstream=${encodeURIComponent(state.upstream)}`;
}

let healthInFlight = null;
export function refreshHealth() {
  if (healthInFlight) return healthInFlight;
  const asked = state.upstream;
  healthInFlight = api("/health").then((r) => {
    if (asked !== state.upstream) return;   // switched meanwhile
    state.healthStatus = r.status;
    const looksLikeHealth = r.data && typeof r.data === "object" && "acervo" in r.data;
    state.health = looksLikeHealth ? r.data : null;
    state.healthError = looksLikeHealth ? "" : (r.data?.detail || `HTTP ${r.status}`);
    state.checkedAt = new Date();
    emit("health");
  }).finally(() => { healthInFlight = null; });
  return healthInFlight;
}

/** Every mutating call goes through here. Re-reads /health first so a switch
 *  of API between rendering and clicking cannot write to the wrong acervo. */
export async function mutate(method, path, { params, body } = {}) {
  await refreshHealth();
  if (readOnly()) {
    return { status: 403, ok: false, data: { detail: readOnlyReason() } };
  }
  return api(path, { method, params, body });
}

// -- DOM ---------------------------------------------------------------------

/** h("a", {href: "#"}, "texto", child) — text children are always text nodes. */
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else if (key === "style" && typeof value === "object") Object.assign(el.style, value);
    else if (value === true) el.setAttribute(key, "");
    else el.setAttribute(key, value);
  }
  append(el, children);
  return el;
}
function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === undefined || child === null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}
export function clear(el, ...children) { el.replaceChildren(); append(el, children); return el; }

export function fmtInt(n) { return n === null || n === undefined ? "—" : Number(n).toLocaleString("pt-BR"); }
export function fmtScore(n, digits = 4) { return n === null || n === undefined ? "—" : Number(n).toFixed(digits); }
export function fmtPct(n) { return n === null || n === undefined ? "—" : `${(n * 100).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`; }

export function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString("pt-BR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
}
export function fmtDuration(ms) {
  if (ms === null || ms === undefined || Number.isNaN(ms) || ms < 0) return "—";
  const s = Math.floor(ms / 1000);
  const hh = Math.floor(s / 3600), mm = Math.floor((s % 3600) / 60), ss = s % 60;
  if (hh) return `${hh} h ${String(mm).padStart(2, "0")} min`;
  if (mm) return `${mm} min ${String(ss).padStart(2, "0")} s`;
  return `${ss} s`;
}
export function elapsed(job, now = Date.now()) {
  if (!job.started_at) return null;
  const end = job.finished_at ? new Date(job.finished_at).getTime() : now;
  return end - new Date(job.started_at).getTime();
}

export const JOB_STATES = {
  queued: "na fila", running: "rodando", completed: "concluído",
  failed: "falhou", cancelled: "cancelado", quota_exhausted: "parado por cota",
};
export const TERMINAL = new Set(["completed", "failed", "cancelled", "quota_exhausted"]);
export const JOB_KINDS = {
  ingest: "Ingestão", reindex: "Reindexação", backfill: "Vetores de catálogo",
  link: "Ligação no grafo", graph_rebuild: "Recriação do grafo",
  annotate: "Anotação", annotate_backfill: "Anotação do acervo",
  gap_analysis: "Análise das lacunas",
};
export const MIND_PHASES = {
  pending: "pendente", annotated: "anotado", related: "relacionado", projected: "projetado",
};

export function badge(text, tone = "neutro", title) {
  return h("span", { class: `badge badge-${tone}`, title }, text);
}
export function stateBadge(s) {
  return h("span", { class: `estado estado-${s}` }, h("span", { class: "estado-ponto", "aria-hidden": "true" }), JOB_STATES[s] || s);
}
export function denseBadge(dense) {
  if (dense === "ok") return badge("denso ok", "bom", "Amostra de vetores densos sem zeros");
  if (dense === "empty") return badge("sem vetores", "neutro", "Nada para amostrar");
  if (dense === "unknown" || !dense) return badge("denso ?", "neutro", "A amostra falhou (Qdrant fora?)");
  if (dense === "DEAD") return badge("denso MORTO", "ruim", "Todos os vetores amostrados são zero");
  return badge(`denso ${dense} zerados`, "ruim", "Parte da amostra tem vetores zerados");
}
export function stageBadge(stage) {
  const tone = stage === "completed" ? "bom" : stage === "corrupt" || stage === "failed" ? "ruim" : "neutro";
  return badge(stage || "sem estado", tone);
}

export function progressBar(done, total, { label } = {}) {
  const known = typeof total === "number" && total > 0;
  const pct = known ? Math.min(100, (done / total) * 100) : 0;
  return h("div", {
    class: `barra${known ? "" : " barra-indeterminada"}`, role: "progressbar",
    "aria-valuemin": "0", "aria-valuemax": known ? String(total) : undefined,
    "aria-valuenow": known ? String(done) : undefined, "aria-label": label || "progresso",
  }, h("span", { style: { width: `${pct}%` } }));
}

export function errorBox(result, what) {
  const detail = result?.data?.detail;
  const text = typeof detail === "string" ? detail : detail ? JSON.stringify(detail) : "";
  let lead;
  if (result.status === 0) lead = "O painel não respondeu.";
  else if (result.status === 502) lead = "A API selecionada não respondeu.";
  else if (result.status === 404) lead = "Não encontrado.";
  else if (result.status === 422) lead = "Parâmetros recusados pela API.";
  else if (result.status === 403) lead = "Recusado.";
  else lead = `${what || "A chamada"} falhou (HTTP ${result.status}).`;
  return h("div", { class: "aviso aviso-ruim", role: "alert" }, h("strong", {}, lead), text ? h("p", {}, text) : null);
}

export function loading(text = "Carregando…") { return h("p", { class: "carregando" }, text); }

export function toast(text, tone = "neutro") {
  const box = document.getElementById("toasts");
  const el = h("div", { class: `toast toast-${tone}` }, text);
  box.append(el);
  setTimeout(() => el.remove(), 6000);
}

export function kv(rows) {
  return h("dl", { class: "kv" }, rows.filter(Boolean).map(([k, v]) => [h("dt", {}, k), h("dd", {}, v ?? "—")]));
}

/** Confirmation for every mutating action. Resolves true only on "ok" (and,
 *  when `typed` is given, only if the person typed it exactly). */
export function confirmAction({ title, message, request, ok = "Confirmar", typed, danger = false }) {
  const dialog = document.getElementById("confirm");
  document.getElementById("confirm-title").textContent = title;
  clear(document.getElementById("confirm-body"), ...(Array.isArray(message) ? message : [message]).map((p) => (p instanceof Node ? p : h("p", {}, p))));
  document.getElementById("confirm-request").textContent = request;
  document.getElementById("confirm-target").textContent = `${state.upstream} (acervo ${version() ?? "?"})`;
  const okButton = document.getElementById("confirm-ok");
  okButton.textContent = ok;
  okButton.classList.toggle("perigo", danger);
  const wrap = document.getElementById("confirm-typed-wrap");
  const input = document.getElementById("confirm-typed");
  const error = document.getElementById("confirm-error");
  error.textContent = "";
  wrap.hidden = !typed;
  input.value = "";
  if (typed) document.getElementById("confirm-typed-label").textContent = `Digite ${typed} para confirmar`;
  return new Promise((resolve) => {
    const onClose = () => {
      dialog.removeEventListener("close", onClose);
      resolve(dialog.returnValue === "ok");
    };
    const onSubmit = (event) => {
      if (typed && event.submitter?.value === "ok" && input.value.trim() !== String(typed)) {
        event.preventDefault();
        error.textContent = `O texto não confere com ${typed}.`;
        input.focus();
      }
    };
    dialog.querySelector("form").onsubmit = onSubmit;
    dialog.returnValue = "cancel";
    dialog.addEventListener("close", onClose);
    dialog.showModal();
    (typed ? input : dialog.querySelector("button.secundario")).focus();
  });
}

/** Run a mutation after confirmation; returns the result, or null if declined. */
export async function confirmedMutation({ method, path, params, body, ...dialog }) {
  const line = `${method} ${path}${query(params)}${body !== undefined ? ` ${JSON.stringify(body)}` : ""}`;
  if (!(await confirmAction({ ...dialog, request: line }))) return null;
  const result = await mutate(method, path, { params, body });
  if (!result.ok) toast(`Falhou: ${result.data?.detail ?? `HTTP ${result.status}`}`, "ruim");
  return result;
}

/** A notice that replaces mutating controls on a read-only API. */
export function readOnlyNotice() {
  return h("div", { class: "aviso aviso-carimbo" },
    h("strong", {}, "Somente leitura."), " ", readOnlyReason());
}

export function parseHashQuery(qs) {
  return Object.fromEntries(new URLSearchParams(qs || ""));
}
export function hashWith(base, params) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "" && v !== false) q.set(k, v);
  const s = q.toString();
  return s ? `${base}?${s}` : base;
}

export function fragmentHref(bookId, path) {
  return `#/livros/${bookId}/f/${encodeURIComponent(path)}`;
}
/** "4280:5.36.f1" -> [4280, "5.36.f1"] */
export function splitKey(key) {
  const i = String(key).indexOf(":");
  return i < 0 ? [null, key] : [Number(key.slice(0, i)), key.slice(i + 1)];
}
