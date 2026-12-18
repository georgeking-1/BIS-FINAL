/* Hospital Quality Explorer - dashboard.
 *
 * This file holds NO data and does NO statistics. Every panel:
 *   1. reads the controls,  2. calls one /api/... route,  3. draws the JSON it gets back.
 * The exact request is printed under each panel so it can be reproduced with curl.
 */
"use strict";

const $ = (id) => document.getElementById(id);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v)) ? "–" : Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const int = (v) => (v === null || v === undefined) ? "–" : Number(v).toLocaleString("en-US");
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const gapUnit = unit => ({ "%": "percentage points", "% of DRG payments": "percentage points of DRG payments",
  "0-100": "score points", "1-5 stars": "stars", ratio: "ratio units" }[unit] || unit || "units");
const SYMBOLS = ["circle", "square", "diamond", "triangle-up", "cross", "x", "triangle-down", "star"];
const series = () => [1, 2, 3, 4, 5, 6, 7, 8].map((i) => css(`--s${i}`));

/* ------------------------------------------------------------------ API client */
async function api(path, params = {}, tag = null) {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") qs.set(k, v);
  const url = path + (qs.toString() ? "?" + qs : "");
  const t0 = performance.now();
  const res = await fetch(url);
  const body = await res.json();
  if (!res.ok) {
    const e = body.error || {};
    const extra = (e.details || []).map((d) => `${d.parameter}: ${d.problem}`).join("; ");
    throw new Error(`${e.message || res.statusText}${extra ? " (" + extra + ")" : ""}`);
  }
  if (tag) {
    const el = document.querySelector(`.apicall[data-for="${tag}"]`);
    const meta = body.meta ? ` · server ${body.meta.elapsed_ms} ms${body.meta.cached ? " (cached)" : ""}` : "";
    if (el) el.innerHTML = `API call: <a href="${esc(url)}" target="_blank" rel="noopener">GET ${esc(url)}</a> · ${Math.round(performance.now() - t0)} ms round trip${meta}`;
  }
  return body;
}

async function withStatus(statusId, btnId, label, fn) {
  const st = $(statusId), btn = $(btnId);
  st.className = "status"; st.textContent = label + "…"; if (btn) btn.disabled = true;
  try { const msg = await fn(); st.textContent = msg || ""; }
  catch (e) { st.className = "status err"; st.textContent = "Error: " + e.message; }
  finally { if (btn) btn.disabled = false; }
}

/* ------------------------------------------------------------------ chart helpers */
function layout(extra = {}) {
  const base = {
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { family: "system-ui, -apple-system, Segoe UI, sans-serif", size: 12, color: css("--text2") },
    margin: { l: 55, r: 15, t: 10, b: 45 }, hoverlabel: { bgcolor: css("--surface"), bordercolor: css("--border"), font: { color: css("--text") } },
    legend: { orientation: "h", y: 1.08, x: 0, font: { color: css("--text") } },
    xaxis: {}, yaxis: {},
  };
  const out = { ...base, ...extra };
  for (const k of Object.keys(out)) if (/^[xy]axis\d*$/.test(k)) {
    out[k] = { gridcolor: css("--grid"), zerolinecolor: css("--border"), linecolor: css("--border"), automargin: true, ...out[k] };
  }
  return out;
}
const draw = (id, traces, lay) => Plotly.react(id, traces, layout(lay), { displayModeBar: false, responsive: true });
const diverging = () => [[0, css("--div-neg")], [0.5, css("--div-mid")], [1, css("--div-pos")]];

function table(id, cols, rows) {
  $(id).innerHTML = "<thead><tr>" + cols.map((c) => `<th class="${c.num ? "num" : ""}">${esc(c.label)}</th>`).join("") + "</tr></thead><tbody>" +
    rows.map((r) => "<tr>" + cols.map((c) => `<td class="${c.num ? "num" : ""}">${c.html ? c.html(r) : esc(c.get ? c.get(r) : r[c.key])}</td>`).join("") + "</tr>").join("") + "</tbody>";
}
const tiles = (id, items) => { $(id).innerHTML = items.map((t) => `<div class="tile"><div class="n">${t.n}</div><div class="l">${esc(t.l)}</div>${t.d ? `<div class="d">${esc(t.d)}</div>` : ""}</div>`).join(""); };

/* ------------------------------------------------------------------ tabs */
const loaded = new Set();
const loaders = {};
function showTab(name) {
  document.querySelectorAll(".tabs button").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === name));
  document.querySelectorAll("section.tab").forEach((s) => (s.hidden = s.id !== "tab-" + name));
  if (!loaded.has(name)) { loaded.add(name); loaders[name] && loaders[name](); }
  window.dispatchEvent(new Event("resize"));
  history.replaceState(null, "", "#" + name);
}
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));

/* ------------------------------------------------------------------ shared schema */
let SCHEMA = null, MEASURES = [];
async function loadSchema() {
  SCHEMA = await api("/api/schema");
  MEASURES = SCHEMA.columns.filter((c) => c.is_measure === 1);
  const opts = (sel) => MEASURES.map((m) => `<option value="${m.column}" ${m.column === sel ? "selected" : ""}>${esc(m.description)}</option>`).join("");
  $("p-target").innerHTML = opts("readm_hosp_wide");
  $("g-measure").innerHTML = `<option value="overall_rating">CMS overall star rating</option>` + opts("readm_hosp_wide");
  $("s-x").innerHTML = opts("px_recommend");
  $("s-y").innerHTML = opts("readm_hosp_wide");
  $("c-features").innerHTML = MEASURES.map((m) => `<label><input type="checkbox" value="${m.column}" ${SCHEMA.default_cluster_features.includes(m.column) ? "checked" : ""}> ${esc(m.description)}</label>`).join("");
  const count = () => ($("c-nfeat").textContent = document.querySelectorAll("#c-features input:checked").length + " selected");
  $("c-features").addEventListener("change", count); count();
}
const label = (col) => (SCHEMA.columns.find((c) => c.column === col) || {}).description || col;
const short = (s) => s.replace("Patient experience: ", "Px: ").replace("30-day ", "");

