// Utilitários compartilhados entre o painel e a página do jogador.
"use strict";

const WEAPONS = {
  ak47: "AK-47", m4a1: "M4A1", awp: "AWP", scout: "Scout", deagle: "Desert Eagle", usp: "USP",
  glock: "Glock", p228: "P228", elite: "Dual Elites", fiveseven: "Five-SeveN", famas: "FAMAS",
  galil: "Galil", sg552: "SG 552", aug: "AUG", g3sg1: "G3SG1", sg550: "SG 550", m249: "M249",
  mp5navy: "MP5", ump45: "UMP-45", p90: "P90", mac10: "MAC-10", tmp: "TMP", m3: "M3",
  xm1014: "XM1014", knife: "Faca", hegrenade: "Granada HE", world: "Queda/mundo",
  vest: "Colete", vesthelm: "Colete + capacete", flashbang: "Flashbang", smokegrenade: "Smoke",
  defuser: "Kit de desarme", nvgs: "Visão noturna", primammo: "Munição primária", secammo: "Munição secundária",
};
const AWARD_ICONS = {
  star: "⭐", skull: "💀", target: "🎯", bolt: "⚡", swap: "🔁", ice: "🧊", shield: "🛡️", scope: "🔭",
  knife: "🔪", bomb: "💥", crown: "👑", c4: "🧨", wire: "✂️", medal: "🏅", fire: "🔥", magnet: "🧲", oops: "🙈",
};
// escalas fixas: a mesma barra significa a mesma coisa em qualquer filtro
const SCALE = {
  rating: 2, kd: 2.5, adr: 150, hs: 1, surv: 1, kpr: 1.5, op_pct: 1, trade_pr: 0.4,
  clutch_pct: 1, win: 1, share: 0.5, duo: 1,
};

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const wname = (w) => WEAPONS[w] || w;

const nf = (d) => new Intl.NumberFormat("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d });
const NF = [nf(0), nf(1), nf(2)];
function fmt(v, kind = "num2") {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  switch (kind) {
    case "pct": return NF[0].format(v * 100) + "%";
    case "int": return NF[0].format(v);
    case "num1": return NF[1].format(v);
    default: return NF[2].format(v);
  }
}
function signed(v) { return v > 0 ? "+" + v : String(v); }
function fdate(ts, withTime = false) {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  const o = { day: "2-digit", month: "2-digit" };
  if (withTime) Object.assign(o, { hour: "2-digit", minute: "2-digit" });
  return d.toLocaleString("pt-BR", o);
}
function fday(day) { // "2026-11-24" -> "ter 24/11"
  const [y, m, d] = day.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  return dt.toLocaleDateString("pt-BR", { weekday: "short" }).replace(".", "") + " " + String(d).padStart(2, "0") + "/" + String(m).padStart(2, "0");
}

async function api(path, params = {}) {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));
  const r = await fetch(path + (q.toString() ? "?" + q : ""));
  const data = await r.json();
  if (!r.ok) throw new Error(data.erro || r.statusText);
  return data;
}

// ---- estado na URL ----
function getParams() { return Object.fromEntries(new URLSearchParams(location.search)); }
function setParams(patch, replace = true) {
  const p = new URLSearchParams(location.search);
  for (const [k, v] of Object.entries(patch)) {
    if (v === "" || v == null || (k === "period" && v === "all") || (k === "bots" && v === "0")) p.delete(k);
    else p.set(k, v);
  }
  const url = location.pathname + (p.toString() ? "?" + p : "");
  history[replace ? "replaceState" : "pushState"](null, "", url);
}
function filterQS(extra = {}) {
  const p = getParams();
  const q = new URLSearchParams();
  for (const k of ["period", "map", "bots"]) if (p[k]) q.set(k, p[k]);
  for (const [k, v] of Object.entries(extra)) if (v) q.set(k, v);
  return q.toString() ? "?" + q : "";
}
function playerLink(id, name) {
  return `<a class="pl" href="/jogador${filterQS({ id })}">${esc(name)}</a>`;
}

