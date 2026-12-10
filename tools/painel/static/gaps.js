// Gaps: the list with the daily analysis on top, and one gap with its
// questions, book attempts, analysis by stage and diary.

import {
  api, h, clear, loading, errorBox, kv, badge, stateBadge, fmtInt, fmtDate,
  readOnly, confirmedMutation, toast, hashWith, onChange, MIND_PHASES,
} from "./lib.js";

const GAP_STATES = { open: "aberta", diagnosed: "diagnosticada", stuck: "presa", closed: "fechada" };
const GAP_TONES = { open: "neutro", diagnosed: "neutro", stuck: "ruim", closed: "bom" };
const GAP_ORIGINS = { demand: "demanda", invented: "inventada", user: "usuário", citation: "citação" };
const DIAGNOSES = { missing: "falta o livro", misranked: "a busca enterra a resposta" };
const VERDICTS = { useful: "útil", partial: "parcial", useless: "inútil", served: "atendida", unserved: "não atendida" };
const ATTEMPT_STATES = {
  pending: "em andamento", completed: "concluída", failed: "falhou", error: "erro transitório", no_candidate: "sem candidato",
};

// The ten search paths, in the order the analysis reports them; the last four
// read the mind (concepts and claims).
const PATHS = [
  ["dense", "denso"], ["lexical", "lexical"], ["sparse", "esparso"], ["active", "ativa"],
  ["active+rerank12", "+rr12"], ["active+rerank40", "+rr40"],
  ["concept", "conceito"], ["claim", "afirmação"], ["active+concept", "+conceito"], ["active+claim", "+afirmação"],
];
const MIND_PATHS = new Set(["concept", "claim", "active+concept", "active+claim"]);
const PATH_LABEL = Object.fromEntries(PATHS);
const STAGES = [["baseline", "base"], ["after_ingest", "depois da ingestão"], ["after_mind", "depois da mente"]];
const STAGE_LABEL = Object.fromEntries(STAGES);
const CAUSES = {
  lexical_empty: "lexical vazio",
  or_operator: "'or' vira OU",
  minus_operator: "'-' vira NÃO",
  dense_deep: "relevante abaixo do top-8 no denso",
  rerank_rescues: "o rerank resgata",
  mind_rescues: "só a mente acha",
  nobody: "nenhum caminho acha",
};

const gapLink = (id) => h("a", { href: `#/lacunas/${id}` }, `#${id}`);
const pathLabel = (p) => PATH_LABEL[p] || p;
const gapStateBadge = (s) => badge(GAP_STATES[s] || s, GAP_TONES[s] || "neutro");

function servedList(paths) {
  return paths.length ? paths.map(pathLabel).join(", ") : "nenhum";
}

/** The newest analysis among a gap's `latest` (one per stage). */
function newestOf(latest) {
  const all = Object.values(latest || {});
  return all.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))[0] || null;
}

// -- list ----------------------------------------------------------------------

function pathsTable(summary) {
  return h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
    h("caption", { class: "visually-hidden" }, "Caminhos de busca e lacunas servidas"),
    h("thead", {}, h("tr", {}, ["Caminho", "Lacunas servidas", "Posição mediana"].map((c) => h("th", { scope: "col" }, c)))),
    h("tbody", {}, PATHS.map(([key, label]) => {
      const p = summary.paths?.[key] || {};
      return h("tr", { class: MIND_PATHS.has(key) ? "caminho-mente" : "" },
        h("th", { scope: "row" }, label, MIND_PATHS.has(key) ? h("span", { class: "nota-curta" }, " (mente)") : null),
        h("td", { class: "num" }, `${fmtInt(p.served ?? 0)} de ${fmtInt(summary.gaps)}`),
        h("td", { class: "num" }, p.median_rank == null ? "—" : String(p.median_rank).replace(".", ",")));
    }))));
}