/* ================================================================== 1. PIPELINE */
loaders.pipeline = async () => {
  const p = await api("/api/pipeline", {}, "pipeline");
  const src = p.sources.filter((s) => s.file !== "footnotes");
  const rawRows = src.reduce((a, s) => a + s.rows, 0);
  const nulls = p.cleaning_log.find((s) => s.step.startsWith("Convert 'Not"));
  $("release").textContent = `CMS release of ${src[0].source_modified}.`;

  const stages = [
    { t: "Acquire", m: `${src.length} files · ${int(rawRows)} rows`, body: `<p><code>pipeline/acquire.py</code> asks the CMS Provider Data Catalog metadata API for each dataset's current file URL (the URL changes every quarterly release, the dataset id does not), downloads the CSV with retries, and records URL, release date, row count and SHA-256 checksum in <code>data/raw/manifest.json</code>.</p><p>Retrieved ${esc(src[0].retrieved_at)}. Total raw size ${fmt(p.sources.reduce((a, s) => a + s.bytes, 0) / 1e6, 0)} MB.</p>` },
    { t: "Clean", m: `${p.cleaning_log.length} logged steps`, body: `<p><code>pipeline/clean.py</code> turns text into typed values, reshapes four differently shaped files to one schema, normalises categories and flags (rather than deletes) problem rows.</p><p>Largest effect: ${esc(nulls ? nulls.affected : "")}. The full log with the cost of every step is below.</p>` },
    { t: "Store", m: `SQLite · ${int(p.tables.hospitals)} hospitals`, body: `<p>One SQLite file, <code>data/hospitals.sqlite</code>:</p><dl class="kv"><dt>hospitals</dt><dd>${int(p.tables.hospitals)} rows, one per hospital, wide and typed (the analysis table)</dd><dt>measures_long</dt><dd>${int(p.tables.measures_long)} rows, one per hospital × measure (all ${int(p.tables.measures)} published measures)</dd><dt>data_dictionary</dt><dd>${int(p.tables.data_dictionary)} documented columns</dd><dt>footnotes</dt><dd>${int(p.tables.footnotes)} CMS codes explaining why a value is missing</dd></dl><p>Indexed on facility id, state and measure id. No imputation is stored: missing stays missing.</p>` },
    { t: "Analyse", m: "5 analyses + validation", body: `<p><code>app/analysis.py</code> contains pure functions (data + parameters in, dictionary out):</p><ul class="plain"><li><b>Clusters</b>: k-means profiles, validated by silhouette, seed stability and an external check against star ratings</li><li><b>Predict</b>: cross-validated regression against a naive baseline, with leakage guards</li><li><b>Compare</b>: group differences with bootstrap confidence intervals and an effect size</li><li><b>Ownership</b>: for-profit vs non-profit gaps, adjusted step by step for size, state and patient income</li><li><b>Sensitivity</b>: one finding re-estimated under 27 alternative cleaning choices</li></ul>` },
    { t: "Serve (API)", m: "13 JSON endpoints", body: `<p><code>app/main.py</code> (FastAPI) validates parameters, runs the analysis, caches the result and returns JSON. Invalid input returns HTTP 422 with a structured error. Interactive documentation: <a href="/docs" target="_blank" rel="noopener">/docs</a>.</p><p>Any program can use it without this page, e.g. <code>curl "http://127.0.0.1:8000/api/analysis/clusters?k=4"</code>.</p>` },
    { t: "Display", m: "this page", body: `<p>This dashboard is static HTML and JavaScript. It holds no data and computes no statistics: each panel sends one request to the API and draws the response. The exact request appears under every panel, so anything you see here can be reproduced from the command line.</p>` },
  ];
  $("flow").innerHTML = stages.map((s, i) => `<li><button data-i="${i}" aria-pressed="${i === 0}"><span class="t">${s.t}</span><span class="m">${esc(s.m)}</span></button></li>`).join("");
  const pick = (i) => { $("stage-detail").innerHTML = `<h2>${stages[i].t}</h2>` + stages[i].body; document.querySelectorAll("#flow button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.i == i)); };
  $("flow").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) pick(+b.dataset.i); });
  pick(0);

  table("sources", [
    { label: "File", key: "file" }, { label: "CMS dataset", html: (r) => `<a href="${esc(r.landing_page)}" target="_blank" rel="noopener">${esc(r.title)}</a> <code>${esc(r.dataset_id)}</code>` },
    { label: "Source updated", key: "source_modified" }, { label: "Rows", num: 1, get: (r) => int(r.rows) },
    { label: "Size (MB)", num: 1, get: (r) => fmt(r.bytes / 1e6, 1) }, { label: "SHA-256", html: (r) => `<code title="${esc(r.sha256)}">${esc(r.sha256.slice(0, 12))}…</code>` },
  ], p.sources);
  table("cleanlog", [
    { label: "#", key: "order", num: 1 }, { label: "Step", html: (r) => `<b>${esc(r.step)}</b>` },
    { label: "What it does", key: "what_it_does" }, { label: "How much it touched", key: "affected" },
    { label: "Cost and why it is acceptable", key: "cost_and_justification" },
  ], p.cleaning_log);
};

/* ================================================================== 2. DATA */
let SUMMARY = null, page = 0;
const PAGE = 15;

const TERRITORIES = {
  AS: "American Samoa", GU: "Guam", MP: "Northern Mariana Islands",
  PR: "Puerto Rico", VI: "U.S. Virgin Islands",
};
const MAP_MEASURES = {
  mean_rating: { column: "overall_rating", name: "Star rating", unit: " / 5", decimals: 2 },
  mean_readm: { column: "readm_hosp_wide", name: "Readmissions", unit: "%", decimals: 2 },
  mean_ed_minutes: { column: "ed_minutes", name: "ED time", unit: " min", decimals: 1 },
  mean_px_recommend: { column: "px_recommend", name: "Would recommend", unit: " / 100", decimals: 1 },
  n: { name: "Hospitals", unit: "", decimals: 0 },
};
const MAP_COLORS = ["#deeff8", "#a3d5e9", "#55b2d1", "#2379ab", "#143e76"];
const CALLOUTS = { HI: [235, 588], VT: [822, 96], NH: [979, 117], MA: [979, 154], RI: [979, 187],
  CT: [979, 220], NJ: [979, 253], DE: [979, 286], MD: [979, 319], DC: [979, 352] };

function mapValue(key, value) {
  const metric = MAP_MEASURES[key];
  return Number.isFinite(value) ? fmt(value, metric.decimals) + metric.unit : "No data";
}

function showState() {
  const code = $("map-state").value;
  const row = SUMMARY.by_state.find((s) => s.state === code);
  const key = $("map-measure").value;
  const metric = MAP_MEASURES[key];
  const count = row[key.replace("mean_", "n_")];
  const coverage = key === "n" ? "Hospitals in analysis scope"
    : `${int(count)} of ${int(row.n)} hospitals reporting`;
  const rows = Object.entries(MAP_MEASURES).map(([id, m]) => {
    const national = id === "n" ? SUMMARY.n_in_scope : SUMMARY.measures.find((s) => s.column === m.column).mean;
    return `<tr class="${id === key ? "current" : ""}"><td>${m.name}</td>
      <td>${mapValue(id, row[id])}</td><td>${mapValue(id, national)}</td></tr>`;
  });
  $("map-detail").innerHTML = `<div class="map-summary">
    <span>${metric.name}</span><strong>${mapValue(key, row[key])}</strong><span>${coverage}</span></div>
    <table><thead><tr><th>Measure</th><th>${esc(code)}</th><th>National</th></tr></thead>
    <tbody>${rows.join("")}</tbody></table>
    <p class="hint">Each reporting hospital counts equally. National figures include U.S. territories.</p>`;
  $("map-records").textContent = `View ${int(row.n)} ${code} ${row.n === 1 ? "hospital" : "hospitals"}`;
  document.querySelectorAll(".state-map [data-state]").forEach((el) => {
    const selected = el.dataset.state === code;
    el.classList.toggle("selected", selected);
    if (el.tagName === "BUTTON") el.setAttribute("aria-pressed", selected);
  });
  const selectedShape = $("state-map").querySelector("path.selected");
  if (selectedShape) selectedShape.parentNode.append(selectedShape);
}