// ---- barra de filtros ----
function renderFilters(el, meta, onChange) {
  const p = getParams();
  const period = p.period || "all";
  const fixed = [["all", "Tudo"], ["today", "Hoje"], ["7d", "Últimos 7 dias"], ["30d", "Últimos 30 dias"]];
  const days = meta.days.map((d) => [d, fday(d)]);
  if (period && !fixed.some(([k]) => k === period) && !meta.days.includes(period)) days.unshift([period, period]);
  const hasBots = meta.players.some((x) => x.bot);
  el.innerHTML = `
    <span class="live" id="live" title="Último evento recebido"><i></i><span>—</span></span>
    <select id="f-period" aria-label="Período">
      <optgroup label="Período">${fixed.map(([k, l]) => `<option value="${k}"${k === period ? " selected" : ""}>${l}</option>`).join("")}</optgroup>
      ${days.length ? `<optgroup label="Dia">${days.map(([k, l]) => `<option value="${k}"${k === period ? " selected" : ""}>${l}</option>`).join("")}</optgroup>` : ""}
    </select>
    <select id="f-map" aria-label="Mapa">
      <option value="">Todos os mapas</option>
      ${meta.maps.map((m) => `<option${m === p.map ? " selected" : ""}>${esc(m)}</option>`).join("")}
    </select>
    ${hasBots ? `<label class="small muted"><input type="checkbox" id="f-bots"${p.bots === "1" ? " checked" : ""}> bots</label>` : ""}
    ${meta.upload ? `<button id="up" type="button" title="Importar um .log do servidor (ou arraste o arquivo para a página)">⬆ Enviar log</button>
      <input type="file" id="up-file" accept=".log,.txt,text/plain" multiple hidden>` : ""}
    <button id="theme" type="button"></button>`;
  $("#theme", el).onclick = cycleTheme;
  UPLOAD.enabled = !!meta.upload;
  UPLOAD.onDone = onChange;
  if (meta.upload) {
    $("#up", el).onclick = () => $("#up-file", el).click();
    $("#up-file", el).onchange = (e) => { uploadFiles([...e.target.files]); e.target.value = ""; };
  }
  applyTheme(getTheme());
  $("#f-period", el).onchange = (e) => { setParams({ period: e.target.value }, false); onChange(); };
  $("#f-map", el).onchange = (e) => { setParams({ map: e.target.value }, false); onChange(); };
  const b = $("#f-bots", el);
  if (b) b.onchange = (e) => { setParams({ bots: e.target.checked ? "1" : "0" }, false); onChange(); };
  updateLive(meta);
  setTitle(meta.title);
}
function setTitle(title, prefix) {
  if (!title) return;
  const b = $("#brand-title");
  if (b) b.textContent = title;
  document.title = prefix ? `${prefix} · ${title}` : title;
}
function updateLive(meta) {
  const el = $("#live");
  if (!el) return;
  const age = meta.last_event ? Date.now() / 1000 - meta.last_event : Infinity;
  el.classList.toggle("on", age < 180);
  el.querySelector("span").textContent = age < 180 ? "ao vivo" : meta.last_event ? "último evento " + fdate(meta.last_event, true) : "sem dados ao vivo";
}
// recarrega quando chega dado novo pelo UDP
function watchLive(onNew, every = 10000) {
  let version = null;
  setInterval(async () => {
    try {
      const m = await api("/api/meta");
      updateLive(m);
      if (version !== null && m.version !== version) onNew(m);
      version = m.version;
    } catch { /* servidor fora do ar: tenta de novo */ }
  }, every);
}

// ---- marcas ----
function bar(v, key, kind = "num2", opts = {}) {
  const max = opts.max ?? SCALE[key] ?? 1;
  const w = v == null ? 0 : Math.max(0, Math.min(1, v / max)) * 100;
  const mark = opts.avg != null ? `<i class="mark" style="left:calc(${Math.min(1, opts.avg / max) * 100}% - 1px)" title="média do grupo: ${fmt(opts.avg, kind)}"></i>` : "";
  return `<div class="bar ${opts.cls || ""}"><span class="v">${fmt(v, kind)}</span><span class="track"><span class="fill" style="width:${w}%"></span>${mark}</span></div>`;
}
function split(ct, t, labels = ["CT", "TR"]) {
  if (ct == null || t == null) return '<div class="muted">—</div>';
  const tot = ct + t || 1;
  return `<div class="split" role="img" aria-label="${labels[0]} ${fmt(ct / tot, "pct")}, ${labels[1]} ${fmt(t / tot, "pct")}">
    <div class="ct" style="flex:${ct}">${labels[0]} ${fmt(ct / tot, "pct")}</div>
    <div class="t" style="flex:${t}">${fmt(t / tot, "pct")} ${labels[1]}</div></div>`;
}