function overviewBlock(overview) {
  const summary = overview.summary || {};
  const last = overview.last_run;
  const causes = Object.entries(summary.causes || {}).sort((a, b) => b[1] - a[1]);
  const helped = summary.mind_helped || [];
  const unserved = summary.unserved || [];
  const run = last?.summary && typeof last.summary === "object" ? last.summary : null;
  return h("section", { class: "bloco" },
    h("h2", {}, "Análise das lacunas"),
    h("div", { class: "acoes-linha" },
      last
        ? h("p", {}, "Última execução: ", h("a", { href: `#/jobs/${last.job_id}`, class: "id" }, last.job_id), " ", stateBadge(last.state))
        : h("p", {}, "Nenhuma análise rodou ainda."),
      readOnly() ? null : h("button", { type: "button", class: "secundario", onclick: async () => {
        const result = await confirmedMutation({
          method: "POST", path: "/growth/analysis/run",
          title: "Rodar a análise das lacunas agora?",
          message: "Mede por quais caminhos de busca cada lacuna é servida. Pode gastar chamadas do juiz LLM; uma análise já na fila é reaproveitada.",
          ok: "Rodar a análise",
        });
        if (result?.ok) { toast(`Job ${result.data.job_id} na fila.`, "bom"); location.hash = `#/jobs/${result.data.job_id}`; }
      } }, "Rodar análise agora…")),
    run ? h("details", { class: "recolhivel" },
      h("summary", {}, `Última execução: ${fmtInt(run.gaps ?? 0)} lacunas analisadas · ${fmtInt((run.mind_helped || []).length)} servidas pela mente · ${fmtInt((run.unserved || []).length)} sem caminho`),
      run.paths ? pathsTable(run) : h("p", { class: "vazio" }, "Sem detalhe por caminho.")) : null,
    !summary.gaps
      ? h("p", { class: "vazio" }, "Sem análises gravadas: nada a resumir.")
      : [
        h("p", { class: "contagem" },
          h("span", {}, `${fmtInt(summary.gaps)} lacunas analisadas (a análise mais nova de cada uma)`),
          overview.closed_gap_ids?.length ? h("span", {}, `${fmtInt(overview.closed_gap_ids.length)} fechadas, fora da conta`) : null),
        pathsTable(summary),
        h("div", { class: "bloco-duplo analise-resumo" },
          h("div", {},
            h("h3", {}, helped.length ? `A mente ajudou em ${fmtInt(helped.length)} lacunas` : "A mente ainda não ajudou em nenhuma lacuna"),
            helped.length ? h("p", { class: "lista-ids" }, helped.map((id) => [gapLink(id), " "])) : null,
            h("h3", {}, `Nenhum caminho serve: ${fmtInt(unserved.length)}`),
            unserved.length ? h("p", { class: "lista-ids" }, unserved.map((id) => [gapLink(id), " "])) : null),
          h("div", {},
            h("h3", {}, "Causas mais frequentes"),
            causes.length
              ? h("ul", { class: "lista-simples" }, causes.map(([code, n]) => h("li", {}, `${CAUSES[code] || code}: `, h("strong", {}, fmtInt(n)))))
              : h("p", { class: "vazio" }, "Nenhuma causa registrada."))),
      ]);
}