function drawMap() {
  const key = $("map-measure").value;
  const digits = MAP_MEASURES[key].decimals;
  // Group displayed values by quintile. Equal values always get the same colour.
  const rounded = (v) => Number(fmt(v, digits).replaceAll(",", ""));
  const values = SUMMARY.by_state.map((s) => s[key]).filter(Number.isFinite)
    .map(rounded).sort((a, b) => a - b);
  const breaks = MAP_COLORS.slice(1).map((_, i) => values[Math.floor(values.length * (i + 1) / MAP_COLORS.length)]);
  const bin = (v) => breaks.filter((cut) => v >= cut).length;
  const swatches = MAP_COLORS.map((color, i) => {
    const group = values.filter((v) => bin(v) === i);
    if (!group.length) return "";
    const low = fmt(group[0], digits), high = fmt(group.at(-1), digits);
    return `<span style="--swatch:${color}">${low === high ? low : low + "–" + high}</span>`;
  });
  if (values.length < SUMMARY.by_state.length) swatches.push('<span style="--swatch:var(--map-empty)">No data</span>');
  $("map-legend").innerHTML = swatches.join("");
  const paths = [], labels = [], territories = [];
  for (const row of SUMMARY.by_state) {
    const code = row.state;
    const shape = STATE_SHAPES[code];
    const value = row[key];
    const index = Number.isFinite(value) ? bin(rounded(value)) : -1;
    const fill = MAP_COLORS[index] || "var(--map-empty)";
    const ink = index >= 3 ? "#fff" : "#10243b";
    const reporting = row[key.replace("mean_", "n_")];
    const coverage = key === "n" ? "hospitals in scope" : `${int(reporting)} of ${int(row.n)} reporting`;
    const title = `${shape?.name || TERRITORIES[code] || esc(code)} · ${mapValue(key, value)} · ${coverage}`;
    if (!shape) {
      territories.push(`<button type="button" data-state="${esc(code)}" style="--swatch:${fill}" title="${title}">${TERRITORIES[code] || esc(code)}</button>`);
      continue;
    }
    const { x, y, path } = shape;
    paths.push(`<path data-state="${code}" fill="${fill}" d="${path}"><title>${title}</title></path>`);
    const callout = CALLOUTS[code];
    if (callout) {
      const [cx, cy] = callout;
      labels.push(`<g data-state="${code}"><title>${title}</title>
        <line x1="${x}" y1="${y}" x2="${cx}" y2="${cy}"/>
        <rect x="${cx - 23}" y="${cy - 14}" width="46" height="28" rx="5" fill="${fill}"/>
        <text x="${cx}" y="${cy}" fill="${ink}">${code}</text></g>`);
    } else {
      labels.push(`<text x="${x}" y="${y}" fill="${ink}">${code}</text>`);
    }
  }
  $("state-map").innerHTML = `<g>${paths.join("")}</g>${labels.join("")}`;
  $("map-territories").innerHTML = territories.join("");
  showState();
}

function setupMap() {
  const options = SUMMARY.by_state.map(({ state }) => ({
    code: state, name: STATE_SHAPES[state]?.name || TERRITORIES[state] || state,
  })).sort((a, b) => a.name.localeCompare(b.name));
  const select = $("map-state");
  for (const { code, name } of options) select.add(new Option(name, code));
  select.value = options.some((o) => o.code === "CT") ? "CT" : options[0].code;
  select.addEventListener("change", showState);
  $("map-measure").addEventListener("change", drawMap);
  $("state-averages").addEventListener("click", (e) => {
    const target = e.target.closest("[data-state]");
    if (!target) return;
    select.value = target.dataset.state;
    showState();
  });
  $("map-records").addEventListener("click", () => {
    $("f-state").value = select.value;
    $("f-own").value = $("f-rating").value = $("f-q").value = "";
    $("f-go").click();
    $("f-state").closest(".card").scrollIntoView({ block: "start" });
    $("f-state").focus({ preventScroll: true });
  });
  drawMap();
}
async function drawCorr() {
  const c = await api("/api/correlations", { method: $("corr-method").value }, "correlations");
  const labs = c.labels.map(short);
  draw("chart-corr", [{ type: "heatmap", z: c.matrix, x: labs, y: labs, customdata: c.pairwise_n, zmin: -1, zmax: 1, colorscale: diverging(), xgap: 2, ygap: 2,
    hovertemplate: "%{y}<br>%{x}<br>r = %{z:.2f} · n = %{customdata:,}<extra></extra>", colorbar: { thickness: 10, len: 0.6, title: { text: "r", side: "right" } } }],
    { margin: { l: 10, r: 10, t: 10, b: 10 }, xaxis: { tickangle: -50, tickfont: { size: 10 } }, yaxis: { autorange: "reversed", tickfont: { size: 10 } } });
}
async function loadRecords() {
  const cols = ["facility_id", "name", "city", "state", "hospital_type", "ownership", "overall_rating", "readm_hosp_wide", "mort_hosp_wide", "ed_minutes", "px_recommend", "n_measures_present"];
  const r = await api("/api/hospitals", { state: $("f-state").value.trim(), ownership: $("f-own").value, min_rating: $("f-rating").value, q: $("f-q").value.trim(), columns: cols.join(","), limit: PAGE, offset: page * PAGE }, "hospitals");
  const num = new Set(["overall_rating", "readm_hosp_wide", "mort_hosp_wide", "ed_minutes", "px_recommend", "n_measures_present"]);
  table("records", cols.map((c) => ({ label: c, num: num.has(c), get: (row) => row[c] === null ? "–" : row[c] })), r.data);
  $("pg-info").textContent = r.total ? `${int(r.offset + 1)}–${int(r.offset + r.returned)} of ${int(r.total)}` : "No hospitals match";
  $("pg-prev").disabled = page === 0; $("pg-next").disabled = r.next_offset === null;
}
loaders.data = async () => {
  SUMMARY = await api("/api/summary");
  const s = SUMMARY, m = (c) => s.measures.find((x) => x.column === c);
  tiles("tiles", [
    { n: int(s.n_hospitals_total), l: "hospitals in the CMS registry" },
    { n: int(s.n_in_scope), l: "in analysis scope", d: "acute care, critical access, VA" },
    { n: fmt(m("readm_hosp_wide").median, 1) + "%", l: "median readmission rate", d: `range ${fmt(m("readm_hosp_wide").min, 1)}–${fmt(m("readm_hosp_wide").max, 1)}` },
    { n: fmt(m("mort_hosp_wide").median, 1) + "%", l: "median 30-day mortality" },
    { n: int(m("ed_minutes").median), l: "median minutes in the ED", d: `up to ${int(m("ed_minutes").max)}` },
    { n: fmt(m("px_recommend").median, 0), l: "median “would recommend” score", d: "scale 0–100" },
  ]);
  const rc = s.rating_counts;
  $("rating-missing").textContent = `${int(s.rating_missing)} more have no rating (too few measures reported).`;
  draw("chart-rating", [{ type: "bar", x: Object.keys(rc).map((k) => k + "★"), y: Object.values(rc), marker: { color: css("--s1") }, text: Object.values(rc).map(int), textposition: "outside", cliponaxis: false, hovertemplate: "%{x}: %{y:,} hospitals<extra></extra>" }],
    { yaxis: { title: { text: "Hospitals" } }, bargap: 0.35, margin: { l: 55, r: 15, t: 25, b: 35 } });
  const ms = [...MEASURES].sort((a, b) => a.missing_pct_in_scope - b.missing_pct_in_scope);
  draw("chart-missing", [{ type: "bar", orientation: "h", y: ms.map((x) => short(x.description)), x: ms.map((x) => x.missing_pct_in_scope), marker: { color: css("--s1") }, hovertemplate: "%{y}<br>%{x:.1f}% missing<extra></extra>" }],
    { xaxis: { title: { text: "% of in-scope hospitals missing" }, range: [0, 50] }, yaxis: { tickfont: { size: 10 } }, margin: { l: 10, r: 15, t: 5, b: 40 }, bargap: 0.3 });
  $("f-own").innerHTML += Object.keys(s.counts.ownership).map((o) => `<option>${esc(o)}</option>`).join("");
  setupMap();
  drawCorr(); $("corr-method").addEventListener("change", drawCorr);
  loadRecords();
  $("f-go").addEventListener("click", () => { page = 0; loadRecords().catch((e) => ($("pg-info").textContent = "Error: " + e.message)); });
  $("pg-prev").addEventListener("click", () => { page--; loadRecords(); });
  $("pg-next").addEventListener("click", () => { page++; loadRecords(); });
};