// ---- tabela ordenável ----
// cols: [{key, label, num, render(row), sort(row)}]
function sortableTable(el, cols, rows, opts = {}) {
  let sortKey = opts.sort || cols.find((c) => c.num)?.key, asc = false;
  const draw = () => {
    const col = cols.find((c) => c.key === sortKey);
    const val = (r) => (col?.sort ? col.sort(r) : r[sortKey]);
    const sorted = [...rows].sort((a, b) => {
      const va = val(a), vb = val(b);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      const c = typeof va === "string" ? va.localeCompare(vb, "pt-BR") : va - vb;
      return asc ? c : -c;
    });
    if (opts.lowLast) sorted.sort((a, b) => opts.lowLast(a) - opts.lowLast(b));
    el.innerHTML = `<div class="tbl-wrap"><table><thead><tr>${opts.rank ? "<th></th>" : ""}${cols.map((c) =>
      `<th class="sort ${c.num ? "n" : ""} ${c.key === sortKey ? "sorted" + (asc ? " asc" : "") : ""}" data-k="${c.key}" title="${esc(c.title || "")}">${c.label}</th>`).join("")}</tr></thead>
      <tbody>${sorted.map((r, i) => `<tr class="${opts.rowClass ? opts.rowClass(r) : ""}">${opts.rank ? `<td class="rank">${i + 1}</td>` : ""}${cols.map((c) =>
        `<td class="${c.num ? "n" : ""}">${c.render ? c.render(r) : esc(r[c.key])}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
    el.querySelectorAll("th.sort").forEach((th) => th.onclick = () => {
      const k = th.dataset.k;
      if (k === sortKey) asc = !asc; else { sortKey = k; asc = typeof rows[0]?.[k] === "string"; }
      draw();
    });
  };
  if (!rows.length) { el.innerHTML = `<div class="empty">${opts.empty || "Sem dados no período."}</div>`; return; }
  draw();
}

// ---- gráfico de linhas (SVG) com crosshair ----
// series: [{name, values:[...], color, dash}]; labels: [...]
const CHARTS = new Map();
let resizeT;
window.addEventListener("resize", () => {
  clearTimeout(resizeT);
  resizeT = setTimeout(() => CHARTS.forEach((fn, el) => (el.isConnected ? fn() : CHARTS.delete(el))), 150);
});
function niceStep(max, n = 4) {
  const raw = max / n, p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 2.5, 5, 10].map((k) => k * p).find((s) => s >= raw);
}
function lineChart(el, labels, series, opts = {}) {
  CHARTS.set(el, () => lineChart(el, labels, series, opts));
  if (labels.length < 2) { el.innerHTML = `<div class="empty">Poucos dias para desenhar a tendência.</div>`; return; }
  const W = Math.max(300, el.clientWidth || 720), H = opts.height || 220, m = { t: 12, r: 16, b: 26, l: 36 };
  const all = series.flatMap((s) => s.values).filter((v) => v != null);
  const yMin = opts.yMin ?? 0;
  const st = niceStep(Math.max(...all, 0.5) - yMin);
  const yMax = yMin + Math.ceil((Math.max(...all, 0.5) - yMin) / st) * st;
  const x = (i) => m.l + (i / (labels.length - 1)) * (W - m.l - m.r);
  const y = (v) => m.t + (1 - (v - yMin) / (yMax - yMin || 1)) * (H - m.t - m.b);
  const ticks = [];
  for (let t = yMin; t <= yMax + 1e-9; t += st) ticks.push(t);
  const step = Math.ceil(labels.length / Math.max(2, Math.floor(W / 90)));
  const path = (vals) => vals.map((v, i) => (v == null ? "" : `${i && vals[i - 1] != null ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`)).join("");
  el.innerHTML = `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || "")}">
    <g class="grid">${ticks.map((t) => `<line x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`).join("")}</g>
    ${opts.ref != null ? `<line x1="${m.l}" x2="${W - m.r}" y1="${y(opts.ref)}" y2="${y(opts.ref)}" stroke="var(--line-2)" stroke-width="1.5"/>` : ""}
    <g class="axis">${ticks.map((t) => `<text x="${m.l - 6}" y="${y(t) + 4}" text-anchor="end">${fmt(t, "num1")}</text>`).join("")}
      ${labels.map((l, i) => (i % step === 0 || i === labels.length - 1) ? `<text x="${x(i)}" y="${H - 6}" text-anchor="middle">${esc(l)}</text>` : "").join("")}</g>
    ${series.map((s) => `<path d="${path(s.values)}" fill="none" stroke="${s.color}" stroke-width="2" ${s.dash ? 'stroke-dasharray="5 4"' : ""} stroke-linejoin="round" stroke-linecap="round"/>`).join("")}
    ${series.filter((s) => !s.dash).map((s) => s.values.map((v, i) => v == null ? "" : `<circle cx="${x(i)}" cy="${y(v)}" r="4" fill="${s.color}" stroke="var(--surface)" stroke-width="2"/>`).join("")).join("")}
    <line class="xh" y1="${m.t}" y2="${H - m.b}" stroke="var(--muted)" stroke-width="1" visibility="hidden"/>
    <rect x="${m.l}" y="0" width="${W - m.l - m.r}" height="${H}" fill="transparent"/>
  </svg><div class="tip"></div></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector(".tip"), xh = el.querySelector(".xh");
  svg.addEventListener("mousemove", (ev) => {
    const r = svg.getBoundingClientRect();
    const px = ((ev.clientX - r.left) / r.width) * W;
    const i = Math.max(0, Math.min(labels.length - 1, Math.round(((px - m.l) / (W - m.l - m.r)) * (labels.length - 1))));
    xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i)); xh.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${esc(opts.tipLabels ? opts.tipLabels[i] : labels[i])}</b>` + series.map((s) =>
      `<div><i style="display:inline-block;width:8px;height:8px;border-radius:2px;background:${s.color};margin-right:6px"></i>${esc(s.name)}: <b style="display:inline">${fmt(s.values[i], opts.kind || "num2")}</b></div>`).join("") + (opts.tipExtra ? opts.tipExtra(i) : "");
    tip.style.display = "block";
    const left = (x(i) / W) * r.width;
    tip.style.left = Math.min(r.width - tip.offsetWidth, Math.max(0, left + 12)) + "px";
    tip.style.top = "8px";
  });
  svg.addEventListener("mouseleave", () => { tip.style.display = "none"; xh.setAttribute("visibility", "hidden"); });
}

// colunas verticais (atividade por dia) com hover por barra
function columnChart(el, labels, values, opts = {}) {
  CHARTS.set(el, () => columnChart(el, labels, values, opts));
  if (!labels.length) { el.innerHTML = '<div class="empty">Sem dados.</div>'; return; }
  const W = Math.max(300, el.clientWidth || 720), H = opts.height || 160, m = { t: 10, r: 8, b: 24, l: 8 };
  const max = Math.max(...values, 1);
  const bw = (W - m.l - m.r) / labels.length;
  const step = Math.ceil(labels.length / Math.max(2, Math.floor(W / 80)));
  el.innerHTML = `<div class="chart"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || "")}">
    <line x1="${m.l}" x2="${W - m.r}" y1="${H - m.b}" y2="${H - m.b}" stroke="var(--line-2)"/>
    ${values.map((v, i) => {
      const h = (v / max) * (H - m.t - m.b), x0 = m.l + i * bw + 1, w = Math.max(2, bw - 2);
      return `<g data-i="${i}"><rect x="${m.l + i * bw}" y="0" width="${bw}" height="${H}" fill="transparent"/>
        <path d="M${x0},${H - m.b}V${H - m.b - h + Math.min(4, h)}q0,-${Math.min(4, h)} ${Math.min(4, w / 2)},-${Math.min(4, h)}H${x0 + w - Math.min(4, w / 2)}q${Math.min(4, w / 2)},0 ${Math.min(4, w / 2)},${Math.min(4, h)}V${H - m.b}Z" fill="${opts.color || "var(--accent)"}"/></g>`;
    }).join("")}
    <g class="axis">${labels.map((l, i) => (i % step === 0) ? `<text x="${m.l + i * bw + bw / 2}" y="${H - 6}" text-anchor="middle">${esc(l)}</text>` : "").join("")}</g>
  </svg><div class="tip"></div></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector(".tip");
  svg.querySelectorAll("g[data-i]").forEach((g) => {
    g.addEventListener("mouseenter", () => {
      const i = +g.dataset.i, r = svg.getBoundingClientRect();
      tip.innerHTML = opts.tip ? opts.tip(i) : `<b>${esc(labels[i])}</b>${values[i]}`;
      tip.style.display = "block";
      tip.style.left = Math.min(r.width - tip.offsetWidth, ((m.l + i * bw + bw) / W) * r.width + 6) + "px";
      tip.style.top = "6px";
    });
    g.addEventListener("mouseleave", () => (tip.style.display = "none"));
  });
}