export function renderGaps(root, _args, params) {
  const filter = { estado: GAP_STATES[params.estado] ? params.estado : "" };
  const select = h("select", { name: "estado", "aria-label": "Estado da lacuna" },
    h("option", { value: "" }, "todas"),
    Object.entries(GAP_STATES).map(([v, l]) => h("option", { value: v, selected: filter.estado === v }, `${v} (${l})`)));
  const top = h("div", {}, loading());
  const countLine = h("p", { class: "contagem" });
  const list = h("div", {}, loading());
  clear(root,
    h("header", { class: "cabeca" }, h("h1", {}, "Lacunas"),
      h("p", { class: "cabeca-sub" }, "Perguntas que o acervo não respondeu bem, agrupadas, e por quais caminhos de busca cada uma é servida.")),
    top,
    h("form", { class: "filtros", onsubmit: (e) => e.preventDefault() }, h("label", {}, "Estado", select)),
    countLine, list);

  let alive = true;
  let controller = null;
  async function drawList() {
    controller?.abort();
    controller = new AbortController();
    const signal = controller.signal;
    clear(list, loading());
    let r;
    try { r = await api("/growth/gaps", { params: { state: filter.estado, limit: 200 }, signal }); } catch { return; }
    if (!alive) return;
    if (!r.ok) { countLine.textContent = ""; clear(list, errorBox(r, "GET /growth/gaps")); return; }
    const gaps = r.data.gaps;
    countLine.textContent = `${fmtInt(gaps.length)} lacunas`;
    if (!gaps.length) { clear(list, h("p", { class: "vazio" }, "Nenhuma lacuna com esse filtro.")); return; }
    const phaseCells = new Map();
    const servedCells = new Map();
    clear(list, h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
      h("thead", {}, h("tr", {}, ["Id", "Rótulo", "Estado", "Origem", "Diagnóstico", "Livros tentados", "Fase da análise", "Caminhos que servem"].map((c) => h("th", { scope: "col" }, c)))),
      h("tbody", {}, gaps.map((g, i) => {
        const phase = h("td", {}, i < 40 ? "…" : "—");
        const served = h("td", {}, i < 40 ? "…" : "—");
        phaseCells.set(g.id, phase); servedCells.set(g.id, served);
        return h("tr", { class: "linha-clicavel", onclick: (event) => {
          if (event.target.closest("a, button") || String(window.getSelection())) return;
          location.hash = `#/lacunas/${g.id}`;
        } },
          h("td", { class: "num" }, h("a", { href: `#/lacunas/${g.id}` }, g.id)),
          h("td", {}, g.label || h("em", {}, "sem rótulo")),
          h("td", {}, gapStateBadge(g.state)),
          h("td", {}, GAP_ORIGINS[g.origin] || g.origin),
          h("td", {}, g.diagnosis ? (DIAGNOSES[g.diagnosis] || g.diagnosis) : "—"),
          h("td", { class: "num" }, fmtInt(g.book_attempts)),
          phase, served);
      })))));
    // The analysis of each row is one request: only the first 40 rows ask.
    await Promise.all(gaps.slice(0, 40).map(async (g) => {
      let a;
      let thrown = null;
      try { a = await api(`/growth/gaps/${g.id}/analysis`, { params: { limit: 1 }, signal }); } catch (error) { thrown = error; }
      if (!alive || signal.aborted) return;
      if (thrown || !a.ok) {
        const why = thrown ? String(thrown.message || thrown) : typeof a.data?.detail === "string" ? a.data.detail : `HTTP ${a.status}`;
        for (const cell of [phaseCells.get(g.id), servedCells.get(g.id)]) { clear(cell, h("span", { class: "erro-curto", title: why }, "erro")); }
        return;
      }
      const newest = a.ok ? newestOf(a.data.latest) : null;
      clear(phaseCells.get(g.id), newest ? STAGE_LABEL[newest.stage] || newest.stage : "—");
      clear(servedCells.get(g.id), newest ? servedList(newest.summary?.served_by || []) : "—");
    }));
  }
  select.addEventListener("change", () => {
    filter.estado = select.value;
    history.replaceState(null, "", hashWith("#/lacunas", filter));
    drawList();
  });

  api("/growth/analysis").then((r) => {
    if (!alive) return;
    clear(top, r.ok ? overviewBlock(r.data) : errorBox(r, "GET /growth/analysis"));
  });
  drawList();
  return () => { alive = false; controller?.abort(); };
}

// -- one gap -------------------------------------------------------------------

function rankCell(path, key) {
  const mind = MIND_PATHS.has(key) ? " caminho-mente" : "";
  if (!path) return h("td", { class: `num${mind}`, title: "não medido" }, "·");
  if (path.unavailable) return h("td", { class: `num${mind}`, title: "o caminho não pôde ser medido" }, "indisp.");
  if (path.unknown) return h("td", { class: `num${mind}`, title: "nada relevante julgado; há passagens ainda sem juízo" }, "?");
  if (path.rank == null) return h("td", { class: `num${mind}`, title: "nada relevante nas 8 primeiras" }, "—");
  return h("td", { class: `num caminho-serve${mind}`, title: `primeira passagem relevante na posição ${path.rank}` }, String(path.rank));
}