/* ================================================================== 3. CLUSTERS */
function clusterParams() {
  const selected = [...document.querySelectorAll("#c-features input:checked")];
  if (selected.length < 2) throw new Error("Select at least two clustering features.");
  return { features: selected.map((input) => input.value).join(","), missing: $("c-missing").value };
}
async function runClusters() {
  await withStatus("c-status", "c-go", "Clustering", async () => {
    const r = await api("/api/analysis/clusters", { k: $("c-k").value, seed: $("c-seed").value, ...clusterParams() }, "clusters");
    const col = series(), k = r.clusters.length;
    draw("chart-cluster", r.clusters.map((c) => {
      const pts = r.points.filter((p) => p.cluster === c.cluster);
      return { type: "scatter", mode: "markers", name: `Cluster ${c.cluster + 1} (${int(c.n)})`, x: pts.map((p) => p.pc1), y: pts.map((p) => p.pc2),
        text: pts.map((p) => `${p.name}, ${p.state}${p.overall_rating ? " · " + p.overall_rating + "★" : ""}`),
        marker: { color: col[c.cluster], symbol: SYMBOLS[c.cluster], size: 6, opacity: 0.6, line: { width: 0.5, color: css("--surface") } }, hovertemplate: "%{text}<extra>Cluster " + (c.cluster + 1) + "</extra>" };
    }), { xaxis: { title: { text: `Component 1 (${fmt(r.pca.explained_variance[0] * 100, 0)}% of variance)` }, zeroline: false }, yaxis: { title: { text: `Component 2 (${fmt(r.pca.explained_variance[1] * 100, 0)}%)` }, zeroline: false }, margin: { l: 55, r: 10, t: 30, b: 45 } });
    $("c-pca").textContent = `The two axes keep ${fmt((r.pca.explained_variance[0] + r.pca.explained_variance[1]) * 100, 0)}% of the variation; the rest is not visible here.`;

    const feats = r.params.features, z = feats.map((f) => r.clusters.map((c) => c.centroid_z[f]));
    draw("chart-centroid", [{ type: "heatmap", z, x: r.clusters.map((c) => `Cluster ${c.cluster + 1}`), y: feats.map((f) => short(r.feature_labels[f])), zmin: -1.6, zmax: 1.6, colorscale: diverging(), xgap: 3, ygap: 3,
      text: z.map((row) => row.map((v) => (v > 0 ? "+" : "") + fmt(v, 2))), texttemplate: "%{text}", textfont: { color: css("--text") },
      customdata: feats.map((f) => r.clusters.map((c) => c.raw_means[f])), hovertemplate: "%{y}<br>%{x}: %{z:+.2f} SD · raw mean %{customdata:.1f}<extra></extra>", showscale: false }],
      { margin: { l: 10, r: 10, t: 10, b: 30 }, yaxis: { autorange: "reversed" }, xaxis: { side: "bottom" } });

    const top = (o) => Object.entries(o).sort((a, b) => b[1] - a[1]).slice(0, 2).map(([n, v]) => `${n} ${fmt(v * 100, 0)}%`).join(", ");
    table("c-table", [
      { label: "Cluster", html: (c) => `<span style="color:${col[c.cluster]}">●</span> Cluster ${c.cluster + 1}` }, { label: "Hospitals", num: 1, get: (c) => int(c.n) },
      { label: "Mean stars", num: 1, get: (c) => fmt(c.mean_overall_rating) }, { label: "Median discharges", num: 1, get: (c) => int(c.median_discharges) },
      { label: "Main ownership", get: (c) => top(c.ownership_share) }, { label: "Main regions", get: (c) => top(c.region_share) },
    ], r.clusters);
    const v = r.validation;
    return `Used ${int(r.n_used)} of ${int(r.n_in_scope)} in-scope hospitals (${int(r.n_dropped)} dropped for missing features). Silhouette ${fmt(v.silhouette)} — ${v.silhouette < 0.25 ? "clusters overlap heavily: treat them as regions of a continuum, not distinct types" : "moderate separation"}. Mean star rating differs by ${fmt(v.external_check.rating_range_across_clusters)} stars between the best and worst cluster.`;
  });
}
async function runCV() {
  await withStatus("cv-status", "cv-go", "Validating k = 2–8 (a few seconds)", async () => {
    const r = await api("/api/analysis/clusters/validation", { k_min: 2, k_max: 8, ...clusterParams() }, "cluster_validation");
    const ks = r.by_k.map((x) => x.k), line = (y, name, c, ax) => ({ type: "scatter", mode: "lines+markers", name, x: ks, y, yaxis: ax, line: { color: c, width: 2 }, marker: { size: 9, color: c }, hovertemplate: `k = %{x}<br>${name}: %{y:.2f}<extra></extra>` });
    draw("chart-cv", [line(r.by_k.map((x) => x.silhouette), "Silhouette", css("--s1"), "y"), line(r.by_k.map((x) => x.stability_ari_mean), "Stability across seeds (ARI)", css("--s2"), "y2")],
      { grid: { rows: 2, columns: 1, pattern: "coupled", roworder: "top to bottom" }, xaxis: { title: { text: "Number of clusters (k)" }, dtick: 1 },
        yaxis: { title: { text: "Silhouette" }, rangemode: "tozero" }, yaxis2: { title: { text: "Stability (ARI)" }, range: [0, 1.05] }, margin: { l: 60, r: 15, t: 30, b: 45 } });
    const stable = r.by_k.filter((x) => x.stability_ari_mean >= 0.9).map((x) => x.k);
    return `Best separation at k = ${r.best_k_by_silhouette}. Stable across random restarts (ARI ≥ 0.9) for k = ${stable.join(", ") || "none"}. Prefer a k that is both.`;
  });
}
loaders.clusters = () => { runClusters(); runCV(); };
$("c-k").addEventListener("input", () => ($("k-val").textContent = $("c-k").value));
$("c-k").addEventListener("change", runClusters);
$("c-go").addEventListener("click", runClusters);
$("cv-go").addEventListener("click", runCV);