// ---- tema: auto / claro / escuro (lembrado no navegador; ?tema= força) ----
const THEMES = { auto: ["◐", "Tema: automático"], claro: ["☀", "Tema: claro"], escuro: ["☾", "Tema: escuro"] };
function getTheme() {
  const q = getParams().tema;
  if (q in THEMES) return q;
  try { return localStorage.getItem("fragboard-tema") || "auto"; } catch { return "auto"; }
}
function applyTheme(t) {
  const root = document.documentElement;
  if (t === "claro") root.dataset.theme = "light";
  else if (t === "escuro") root.dataset.theme = "dark";
  else delete root.dataset.theme;
  const b = $("#theme");
  if (b) { b.textContent = THEMES[t][0]; b.title = THEMES[t][1]; b.setAttribute("aria-label", THEMES[t][1]); }
}
applyTheme(getTheme());
function cycleTheme() {
  const order = Object.keys(THEMES);
  const t = order[(order.indexOf(getTheme()) + 1) % order.length];
  try { localStorage.setItem("fragboard-tema", t); } catch { /* sem storage: vale só nesta página */ }
  setParams({ tema: "" });
  applyTheme(t);
  CHARTS.forEach((fn, el) => el.isConnected && fn());
}

// ---- envio de log: botão ou arrastar e soltar em qualquer lugar ----
const UPLOAD = { enabled: false, onDone: null, busy: false };
function toast(html, keep) {
  let t = $("#toast");
  if (!t) { t = document.createElement("div"); t.id = "toast"; t.setAttribute("role", "status"); document.body.append(t); }
  t.innerHTML = html + (keep ? "" : '<button class="x" aria-label="Fechar">×</button>');
  t.hidden = false;
  const x = t.querySelector(".x");
  if (x) x.onclick = () => (t.hidden = true);
  return t;
}
async function uploadFiles(files) {
  if (!files.length || UPLOAD.busy) return;
  UPLOAD.busy = true;
  const rows = files.map((f) => ({ f, status: "na fila", cls: "muted" }));
  const draw = (done) => toast(`<b>${done ? "Importação concluída" : "Importando log…"}</b><ul>${rows.map((r) =>
    `<li><span>${esc(r.f.name)}</span><span class="${r.cls}">${r.status}</span></li>`).join("")}</ul>`, !done);
  let any = false;
  for (const r of rows) {
    r.status = "enviando…"; draw(false);
    try {
      const res = await fetch("/api/upload", { method: "POST", body: r.f, headers: { "X-Filename": encodeURIComponent(r.f.name), "Content-Type": "text/plain" } });
      const d = await res.json();
      if (!res.ok) throw new Error(d.erro || res.statusText);
      any = any || d.novas > 0;
      r.cls = d.novas ? "pos" : "muted";
      r.status = d.novas
        ? `${fmt(d.partidas, "int")} ${d.partidas === 1 ? "partida" : "partidas"} · ${fmt(d.novas, "int")} linhas`
        : d.duplicadas ? "já importado" : "nenhuma linha de log reconhecida";
    } catch (e) { r.status = e.message; r.cls = "neg"; }
  }
  draw(true);
  UPLOAD.busy = false;
  if (any && UPLOAD.onDone) UPLOAD.onDone();
}
(() => {
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  const overlay = () => {
    let o = $("#drop");
    if (!o) { o = document.createElement("div"); o.id = "drop"; o.innerHTML = "<div>Solte o <b>.log</b> do servidor para importar</div>"; o.hidden = true; document.body.append(o); }
    return o;
  };
  addEventListener("dragenter", (e) => { if (UPLOAD.enabled && hasFiles(e)) { depth++; overlay().hidden = false; } });
  addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; overlay().hidden = true; } });
  addEventListener("dragover", (e) => { if (UPLOAD.enabled && hasFiles(e)) e.preventDefault(); });
  addEventListener("drop", (e) => {
    if (!UPLOAD.enabled || !hasFiles(e)) return;
    e.preventDefault(); depth = 0; overlay().hidden = true;
    uploadFiles([...e.dataTransfer.files]);
  });
})();

function header(active) {
  return `<header class="top"><div class="wrap">
    <a class="brand" href="/${filterQS()}"><span class="logo"><svg viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="9" fill="none" stroke="currentColor" stroke-width="2.5"/><path d="M16 3v7M16 22v7M3 16h7M22 16h7" stroke="currentColor" stroke-width="2.5" stroke-linecap="round"/><circle cx="16" cy="16" r="2" fill="currentColor"/></svg></span><span><span id="brand-title">Fragboard</span><small>Counter-Strike: Source</small></span></a>
    <div class="filters" id="filters"></div></div></header>`;
}