function analysisBlock(a, { open = true } = {}) {
  const served = a.summary?.served_by || [];
  // The domain's `mind_helped`: a mind path serves and every other path is a
  // judged miss (an unknown or unavailable one might serve).
  const plain = a.questions.flatMap((q) => Object.entries(q.paths).filter(([key]) => !MIND_PATHS.has(key)).map(([, p]) => p));
  const mindOnly = open && a.stage === "after_mind" && served.some((p) => MIND_PATHS.has(p))
    && plain.length > 0 && plain.every((p) => p.rank == null && !p.unknown && !p.unavailable);
  const when = `${fmtDate(a.created_at)}${a.config_version != null ? `, config v${a.config_version}` : ""}`;
  const table = h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela tabela-analise" },
    h("caption", { class: "visually-hidden" }, `Posição da primeira passagem relevante, por pergunta e caminho, ${STAGE_LABEL[a.stage] || a.stage}`),
    h("thead", {}, h("tr", {},
      h("th", { scope: "col" }, "Pergunta"),
      PATHS.map(([key, label]) => h("th", { scope: "col", class: `num${MIND_PATHS.has(key) ? " caminho-mente" : ""}` }, label)))),
    h("tbody", {}, a.questions.map((q) => {
      const tags = [...new Set(Object.values(q.paths).flatMap((p) => p.causes || []))];
      return h("tr", {},
        h("th", { scope: "row" }, h("div", { class: "pergunta-celula" },
          h("span", {}, q.question),
          tags.length ? h("span", { class: "causas" }, tags.map((c) => badge(CAUSES[c] || c, "papel"))) : null)),
        PATHS.map(([key]) => rankCell(q.paths[key], key)));
    }))));
  const body = [
    h("p", { class: "nota" }, `Livros: ${(a.books || []).map(([b, p]) => `${b} (${MIND_PHASES[p] || p || "sem mente"})`).join(", ") || "nenhum"}. Servida por: ${servedList(served)}.`),
    mindOnly ? h("p", { class: "mente-ajudou", role: "note" }, h("strong", {}, "⚑ A mente ajudou nesta lacuna"), ": só caminhos da mente a servem.") : null,
    a.questions.length ? table : h("p", { class: "vazio" }, "Esta análise não tem perguntas."),
    h("p", { class: "nota" }, "Número: posição da primeira passagem relevante nas 8 primeiras. — nada relevante; ? ainda sem juízo; indisp. o caminho não foi medido."),
  ];
  if (!open) return h("details", { class: "recolhivel" }, h("summary", {}, `${STAGE_LABEL[a.stage] || a.stage} — ${when}`), body);
  return h("div", { class: "analise-estagio" },
    h("h3", {}, `Análise — ${STAGE_LABEL[a.stage] || a.stage} (${when})`), body);
}