/* ================================================================== 4. PREDICT */
const alpha = () => +(10 ** +$("p-alpha").value).toPrecision(2);
$("p-alpha").addEventListener("input", () => ($("alpha-val").textContent = alpha()));
$("p-model").addEventListener("change", () => ($("p-alpha-wrap").style.visibility = $("p-model").value === "ridge" ? "visible" : "hidden"));
async function runPredict() {
  await withStatus("p-status", "p-go", $("p-model").value === "forest" ? "Training random forest (about 10 seconds the first time)" : "Training", async () => {
    const r = await api("/api/analysis/predict", { target: $("p-target").value, model: $("p-model").value, alpha: alpha(), folds: $("p-folds").value, missing: $("p-missing").value, include_structure: $("p-struct").checked }, "predict");
    const m = r.metrics, gain = 1 - m.mae_cv / m.baseline_mae_cv;
    tiles("p-tiles", [
      { n: fmt(m.r2_cv), l: "cross-validated R²", d: `baseline ${fmt(m.baseline_r2_cv)}` },
      { n: fmt(m.mae_cv), l: "typical error (MAE)", d: `baseline ${fmt(m.baseline_mae_cv)} → ${fmt(Math.abs(gain) * 100, 0)}% ${gain >= 0 ? "lower" : "higher"}` },
      { n: `${fmt(Math.min(...m.fold_r2))}–${fmt(Math.max(...m.fold_r2))}`, l: "R² range across folds", d: `SD ${fmt(m.fold_r2_sd, 3)}` },
      { n: int(r.n_used), l: "hospitals used", d: `${r.n_features} features` },
    ]);
    const a = r.points.map((p) => p.actual), lo = Math.min(...a), hi = Math.max(...a);
    draw("chart-pred", [
      { type: "scatter", mode: "lines", x: [lo, hi], y: [lo, hi], line: { color: css("--muted"), dash: "dash", width: 1.5 }, hoverinfo: "skip", name: "Perfect prediction" },
      { type: "scatter", mode: "markers", x: a, y: r.points.map((p) => p.predicted), text: r.points.map((p) => `${p.name}, ${p.state}`), name: "Hospital", marker: { color: css("--s1"), size: 5, opacity: 0.35 }, hovertemplate: "%{text}<br>actual %{x:.1f} · predicted %{y:.1f}<extra></extra>" },
    ], { xaxis: { title: { text: "Actual: " + short(r.target_label) } }, yaxis: { title: { text: "Predicted (out-of-fold)" } }, margin: { l: 55, r: 10, t: 30, b: 45 } });
    const unit = SCHEMA.columns.find(c => c.column === r.params.target)?.unit;
    $("resid-title").textContent = "Residuals vs predicted values — " + short(r.target_label);
    draw("chart-resid", [{
      type: "scatter", mode: "markers", x: r.points.map(p => p.predicted), y: r.points.map(p => p.residual),
      customdata: r.points.map(p => [p.name, p.state, p.actual]),
      marker: { color: css("--s1"), size: 5, opacity: 0.38 },
      hovertemplate: "%{customdata[0]}, %{customdata[1]}<br>Actual %{customdata[2]:.2f} · predicted %{x:.2f}<br>Residual %{y:+.2f}<extra></extra>",
    }], {
      showlegend: false, xaxis: { title: { text: "Predicted (" + unit + ")" } },
      yaxis: { title: { text: "Actual − predicted (" + gapUnit(unit) + ")" }, rangemode: "tozero", zeroline: false },
      shapes: [{ type: "line", xref: "paper", x0: 0, x1: 1, y0: 0, y1: 0, line: { color: css("--text"), width: 1.5, dash: "dash" } }],
    });
    const imp = r.importance.slice(0, 14).reverse(), c = { measure: css("--s1"), structure: css("--s2") };
    draw("chart-imp", ["measure", "structure"].map((g) => ({ type: "bar", orientation: "h", name: g === "measure" ? "Quality measure" : "Hospital characteristic",
      y: imp.map((i) => short(i.label)), x: imp.map((i) => (i.group === g ? i.value : null)), marker: { color: c[g] }, hovertemplate: "%{y}<br>%{x:.3f}<extra></extra>" })),
      { barmode: "overlay", bargap: 0.3, xaxis: { title: { text: r.params.model === "ridge" ? "Change in target per +1 SD of feature" : "Importance (share)" }, zeroline: true, zerolinewidth: 1.5 }, yaxis: { tickfont: { size: 10 } }, margin: { l: 10, r: 15, t: 30, b: 45 } });
    $("p-imp-hint").textContent = r.params.model === "ridge" ? "Ridge coefficients on standardised features. Bars right of zero raise the prediction, left lower it. This is association, not cause." : "Random-forest importance: how much each feature reduces error. It has no sign and is spread across correlated features.";
    const v = r.validation;
    $("p-valid").innerHTML = `<dl class="kv"><dt>Method</dt><dd>${esc(v.method)}</dd><dt>Baseline</dt><dd>${esc(v.baseline)}</dd><dt>Left out to avoid leakage</dt><dd>${r.excluded_for_leakage.map((x) => `<code>${x}</code>`).join(" ")}</dd><dt>Other guards</dt><dd>${v.leakage_guards.map(esc).join("; ")}</dd><dt>Errors vs size</dt><dd>Spearman ${fmt(v.residual_vs_size_spearman)} between absolute error and discharges (positive = larger hospitals are predicted less well; CMS shrinks small hospitals toward the national mean, which makes them look average and easy to predict)</dd></dl><ul class="plain">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`;
    return m.r2_cv >= 0
      ? `This model explained ${fmt(m.r2_cv * 100, 0)}% of the variation in “${r.target_label}” across held-out hospitals.`
      : "Cross-validated R² was negative. Predicting the overall mean would have yielded smaller squared errors.";
  });
}
loaders.predict = runPredict;
$("p-go").addEventListener("click", runPredict);

/* ================================================================== 5. COMPARE */
$("g-conf").addEventListener("input", () => ($("conf-val").textContent = $("g-conf").value + "%"));
async function runCompare() {
  await withStatus("g-status", "g-go", "Bootstrapping", async () => {
    const r = await api("/api/analysis/compare", { measure: $("g-measure").value, group_by: $("g-group").value, confidence: $("g-conf").value / 100 }, "compare");
    const g = r.groups, pct = fmt(r.params.confidence * 100, 0);
    $("g-title").textContent = `${r.measure_label} by ${r.params.group_by.replace("_", " ")}` + (r.better_direction ? ` (${r.better_direction} is better)` : "");
    $("chart-compare").style.height = Math.max(260, 70 + g.length * 30) + "px";
    draw("chart-compare", [{ type: "scatter", mode: "markers", y: g.map((x) => x.group), x: g.map((x) => x.mean), customdata: g.map((x) => [x.ci_low, x.ci_high, x.n]),
      error_x: { type: "data", symmetric: false, array: g.map((x) => x.ci_high - x.mean), arrayminus: g.map((x) => x.mean - x.ci_low), color: css("--s1"), thickness: 2, width: 6 },
      marker: { color: css("--s1"), size: 11 }, hovertemplate: `%{y}<br>mean %{x:.2f}<br>${pct}% CI %{customdata[0]:.2f} to %{customdata[1]:.2f}<br>n = %{customdata[2]:,}<extra></extra>` }],
      { xaxis: { title: { text: `${r.measure_label}${r.unit ? " (" + r.unit + ")" : ""}` } }, yaxis: { type: "category", tickfont: { color: css("--text") } }, showlegend: false, margin: { l: 10, r: 20, t: 15, b: 45 },
        shapes: [{ type: "line", x0: r.overall_mean, x1: r.overall_mean, yref: "paper", y0: 0, y1: 1, line: { color: css("--muted"), dash: "dash", width: 1.5 } }],
        annotations: [{ x: r.overall_mean, yref: "paper", y: 1.04, text: `all hospitals ${fmt(r.overall_mean)}`, showarrow: false, font: { size: 11, color: css("--text2") } }] });
    const t = r.test, e = t.epsilon_squared, size = e < 0.01 ? "negligible" : e < 0.08 ? "small" : e < 0.26 ? "medium" : "large";
    $("g-test").innerHTML = `<p class="hint">Kruskal–Wallis p = ${t.p_value < 0.0001 ? "&lt; 0.0001" : fmt(t.p_value, 4)}; effect size ε² = ${fmt(e, 3)} (<b>${size}</b>). ${r.skipped_small_groups.length ? `Skipped ${r.skipped_small_groups.length} group(s) with fewer than ${r.params.min_group_n} hospitals: ${r.skipped_small_groups.map((s) => esc(s.group)).join(", ")}.` : ""}</p><ul class="plain">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul><br>`;
    table("g-table", [{ label: "Group", key: "group" }, { label: "Hospitals", num: 1, get: (x) => int(x.n) }, { label: "Mean", num: 1, get: (x) => fmt(x.mean) },
      { label: `${pct}% CI`, num: 1, get: (x) => `${fmt(x.ci_low)} – ${fmt(x.ci_high)}` }, { label: "Median", num: 1, get: (x) => fmt(x.median) }, { label: "Middle 50%", num: 1, get: (x) => `${fmt(x.p25, 1)} – ${fmt(x.p75, 1)}` }], g);
    return `The highest and lowest group means differ by ${fmt(g[g.length - 1].mean - g[0].mean)} ${gapUnit(r.unit)}. Effect size is ${size}.`;
  });
}
loaders.compare = runCompare;
["g-go"].forEach((id) => $(id).addEventListener("click", runCompare));
$("g-conf").addEventListener("change", runCompare);

/* ================================================================== 7. SENSITIVITY */
// Each heatmap shares the same linear colour scale. Label every cell so small
// differences and changes of sign remain legible without relying on colour.
function drawSensitivity(r, names, out) {
  $("sens-title").textContent = short(r.x_label) + " × " + short(r.y_label);
  const grid = $("sens-grid");
  grid.replaceChildren();
  const thresholds = [0, 300, 1000];
  for (const [method, title] of Object.entries(names)) {
    const matrix = document.createElement("table");
    matrix.innerHTML = `<caption>${esc(title)}</caption><thead><tr><th scope="col">Outliers</th>${thresholds.map(n => `<th scope="col">${n ? "≥" + int(n) : "Any"}</th>`).join("")}</tr></thead>`;
    const body = matrix.createTBody();
    for (const [rule, label] of Object.entries(out)) {
      const row = body.insertRow();
      row.innerHTML = `<th scope="row">${esc(label)}</th>`;
      for (const min of thresholds) {
        const cell = row.insertCell();
        const sc = r.scenarios.find(x => x.missing === method && x.outliers === rule && x.min_discharges === min);
        if (!sc || sc.pearson_r == null) { cell.textContent = "–"; continue; }
        const btn = document.createElement("button");
        const value = sc.pearson_r;
        const context = [title, label, min ? `≥${int(min)} discharges` : "Any size"].join(" · ");
        btn.textContent = fmt(value, 3);
        btn.style.setProperty("--ink", value < 0 ? "var(--heat-neg)" : "var(--heat-pos)");
        btn.style.setProperty("--weight", Math.abs(value) * 100 + "%");
        if (Math.abs(value) >= 0.65) btn.classList.add("deep");
        btn.setAttribute("aria-label", `${context}, r = ${btn.textContent}${sc.is_default ? ", default" : ""}`);
        btn.setAttribute("aria-pressed", "false");
        btn.onclick = () => {
          grid.querySelector('[aria-pressed="true"]')?.setAttribute("aria-pressed", "false");
          btn.setAttribute("aria-pressed", "true");
          $("sens-detail").innerHTML = `<strong>${esc(context)}</strong><br>${int(sc.n)} hospitals · Pearson r = ${fmt(value, 3)} (95% CI ${fmt(sc.ci_low, 3)} to ${fmt(sc.ci_high, 3)}) · Spearman ρ = ${fmt(sc.spearman_rho, 3)}`;
        };
        cell.append(btn);
        if (sc.is_default) { btn.classList.add("default"); btn.click(); }
      }
    }
    grid.append(matrix);
  }
}

async function runSens() {
  await withStatus("s-status", "s-go", "Running 27 scenarios", async () => {
    const r = await api("/api/analysis/sensitivity", { x: $("s-x").value, y: $("s-y").value }, "sensitivity");
    const s = r.summary, names = { pairwise: "Hospitals with both values", full_profile: "Hospitals with all 23 measures", median_impute: "Median imputation" }, col = series();
    const out = { keep: "keep outliers", winsorize: "winsorise 1–99%", drop: "drop beyond 3×IQR" };
    drawSensitivity(r, names, out);
    const rowLabel = (sc) => `${names[sc.missing].replace("Hospitals with ", "")} · ${out[sc.outliers]} · ≥${sc.min_discharges} disch.`;
    const rows = [...r.scenarios].reverse();
    const intervals = () => draw("chart-sens", Object.keys(names).map((mk, i) => {
      const sub = rows.filter((sc) => sc.missing === mk);
      return { type: "scatter", mode: "markers", name: names[mk], y: sub.map(rowLabel), x: sub.map((sc) => sc.pearson_r), customdata: sub.map((sc) => [sc.ci_low, sc.ci_high, sc.n, sc.spearman_rho]),
        error_x: { type: "data", symmetric: false, array: sub.map((sc) => sc.ci_high - sc.pearson_r), arrayminus: sub.map((sc) => sc.pearson_r - sc.ci_low), color: col[i], thickness: 1.5, width: 3 },
        marker: { color: col[i], size: sub.map((sc) => (sc.is_default ? 15 : 8)), symbol: sub.map((sc) => (sc.is_default ? "star" : SYMBOLS[i])), line: { width: 1, color: css("--surface") } },
        hovertemplate: "%{y}<br>r = %{x:.3f} (95% CI %{customdata[0]:.3f} to %{customdata[1]:.3f})<br>Spearman %{customdata[3]:.3f} · n = %{customdata[2]:,}<extra></extra>" };
    }), { xaxis: { title: { text: `Pearson r between “${short(r.x_label)}” and “${short(r.y_label)}”` }, zeroline: true, zerolinewidth: 2, zerolinecolor: css("--text2") },
      yaxis: { type: "category", categoryorder: "array", categoryarray: rows.map(rowLabel), tickfont: { size: 10.5 } }, margin: { l: 10, r: 20, t: 40, b: 50 } });
    const more = $("sens-more");
    more.ontoggle = () => { if (more.open) intervals(); };
    if (more.open) intervals();
    tiles("s-tiles", [
      { n: fmt(r.default.pearson_r), l: "r in the default pipeline", d: `n = ${int(r.default.n)}` },
      { n: `${fmt(s.r_min)} to ${fmt(s.r_max)}`, l: `range across ${s.n_scenarios} scenarios`, d: `spread ${fmt(s.r_range)}` },
      { n: s.sign_consistent ? "Yes" : "No", l: "same direction in every scenario" },
      { n: s.all_cis_exclude_zero ? "Yes" : "No", l: "every interval excludes zero" },
    ]);
    const nice = { missing: "Missing-value handling", outliers: "Outlier handling", min_discharges: "Minimum hospital size" };
    $("s-choice").innerHTML = `<p class="hint">Average r at each level of a choice, holding the others at all their values. The choice whose levels differ most is the one the finding is most sensitive to: <b>${nice[s.most_influential_choice]}</b>.</p><dl class="kv">` +
      Object.entries(s.mean_r_by_choice).map(([k, v]) => `<dt>${nice[k]}</dt><dd>${Object.entries(v).map(([lv, val]) => `${esc(names[lv] || out[lv] || "≥" + lv + " discharges")}: <b>${fmt(val, 3)}</b>`).join(" · ")}</dd>`).join("") + `</dl><ul class="plain">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`;
    if (!s.sign_consistent) return "The direction of the association depends on the cleaning choices.";
    const direction = s.r_min > 0 ? "positive" : "negative";
    return `The correlation stays ${direction} across all ${s.n_scenarios} scenarios. ${s.all_cis_exclude_zero ? "Every 95% interval excludes zero." : "At least one 95% interval includes zero."}`;
  });
}
loaders.sensitivity = runSens;
$("s-go").addEventListener("click", runSens);