export function renderGap(root, [idText]) {
  const id = Number(idText);
  const body = h("div", {}, loading());
  clear(root, h("p", { class: "migalha" }, h("a", { href: "#/lacunas" }, "Lacunas"), " / ", String(id)), body);
  let alive = true;

  async function draw() {
    const [gap, analysis] = await Promise.all([api(`/growth/gaps/${id}`), api(`/growth/gaps/${id}/analysis`, { params: { limit: 50 } })]);
    if (!alive) return;
    if (!gap.ok) { clear(body, errorBox(gap, `GET /growth/gaps/${id}`)); return; }
    const g = gap.data;
    const reopenable = g.state === "stuck" || g.state === "closed";
    const latest = analysis.ok ? STAGES.map(([k]) => analysis.data.latest[k]).filter(Boolean) : [];
    const latestIds = new Set(latest.map((a) => a.id));
    const older = analysis.ok ? analysis.data.history.filter((a) => !latestIds.has(a.id)) : [];

    clear(body,
      h("header", { class: "cabeca cabeca-job" },
        h("div", {},
          h("h1", {}, g.label || `Lacuna ${g.id}`),
          h("p", { class: "selos" }, gapStateBadge(g.state), badge(GAP_ORIGINS[g.origin] || g.origin, "neutro"),
            g.diagnosis ? badge(DIAGNOSES[g.diagnosis] || g.diagnosis, "papel") : null,
            h("span", { class: "arvore-num" }, `${fmtInt(g.book_attempts)} livros tentados · ${fmtInt(g.tune_attempts)} ajustes`))),
        reopenable && !readOnly() ? h("button", { type: "button", class: "secundario", onclick: async () => {
          const result = await confirmedMutation({
            method: "POST", path: `/growth/gaps/${id}/reopen`,
            title: `Reabrir a lacuna ${id}?`,
            message: "Volta a lacuna a aberta e zera as tentativas de livro e de ajuste; os livros já tentados continuam excluídos.",
            ok: "Reabrir",
          });
          if (result?.ok) { toast(`Lacuna ${id} reaberta.`, "bom"); draw(); }
        } }, "Reabrir…") : null),

      h("section", { class: "bloco" }, h("h2", {}, "Perguntas"),
        g.questions.length ? h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
          h("thead", {}, h("tr", {}, ["Pergunta", "Origem", "Aviso de quem buscou", "Veredito do juiz", "Quando"].map((c) => h("th", { scope: "col" }, c)))),
          h("tbody", {}, g.questions.map((q) => h("tr", {},
            h("td", {}, q.question), h("td", {}, q.origin),
            h("td", {}, q.feedback ? VERDICTS[q.feedback] || q.feedback : "—"),
            h("td", {}, q.judgement ? VERDICTS[q.judgement] || q.judgement : "—"),
            h("td", { class: "num" }, fmtDate(q.ts)))))))
          : h("p", { class: "vazio" }, "Sem perguntas.")),

      h("section", { class: "bloco" }, h("h2", {}, "Tentativas de livro"),
        g.attempts.length ? h("div", { class: "tabela-rolavel" }, h("table", { class: "tabela" },
          h("thead", {}, h("tr", {}, ["Livro", "Estado", "Motivo", "Fase da mente", "Resultado", "Quando"].map((c) => h("th", { scope: "col" }, c)))),
          h("tbody", {}, g.attempts.map((t) => h("tr", {},
            h("td", {}, t.book_id ? h("a", { href: `#/livros/${t.book_id}` }, String(t.book_id)) : "—"),
            h("td", {}, ATTEMPT_STATES[t.state] || t.state, t.error ? h("p", { class: "erro-curto", title: t.error }, t.error) : null),
            h("td", {}, t.reason || "—"),
            h("td", { "data-book": t.book_id || "" }, "—"),
            h("td", {}, t.outcome ? `${t.outcome}${t.total ? ` (${t.served ?? 0}/${t.total})` : ""}` : "—"),
            h("td", { class: "num" }, fmtDate(t.created_at)))))))
          : h("p", { class: "vazio" }, "Nenhum livro foi tentado para esta lacuna.")),

      h("section", { class: "bloco" }, h("h2", {}, "Análise"),
        !analysis.ok ? errorBox(analysis, `GET /growth/gaps/${id}/analysis`)
          : latest.length
            ? [h("div", { class: `analise-lado analise-${latest.length}` }, latest.map((a) => analysisBlock(a))),
              older.length ? h("details", { class: "recolhivel" }, h("summary", {}, `Histórico (${fmtInt(older.length)} análises mais antigas)`),
                older.map((a) => analysisBlock(a, { open: false }))) : null]
            : h("p", { class: "vazio" }, "Esta lacuna ainda não foi analisada. A análise roda todo dia; também dá para pedir em Lacunas.")),

      h("section", { class: "bloco" }, h("h2", {}, "Diário"),
        g.events.length ? h("ol", { class: "diario" }, g.events.map((e) => h("li", {},
          h("span", { class: "arvore-num" }, fmtDate(e.ts)), " ", h("strong", {}, e.kind),
          e.book_id ? [" · livro ", h("a", { href: `#/livros/${e.book_id}` }, String(e.book_id))] : null,
          e.data && Object.keys(e.data).length ? h("code", { class: "diario-dados" }, ` ${JSON.stringify(e.data)}`) : null)))
          : h("p", { class: "vazio" }, "Nada no diário desta lacuna.")));

    // The mind phase of an attempt's book is not in the gap payload: read it
    // from the analysis books when this gap has one.
    const phases = new Map(latest.flatMap((a) => (a.books || []).map(([b, p]) => [b, p])));
    for (const cell of body.querySelectorAll("td[data-book]")) {
      const phase = phases.get(Number(cell.dataset.book));
      if (phase !== undefined) cell.textContent = MIND_PHASES[phase] || phase || "—";
    }
  }
  draw();
  let wasReadOnly = readOnly();
  const off = onChange(() => { if (readOnly() !== wasReadOnly) { wasReadOnly = readOnly(); draw(); } });
  return () => { alive = false; off(); };
}