/* ================================================================== 6. OWNERSHIP */
$("o-conf").addEventListener("input", () => ($("o-conf-val").textContent = $("o-conf").value + "%"));
// Keep the numerical values beside the intervals, including on narrow screens.
// Zero and every CI endpoint share one horizontal scale in the original units.
function drawAdjustment(r, measure, pct) {
  const steps = r.specs.map(s => ({ ...s, estimate: measure.specs[s.key] }));
  const estimates = steps.map(s => s.estimate).filter(Boolean);
  const unit = gapUnit(measure.unit);
  $("o-focus-title").textContent = measure.label + " — five adjustment steps";
  $("o-focus-hint").textContent = `${r.comparison_label} minus non-profit, in ${unit}. Each dot shows the estimated gap and each line its ${pct}% confidence interval. The vertical line marks zero.`;
  const low = Math.min(0, ...estimates.map(s => s.ci_low));
  const high = Math.max(0, ...estimates.map(s => s.ci_high));
  const pos = x => 3 + 94 * (x - low) / (high - low || 1);
  const sign = v => (v > 0 ? "+" : "") + fmt(v, measure.unit === "ratio" ? 3 : 2);
  const rows = steps.map(({ label, estimate: s, income_sample_only }, i) => {
    const name = `<span>${i + 1}. ${esc(label)}</span>`;
    if (!s) return `<div class="step-row">${name}<span>Insufficient data</span></div>`;
    return `<div class="step-row${income_sample_only ? " paired" : ""}">
      ${name}<span class="step-count">n = ${int(s.n)}</span>
      <span aria-hidden="true" class="step-track"><i style="left:${pos(s.ci_low)}%;width:${pos(s.ci_high) - pos(s.ci_low)}%"></i><b style="left:${pos(s.gap)}%"></b></span>
      <span class="step-est"><strong>${sign(s.gap)}</strong> [${sign(s.ci_low)}, ${sign(s.ci_high)}]</span>
    </div>`;
  });
  const stepsEl = $("o-steps");
  stepsEl.style.setProperty("--zero", pos(0) + "%");
  stepsEl.innerHTML = rows.join("");
  const before = measure.specs.state_income_sample, after = measure.specs.income;
  const share = measure.share_of_gap_explained_by_income;
  let change = "Too few hospitals with income data for a comparison of steps 4 and 5.";
  if (before && after && before.n === after.n) {
    change = `Steps 4 and 5 use the same ${int(after.n)} hospitals. Adding the share of Medicare patients also enrolled in Medicaid changes the gap from ${sign(before.gap)} to ${sign(after.gap)} ${unit}.`;
    if (share != null && share <= 1 && Math.abs(share) >= 0.005) {
      change += ` The estimated gap is ${fmt(Math.abs(share) * 100, 0)}% ${share > 0 ? "smaller" : "larger"}.`;
    }
    change += " This adjustment uses a proxy for income and cannot establish causation.";
  }
  $("o-change").textContent = change;
}

async function runOwnership() {
  await withStatus("o-status", "o-go", "Fitting 70 adjusted models (a few seconds the first time)", async () => {
    const r = await api("/api/analysis/ownership", { comparison: $("o-comp").value, measure: $("o-measure").value || "readm_hosp_wide", confidence: $("o-conf").value / 100 }, "ownership");
    const col = series(), pct = fmt(r.params.confidence * 100, 0), fpName = r.comparison_label;
    if (!$("o-measure").options.length) {
      $("o-measure").innerHTML = r.results.map((x) => `<option value="${x.measure}" ${x.measure === r.params.measure ? "selected" : ""}>${esc(x.label)}</option>`).join("");
      $("o-measure").addEventListener("change", runOwnership);
    }
    const byM = Object.fromEntries(r.results.map((x) => [x.measure, x])), readm = byM.readm_hosp_wide, pen = byM.hrrp_penalty_pct;
    const g = (x, k) => (x.specs[k] ? x.specs[k].gap : null);
    const signed = (v, d = 2) => (v === null ? "–" : (v > 0 ? "+" : "") + fmt(v, d));
    drawAdjustment(r, byM[r.params.measure], pct);
    const sh = readm.share_of_gap_explained_by_income;
    tiles("o-tiles", [
      { n: `${int(r.profiles.for_profit.n)} / ${int(r.profiles.non_profit.n)}`, l: `${fpName} / non-profit hospitals` },
      { n: signed(g(readm, "raw")) + " pp", l: "readmission gap, unadjusted", d: `${fmt(readm.mean_for_profit, 1)}% vs ${fmt(readm.mean_non_profit, 1)}%` },
      { n: signed(g(readm, "income")) + " pp", l: "readmission gap, fully adjusted", d: "pp = percentage points" },
      { n: sh === null ? "–" : fmt(sh * 100, 0) + "%", l: "reduction in the readmission gap after income adjustment", d: sh === null ? "no clear gap to explain" : "change from step 4 to step 5" },
      { n: signed(g(pen, "state")) + " pp", l: "CMS readmission penalty gap", d: "CMS already compares within income groups" },
    ]);

    const P = r.profiles, prow = (label, f) => ({ label, fp: f(P.for_profit), np: f(P.non_profit) });
    const pc = (v) => (v === null || v === undefined ? "–" : fmt(v * 100, 0) + "%");
    table("o-profile", [{ label: "", key: "label" }, { label: fpName, key: "fp", num: 1 }, { label: "Non-profit", key: "np", num: 1 }], [
      prow("Hospitals", (p) => int(p.n)),
      prow("Median discharges (size)", (p) => int(p.median_discharges)),
      prow("Critical access (small rural)", (p) => pc(p.critical_access_share)),
      prow("No emergency department", (p) => pc(p.no_emergency_dept_share)),
      prow("In the South", (p) => pc(p.region_share.South || 0)),
      prow("No CMS star rating", (p) => pc(p.no_star_rating_share)),
      prow("Median low-income patient share", (p) => (p.median_dual_pct === null ? "–" : fmt(p.median_dual_pct, 1) + "%")),
      prow("…in the poorest income group (5)", (p) => pc(p.income_quintile_share["5"])),
      prow("…in the wealthiest income group (1)", (p) => pc(p.income_quintile_share["1"])),
      prow("Top states", (p) => Object.entries(p.top_states).slice(0, 3).map(([s, n]) => `${s} ${n}`).join(", ")),
    ]);

    // Forest plot: three of the five steps, offset vertically within each measure row.
    const show = [["raw", "No adjustment", "circle"], ["state", "+ size, type, ED volume, state", "square"], ["income", "+ low-income patient share", "diamond"]];
    const rows = [...r.results].reverse(), offs = [0.25, 0, -0.25];
    draw("chart-own", show.map(([k, name, sym], i) => {
      const pts = rows.map((x, j) => ({ x, j, s: x.specs[k] })).filter((p) => p.s);
      return {
        type: "scatter", mode: "markers", name, x: pts.map((p) => p.s.worse_sd), y: pts.map((p) => p.j + offs[i]),
        customdata: pts.map((p) => [p.x.label, p.s.gap, p.s.ci_low, p.s.ci_high, p.s.n, gapUnit(p.x.unit)]),
        error_x: { type: "data", symmetric: false, array: pts.map((p) => p.s.worse_sd_high - p.s.worse_sd), arrayminus: pts.map((p) => p.s.worse_sd - p.s.worse_sd_low), color: col[i], thickness: 1.5, width: 3 },
        marker: { color: col[i], symbol: sym, size: 9, line: { width: 1, color: css("--surface") } },
        hovertemplate: `%{customdata[0]}<br>${name}<br>gap %{customdata[1]:+.2f} %{customdata[5]} (${pct}% CI %{customdata[2]:+.2f} to %{customdata[3]:+.2f})<br>%{x:+.2f} SD · n = %{customdata[4]:,}<extra></extra>`,
      };
    }), {
      xaxis: { title: { text: `← ${fpName} better · standard deviations · ${fpName} worse →` }, zeroline: true, zerolinewidth: 2, zerolinecolor: css("--text2") },
      yaxis: { tickvals: rows.map((_, j) => j), ticktext: rows.map((x) => short(x.label)), range: [-0.6, rows.length - 0.4], showgrid: false, zeroline: false, tickfont: { size: 11 } },
      shapes: rows.slice(1).map((_, j) => ({ type: "line", xref: "paper", x0: 0, x1: 1, y0: j + 0.5, y1: j + 0.5, line: { color: css("--grid"), width: 1 } })),
      margin: { l: 10, r: 20, t: 40, b: 50 },
    });

    const bi = r.by_income_quintile, gs = bi.groups, m = byM[bi.measure];
    $("o-inc-title").textContent = `${bi.label}: gap within each patient-income group`;
    draw("chart-own-inc", gs.length ? [{
      type: "scatter", mode: "markers",
      x: gs.map((q) => `Group ${q.peer_group}<br>${fmt(q.dual_pct_min, 0)}–${fmt(q.dual_pct_max, 0)}% low-income`), y: gs.map((q) => q.gap),
      customdata: gs.map((q) => [q.ci_low, q.ci_high, q.n_for_profit, q.n_non_profit]),
      error_y: { type: "data", symmetric: false, array: gs.map((q) => q.ci_high - q.gap), arrayminus: gs.map((q) => q.gap - q.ci_low), color: col[0], thickness: 2, width: 6 },
      marker: { color: gs.map((q) => (q.reliable ? col[0] : css("--surface"))), size: 12, line: { color: col[0], width: 2 } },
      hovertemplate: `%{x}<br>gap %{y:+.2f} (${pct}% CI %{customdata[0]:+.2f} to %{customdata[1]:+.2f})<br>%{customdata[2]} for-profit · %{customdata[3]} non-profit<extra></extra>`,
    }] : [], {
      yaxis: { title: { text: `${fpName} minus non-profit${m.unit ? " (" + gapUnit(m.unit) + ")" : ""}` }, rangemode: "tozero", zeroline: true, zerolinewidth: 2, zerolinecolor: css("--text2") },
      xaxis: { title: { text: "← wealthier patients · income group (CMS peer group) · poorer patients →" } }, showlegend: false, margin: { l: 60, r: 15, t: 15, b: 75 },
      annotations: gs.length ? [] : [{ text: "Too few for-profit hospitals with income data to split by income.", showarrow: false, xref: "paper", yref: "paper", x: 0.5, y: 0.5 }],
    });

    const cell = (s) => (s ? `${signed(s.gap)}${s.excludes_zero ? "" : ' <span title="interval includes zero">(ns)</span>'}` : "–");
    table("o-table", [
      { label: "Measure", html: (x) => `${esc(x.label)}${x.better_direction ? ` <span class="hint">(${x.better_direction} is better)</span>` : ""}` },
      ...r.specs.map((s, i) => ({ label: `${i + 1}. ${s.label}`, num: 1, html: (x) => cell(x.specs[s.key]) })),
      { label: "Reduction, steps 4–5", num: 1, get: (x) => (x.share_of_gap_explained_by_income === null ? "–" : fmt(x.share_of_gap_explained_by_income * 100, 0) + "%") },
    ], r.results);
    const v = r.validation;
    $("o-valid").innerHTML = `<dl class="kv"><dt>Method</dt><dd>${esc(v.method)}</dd><dt>Steps</dt><dd>${esc(v.ladder)}</dd><dt>Income measure</dt><dd>${esc(v.income_proxy)}</dd><dt>Cross-check</dt><dd>${esc(v.cross_check)}</dd></dl><p class="hint">Gaps are ${esc(fpName.toLowerCase())} minus non-profit, in each measure's own units. Rate gaps use percentage points. A negative reduction means the gap widened. (ns) = the ${pct}% interval includes zero.</p><ul class="plain">${r.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul><br>`;

    const clear = (sign) => r.results.filter((x) => x.specs.income?.excludes_zero && Math.sign(x.specs.income.worse_sd) === sign).length;
    return `After full adjustment, ${fpName.toLowerCase()} hospitals are clearly worse on ${clear(1)} of ${r.results.length} measures and clearly better on ${clear(-1)}.`;
  });
}
loaders.ownership = runOwnership;
$("o-go").addEventListener("click", runOwnership);
$("o-comp").addEventListener("change", runOwnership);
$("o-conf").addEventListener("change", runOwnership);

/* ------------------------------------------------------------------ boot */
loadSchema().then(() => {
  const tab = location.hash.slice(1);
  showTab(Object.hasOwn(loaders, tab) ? tab : "pipeline");
})
  .catch((e) => (document.querySelector("main").innerHTML = `<p class="status err">Could not reach the API: ${esc(e.message)}. Start it with <code>uvicorn app.main:app</code>.</p>`));
