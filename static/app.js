// ---------- state ----------
let activeTab = "dashboard";
let allActs = [];
let actFilter = "all", actSort = "date", actDir = -1, dashWeeks = 13, actAll = false;
let volSport = "all", mapSportF = "all", anaView = "overview", weekView = "this";
const wcfg = { metric: "km", weeks: 13, stacked: true };
let volumeChart, formChart, effChart;
let detailCharts = [];
let map = null, heatLayer = null;

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!res.ok) { let d = res.statusText; try { d = (await res.json()).detail || d; } catch {} throw new Error(d); }
  return res.status === 204 ? null : res.json();
}
// ---------- language ----------
// The page is written in English. I18N comes with the page and holds the texts of the chosen language:
// T`Week ${n}` looks up "Week {0}", tx(text) looks up a text that was put together elsewhere.
const T = (s, ...v) => { const key = s.reduce((a, p, i) => `${a}{${i - 1}}${p}`), text = I18N.texts[key] ?? key; return text.replace(/\{(\d+)\}/g, (_, i) => v[i]); };
const tx = s => I18N.texts[s] ?? s;
const num = x => I18N.comma ? String(x).replace(".", ",") : String(x);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const pad = n => String(n).padStart(2, "0");
function fmtHMS(sec) { if (!sec) return "–"; sec = Math.round(sec); const h = ~~(sec / 3600), m = ~~((sec % 3600) / 60), s = sec % 60; return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`; }
function fmtDate(s) { if (!s) return ""; const p = String(s).slice(0, 10).split("-"); return p.length === 3 ? `${fmtDateShort(s)}${I18N.lang === "de" ? "" : " "}${p[0]}` : s; }
function fmtDateShort(s) { if (!s) return ""; const p = String(s).slice(0, 10).split("-"); return p.length < 3 ? s : I18N.lang === "de" ? `${p[2]}.${p[1]}.` : `${+p[2]} ${MONTHS[p[1] - 1]}`; }
function parseHMS(str) { if (!str) return null; const p = str.split(":").map(Number); if (p.some(isNaN)) return null; while (p.length < 3) p.unshift(0); return p[0] * 3600 + p[1] * 60 + p[2]; }
function paceSecPerKm(a) { const km = (a.distance_m || 0) / 1000, d = a.duration_s || 0; return (km < .1 || !d) ? null : d / km; }
function paceStr(a) {
  const m = a.distance_m || 0, d = a.duration_s || 0;
  if (m < 30 || !d) return "–";
  if (a.sport === "swim") { return `${fmtPaceS(d / (m / 100))}/100m`; }
  if (a.sport === "bike") return (m / 1000 / (d / 3600)).toFixed(1) + " km/h";
  if (a.sport === "strength" || a.sport === "other") return "–";
  return `${fmtPaceS(d / (m / 1000))}/km`;
}
function fmtPaceS(s) { s = Math.round(s); return `${~~(s / 60)}:${pad(s % 60)}`; }

// ---------- shared bits ----------
const ic = name => `<svg class="ic" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const SPORT_LABEL = { run: T`Running`, bike: T`Cycling`, swim: T`Swimming`, strength: T`Strength`, hike: T`Hiking`, multi: "Multisport", tri: "Triathlon", other: T`Other` };
// colours live in style.css and change with the theme, so they are read when they are needed
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const SPORT_COLOR = {};
["run", "bike", "swim", "strength", "hike", "multi", "other"].forEach(k => Object.defineProperty(SPORT_COLOR, k, { enumerable: true, get: () => css("--" + k) }));
// Garmin activity type → readable label (Yoga etc. are stored as sport "other")
const TYPE_LABEL = { yoga: "Yoga", hiit: "HIIT", strength_training: T`Strength`, indoor_cardio: "Cardio", elliptical: T`Elliptical`,
  fitness_equipment: "Fitness", cross_country_skiing_ws: T`Cross-country skiing`, badminton: "Badminton", hiking: T`Hiking` };
const sportIcon = (sp, kind) => { const k = kind === "rest" ? "rest" : (SPORT_LABEL[sp] && sp !== "tri" ? sp : "other"); return `<span class="s-${k}" style="display:inline-flex">${ic(k)}</span>`; };
const LEVEL = { easy: 1, moderate: 2, hard: 3 };
const lvl = i => LEVEL[i] ? `<span class="lvl lvl-${LEVEL[i]}" role="img" aria-label="${T`Intensity: ${tx(i)}`}" title="${tx(i)}"><i></i><i></i><i></i></span>` : "";
const esc = s => String(s ?? "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
// the icon already says which sport it is
const shortTitle = d => d.before ? T`Before you started` : d.kind === "rest" ? T`Rest day` : cap(d.title.replace(/\//g, "/\u200b").replace(/^(Rad|Bike) – /, ""));
const exercises = d => d?.exercises ? `<ul class="ex">${d.exercises.map(x => `<li><span>${x.name}</span><b>${x.sets}</b></li>`).join("")}</ul>` : "";
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : "";
let toastTimer;
function toast(text, ms = 5000) {
  const t = $("#toast"); t.textContent = text; t.classList.remove("hidden");
  clearTimeout(toastTimer); if (ms) toastTimer = setTimeout(() => t.classList.add("hidden"), ms);
}
function segInit(sel, key, fn) {
  $$(sel + " button").forEach(b => b.onclick = () => {
    $$(sel + " button").forEach(x => x.classList.toggle("active", x === b)); fn(b.dataset[key]);
  });
}
// Chart.js and Leaflet are only fetched when a tab needs them (or in the background once
// the first page stands), so "Today" does not wait for them
const libs = {};
const loadLib = src => libs[src] ||= new Promise((ok, fail) => {
  const css = src.endsWith(".css"), el = document.createElement(css ? "link" : "script");
  if (css) { el.rel = "stylesheet"; el.href = src; } else el.src = src;
  el.onload = ok; el.onerror = () => { delete libs[src]; fail(new Error(T`A library could not be loaded. Are you online?`)); };
  css ? document.head.prepend(el) : document.head.append(el);   // css first, so style.css wins
});
let chartReady = null, mapReady = null;
const needChart = () => chartReady ||= loadLib("https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js").then(chartDefaults).catch(e => { chartReady = null; throw e; });
const needMap = () => mapReady ||= Promise.all([loadLib("https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"),
  loadLib("https://unpkg.com/leaflet@1.9.4/dist/leaflet.js").then(() => loadLib("https://unpkg.com/leaflet.heat@0.2.0/dist/leaflet-heat.js"))]).then(() => {
    // the heat layer cannot draw while the map is hidden (window resized on another tab)
    const draw = L.HeatLayer.prototype._redraw; L.HeatLayer.prototype._redraw = function () { if (this._map?.getSize().x) draw.call(this); else this._frame = null; };
  }).catch(e => { mapReady = null; throw e; });
function chartDefaults() {
  Chart.defaults.font.family = '"Archivo", system-ui, sans-serif';
  Chart.defaults.font.size = 12.5;
  chartTheme();
  Chart.defaults.maintainAspectRatio = false;
  Chart.defaults.plugins.legend.labels.boxWidth = 10; Chart.defaults.plugins.legend.labels.boxHeight = 10;
  Object.assign(Chart.defaults.plugins.tooltip, { padding: 10, cornerRadius: 8 });
}
function chartTheme() { Chart.defaults.color = css("--muted"); Chart.defaults.plugins.tooltip.backgroundColor = css("--tooltip"); }
// ---------- light / dark ----------
function labelTheme() {
  const dark = document.documentElement.dataset.theme === "dark", b = $("#themeBtn");
  b.title = dark ? T`Light` : T`Dark`; b.setAttribute("aria-label", dark ? T`Switch to light mode` : T`Switch to dark mode`);
  $("meta[name=theme-color]").content = dark ? "#181c22" : "#ffffff";
}
$("#themeBtn").onclick = () => {
  const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("theme", t); } catch {}
  labelTheme();
  if (window.Chart) chartTheme();
  if (activeTab === "analyse") loadAnalyse();          // charts are drawn on canvas and need the new colours
};
labelTheme();

// ---------- tabs ----------
// every page has its own address (the same list is in main.py): path → tab, analysis view
const PAGES = { "/": ["dashboard"], "/plan": ["events"], "/map": ["karte"], "/settings": ["setup"], "/analysis": ["analyse", "overview"],
  "/analysis/running": ["analyse", "run"], "/analysis/cycling": ["analyse", "bike"], "/analysis/load": ["analyse", "load"], "/analysis/race-times": ["analyse", "race"], "/analysis/recovery": ["analyse", "nights"] };
const mark = (links, on) => links.forEach(x => { x.classList.toggle("active", x === on); if (x === on) x.setAttribute("aria-current", "page"); else x.removeAttribute("aria-current"); });
function openPage(path, push = true) {
  if (path === "/analysis/recovery" && !I18N.nights) path = "/analysis";      // switched off in the settings
  const [tab, view] = PAGES[path] || PAGES["/"], link = $(`[data-tab=${tab}]`), changed = tab !== activeTab;
  if (push && path !== location.pathname) history.pushState(null, "", path);
  mark($$("[data-tab]"), link);
  $$(".tab").forEach(x => x.classList.toggle("active", x.id === tab));
  activeTab = tab;
  if (changed) scrollTo({ top: 0, behavior: "instant" });
  let name = link.textContent.trim() || link.title;
  if (view) {
    const v = $(`#anaView [data-v=${view}]`);
    anaView = view; link.href = path;                    // "Analysis" leads back to the view that was open last
    mark($$("#anaView a"), v); v.scrollIntoView({ block: "nearest", inline: "center" });
    if (view !== "overview") name = v.textContent.trim();
  }
  document.title = tab === "dashboard" ? "Event TRAINer" : `${name} | Event TRAINer`;
  if (tab === "analyse") loadAnalyse();
  else if (tab === "karte") loadMap();
  else if (tab === "events") loadEvents();
}
// a plain click stays on the page; Ctrl, Shift and the middle button open a new tab as usual
$$("a[data-tab], a[data-v]").forEach(a => a.onclick = e => {
  if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  e.preventDefault(); openPage(a.pathname);
});
addEventListener("popstate", () => openPage(location.pathname, false));

// ---------- status ----------
async function refreshStatus() {
  const s = await api("/api/status");
  const lab = $("#syncLabel"), btn = $("#syncNewBtn"), el = $("#connStatus");
  const days = s.last_sync ? Math.round((new Date().setHours(0, 0, 0, 0) - new Date(s.last_sync).setHours(0, 0, 0, 0)) / 864e5) : null;
  lab.innerHTML = days == null ? "Sync" : `<span class="wide">${T`Last sync `}</span>${days === 0 ? T`today` : days === 1 ? T`yesterday` : T`${days} days ago`}`;
  btn.title = T`Get new activities from Garmin`;
  btn.classList.toggle("stale", days != null && days >= 2);
  btn.classList.toggle("hidden", !s.logged_in);
  el.textContent = s.logged_in ? `${T`Connected.`}${s.last_sync ? `${T` Last sync on ${fmtDate(s.last_sync)}, ${s.activity_count} activities.`}` : ""}` : T`Not connected.`;
  $("#loginWrap").classList.toggle("hidden", s.logged_in);
  $("#logoutBtn").classList.toggle("hidden", !s.logged_in);
  $("#noData").classList.toggle("hidden", s.activity_count > 0);
  $("#dashboard").classList.toggle("fresh", s.fresh);
  $$(".folder").forEach(x => x.textContent = s.folder);
  $("#dashboard").classList.toggle("no-data", !s.activity_count);      // empty charts tell nothing
  document.body.classList.toggle("no-garmin", !s.logged_in);
  return s;
}

// ---------- today ----------
async function loadDashboard() {
  // every part appears as soon as its own answer is there
  await Promise.all([
    refreshStatus().catch(() => {}),
    api("/api/suggestion").catch(() => null).then(renderSuggest).finally(() => $("#dashboard").classList.remove("loading")),
    api(`/api/summary?sport=all&weeks=${dashWeeks}`).then(renderCards),
    nightLine(),
    api("/api/activities?sport=all&limit=500").then(acts => { allActs = acts; renderActs(); }),
  ]);
}
$("#dashPeriod").onchange = e => { dashWeeks = +e.target.value; loadDashboard(); };

let lastSuggest = null, lastAnchorDate = null;
const PUSHABLE = ["easy", "recovery", "endurance", "long", "quality", "opener"];
const canPush = d => d && !d.done && (d.sport === "run" || d.sport === "bike") && PUSHABLE.includes(d.kind);
// Indoor TRAINer is a separate program. If it does not run on this computer, the click says so
const ridesIndoor = s => s && !s.done && !s.skipped && s.sport === "bike" && ["easy", "endurance", "recovery", "long", "quality", "opener"].includes(s.kind);
const indoorButton = (d, msgId, cls) => d && !d.past && (ridesIndoor(d) || ridesIndoor(d.second)) ? `<button class="${cls}" onclick="sendIndoor('${d.date}', this, '${msgId}')">${ic("bike")}${T`Send to Indoor TRAINer`}</button>` : "";
async function sendIndoor(date, btn, msgId) {
  const msg = $("#" + msgId);
  btn.disabled = true; msg.className = "msg"; msg.textContent = T`Sending …`;
  try {
    const r = await api("/api/workout/indoor", { method: "POST", body: JSON.stringify({ date }) }), a = document.createElement("a");
    a.href = r.url; a.target = "indoor"; a.textContent = T`Open Indoor TRAINer`;
    msg.className = "msg ok"; msg.replaceChildren(T`“${r.name}” is ready in Indoor TRAINer.` + " ", a);
  } catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
  finally { btn.disabled = false; }
}
function renderSuggest(s) {
  if (!s) return;
  lastSuggest = s;
  renderToday(s); renderRecovery(s.recovery); renderHints(s); renderWeek();
  $("#prepBox").innerHTML = racePrepHTML(s.race_prep, true);
  return api("/api/home").then(renderGauges).catch(() => {});
}
// one ring per sport, like the rings on a watch: full circle = everything planned for the week is done
const ringLabel = r => T`${r.label || SPORT_NAME[r.sport]} ${r.pct} percent`;
function ringsSvg(rings) {
  const W = rings.length > 3 ? 14 : 18, body = rings.map((r, i) => {
    const R = 92 - i * (W + 3), len = 2 * Math.PI * R, part = Math.min(1, r.pct / 100);
    return `<g class="${r.cls || `s-${r.sport}`}"><circle class="ring-bg" cx="110" cy="110" r="${R}" stroke-width="${W}"/>
      ${part ? `<circle class="ring" cx="110" cy="110" r="${R}" stroke-width="${W}" stroke-dasharray="${(len * part).toFixed(1)} ${len.toFixed(1)}" style="--len:${(len * part).toFixed(1)}"/>` : ""}
      <svg class="ring-ic${part ? " on" : ""}" x="${110 - W * .36}" y="${110 - R - W * .36}" width="${W * .72}" height="${W * .72}" viewBox="0 0 24 24"><use href="#i-${r.icon || r.sport}"/></svg></g>`; }).join("");
  return `<svg class="gauge" viewBox="0 0 220 220" role="img" aria-label="${esc(rings.map(ringLabel).join(", "))}">${body}</svg>`;
}
// open arc with a colour run and a dot, no scale. Each gauge: lowest value, highest value, colours from left to right
const ARCS = {
  ratio: { min: .4, max: 1.8, stops: [[0, "--g-build"], [.22, "--g-even"], [.36, "--g-fresh"], [.58, "--g-fresh"], [.7, "--g-even"], [.8, "--g-build"], [1, "--g-tired"]] },
  mono: { min: 30, max: 80, stops: [[0, "--g-fresh"], [.5, "--g-fresh"], [.62, "--g-even"], [.74, "--g-build"], [1, "--g-tired"]] },
};
function arcSvg(id, value, text, name) {
  const { min, max, stops } = ARCS[id];
  const a = -130 + 260 * (Math.max(min, Math.min(max, value)) - min) / (max - min), pt = d => { const t = (d - 90) * Math.PI / 180; return `${(110 + 88 * Math.cos(t)).toFixed(1)} ${(110 + 88 * Math.sin(t)).toFixed(1)}`; };
  // short pieces, each a bit further along the colours: an SVG gradient cannot follow a curve
  const N = 52;
  const color = t => { const k = Math.max(1, stops.findIndex(s => t <= s[0])), [a0, c0] = stops[k - 1], [a1, c1] = stops[k]; return `color-mix(in oklab, var(${c1}) ${Math.round((t - a0) / (a1 - a0) * 100)}%, var(${c0}))`; };
  const parts = Array.from({ length: N }, (_, i) => `<path class="arc${i === 0 || i === N - 1 ? " end" : ""}" style="stroke:${color(i / (N - 1))}" d="M${pt(-130 + 260 * i / N)}A88 88 0 0 1 ${pt(-130 + 260 * (i + 1) / N + (i < N - 1 ? .6 : 0))}"/>`);
  return `<svg class="gauge" viewBox="0 0 220 220" role="img" aria-label="${name} ${text}">${parts[0] + parts[N - 1] + parts.slice(1, -1).join("")}
    <g class="arc-dot" style="--a:${a.toFixed(1)}deg"><circle cx="110" cy="22" r="13"/></g><text x="110" y="112">${text}</text></svg>`;
}
const SPORT_NAME = { run: T`Running`, bike: T`Cycling`, swim: T`Swimming`, strength: T`Strength` };
const FORM_WORD = { fresh: T`Fresh`, balanced: T`Balanced`, building: T`Building up`, overload: T`Very tired` };
// every graphic leads to its details: `to` = the part of the analysis page "Load" it belongs to
const cardLink = (to, cls, inner) => `<a class="panel gauge-card ${cls}" href="/analysis/load" onclick="return openLoad(event, '${to}')">${inner}</a>`;
const gaugeCard = (title, body, big, sub, cls = "", to = "#formStats") => cardLink(to, cls, `<h3>${title}${ic("chev")}</h3>${body}<div class="g-value"><b>${big}</b><span class="muted">${sub}</span></div>`);
let loadPart = null;
function openLoad(e, part) {
  if (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return true;
  loadPart = part;
  if (part === "#volumeChart") $("#metricToggle [data-metric=hours]").click();      // the card counts hours, so does the chart then
  openPage("/analysis/load");
  return false;
}
// form as one plain line over six weeks: dashed = fitness and fatigue are level, dot = today
const FORM_DOT = { fresh: "--g-fresh", balanced: "--g-even", building: "--g-build", overload: "--g-tired" };
function formLine(f) {
  const W = 300, H = 170, P = 14, v = f.line, lo = Math.min(-30, ...v), hi = Math.max(15, ...v);
  const x = i => P + i * (W - 2 * P) / Math.max(1, v.length - 1), y = n => P + (hi - n) * (H - 2 * P) / (hi - lo), at = i => `${x(i).toFixed(1)} ${y(v[i]).toFixed(1)}`;
  const mid = i => `${((x(i) + x(i + 1)) / 2).toFixed(1)} ${((y(v[i]) + y(v[i + 1])) / 2).toFixed(1)}`, end = v.length - 1;
  return `<div class="form-box"><svg class="form-line" viewBox="0 0 ${W} ${H}" role="img" aria-label="${T`Form over the last 6 weeks, today ${signed(f.value)}`}"><path class="zero" d="M${P} ${y(0).toFixed(1)}H${W - P}"/>
    <path class="run" d="M${at(0)}${v.slice(1, -1).map((_, i) => `Q${at(i + 1)} ${mid(i + 1)}`).join("")}L${at(end)}"/><circle cx="${x(end)}" cy="${y(v[end]).toFixed(1)}" r="9" style="fill:var(${FORM_DOT[f.state]})"/></svg>
    <div class="form-ax"><span>${T`6 weeks ago`}</span><span>${T`today`}</span></div></div>`;
}
const formCard = f => gaugeCard("Form", formLine(f), FORM_WORD[f.state], f.week_ago == null ? signed(f.value) : T`${signed(f.value)}, a week ago ${signed(f.week_ago)}`, "form-card", "#formChart");
let gaugesKey = "";
function renderGauges(h) {
  const key = JSON.stringify(h);
  if (key === gaugesKey) return;                      // same numbers: do not swing the needles again
  gaugesKey = key;
  const w = h.week, f = h.form, trained = h.days.filter(d => d.level).length, names = [T`Rest`, T`Easy`, T`Moderate`, T`Hard`];
  $("#gauges").innerHTML = gaugeCard(T`Volume this week`, ringsSvg(w.rings), `${w.pct} %`, T`${num(w.done_h)} of ${num(w.total_h)} h`, "", "#volumeChart")
    + (f ? formCard(f) : "")
    + cardLink("#zoneBox", "cal-card", `<h3>${T`Last 12 weeks`}${ic("chev")}</h3><div class="cal" role="img" aria-label="${T`${trained} training days in the last 12 weeks`}">
        ${[T`Mon`, "", T`Wed`, "", T`Fri`, "", T`Sun`].map(d => `<span class="cal-day">${d}</span>`).join("")}${h.days.map(d => `<i class="l${d.level}${d.future ? " future" : ""}" title="${fmtDate(d.date)}: ${names[d.level]}${d.min ? `, ${d.min} min` : ""}"></i>`).join("")}</div>
        <div class="g-value"><b>${trained}</b><span class="muted">${T`training days`}</span></div>
        <div class="cal-key">${[1, 2, 3].map(l => `<span><i class="l${l}"></i>${names[l]} <b>${h.days.filter(d => d.level === l).length}</b></span>`).join("")}</div>`);
}
function renderToday(s) {
  const t = s.today, g = s.goal, rest = t.kind === "rest", det = t.detail || {};
  const facts = rest ? [] : [det.dist, det.dur].filter(x => x && /\d/.test(x));
  const act = t.done ? "" : (canPush(t) ? `<button class="to-watch" onclick="pushWorkout('${t.date}', this, 'todayMsg')">${ic("watch")}${T`Send to watch`}</button>` : "");
  $("#todayBox").innerHTML = `<div class="today-main">
      <div class="today-date">${T`Today, ${t.weekday} ${fmtDateShort(t.date)}`}</div>
      <h1>${esc(shortTitle(t))}</h1>
      ${facts.length || !rest ? `<div class="today-facts">${facts.map(f => `<span>${f}</span>`).join("")}
        ${rest ? "" : `<span class="lvl-t">${lvl(t.intensity)}${cap(tx(t.intensity))}</span>`}</div>` : ""}
      ${det.text ? `<p class="today-text">${cap(det.text)}</p>` : ""}${exercises(det)}
      ${t.second ? `<p class="today-second">${t.second.done ? ic("check") : sportIcon(t.second.sport, t.second.kind)}<span>${t.done && !t.second.done ? T`Still open` : T`Plus`}: <b>${esc(shortTitle(t.second))}</b>${t.second.detail.dur ? `, ${t.second.detail.dur}` : ""}</span></p>${t.second.detail.exercises ? `<details class="today-ex"><summary>${T`Exercises`}</summary><p>${t.second.detail.text}</p>${exercises(t.second.detail)}</details>` : ""}` : ""}
      ${t.note ? `<p class="today-note">${t.note}</p>` : ""}
      <div class="today-actions">${act}${indoorButton(t, "todayMsg", "ghost")}<button class="ghost" onclick="openDayEditor('${t.date}')">${T`Change`}</button></div>
      <div id="todayMsg" class="msg"></div>
    </div>
    ${g && !g.is_default && g.days_left ? `<div class="countdown"><b>${g.days_left}</b><span>${T`days until ${esc(g.name)}`}</span></div>` : ""}`;
}
// the running paces of this week and what moved them
const paceDiff = f => Math.abs(f.faster_s) < 1 ? T`about as fast as four weeks ago` : f.faster_s > 0 ? T`${f.faster_s} s faster than four weeks ago` : T`${-f.faster_s} s slower than four weeks ago`;
const paceLine = f => !f ? "" : `<p class="muted week-sub pace-line">${T`Your paces: easy ${f.used.easy}, tempo ${f.used.tempo} /km`}${f.held ? T`, kept since ${fmtDateShort(f.held)}` : f.available ? `, ${paceDiff(f)}` : ""}. <button class="act-name" onclick="showAna('run')">${T`Why?`}</button></p>`;
let tempoChart = null;
function renderForm(f) {
  $("#formBox").parentElement.classList.toggle("hidden", !f);
  tempoChart?.destroy(); tempoChart = null;
  if (!f) return;
  const sum = f.off ? T`Your form drops at the moment, because you have not run for a while. It comes back about as fast as it went.`
    : Math.abs(f.change) < .7 ? T`Your form is about the same as four weeks ago.` : f.change > 0 ? T`You have become ${num(f.change.toFixed(1))} % fitter in four weeks.` : T`Your form is ${num((-f.change).toFixed(1))} % lower than four weeks ago.`;
  const facts = !f.available ? [] : [
    f.vo2[0] && f.vo2[1] ? [T`VO₂max from Garmin`, `${num(f.vo2[0].toFixed(1))} → <b>${num(f.vo2[1].toFixed(1))}</b>`] : null,
    f.beats === null ? null : [T`Pulse at the same pace`, `<b>${f.beats ? T`${Math.abs(f.beats)} beats ${f.beats < 0 ? T`lower` : T`higher`}` : T`unchanged`}</b>`],
    f.good[0] || f.good[1] ? [T`Sessions with a training effect of 3 or more`, `<b>${f.good[1]}</b> ${T`(usually ${num(f.good[0].toFixed(1))})`}`] : null].filter(Boolean);
  $("#formBox").innerHTML = `${f.available ? `<p>${sum}</p>` : `<p>${T`Your form shows after a few weeks of recorded runs.`}</p>`}
    <table><thead><tr><th></th><th class="num">${T`Four weeks ago`}</th><th class="num">${T`Now`}</th></tr></thead><tbody>
      <tr><td>${T`Easy run`}</td><td class="num">${f.before.easy}</td><td class="num"><b>${f.now.easy}</b> /km</td></tr><tr><td>${T`Tempo run`}</td><td class="num">${f.before.tempo}</td><td class="num"><b>${f.now.tempo}</b> /km</td></tr></tbody></table>
    ${facts.length ? `<h4>${T`What your data show, last four weeks`}</h4><table><tbody>${facts.map(([a, b]) => `<tr><td>${a}</td><td class="num">${b}</td></tr>`).join("")}</tbody></table>` : ""}
    ${f.held ? `<p class="pace-held">${T`Your plan keeps the paces of ${fmtDate(f.held)}: easy ${f.used.easy}, tempo ${f.used.tempo} /km.`}</p>` : ""}
    <button class="ghost sm" onclick="holdPaces(${!f.held})">${f.held ? T`Let the paces follow my form again` : T`Keep my paces as they are`}</button>
    <details class="explain"><summary>${T`How is this calculated?`}</summary><div class="explain-body"><p>${T`Every run counts a little: the VO₂max from Garmin, your pulse at the same pace and your training with its training effect. Heat is taken out. Up to five days without training change nothing. Two weeks cost about 2 %, four weeks about 7 %, half of it if you ride or swim instead. Hard runs show how fast you were on that day, this curve shows what became of it.`}</p><p>${T`Your plan gets new paces every Monday. Tempo runs and intervals of the weeks ahead already become faster step by step, as much as your goal needs and as is realistic. Which sessions you do and when does not depend on this curve.`}</p></div></details>`;
  if (f.values?.length > 4) {
    tempoChart = simpleLine("tempoChart", f.labels.map(fmtDateShort), f.values, SPORT_COLOR.run);
    const o = tempoChart.options; o.scales.y.reverse = true; o.scales.y.ticks.callback = v => fmtPaceS(v); o.scales.y.ticks.stepSize = 5;
    o.plugins.tooltip.callbacks = { title: c => T`Week from ${c[0].label}`, label: c => `${fmtPaceS(c.parsed.y)} /km` }; tempoChart.update();
  }
  $("#tempoChart").parentElement.classList.toggle("hidden", !tempoChart);
}
async function holdPaces(on) { await api("/api/pace-hold", { method: "POST", body: JSON.stringify({ on }) }); await loadDashboard(); loadAnalyse(); }
// what the last nights mean for today. Nothing changes without a click
function renderRecovery(r) {
  const b = (a, text, cls = "ghost") => `<button class="${cls} sm" onclick="answerRecovery('${a}', this)">${text}</button>`;
  const btn = !r ? "" : { ask: b("fine", T`Good`) + b("bad", T`Not good`), offer: b("accept", T`Change today`, "") + b("keep", T`Keep my plan`), done: b("undo", T`Undo`), info: "" }[r.state];
  $("#recoveryBox").innerHTML = !r ? "" : `<div class="hint"><div><p>${r.why.map(esc).join(" ")} ${r.state === "ask" ? `<b>${esc(r.text)}</b>` : esc(r.text)}</p>${btn ? `<div class="hint-btns">${btn}</div>` : ""}</div>${
    r.state === "info" ? `<button class="quiet" title="${T`Hide for today`}" aria-label="${T`Hide for today`}" onclick="answerRecovery('keep', this)">${ic("x")}</button>` : ""}</div>`;
}
async function answerRecovery(answer, btn) {
  $$("#recoveryBox button").forEach(x => x.disabled = true);
  try { renderSuggest(await api("/api/recovery", { method: "POST", body: JSON.stringify({ answer }) })); }
  catch (e) { toast(e.message); $$("#recoveryBox button").forEach(x => x.disabled = false); }
}
// hints can be dismissed for the rest of the week, they come back next Monday
function renderHints(s) {
  const monday = s.week[0].date, hidden = warnHidden(monday);
  const shown = (s.warnings || []).filter(w => !hidden.includes(w));
  const missed = s.missed && !hidden.includes(s.missed) ? s.missed : null;
  $("#hintBox").innerHTML = (missed ? `<div class="hint"><div><p>${esc(missed)}</p><button class="ghost sm" onclick="rebalanceWeek('${monday}')">${T`Reshuffle rest of week`}</button></div>
    <button class="quiet" title="${T`Hide for this week`}" aria-label="${T`Hide this hint for this week`}" onclick="hideWarns('${monday}', lastSuggest.missed)">${ic("x")}</button></div>` : "") + (shown.length ? `<div class="hint"><div>${shown.map(w => `<p>${w}</p>`).join("")}</div>
    <button class="quiet" title="${T`Hide for this week`}" aria-label="${T`Hide this hint for this week`}" onclick="hideWarns('${monday}', ...lastSuggest.warnings)">${ic("x")}</button></div>` : "");
}
function warnHidden(monday) {
  try { return JSON.parse(localStorage.getItem(`hideWarn_${monday}`) || "[]"); } catch { return []; }
}
function hideWarns(monday, ...texts) {
  try { localStorage.setItem(`hideWarn_${monday}`, JSON.stringify([...new Set([...warnHidden(monday), ...texts])])); } catch {}
  renderHints(lastSuggest);
}

// ---------- week ----------
function setWeek(v) { weekView = v; renderWeek(); }
function renderWeek() {
  const s = lastSuggest, cur = weekView === "this" || !s.next_week;
  const days = cur ? s.week : s.next_week, ph = cur ? s.phase : s.next_phase, after = cur ? s.after : s.next_after, monday = days[0].date;
  const item = (icon, title, text, fn) => `<button onclick="this.closest('details').open=false; ${fn}">${ic(icon)}<span>${title}<small>${text}</small></span></button>`;
  $("#weekBox").innerHTML = `<div class="sec-head">
      <div><h2>${cur ? T`This week` : T`Next week`}</h2>${phaseLine(ph, after)}${cur ? paceLine(s.form) + trackLine(s.track) : ""}</div>
      <div class="controls">
        ${s.next_week ? `<div class="seg"><button class="${cur ? "active" : ""}" onclick="setWeek('this')">${T`This`}</button><button class="${cur ? "" : "active"}" onclick="setWeek('next')">${T`Next`}</button></div>` : ""}
        <details class="menu"><summary>${T`Change week`}</summary><div class="menu-pop">
          ${item("watch", T`Send to Garmin`, T`Runs and rides into your Garmin calendar`, `pushWeek('${monday}')`)}
          ${item("sync", T`Reshuffle rest of week`, T`From the day you changed last, earlier days stay`, `rebalanceWeek('${monday}')`)}
          ${cur ? item("x", T`Discard my changes`, T`Back to this week's plan`, `resetWeek('${monday}')`) : ""}
        </div></details>
      </div></div>
    ${cur ? renderFill(s.fill) : ""}
    <div class="week">${days.map(dayCard).join("")}</div>
    <div class="msg" id="weekMsg"></div>`;
}
// phase, week number, recovery week / extra run
function phaseLine(ph, after) {
  if (after) return `<p class="muted week-sub">${T`Recovery after ${esc(after.name)} until ${fmtDateShort(after.until)}`}</p><p class="muted week-why">${after.text}</p>`;
  if (!ph) return "";
  if (ph.focus) return `<p class="muted week-sub">${ph.block ? T`${ph.name}, week ${ph.week_no} of ${ph.total}` + (ph.deload ? T`. Easier week` : "") : ph.name}</p>${ph.why.map(w => `<p class="muted week-why">${w}</p>`).join("")}`;
  return `<p class="muted week-sub">${T`${ph.phase}, week ${ph.week_no} of ${ph.total}`}${ph.deload ? T`. Recovery week` : ""}${ph.ramp_start ? T`. ${ph.runs} runs from now on` : ""}</p>${ph.why.map(w => `<p class="muted week-why">${w}</p>`).join("")}`;
}
function dayCard(d) {
  const rest = d.kind === "rest", det = d.detail || {};
  const meta = rest || d.skipped || d.moved ? "" : [det.dist, det.dur].filter(Boolean).join("<br>");
  let state;
  if (d.check) state = `<span class="d-state ${d.check.ok === true ? "ok" : d.check.ok === false ? "warn" : "plain"}" title="${esc(d.check.text)}">${d.check.ok === true ? ic("check") : ""}${esc(cap(d.check.short))}</span>`;
  else if (d.done) state = `<span class="d-state ok">${ic("check")}${d.moved_from ? T`instead of ${d.moved_from}` : T`Done`}</span>`;
  else if (d.skipped) state = `<span class="d-state plain">${T`Skipped`}</span>`;
  else if (d.moved) state = `<span class="d-state plain">${T`Moved`}</span>`;
  else state = rest ? "<span class=\"d-state\"></span>" : `<span class="d-state plain">${lvl(d.intensity)}</span>`;
  return `<button class="day ${d.is_today ? "today-col" : ""} ${rest ? "rest" : ""} ${d.skipped || d.moved ? "skipped" : ""}" onclick="openDayEditor('${d.date}')">
      <span class="d-date"><b>${d.is_today ? T`Today` : d.day}</b> ${fmtDateShort(d.date)}${d.edited ? `<span title="${T`changed by you`}" style="margin-left:auto">${ic("edit")}</span>` : ""}</span>
      <span class="d-ic">${d.before ? "" : sportIcon(d.sport, d.kind)}</span>
      <span class="d-title">${esc(shortTitle(d))}</span>
      <span class="d-meta">${meta}</span>${state}${secondRow(d.second)}</button>`;
}

// second session of the day, with its own state
function secondRow(x) {
  if (!x) return "";
  const warn = x.check && x.check.ok === false;
  return `<span class="d-second ${x.done ? (warn ? "warn" : "ok") : ""} ${x.skipped ? "skipped" : ""}" title="${esc(x.check?.text || x.detail.text || "")}">${x.done && !warn ? ic("check") : sportIcon(x.sport, x.kind)}<span><b>${esc(shortTitle(x))}</b> ${warn ? esc(x.check.short) : x.detail.dur || ""}</span></span>`;
}

const SESSION_MENU = {
  run: [
    { kind: "easy", title: "Easy run", intensity: "easy" },
    { kind: "long", title: "Long run", intensity: "moderate" },
    { kind: "quality", title: "Intervals (VO₂max)", intensity: "hard" },
    { kind: "quality", title: "Tempo / threshold run", intensity: "hard" },
    { kind: "recovery", title: "Recovery run", intensity: "easy" },
  ],
  bike: [
    { kind: "endurance", title: "Endurance (zone 2)", intensity: "easy" },
    { kind: "long", title: "Long ride", intensity: "moderate" },
    { kind: "quality", title: "Sweet spot / threshold", intensity: "hard" },
    { kind: "quality", title: "VO₂max intervals", intensity: "hard" },
  ],
  swim: [
    { kind: "easy", title: "Easy swim", intensity: "easy" },
    { kind: "quality", title: "Swim intervals", intensity: "hard" },
  ],
  strength: [
    { kind: "strength", title: "Full-body strength", intensity: "moderate" },
    { kind: "strength", title: "Core strength", intensity: "easy" },
  ],
};
const SECOND_MENU = [["strength", 0], ["strength", 1], ["run", 0], ["bike", 0], ["swim", 0]].map(([sp, i]) => ({ sport: sp, ...SESSION_MENU[sp][i] }));
const findDay = date => [...(lastSuggest?.week || []), ...(lastSuggest?.next_week || [])].find(x => x.date === date);
function openDayEditor(date) {
  const d = findDay(date), det = d?.detail || {};
  const opt = (sp, o) => `<button onclick='applyOverride("${date}",${JSON.stringify({ sport: sp, ...o })})'>${sportIcon(sp, o.kind)}${tx(o.title)}${o.kind === "rest" ? "" : lvl(o.intensity)}</button>`;
  let html = `<div class="muted">${d ? d.day + " " : ""}${fmtDate(date)}</div><h2>${d ? esc(shortTitle(d)) : T`Day`}</h2>`;
  if (d) {
    const facts = d.kind === "rest" ? "" : [det.dist, det.dur].filter(Boolean).join(", ");
    html += `<p class="day-now">${facts ? `<b>${facts}</b><br>` : ""}${cap(det.text || "")}</p>${exercises(det)}`;
    if (d.check) html += `<p class="day-now muted">${esc(d.check.text)}</p>`;
  }
  if (canPush(d)) html += `<button class="wide-btn to-watch" onclick="pushWorkout('${date}', this, 'pushMsg')">${ic("watch")}${T`Send to watch`}</button>`;
  html += `${indoorButton(d, "pushMsg", "ghost wide-btn")}<div id="pushMsg" class="msg"></div>`;
  if (d && !d.past && !d.done && d.kind !== "rest" && d.sport !== "strength") {
    html += `<h3>${T`Adjust the duration`}</h3><div class="scale-row">
        <button class="ghost" onclick='adjust("${date}",{target_min:40})'>${T`under 45 min`}</button>
        <button class="ghost" onclick='adjust("${date}",{target_min:55})'>${T`under 1 h`}</button>
        <button class="ghost" onclick='adjust("${date}",{scale:1})'>${T`normal`}</button>
        <button class="ghost" onclick='adjust("${date}",{scale:1.3})'>${T`longer`}</button></div><div id="durMsg" class="msg" role="status"></div>`;
  }
  if (d && (d.second || !d.past)) {
    const x = d.second, set = (o, inner) => `<button onclick='setSecond("${date}",${JSON.stringify(o)})'>${inner}</button>`;
    html += `<h3>${T`Second session`}</h3>${x ? `<p class="day-now"><b>${esc(shortTitle(x))}</b>${x.detail.dur ? `, ${x.detail.dur}` : ""}<br>${esc(x.check?.text || x.detail.text || "")}</p>${exercises(x.detail)}` : ""}`;
    if (!d.past && !x?.done) html += `<div class="opts">${SECOND_MENU.filter(o => o.sport !== d.sport && tx(o.title) !== x?.title)
      .map(o => set(o, sportIcon(o.sport, o.kind) + tx(o.title) + lvl(o.intensity))).join("")}${x ? set({ kind: "none" }, ic("x") + T`No second session`) : ""}</div>`;
  }
  html += `<h3>${T`Instead`}</h3><div class="opts">${opt("run", { kind: "rest", title: "Rest day / break", intensity: "easy" })}
    ${["run", "bike", "swim", "strength"].map(sp => SESSION_MENU[sp].map(o => opt(sp, o)).join("")).join("")}</div>
    ${d?.edited || d?.second?.edited ? `<button class="ghost wide-btn" onclick="resetOverride('${date}')">${T`Back to the plan`}</button>` : ""}`;
  $("#dayModalContent").innerHTML = html;
  $("#dayModal").classList.remove("hidden");
  $("#dayModal .modal-card").scrollTop = 0;
}
async function pushWorkout(date, btn, msgId) {
  const msg = $("#" + msgId);
  btn.disabled = true; msg.className = "msg"; msg.textContent = T`Sending …`;
  try {
    const r = await api("/api/workout/push", { method: "POST", body: JSON.stringify({ date }) });
    msg.className = "msg ok"; msg.textContent = r.scheduled
      ? T`“${r.name}” is in your Garmin calendar for ${fmtDateShort(date)}. It reaches the watch with the next sync.`
      : T`“${r.name}” is uploaded but has no date. Set one in Garmin Connect.`;
  } catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
  finally { btn.disabled = false; }
}
async function applyOverride(date, o) {
  lastAnchorDate = date;
  const r = await api("/api/plan/override", { method: "POST", body: JSON.stringify({ date, ...o }) });
  $("#dayModal").classList.add("hidden");
  renderSuggest(r);
}
async function setSecond(date, o) {
  lastAnchorDate = date;
  const r = await api("/api/plan/second", { method: "POST", body: JSON.stringify({ date, ...o }) });
  $("#dayModal").classList.add("hidden");
  renderSuggest(r);
}
// how = { target_min } or { scale }. The window stays open and shows the new session
async function adjust(date, how) {
  const d = findDay(date);
  if (!d) return;
  lastAnchorDate = date;
  try {
    const { sport, kind, title, intensity } = d;
    renderSuggest(await api("/api/plan/override", { method: "POST", body: JSON.stringify({ date, sport, kind, title, intensity, ...how }) }));
  } catch (e) { const m = $("#durMsg"); m.className = "msg err"; m.textContent = e.message; return; }
  openDayEditor(date);
  const m = $("#durMsg"), dur = findDay(date).detail.dur;
  m.className = "msg ok"; m.textContent = dur === d.detail.dur ? T`No change, the session takes ${dur}.` : T`The session now takes ${dur}.`;
}
async function rebalanceWeek(weekMonday) {
  const r = await api("/api/plan/rebalance", { method: "POST", body: JSON.stringify({ week_monday: weekMonday, anchor_date: lastAnchorDate }) });
  renderSuggest(r);
}
async function pushWeek(monday) {
  const msg = $("#weekMsg");
  msg.className = "msg"; msg.textContent = T`Sending to Garmin …`;
  try {
    const r = await api("/api/workout/push-week", { method: "POST", body: JSON.stringify({ week_monday: monday }) });
    let t = r.sent.length
      ? T`In your Garmin calendar: ${r.sent.map(x => `${x.day} ${x.title}`).join(", ")}.`
      : T`There is no run or ride left in this week.`;
    if (r.removed.length) t += T` Old entries removed: ${r.removed.join(", ")}.`;
    if (r.errors.length) t += T` Did not work: ${r.errors.map(e => e.day).join(", ")}.`;
    msg.className = "msg " + (r.errors.length ? "err" : "ok"); msg.textContent = t;
  } catch (e) { msg.className = "msg err"; msg.textContent = e.message; }
}
async function resetWeek(weekMonday) {
  const r = await api("/api/plan/reset-week", { method: "POST", body: JSON.stringify({ week_monday: weekMonday }) });
  renderSuggest(r);
}
async function resetOverride(date) {
  const r = await api(`/api/plan/override/${date}`, { method: "DELETE" });
  $("#dayModal").classList.add("hidden");
  renderSuggest(r);
}
$("#dayModalClose").onclick = () => $("#dayModal").classList.add("hidden");
$("#dayModal").onclick = e => { if (e.target.id === "dayModal") $("#dayModal").classList.add("hidden"); };
document.addEventListener("keydown", e => { if (e.key === "Escape") { $("#dayModal").classList.add("hidden"); if (!$("#detailModal").classList.contains("hidden")) $("#modalClose").onclick(); } });
$$(".modal").forEach(m => {
  let back = null;
  new MutationObserver(() => {
    const open = !m.classList.contains("hidden");
    if (open === !!back) return;
    $$("main, .top").forEach(x => { x.inert = open; });
    if (!open) { back(); back = null; return; }
    const from = document.activeElement, call = from?.closest("[onclick]")?.getAttribute("onclick");
    back = () => { const el = from?.isConnected ? from : [...document.querySelectorAll("[onclick]")].find(x => x.getAttribute("onclick") === call); el?.focus({ preventScroll: true }); };
    m.querySelector(".modal-close").focus();
  }).observe(m, { attributes: true, attributeFilter: ["class"] });
});
document.addEventListener("click", e => $$("details.menu[open]").forEach(m => { if (!m.contains(e.target)) m.open = false; }));

// ---------- stats + activities ----------
const stat = (k, v, sub = "", icon = "") => `<div class="stat"><div class="k">${icon}${k}</div><div class="v">${v}</div><div class="s">${sub}</div></div>`;
const signed = n => (n > 0 ? "+" : n < 0 ? "−" : "") + num(Math.abs(n));
function renderCards(s) {
  const cards = [
    stat(T`Per week`, `${num(s.weekly_hours)} <small>h</small>`, T`${num(s.weekly_km)} km running and cycling`),
    stat(T`Running`, `${num(s.run.km)} <small>km</small>`, T`${s.run.count}×, longest ${num(s.run.longest_km)} km`, sportIcon("run")),
    stat(T`Cycling`, `${num(s.bike.km)} <small>km</small>`, T`${s.bike.count}×, longest ride ${num(s.bike.longest_km)} km`, sportIcon("bike")),
  ];
  if (s.swim.count) cards.push(stat(T`Swimming`, `${num((s.swim.meters / 1000).toFixed(1))} <small>km</small>`, `${s.swim.count}×`, sportIcon("swim")));
  $("#statCards").innerHTML = cards.join("");
}

const ACT_VAL = { date: a => a.start_time || "", sport: a => a.sport || "", name: a => (a.name || "").toLowerCase(),
  dist: a => a.distance_m || 0, dur: a => a.duration_s || 0, hr: a => a.avg_hr || 0, pace: a => actFilter === "bike" ? -(a.power_w || 0) : paceSecPerKm(a) ?? 1e9 };
// rides: watts (speed only if the ride was recorded without power), everything else: pace
const effortStr = a => a.sport === "bike" && a.power_w ? `${a.power_w} W` : paceStr(a) === "–" ? "" : num(paceStr(a));
function renderActs() {
  const cutoff = new Date(Date.now() - dashWeeks * 7 * 864e5).toISOString().slice(0, 10);
  let list = allActs.filter(a => (actFilter === "all" || a.sport === actFilter) && (a.start_time || "").slice(0, 10) >= cutoff);
  list = list.slice().sort((x, y) => {
    const vx = ACT_VAL[actSort](x), vy = ACT_VAL[actSort](y);
    const cmp = typeof vx === "string" ? vx.localeCompare(vy) : vx - vy;
    return cmp * actDir;
  });
  const total = list.length;
  list = list.slice(0, actAll ? 50 : 10);
  $("#actMore").textContent = total > 10 ? (actAll ? T`Show less` : T`Show ${Math.min(total, 50)}`) : "";
  $("#actMore").classList.toggle("hidden", total <= 10);
  $("#actPace").textContent = { all: T`Pace / watts`, bike: T`Watts (NP)` }[actFilter] || T`Pace`;
  const tb = $("#actTable tbody");
  tb.innerHTML = list.length ? list.map(a => `<tr onclick="openDetail(${a.id})">
    <td>${fmtDateShort(a.start_time)}<span class="wide">${I18N.lang === "de" ? "" : " "}${String(a.start_time).slice(0, 4)}</span></td>
    <td><button class="act-name" title="${TYPE_LABEL[a.type_key] || SPORT_LABEL[a.sport] || a.sport}">${sportIcon(a.sport)}<span>${esc(a.name) || TYPE_LABEL[a.type_key] || SPORT_LABEL[a.sport]}</span></button></td>
    <td class="num">${a.distance_m > 50 ? num((a.distance_m / 1000).toFixed(1)) : ""}</td>
    <td class="num">${fmtHMS(a.duration_s)}</td>
    <td class="num wide">${effortStr(a)}</td>
    <td class="num wide">${a.avg_hr ? Math.round(a.avg_hr) : ""}</td></tr>`).join("") : `<tr><td colspan="6" class="muted">${T`No activities in this period.`}</td></tr>`;
  $$("#actTable th.sortable").forEach(th => th.setAttribute("aria-sort", th.dataset.key === actSort ? (actDir < 0 ? "descending" : "ascending") : "none"));
}
$("#actMore").onclick = () => { actAll = !actAll; renderActs(); };
segInit("#actSport", "s", v => { actFilter = v; renderActs(); });
$$("#actTable th.sortable").forEach(th => th.onclick = () => {
  const k = th.dataset.key;
  if (actSort === k) actDir *= -1;
  else { actSort = k; actDir = (k === "name" || k === "pace") ? 1 : -1; }
  renderActs();
});

// ---------- analysis ----------
async function loadAnalyse() {
  const view = anaView;
  $$(".ana").forEach(x => x.classList.toggle("hidden", x.dataset.ana !== view));
  if (view === "overview") return renderOverview(await api("/api/overview"));
  try { await needChart(); } catch (e) { toast(e.message); return; }
  const get = (...urls) => Promise.all(urls.map(u => api(u)));
  if (view === "run") { const [r, g] = await get("/api/run-analysis", "/api/gear"); renderGear("#shoeBox", g.filter(x => x.type === "shoes")); renderVo2(r.vo2); renderRoad(r.road); renderForm(r.form); renderPace(r.pace); renderLongRuns(r.long); renderCompare(r.compare); renderHeat(r.heat); }
  else if (view === "bike") { const [b, c, g] = await get("/api/bike", "/api/power-curve", "/api/gear"); renderGear("#bikeGearBox", g.filter(x => x.type === "bike")); renderBike(b); renderCurve(c); }
  else if (view === "load") {
    const [f, ins, vol] = await get("/api/form", "/api/insights", `/api/weekly?sport=${volSport}&weeks=${wcfg.weeks}&metric=${wcfg.metric}`);
    renderFormChart(f); renderZones(ins.zones); renderVolume(vol);
    if (loadPart) { $(loadPart).closest(".panel, .stats").scrollIntoView({ block: "start" }); loadPart = null; }
  } else if (view === "nights") renderNights(await api("/api/nights"));
  else { const [pred, bests] = await get("/api/predictions?sport=run", "/api/bests?sport=run"); renderPredictions(pred); renderBests(bests); }
}
// shoes and bikes as entered in Garmin Connect; without any the panel stays away
function renderGear(box, list) {
  $(box).parentElement.classList.toggle("hidden", !list.length);
  $(box).innerHTML = `<div class="rows">${list.map(g => {
    const about = [g.model ? esc(g.model) : "", g.type === "shoes" ? T`${g.count} runs` : T`${g.count} rides`, g.last ? T`last used ${fmtDate(g.last)}` : "", g.pace ? T`average ${g.pace} /km` : ""].filter(Boolean).join(", ");
    const left = !g.active ? T`Retired` : !g.max_km ? "" : g.left_km <= 0 ? T`Over your limit of ${num(g.max_km)} km`
      : T`${g.left_km} km left` + (g.weeks_left ? T`, about ${g.weeks_left} weeks` : "");
    return `<div class="row gear ${g.active ? "" : "past"}"><span class="grow"><b>${esc(g.name)}</b><br><span class="muted">${about}</span></span>
      <span class="gear-km"><b>${num(Math.round(g.km))}${g.max_km ? T` <small>of ${num(g.max_km)} km</small>` : " <small>km</small>"}</b>
        ${g.max_km ? `<i><u class="${g.active && g.pct >= 90 ? "warn" : ""}" style="width:${Math.min(100, g.pct)}%"></u></i>` : ""}${left ? `<span class="muted">${left}</span>` : ""}</span></div>`; }).join("")}</div>`;
}
function showAna(v) { openPage($(`#anaView [data-v=${v}]`).pathname); scrollTo({ top: 0 }); }
const DIR = { up: T`better`, down: T`worse`, flat: T`unchanged` };
function renderOverview(o) {
  $("#ovCards").innerHTML = o.cards.map(c => `<button class="ov-card" onclick="showAna('${c.view}')"><span class="ov-k">${c.title}</span>
      <span class="ov-h ${c.dir}"><i role="img" aria-label="${DIR[c.dir]}">${ic("arrow")}</i>${c.head}</span><span class="ov-t">${c.text}</span></button>`).join("")
    || `<div class="panel"><p class="muted">${T`Not enough data yet. After a few weeks of training you will see here what is getting better and what is getting worse.`}</p></div>`;
  $("#ovFocus").innerHTML = o.focus ? `<div class="panel ov-focus"><h3>${T`What to look out for`}</h3><p>${o.focus}</p></div>` : "";
  $("#ovFigures").innerHTML = o.figures.map(f => f.id === "form" ? formCard(f) : gaugeCard(f.k, arcSvg(f.id, f.x, f.v, f.k), f.word, f.s, f.id)).join("");
  $("#ovFigures").classList.toggle("hidden", !o.figures.length);
}
$("#loadWeatherBtn").onclick = async () => {
  const btn = $("#loadWeatherBtn"), msg = $("#weatherMsg"); btn.disabled = true;
  msg.textContent = T`Loading temperatures, this can take a while …`;
  try {
    const r = await api("/api/weather/sync", { method: "POST", body: JSON.stringify({ sport: "run", days: 0, limit: 150 }) });
    msg.textContent = T`${r.total} runs with temperature, ${r.fetched} of them new.` + (r.remaining ? T` ${r.remaining} are still missing, load again to get them.` : "");
    loadAnalyse();
  } catch (e) { msg.textContent = e.message; }
  finally { btn.disabled = false; }
};
function renderHeat(h) {
  const box = $("#heatBox");
  if (!h || !h.available) { box.innerHTML = `<p class="muted">${T`This needs runs with temperature data.`}</p>`; return; }
  box.innerHTML = `<table><thead><tr><th>${T`Temperature`}</th><th class="num">${T`Pace`}</th><th class="num">${T`Avg pulse`}</th><th class="num">${T`Runs`}</th></tr></thead><tbody>
    ${h.bands.map(b => `<tr><td>${b.label}</td><td class="num"><b>${fmtPaceS(b.pace_s)}</b> /km</td><td class="num">${b.hr ? Math.round(b.hr) : ""}</td><td class="num">${b.count}</td></tr>`).join("")}</tbody></table>
    ${h.verdict ? `<p style="margin-top:12px">${h.verdict}</p>` : ""}`;
}

const AX = { get color() { return css("--muted"); } }, GRID = { get color() { return css("--grid"); } }, NOBORDER = { display: false };
const lineScales = (n = 8) => ({ x: { ticks: { ...AX, autoSkip: true, maxTicksLimit: n, maxRotation: 0 }, grid: { display: false }, border: NOBORDER }, y: { ticks: { ...AX, maxTicksLimit: 5 }, grid: { ...GRID }, border: NOBORDER } });
const simpleLine = (id, labels, data, color) => new Chart($("#" + id), { type: "line",
  data: { labels, datasets: [{ data, borderColor: color, borderWidth: 2, tension: .25, spanGaps: true, cubicInterpolationMode: "monotone", pointRadius: 2.5, pointBackgroundColor: color, pointHoverRadius: 5 }] },
  options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { display: false } }, scales: lineScales() } });
// intensity ramp Z1..Z5: one hue, light → dark
const ZC = [1, 2, 3, 4, 5].map(i => `var(--z${i})`);

let bikePowerChart, curveChart, fitChart;
function renderCurve(c) {
  curveChart?.destroy(); curveChart = null;
  $("#curveChart").parentElement.classList.toggle("hidden", !c.available);
  if (!c.available) { $("#curveBox").innerHTML = `<p class="muted">${T`This needs rides with a power meter from the last 90 days.`}</p>`; return; }
  const ds = (label, data, color, w) => ({ label, data, borderColor: color, backgroundColor: color, borderWidth: w, pointRadius: 4 });
  const opt = lineScales(); Object.assign(opt.y, { type: "logarithmic", min: 100, max: 1600 });   // sprint and hour in one picture
  opt.y.ticks = { ...AX, autoSkip: false, callback: v => [100, 200, 400, 800, 1600].includes(v) ? v : null }; opt.y.afterBuildTicks = a => { a.ticks = [100, 200, 400, 800].map(value => ({ value })); };
  const all = [...c.now, ...c.before].filter(Boolean); opt.y.max = Math.max(...all) * 1.15; opt.y.min = Math.min(100, ...all);
  curveChart = new Chart($("#curveChart"), { type: "line", data: { labels: c.labels, datasets: [ds(T`Last 90 days`, c.now, SPORT_COLOR.bike, 3), ds(T`90 days before`, c.before, css("--other"), 2)] },
    options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { align: "start" }, tooltip: { callbacks: { label: x => `${x.dataset.label}: ${x.parsed.y} W` } } }, scales: opt } });
  const w = v => v ? `${v} W` : "–";
  $("#curveBox").innerHTML = `<table><thead><tr><th>${T`Duration`}</th><th class="num">${T`Last 90 days`}</th><th class="num">${T`Before`}</th><th class="num">${T`A year ago`}</th></tr></thead><tbody>
    ${c.labels.map((l, i) => `<tr><td>${l}</td><td class="num"><b>${w(c.now[i])}</b></td><td class="num">${w(c.before[i])}</td><td class="num muted">${w(c.year[i])}</td></tr>`).join("")}</tbody></table>
    <p class="muted" style="margin-top:12px">${T`These are the best values from normal rides. Without a hard effort of exactly this length, the value is lower than what you could do.`}</p>`;
}
function renderBike(b) {
  $("#ftpInput").value = b.ftp || "";
  const st = b.stats;
  renderFtp(b.ftp_trend);
  $("#bikeStats").innerHTML = [
    stat("FTP", `${b.ftp || "–"} <small>W</small>`, T`Threshold power`),
    stat(T`Total`, `${st.km} <small>km</small>`, T`${st.count} rides, ${st.hours} h`),
    stat(T`Longest ride`, `${num(st.longest_km)} <small>km</small>`, T`up to ${st.elevation} m of climbing`),
    stat(T`Best power`, `${st.best_power || "–"} <small>W</small>`, T`NP of one ride`),
  ].join("");
  $("#bikeZones").innerHTML = b.zones.length ? `<table><tbody>${b.zones.map(z => `<tr><td>${z.name}</td><td class="num"><b>${z.lo}–${z.hi}</b> W</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">${T`Enter your FTP above to see the zones here.`}</p>`;
  $("#blockBox").innerHTML = b.blocks.length ? `<table><thead><tr><th>${T`Ride`}</th><th class="num">${T`Power`}</th><th class="num">${T`Pulse`}</th><th class="num">${T`Duration`}</th></tr></thead><tbody>
    ${b.blocks.map(x => `<tr><td><button class="act-name" onclick="openDetail(${x.id})">${fmtDate(x.date)}</button></td><td class="num"><b>${x.watts}</b> W</td><td class="num">${x.hr}</td><td class="num">${x.min} min</td></tr>`).join("")}</tbody></table>
    <p class="muted" style="margin-top:12px">${T`The same watts with a lower pulse mean that you are fitter. Single rides differ by several beats, so your plan still goes by your FTP only.`}</p>`
    : `<p class="muted">${T`This needs steady blocks of five minutes or more near your threshold.`}</p>`;
  bikePowerChart?.destroy();
  bikePowerChart = simpleLine("bikePowerChart", b.labels, b.power, SPORT_COLOR.bike);
}
const setFtp = async v => { await api("/api/ftp", { method: "POST", body: JSON.stringify({ value: v }) }); loadAnalyse(); loadDashboard(); };
$("#ftpSave").onclick = () => setFtp(parseInt($("#ftpInput").value) || null);
$("#ftpReset").onclick = () => setFtp(null);

let curWv = null;
function renderVolume(wv) {
  curWv = wv;
  volumeChart?.destroy();
  $("#volumeDetail").innerHTML = "";
  const used = wv.series.filter(s => s.data.some(x => x > 0));
  const datasets = used.map(s => ({ label: s.label, data: s.data, backgroundColor: SPORT_COLOR[s.sport] || SPORT_COLOR.other,
    stack: "v", borderRadius: 3, borderColor: css("--panel") || css("--sc-surface"), borderWidth: { top: 2 }, maxBarThickness: 44 }));
  const sc2 = lineScales(14); sc2.x.stacked = sc2.y.stacked = true; sc2.y.beginAtZero = true;
  volumeChart = new Chart($("#volumeChart"), { type: "bar", data: { labels: wv.labels, datasets },
    options: { onClick: (e, els, ch) => { const hit = ch.getElementsAtEventForMode(e, "index", { intersect: false }, true); if (hit.length) showWeekDetail(hit[0].index); },
      interaction: { intersect: false, mode: "index" },
      plugins: { legend: { display: datasets.length > 1, align: "start" },
        tooltip: { filter: c => c.parsed.y > 0, callbacks: { label: c => `${c.dataset.label}: ${num(c.parsed.y)} ${wv.unit}` } } }, scales: sc2 } });
}
const zoneBar = (pct, click) => `<div class="zonebar">${pct.map((p, i) => p > 0 ? `<button class="z${i}" ${click ? `onclick="showZoneActivities(${i})"` : "tabindex=-1"} title="Zone ${i + 1}: ${p} %" style="width:${p}%;background:${ZC[i]}">${p >= 7 ? "Z" + (i + 1) : ""}</button>` : "").join("")}</div>`;
const zoneTrio = (a, b, c) => `<div class="trio"><span><b>${a} %</b> ${T`easy (Z1–2)`}</span><span><b>${b} %</b> ${T`moderate (Z3)`}</span><span><b>${c} %</b> ${T`hard (Z4–5)`}</span></div>`;
async function showWeekDetail(index) {
  const start = curWv && curWv.week_starts[index];
  if (!start) return;
  const box = $("#volumeDetail");
  const d = await api(`/api/week-detail?start=${start}`);
  box.innerHTML = `<div class="week-detail-box"><div class="wdh"><h3>${T`Week from ${fmtDate(start)}`}</h3>
      <button class="quiet icon-only" aria-label="${T`Close`}" onclick="document.getElementById('volumeDetail').innerHTML=''">${ic("x")}</button></div>
    <p class="muted">${T`${d.count} sessions, ${num(d.hours)} h, ${num(d.km)} km`}</p>
    <div class="rows">${d.activities.map(a => `<button class="row" onclick="openDetail(${a.id})">${sportIcon(a.sport)}<span class="grow">${esc(a.name || SPORT_LABEL[a.sport])}<br><span class="muted">${fmtDateShort(a.date)}${a.avg_hr ? T`, avg pulse ${Math.round(a.avg_hr)}` : ""}</span></span>
      <span class="num">${a.km ? num(a.km) + " km<br>" : ""}<span class="muted">${fmtHMS(a.duration_s)}</span></span></button>`).join("") || `<p class="muted">${T`No activities.`}</p>`}</div>
    ${d.has_zones ? zoneBar(d.zone_pct) + zoneTrio(d.zone_pct[0] + d.zone_pct[1], d.zone_pct[2], d.zone_pct[3] + d.zone_pct[4]) : ""}</div>`;
}
segInit("#volSport", "s", v => { volSport = v; loadAnalyse(); });
segInit("#metricToggle", "metric", v => { wcfg.metric = v; if (activeTab === "analyse") loadAnalyse(); });
$("#horizon").onchange = e => { wcfg.weeks = +e.target.value; loadAnalyse(); };

const FORM_EXPLAIN = `<details class="explain"><summary>${T`What do the values mean?`}</summary><div class="explain-body">
  <p>${T`Every session creates a training load (Garmin Training Load, otherwise duration times intensity).`}</p>
  <p>${T`<b>Fitness</b> is your average load over 42 days and changes slowly. <b>Fatigue</b> is the average over 7 days.`}</p>
  <p>${T`<b>Form</b> is fitness minus fatigue. Before a race it should be positive, while building up −10 to −25 is normal.`}</p></div></details>`;
// named areas behind the curve, so a value explains itself (limits as in form_curve)
const FORM_BANDS = [[8, Infinity, "--form-fresh", T`Fresh`], [-10, 8, "--form-even", T`Balanced`], [-25, -10, "--form-build", T`Building up`], [-Infinity, -25, "--form-tired", T`Very tired`]];
const formBands = { id: "formBands", beforeDatasetsDraw({ ctx, chartArea: a, scales: { y } }) {
  ctx.save();
  FORM_BANDS.forEach(([lo, hi, fill]) => {
    const top = Math.max(a.top, y.getPixelForValue(Math.min(hi, y.max))), bot = Math.min(a.bottom, y.getPixelForValue(Math.max(lo, y.min)));
    if (bot - top < 1) return;
    ctx.fillStyle = css(fill); ctx.fillRect(a.left, top, a.width, bot - top);
  });
  ctx.restore();
}, afterDatasetsDraw({ ctx, chartArea: a, scales: { y } }) {      // names on top of the curve, on their own ground
  ctx.save(); ctx.font = "600 12px Archivo, system-ui, sans-serif"; ctx.textBaseline = "top";
  FORM_BANDS.forEach(([lo, hi, fill, name]) => {
    const top = Math.max(a.top, y.getPixelForValue(Math.min(hi, y.max))), bot = Math.min(a.bottom, y.getPixelForValue(Math.max(lo, y.min)));
    if (bot - top < 20) return;
    ctx.fillStyle = css(fill); ctx.fillRect(a.left + 2, top + 2, ctx.measureText(name).width + 12, 17);
    ctx.fillStyle = css("--muted"); ctx.fillText(name, a.left + 8, top + 5);
  });
  ctx.restore();
} };
function renderFormChart(f) {
  formChart?.destroy(); fitChart?.destroy(); formChart = fitChart = null;
  if (!f.available) { $("#formLegend").innerHTML = `<p class="muted">${T`Not enough data yet.`}</p>`; $("#formStats").innerHTML = ""; return; }
  $("#formStats").innerHTML = stat("Form", signed(f.form), f.message) + stat("Fitness", num(f.fitness), T`Average over 42 days`) + stat(T`Fatigue`, num(f.fatigue), T`Average over 7 days`);
  const line = (id, data, color, name, extra = {}, plugins = []) => { const sc2 = lineScales(10); Object.assign(sc2.y, extra);
    return new Chart($(id), { type: "line", plugins, data: { labels: f.labels.map(fmtDateShort), datasets: [{ label: name, data, borderColor: color, borderWidth: 2.5, tension: .3, pointRadius: 0, pointHoverRadius: 5, pointBackgroundColor: color }] },
      options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${name}: ${num(c.parsed.y)}` } } }, scales: sc2 } }); };
  formChart = line("#formChart", f.tsb, css("--sc-ink"), "Form", { grid: { display: false }, suggestedMin: -30, suggestedMax: 15 }, [formBands]);
  const two = (label, data, color) => ({ label, data, borderColor: color, backgroundColor: color, borderWidth: 2.5, tension: .3, pointRadius: 0, pointHoverRadius: 5 });
  const sc3 = lineScales(10); sc3.y.beginAtZero = true;
  fitChart = new Chart($("#fitChart"), { type: "line", data: { labels: f.labels.map(fmtDateShort), datasets: [two(T`Fitness (42 days)`, f.ctl, SPORT_COLOR.run), two(T`Fatigue (7 days)`, f.atl, css("--fatigue"))] },
    options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { align: "start" }, tooltip: { callbacks: { label: c => `${c.dataset.label}: ${num(c.parsed.y)}` } } }, scales: sc3 } });
  $("#formLegend").innerHTML = FORM_EXPLAIN;
}
// an axis with real days and a label at the first of a month
function monthAxis(from, today) {
  const span = today - from, step = span < 250 ? 1 : span < 500 ? 2 : span < 1100 ? 4 : 12;
  return { type: "linear", min: from, max: today + 2, grid: { display: false }, border: NOBORDER, ticks: { ...AX, maxRotation: 0, autoSkip: false, callback: n => { const d = dayIso(n); return `${d.slice(5, 7)}/${d.slice(2, 4)}`; } },
    afterBuildTicks: ax => { const t = [], d = new Date(dayIso(from) + "T00:00Z"); d.setUTCDate(1); d.setUTCMonth(d.getUTCMonth() + 1); while (d.getUTCMonth() % step) d.setUTCMonth(d.getUTCMonth() + 1);
      for (; dayNo(d.toISOString().slice(0, 10)) <= today; d.setUTCMonth(d.getUTCMonth() + step)) t.push({ value: dayNo(d.toISOString().slice(0, 10)) }); ax.ticks = t; } };
}
const areaFill = col => ({ chart: { ctx, chartArea: a } }) => { if (!a) return "transparent"; const h = ctx.createLinearGradient(0, a.top, 0, a.bottom); h.addColorStop(0, col + "40"); h.addColorStop(1, col + "00"); return h; };
const vo2Stat = (k, val, sub) => `<div><span class="muted">${k}</span><b>${val}</b><span class="muted">${sub}</span></div>`;
let vo2Chart, vo2Data, vo2Months = 12;
segInit("#vo2Range", "m", m => { vo2Months = +m; renderVo2(vo2Data); });
const dayNo = iso => Math.round(Date.parse(iso + "T00:00Z") / 864e5), dayIso = n => new Date(n * 864e5).toISOString().slice(0, 10);
const goalLine = { id: "goalLine", afterDatasetsDraw({ ctx, chartArea: a, scales: { y } }, _, o) {
  if (!o.value) return;
  const py = y.getPixelForValue(o.value);
  ctx.save(); ctx.strokeStyle = ctx.fillStyle = css("--accent-text"); ctx.lineWidth = 1.5; ctx.setLineDash([6, 5]);
  ctx.beginPath(); ctx.moveTo(a.left, py); ctx.lineTo(a.right, py); ctx.stroke();
  ctx.font = "600 12px Archivo, system-ui, sans-serif"; ctx.textBaseline = "bottom"; ctx.fillText(o.text, a.left + 4, py - 4); ctx.restore();
} };
function renderVo2(v) {
  vo2Data = v; vo2Chart?.destroy(); vo2Chart = null;
  $("#vo2Chart").parentElement.classList.toggle("hidden", !v.available); $("#vo2Range").classList.toggle("hidden", !v.available);
  if (!v.available) { $("#vo2Stats").innerHTML = ""; $("#vo2Note").innerHTML = `<p class="muted">${T`Garmin has not delivered a value yet. It comes after a few runs with pulse and GPS.`}</p>`; return; }
  const today = dayNo(new Date().toISOString().slice(0, 10)), g = v.goal, one = x => num(x.toFixed(1));
  let from = vo2Months ? today - Math.round(vo2Months * 30.44) : dayNo(v.points[0][0]);
  const pts = v.points.map(([d, y]) => ({ x: dayNo(d), y })).filter(p => p.x >= from);
  const st = vo2Stat;
  $("#vo2Stats").innerHTML = st(T`Now`, one(v.now), fmtDate(v.date)) + st(T`Highest value in 12 months`, one(v.best.value), fmtDate(v.best.date))
    + (v.year_ago ? st(T`A year ago`, one(v.year_ago), T`today ${signed(+(v.now - v.year_ago).toFixed(1))}`) : "") + (g ? st(T`Needed for ${g.time}`, one(g.needs), v.now >= g.needs ? T`reached` : T`${one(g.needs - v.now)} to go`) : "");
  const col = SPORT_COLOR.run, sc = lineScales(), ys = pts.map(p => p.y).concat(g ? [g.needs] : []);
  Object.assign(sc.y, { min: 2 * Math.floor((Math.min(...ys) - .5) / 2), max: 2 * Math.ceil((Math.max(...ys) + .5) / 2) }); sc.y.ticks = { ...AX, stepSize: 2, precision: 0 };
  sc.x = monthAxis(from, today);
  vo2Chart = new Chart($("#vo2Chart"), { type: "line", plugins: [goalLine],
    data: { datasets: [{ data: pts, borderColor: col, backgroundColor: areaFill(col), fill: "start", borderWidth: 2.5, cubicInterpolationMode: "monotone", pointRadius: pts.length > 160 ? 0 : 3, pointHoverRadius: 6, pointBackgroundColor: col }] },
    options: { interaction: { intersect: false, mode: "nearest", axis: "x" }, scales: sc, plugins: { legend: { display: false }, goalLine: g ? { value: g.needs, text: T`${one(g.needs)} for ${g.time}` } : {},
      tooltip: { displayColors: false, callbacks: { title: c => fmtDate(dayIso(c[0].parsed.x)), label: c => `VO₂max ${one(c.parsed.y)}` } } } } });
  $("#vo2Note").innerHTML = `<p class="muted">${T`All values come straight from Garmin.`}</p>`;
}
let ftpChart, ftpData, ftpMonths = 12;
segInit("#ftpRange", "m", m => { ftpMonths = +m; renderFtp(ftpData); });
function renderFtp(f) {
  ftpData = f; ftpChart?.destroy(); ftpChart = null;
  $("#ftpChart").parentElement.classList.toggle("hidden", !f.available); $("#ftpRange").classList.toggle("hidden", !f.available);
  if (!f.available) { $("#ftpStats").innerHTML = ""; $("#ftpNote").innerHTML = `<p class="muted">${T`Garmin has not delivered an FTP yet. It comes after a few rides with a power meter and pulse.`}</p>`; return; }
  const today = dayNo(new Date().toISOString().slice(0, 10)), all = f.points.map(([d, y]) => ({ x: dayNo(d), y })), W = v => `${v} <small>W</small>`;
  const from = ftpMonths ? today - Math.round(ftpMonths * 30.44) : all[0].x, before = all.filter(p => p.x < from).at(-1);
  // a value holds until Garmin sets the next one
  const pts = [...(before ? [{ x: from, y: before.y, held: true }] : []), ...all.filter(p => p.x >= from), { x: today, y: all.at(-1).y, held: true }];
  $("#ftpStats").innerHTML = vo2Stat(T`Now`, W(f.now), T`since ${fmtDate(f.date)}`) + vo2Stat(T`Highest value in 12 months`, W(f.best.value), fmtDate(f.best.date))
    + (f.year_ago ? vo2Stat(T`A year ago`, W(f.year_ago), T`today ${signed(f.now - f.year_ago)}`) : "") + (f.own ? vo2Stat(T`Your own value`, W(f.own), T`your plan uses it`) : "");
  const col = SPORT_COLOR.bike, sc = lineScales(), ys = pts.map(p => p.y).concat(f.own || []);
  Object.assign(sc.y, { min: 10 * Math.floor((Math.min(...ys) - 3) / 10), max: 10 * Math.ceil((Math.max(...ys) + 3) / 10) }); sc.y.ticks = { ...AX, stepSize: 10, precision: 0 };
  sc.x = monthAxis(from, today);
  ftpChart = new Chart($("#ftpChart"), { type: "line", plugins: [goalLine],
    data: { datasets: [{ data: pts, stepped: true, borderColor: col, backgroundColor: areaFill(col), fill: "start", borderWidth: 2.5, pointRadius: pts.map(p => p.held ? 0 : 4), pointHoverRadius: 6, pointBackgroundColor: col }] },
    options: { interaction: { intersect: false, mode: "nearest", axis: "x" }, scales: sc, plugins: { legend: { display: false }, goalLine: f.own ? { value: f.own, text: T`Your own value: ${f.own} W` } : {},
      tooltip: { displayColors: false, callbacks: { title: c => fmtDate(dayIso(c[0].parsed.x)), label: c => `FTP ${c.parsed.y} W` } } } } });
  $("#ftpNote").innerHTML = `<p class="muted">${f.own ? T`You entered your own FTP, so your plan does not follow Garmin at the moment. “Garmin's value” below changes that.`
    : f.plan && f.plan < f.now ? T`Garmin sets this value after hard rides, and your plan takes it over with every sync. Because you have not ridden for a while, the plan uses ${f.plan} W for now.`
    : T`Garmin sets this value after hard rides, and your plan takes it over with every sync. After more than five days without a ride, the plan lowers the watts a little until you are back.`}</p>`;
}
// ---------- the goal over time ----------
let trackChart;
function trackHTML(t) {
  if (!t?.line) return "";
  const min = t.faster_s === null ? 0 : Math.round(Math.abs(t.faster_s) / 60);
  return `<div class="track"><h4>${T`What to expect on race day`}</h4><div class="chart-box"><canvas id="trackChart"></canvas></div>
    <p>${T`Right now ${t.now[0]} to ${t.now[1]}.`} ${t.then ? min < 1 ? T`That is the same as four weeks ago.` : t.faster_s > 0 ? T`That is about ${min} min faster than four weeks ago.` : T`That is about ${min} min slower than four weeks ago.` : ""}</p>
    ${t.tempo ? `<table><tbody><tr><td>${T`Tempo run today`}</td><td class="num"><b>${t.tempo.now}</b> /km</td></tr><tr><td>${T`Planned for race day`}</td><td class="num"><b>${t.tempo.plan}</b> /km</td></tr>
      <tr><td>${T`Needed for ${fmtHMS(t.goal)}`}</td><td class="num"><b>${t.tempo.needs}</b> /km</td></tr></tbody></table>` : ""}
    ${t.easier ? `<p>${T`A goal that fits your form of today is ${t.easier}. Your goal stays as it is until you change it.`}</p>` : ""}
    <details class="explain"><summary>${T`How is this calculated?`}</summary><div class="explain-body"><p>${T`Your form of each week, plus what the weeks left until the race usually bring. If you improve as planned, the band stays level. If it rises, you are ahead of that, if it falls, your goal moves away. The judgement only changes when two weeks in a row say the same. Forecasts for a marathon are often off by five minutes or more.`}</p></div></details></div>`;
}
async function drawTrack(t) {
  if (!t?.line) return;
  try { await needChart(); } catch { return; }
  trackChart?.destroy(); trackChart = null;
  if (!$("#trackChart")) return;
  const col = SPORT_COLOR.run, sc = lineScales(), ys = t.line.flatMap(x => [x.fast, x.slow]).concat(t.goal || []), long = Math.max(...ys) > 5400, step = long ? 300 : 60;
  const say = s => long ? `${~~(s / 3600)}:${pad(Math.round(s % 3600 / 60) % 60)}` : `${~~(s / 60)}:${pad(Math.round(s % 60))}`;
  Object.assign(sc.y, { reverse: true, min: step * Math.floor(Math.min(...ys) / step - .3), max: step * Math.ceil(Math.max(...ys) / step + .3) }); sc.y.ticks = { ...AX, autoSkip: false, callback: say };
  sc.y.afterBuildTicks = ax => { const gap = step * Math.ceil((ax.max - ax.min) / step / 6); ax.ticks = []; for (let v = ax.min; v <= ax.max; v += gap) ax.ticks.push({ value: v }); };
  const ds = k => ({ data: t.line.map(x => x[k]), borderColor: col, borderWidth: 2, tension: .25, pointRadius: 0, pointHoverRadius: 5, pointBackgroundColor: col });
  trackChart = new Chart($("#trackChart"), { type: "line", plugins: [goalLine], data: { labels: t.line.map(x => fmtDateShort(x.day)), datasets: [ds("fast"), { ...ds("slow"), fill: "-1", backgroundColor: col + "26" }] },
    options: { interaction: { intersect: false, mode: "index" }, scales: sc, plugins: { legend: { display: false }, goalLine: t.goal ? { value: t.goal, text: T`Goal ${fmtHMS(t.goal)}` } : {},
      tooltip: { displayColors: false, filter: c => !c.datasetIndex, callbacks: { title: c => T`Week from ${c[0].label}`, label: c => T`${say(t.line[c.dataIndex].fast)} to ${say(t.line[c.dataIndex].slow)}` } } } } });
}
const trackLine = t => !t ? "" : `<p class="muted week-sub track-line">${t.verdict ? T`Goal ${fmtHMS(t.goal)}: ${t.verdict}, expected ${t.now[0]} to ${t.now[1]}` : T`Expected on race day: ${t.now[0]} to ${t.now[1]}`}. <button class="act-name" onclick="openTrack()">${T`Show course`}</button></p>`;
async function openTrack() {
  openPage("/plan");
  for (let i = 0; i < 60 && !$("#goalFold"); i++) await new Promise(r => setTimeout(r, 100));
  const d = $("#goalFold"); if (d) { d.open = true; d.scrollIntoView({ block: "start", behavior: "smooth" }); }
}
// ---------- recovery data (optional, switched on in the settings) ----------
let nightData, nightMonths = 3, nightCharts = [];
const hm = min => { const m = Math.round(min); return `${~~(m / 60)}:${pad(m % 60)}`; }, whole = v => num(Math.round(v));
const NIGHT = { sleep: { box: "#sleepBox", say: v => `${hm(v)} h`, color: "--strength" }, pulse: { box: "#pulseBox", say: v => T`${whole(v)} bpm`, color: "--fatigue" }, hrv: { box: "#hrvBox", say: v => `${whole(v)} ms`, color: "--run" } };
const NIGHT_EXPLAIN = {
  sleep: [T`While you sleep your body repairs itself and turns training into fitness. Adults should regularly get at least 7 hours, and many people need more when they train a lot.`,
    T`One short night is no problem. Short nights in a row make training feel harder and recovery slower. The watch estimates your sleep from movement and pulse, so it can be somewhat off.`],
  pulse: [T`This is how often your heart beats per minute when you are completely at rest. Endurance training lowers it over months, because the heart moves more blood with every beat.`,
    T`What counts is the comparison with yourself. It goes up after hard days, little sleep, alcohol, in the heat and sometimes before you feel ill.`],
  hrv: [T`The time between two heartbeats always varies a little. HRV says by how much, in milliseconds. A rested body varies more, a strained one less.`,
    T`Do not compare your value with that of others, it depends a lot on age and genes. Alcohol, short nights, heat and illness lower it. A single night jumps around and the watch measures at the wrist, so only the average of a week counts.`] };
segInit("#nightRange", "m", m => { nightMonths = +m; renderNights(nightData); });
function renderNights(d) {
  nightData = d; nightCharts.forEach(c => c.destroy()); nightCharts = [];
  if (!d.on) return;
  $("#nightSum").classList.toggle("hidden", !d.says.sum); $("#nightSum").textContent = d.says.sum || "";
  const today = dayNo(new Date().toISOString().slice(0, 10)), all = Object.keys(NIGHT).flatMap(k => d[k].points.map(p => dayNo(p[0])));
  const from = nightMonths ? today - Math.round(nightMonths * 30.44) : Math.min(today - 30, ...all);
  for (const [k, { box, say, color }] of Object.entries(NIGHT)) {
    const m = d[k], pts = m.points.filter(p => dayNo(p[0]) >= from), col = css(color), st = (a, b, c) => `<div><span class="muted">${a}</span><b>${b}</b><span class="muted">${c}</span></div>`;
    if (!m.last) { $(box).innerHTML = `<p class="muted">${T`No values yet. They come after a night with the watch on.`}</p>`; continue; }
    $(box).innerHTML = `<div class="vo2-stats">${st(T`Last night measured`, say(m.last[1]), fmtDate(m.last[0]))}${st(T`Average over 7 days`, m.week == null ? "–" : say(m.week), m.week_nights === 1 ? T`1 night` : T`${m.week_nights} nights`)}${
      m.usual ? st(T`Your usual range`, `${say(m.usual[0]).replace(/ .*/, "")}–${say(m.usual[1])}`, T`from the last ${d.window} days`) : st(T`Your usual range`, "–", T`${m.recent} of ${d.enough} nights so far`)}</div>${d.says[k].map(x => `<p class="night-say">${esc(x)}</p>`).join("")}`
      + (pts.length ? `<div class="chart-box"><canvas></canvas></div>` : `<p class="muted">${T`No nights in this period.`}</p>`)
      + `<details class="explain"><summary>${T`What does this value mean?`}</summary><div class="explain-body">${NIGHT_EXPLAIN[k].map(x => `<p>${x}</p>`).join("")}</div></details>`;
    if (!pts.length) continue;
    // a gap of more than a week interrupts the lines
    const xs = []; pts.forEach((p, i) => { const x = dayNo(p[0]); if (i && x - xs.at(-1).x > 7) xs.push({ x: x - 1, p: [] }); xs.push({ x, p }); });
    const col3 = i => xs.map(({ x, p }) => ({ x, y: p[i] ?? null })), plain = { pointRadius: 0, pointHoverRadius: 0, borderWidth: 0 };
    const sc = lineScales(); Object.assign(sc.x, { type: "linear", min: from, max: today + 1, ticks: { ...AX, maxRotation: 0, autoSkip: false, callback: n => fmtDateShort(dayIso(n)) },
      afterBuildTicks: ax => { const n = innerWidth < 700 ? 3 : 6, step = Math.max(1, Math.round((today - from) / n)); ax.ticks = Array.from({ length: n }, (_, i) => ({ value: today - i * step })).filter(t => t.value >= from).reverse(); } });
    sc.y.grace = "8%"; sc.y.ticks = { ...AX, maxTicksLimit: 5, callback: say }; if (k === "sleep") sc.y.ticks.stepSize = 60;
    nightCharts.push(new Chart($(box + " canvas"), { type: "line", data: { datasets: [
      { ...plain, label: "lo", data: col3(3) }, { ...plain, label: T`Your usual range`, data: col3(4), fill: "-1", backgroundColor: col + "22" },
      { label: T`Average over 7 days`, data: col3(2), borderColor: col, backgroundColor: col, borderWidth: 2.5, tension: .3, pointRadius: 0, pointHoverRadius: 0 },
      { label: T`Single night`, data: col3(1), showLine: false, pointRadius: 2.5, pointHoverRadius: 5, borderColor: col + "90", backgroundColor: col + "90" }] },
      options: { animation: false, interaction: { intersect: false, mode: "index" }, scales: sc, plugins: { legend: { align: "start", labels: { filter: l => l.text !== "lo" && (l.datasetIndex !== 1 || pts.some(p => p[3] != null)) } },
        tooltip: { filter: c => c.datasetIndex > 1 && c.parsed.y != null, callbacks: { title: c => c.length ? fmtDate(dayIso(c[0].parsed.x)) : "", label: c => `${c.dataset.label}: ${say(c.parsed.y)}` } } } } }));
  }
}
// one factual line under today's session, only on days with a measured night
async function nightLine() {
  const n = I18N.nights ? (await api("/api/nights").catch(() => ({}))).today : null, el = $("#nightLine");
  el.classList.toggle("hidden", !n);
  if (n) el.innerHTML = `${T`Last night`}: ${[T`${hm(n.sleep)} h sleep`, n.pulse && T`resting heart rate ${whole(n.pulse)}`, n.hrv && `HRV ${whole(n.hrv)} ms`].filter(Boolean).join(", ")}. <button class="act-name" onclick="openPage('/analysis/recovery')">${T`What does it mean?`}</button>`;
}
function showNightSwitch(stored) {
  I18N.nights = !!I18N.nights;
  $$("#nightSeg button").forEach(b => b.classList.toggle("active", !!b.dataset.on === I18N.nights));
  $("#anaView [data-v=nights]").classList.toggle("hidden", !I18N.nights); showAdapt();
  const msg = $("#nightMsg"), n = stored === 1 ? T`1 night` : T`${stored} nights`; msg.className = "msg"; msg.innerHTML = "";
  if (I18N.nights) msg.innerHTML = stored ? T`${n} loaded.` : T`Garmin has no nights for you yet. They appear here after the next sync.`;
  else if (stored) { msg.innerHTML = `${T`Switched off. ${n} are still stored on this computer.`} <button class="ghost sm">${T`Delete them`}</button>`;
    msg.querySelector("button").onclick = async () => { await api("/api/nights", { method: "DELETE" }); showNightSwitch(0); toast(T`Deleted.`); }; }
}
// the second switch only makes sense with the nights themselves
async function showAdapt(d) {
  const on = I18N.nights && !!I18N.adapt, msg = $("#adaptMsg"); msg.className = "msg";
  $$("#adaptSeg button").forEach(b => { b.classList.toggle("active", !!b.dataset.on === on); b.disabled = !I18N.nights; });
  if (!I18N.nights) { msg.textContent = T`Switch on the recovery data first.`; return; }
  if (!on) { msg.textContent = ""; return; }
  d ||= (await api("/api/nights").catch(() => ({}))).adapt;
  if (d && I18N.adapt) msg.textContent = !d.pulse ? T`Your sleep counts now. Your resting heart rate joins in after ${d.known} nights with the watch on.` : d.hrv ? T`Resting heart rate, sleep and HRV count now.`
    : T`Resting heart rate and sleep count now. HRV joins in once you wear the watch on at least ${d.hrv_nights} nights a week.`;
}
segInit("#adaptSeg", "on", async on => {
  if (!!on === !!I18N.adapt || !I18N.nights) return showAdapt();
  try { const r = await api("/api/nights/adapt", { method: "POST", body: JSON.stringify({ on: !!on }) }); I18N.adapt = r.on; await showAdapt(r); loadDashboard(); }
  catch (err) { await showAdapt(); const msg = $("#adaptMsg"); msg.className = "msg err"; msg.textContent = err.message; }
});
segInit("#nightSeg", "on", async on => {
  if (!!on === I18N.nights) return;
  const msg = $("#nightMsg"), seg = $$("#nightSeg button"); seg.forEach(b => b.disabled = true);
  msg.className = "msg"; msg.textContent = on ? T`Loading the nights of the last year …` : "";
  try { const r = await api("/api/nights", { method: "POST", body: JSON.stringify({ on: !!on }) }); I18N.nights = r.on; showNightSwitch(r.stored); loadDashboard();
    if (!r.on && anaView === "nights") { anaView = "overview"; $("[data-tab=analyse]").href = "/analysis"; }
  } catch (err) { showNightSwitch(0); msg.className = "msg err"; msg.textContent = err.message; }
  finally { seg.forEach(b => b.disabled = false); }
});
let roadChart;
function renderRoad(r) {
  roadChart?.destroy(); roadChart = null;
  $("#roadPanel").classList.toggle("hidden", !r.available);
  if (!r.available) return;
  $("#roadTitle").textContent = T`Your road to ${r.name}`;
  // how far the goal pace already carries, drawn on the length of the race
  const p = r.pace, km = p?.now?.km || 0, race = num(+r.race_km.toFixed(1)), at = x => `${Math.min(100, 100 * x / r.race_km).toFixed(1)}%`, best = p?.best && p.best.km > km + .3 ? p.best : null, l = r.longs;
  $("#roadStats").innerHTML = (p ? `<p class="hold-head"><b>${num(km)} km</b> ${T`in one go at your goal pace of ${p.pace}/km`}</p>
      <div class="hold-track" role="img" aria-label="${T`${num(km)} of ${race} km`}"><i style="width:${at(km)}"></i>${best ? `<span style="left:${at(best.km)}"></span>` : ""}</div>
      <div class="hold-ax">${best ? `<span class="hold-best${best.km > r.race_km * .35 ? " left" : ""}" style="left:${at(best.km)}">${T`Best ${num(best.km)} km`}</span>` : ""}<span class="hold-end">${T`Race ${race} km`}</span></div>
      <p class="muted">${p.now ? T`The longest stretch of the last ${p.weeks} weeks that you ran at this average or faster, on ${fmtDateShort(p.now.date)}.` : T`No stretch at this average in the last ${p.weeks} weeks yet.`}${best ? T` Your best so far is from ${fmtDate(best.date)}.` : ""}${r.race_km >= 30 ? T` In training, 20 to 25 km of it are plenty, the rest comes on race day.` : ""}</p>` : "")
    + (l ? `<p class="hold-long">${T`<b>${l.left} long runs</b> to go until the race`}${l.big ? T`, ${l.big} of them ${l.from} km or longer` : ""}. ${T`The next one: ${l.next} km.`}</p>` : "");
  const run = SPORT_COLOR.run, w = r.weeks, gap = css("--panel");
  const ds = (label, data, color) => ({ label, data, backgroundColor: color, stack: "w", borderColor: gap, borderWidth: { top: 2 }, borderRadius: 4, maxBarThickness: 34 });
  const sc = lineScales(10); sc.x.stacked = sc.y.stacked = true; sc.y.beginAtZero = true;
  roadChart = new Chart($("#roadChart"), { type: "bar", data: { labels: w.map(x => x.race ? T`Race` : fmtDateShort(x.date)),
      datasets: [ds(T`Long run`, w.map(x => x.long), run), ds(T`Other runs`, w.map(x => +(x.done - x.long).toFixed(1)), run + "80"), ds(T`Planned`, w.map(x => x.open), css("--track"))] },
    options: { interaction: { intersect: false, mode: "index" }, scales: sc, plugins: { legend: { align: "start" }, tooltip: { filter: c => c.parsed.y > 0,
      callbacks: { title: c => w[c[0].dataIndex].race ? T`Race week` : T`Week from ${c[0].label}`, label: c => `${c.dataset.label}: ${num(c.parsed.y)} km${c.datasetIndex === 2 && w[c.dataIndex].plan_long ? T`, longest run ${w[c.dataIndex].plan_long} km` : ""}` } } } } });
}
function renderPace(e) {
  effChart?.destroy(); effChart = null;
  $("#effChart").parentElement.classList.toggle("hidden", !e.available);
  if (!e.available) { $("#effNote").innerHTML = `<p class="muted">${T`This needs easy runs with pulse data.`}</p>`; return; }
  $("#paceTitle").textContent = T`Easy pace at pulse ${e.pulse}`;
  effChart = simpleLine("effChart", e.labels.map(fmtDateShort), e.values, SPORT_COLOR.run);
  const o = effChart.options; o.scales.y.reverse = true; o.scales.y.ticks.callback = v => fmtPaceS(v); o.scales.y.ticks.stepSize = 15;
  o.plugins.tooltip.callbacks = { title: c => T`Week from ${c[0].label}`, label: c => `${fmtPaceS(c.parsed.y)} /km` }; effChart.update();
  const t = e.trend, word = t && { up: T`You have become faster`, down: T`You have become slower`, flat: T`This has stayed about the same` }[t.dir];
  $("#effNote").innerHTML = `<p>${t ? T`${word}: ${t.now} /km over the last four weeks, ${t.before} /km in the eight weeks before.` : T`A trend needs a few more easy runs.`}</p>
    <details class="explain"><summary>${T`How is this calculated?`}</summary><div class="explain-body"><p>${T`Only easy runs count. Their pace is converted to a pulse of ${e.pulse}, your usual pulse on them. Higher means faster. Heat and tired legs push the value down, so look at the course over weeks and not at a single point.`}</p></div></details>`;
}
function renderLongRuns(l) {
  $("#longBox").innerHTML = l.available ? `<p>${T`This is how much pace you lost in the second half at the same pulse. Below ${l.steady} % counts as steady.`}</p>
    <div class="rows">${l.rows.map(r => { const v = Math.max(0, r.drift), ok = v < l.steady;
      return `<button class="row long-row" onclick="openDetail(${r.id})"><span class="grow"><b>${num(r.km)} km</b><br><span class="muted">${fmtDate(r.date)}, ${r.pace} /km${r.hr ? T`, pulse ${r.hr}` : ""}</span></span>
        <span class="drift ${ok ? "ok" : "warn"}"><i><u style="width:${Math.min(100, v * 10)}%"></u></i><b>${v < .5 ? T`no loss` : `${num(v.toFixed(1))} %`}</b></span></button>`; }).join("")}</div>
    <details class="explain"><summary>${T`How is this calculated?`}</summary><div class="explain-body"><p>${T`Metres per heartbeat in the first and second half. The first 10 minutes and breaks do not count. Runs of at least 75 min and 12 km from the last 12 months.`}</p></div></details>`
    : `<p class="muted">${T`This needs runs of 75 min or more with a pulse curve.`}</p>`;
}
function renderCompare(c) {
  $("#compareBox").innerHTML = c.available ? `<table><thead><tr><th></th><th class="num">${T`Last ${c.days} days`}</th><th class="num">${T`A year ago`}</th><th class="num">${T`Difference`}</th></tr></thead><tbody>
    ${c.rows.map(r => `<tr><td>${r.label}</td><td class="num"><b>${r.now}</b></td><td class="num">${r.then}</td><td class="num delta ${r.good === true ? "good" : r.good === false ? "bad" : "muted"}">${r.delta}</td></tr>`).join("")}</tbody></table>
    <p class="muted" style="margin-top:12px">${T`${c.runs[0]} easy runs against ${c.runs[1]} in the same period last year.`}</p>`
    : `<p class="muted">${T`This needs at least five easy runs in both periods.`}</p>`;
}
function renderZones(z) {
  const box = $("#zoneBox");
  if (!z.available) { box.innerHTML = `<p class="muted">${T`No zone data yet.`}</p>`; return; }
  box.innerHTML = `${zoneBar(z.pct, true)}${zoneTrio(z.easy, z.mid, z.hard)}
    <p>${z.verdict}</p><p class="muted" style="margin-top:8px">${T`${num(z.hours)} h analysed, by heart rate. Tap a zone to see its runs.`}</p><div id="zoneResults"></div>`;
}
async function showZoneActivities(zone) {
  const el = $("#zoneResults"), acts = await api(`/api/zone/${zone}/activities`);
  el.innerHTML = `<div class="week-detail-box"><h3>${acts.length ? T`Runs mostly in zone ${zone + 1}` : T`No run was mostly in zone ${zone + 1}`}</h3><div class="rows">${acts.slice(0, 12).map(a =>
    `<button class="row" onclick="openDetail(${a.id})"><span class="grow">${esc(a.name || T`Run`)}<br><span class="muted">${fmtDate(a.date)}, ${num(a.km)} km, ${fmtHMS(a.duration_s)}</span></span><span class="big">${a.pct} %</span></button>`).join("")}</div></div>`;
}

function renderPredictions(p) {
  const box = $("#predBox");
  if (!p.supported) { box.innerHTML = `<p class="muted">${p.message}</p>`; return; }
  const best = p.potential, now = p.current, race = best || now, v = p.vo2, t = p.triathlon;
  if (!race && !(t && t.available)) { box.innerHTML = `<p class="muted">${p.message || T`No data.`}</p>`; return; }
  let html = "";
  if (race) {
    const at = (src, lab) => src?.predictions.find(x => x.label === lab);
    html += `<table><thead><tr><th>${T`Distance`}</th>${best ? `<th class="num">${T`Best times`}</th><th class="num wide">${T`Pace`}</th>` : ""}${now ? `<th class="num"><span class="wide">${T`Last `}</span>${p.window}</th>` : ""}${v ? `<th class="num">${T`Upper limit`}</th>` : ""}</tr></thead><tbody>
      ${race.predictions.map(x => `<tr><td>${x.label}</td>${best ? `<td class="num"><b>${fmtHMS(x.time_s)}</b></td><td class="num wide">${x.pace}</td>` : ""}
        ${now ? `<td class="num">${fmtHMS(at(now, x.label)?.time_s)}</td>` : ""}${v ? `<td class="num muted">${fmtHMS(at(v, x.label)?.time_s)}</td>` : ""}</tr>`).join("")}</tbody></table>
      <ul class="plain-list muted" style="margin-top:14px">
        ${best ? `<li>${T`<b>Best times:</b> projected from your fastest segments of all years, ${best.basis.from}. The plan uses these too.`}</li>` : ""}
        ${now ? `<li>${T`<b>Last ${p.window}:</b> ${now.basis.from}. These were training runs. You will be faster in a race unless you went all out here.`}</li>` : ""}
        ${v ? `<li>${T`<b>Upper limit:</b> what your VO₂max of ${num(v.value)} allows with perfect endurance.`}</li>` : ""}</ul>`;
  }
  if (p.form_trend && p.form_trend.available)
    html += `<p class="muted" style="margin-top:10px">${T`Avg pace of the last 4 weeks: ${p.form_trend.recent_pace} /km, before that ${p.form_trend.prev_pace} /km.`}</p>`;
  if (t && t.available) html += `<details class="explain"><summary>${T`Triathlon times`}</summary><table style="margin-top:8px"><thead><tr><th>${T`Distance`}</th><th class="num">${T`Total`}</th><th class="num wide">${T`Swimming`}</th><th class="num wide">${T`Cycling`}</th><th class="num wide">${T`Run`}</th></tr></thead><tbody>
      ${t.predictions.map(x => { const L = x.legs, miss = x.missing && x.missing.length;
        return `<tr><td>${x.label}</td><td class="num">${miss ? `<span class="muted">${T`missing: ${x.missing.join(", ")}`}</span>` : `<b>${fmtHMS(x.total_s)}</b>`}</td><td class="num wide">${L.swim ? fmtHMS(L.swim) : ""}</td><td class="num wide">${L.bike ? fmtHMS(L.bike) : ""}</td><td class="num wide">${L.run ? fmtHMS(L.run) : ""}</td></tr>`; }).join("")}</tbody></table>
      <p class="muted" style="margin-top:8px">${[t.missing_note, t.note].filter(Boolean).join(" ")}</p></details>`;
  box.innerHTML = html;
}
function renderBests(bests) {
  $("#bestsBox").innerHTML = bests.length ? bests.map(b => `<button class="row" onclick="openDetail(${b.id})"><span class="grow">${b.label}<br><span class="muted">${fmtDate(b.date)}, ${b.detail}</span></span>
    <span class="big">${num(b.value)}</span></button>`).join("") : `<p class="muted">${T`No personal bests.`}</p>`;
}

// ---------- map ----------
function ensureMap() {
  if (map) return;
  map = L.map("map", { zoomControl: true, renderer: L.canvas({ tolerance: 4 }) }).setView([51.2, 10.4], 6);
  // CARTO basemaps now require an API key (tiles render "API KEY REQUIRED") →
  // keyless OpenStreetMap tiles, desaturated via CSS (.leaflet-tile-pane) so the
  // colourful heatmap keeps its contrast
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    { maxZoom: 19, attribution: T`© OpenStreetMap contributors` }).addTo(map);
  map.on("moveend", mapNote);
}
// how many routes there are and how many of them the current section of the map does not show
let mapData = null, mapFitted = false;
function mapNote() {
  if (!mapData) return;
  const b = map.getBounds(), out = mapData.routes.filter(r => r.points?.length && !r.points.some(p => b.contains(p))).length;
  $("#mapMsg").textContent = mapData.total === 0
    ? T`No routes yet. “Load new routes” gets them from Garmin.`
    : T`${mapData.count} routes.` + (out ? T` Outside this section: ${out}.` : "");
}
let mapUrl;
async function loadMap() {
  try { await needMap(); } catch (e) { $("#mapMsg").textContent = e.message; return; }
  ensureMap(); map.invalidateSize({ animate: false });      // measure now: the window may have changed while the map was hidden
  const weeks = +$("#mapHorizon").value;
  const url = mapUrl = `/api/routes?sport=${mapSportF}&weeks=${weeks}`, data = await api(url);
  if (url !== mapUrl) return;                              // the filter was changed again in the meantime
  mapData = data; drawHeat(data.routes);
  if (!mapFitted) mapFitted = fitHome(data.routes);        // only once: a filter keeps the section you are looking at
  mapNote();
}
let routeLayer;
function drawHeat(routes) {
  [heatLayer, routeLayer].forEach(l => { if (l) map.removeLayer(l); });
  heatLayer = routeLayer = null;
  const pts = [];
  routes.forEach(r => r.points.forEach(p => pts.push([p[0], p[1], 0.4])));
  // low per-point weight → a road ridden once stays cool, often-used roads accumulate to red
  if (pts.length) heatLayer = L.heatLayer(pts, { radius: 7, blur: 10, minOpacity: 0.4, max: 3.0,
    gradient: { 0.15: "#2b6cff", 0.35: "#00c2c2", 0.55: "#22c55e", 0.75: "#f4d03f", 0.9: "#f39c12", 1: "#e0453e" } }).addTo(map);
  // per-route lines: faint by default, highlight + info on hover, click → detail
  routeLayer = L.layerGroup();
  const col = s => ({ bike: "#12a573", run: "#257de0", hike: "#c98500", multi: "#6b7280", swim: "#ee7fac" }[s] || "#6b7280");
  routes.forEach(r => {
    if (!r.points || r.points.length < 2) return;
    const pl = L.polyline(r.points, { color: col(r.sport), weight: 2, opacity: 0.12 });
    pl.bindTooltip(`<b>${esc(r.name || SPORT_LABEL[r.sport] || SPORT_LABEL.other)}</b> · ${fmtDate(r.date)}<br>${num(r.km)} km · ${fmtHMS(r.duration_s)}`, { sticky: true });
    pl.on("mouseover", () => pl.setStyle({ opacity: 0.95, weight: 4 }));
    pl.on("mouseout", () => pl.setStyle({ opacity: 0.12, weight: 2 }));
    pl.on("click", () => openDetail(r.id));
    routeLayer.addLayer(pl);
  });
  routeLayer.addTo(map);
}
function fitHome(routes) {
  // zoom to the HOME area (where most activities start), not the bounding box of
  // everything — one holiday in Patagonia used to zoom the map out to the whole world
  const starts = routes.filter(r => r.points && r.points.length).map(r => r.points[0]);
  if (!starts.length) return false;
  const med = a => a.slice().sort((x, y) => x - y)[Math.floor(a.length / 2)];
  const cLat = med(starts.map(p => p[0])), cLng = med(starts.map(p => p[1]));
  const home = p => Math.abs(p[0] - cLat) < 1.4 && Math.abs(p[1] - cLng) < 2.1;   // ~150 km
  let minLa = 90, maxLa = -90, minLo = 180, maxLo = -180;
  routes.forEach(r => {
    if (!r.points?.length || !home(r.points[0])) return;
    r.points.forEach(([la, lo]) => {        // plain loop: spread on 100k+ points can blow the stack
      if (la < minLa) minLa = la; if (la > maxLa) maxLa = la;
      if (lo < minLo) minLo = lo; if (lo > maxLo) maxLo = lo;
    });
  });
  if (maxLa >= minLa) map.fitBounds([[minLa, minLo], [maxLa, maxLo]], { padding: [20, 20] });
  return true;
}
segInit("#mapSport", "s", v => { mapSportF = v; loadMap(); });
$("#mapHorizon").onchange = () => loadMap();
$("#loadRoutesBtn").onclick = async () => {
  const btn = $("#loadRoutesBtn"); btn.disabled = true;
  const weeks = +$("#mapHorizon").value;
  $("#mapMsg").textContent = T`Loading routes, this can take a while …`;
  try {
    const r = await api("/api/routes/sync", { method: "POST", body: JSON.stringify({ sport: mapSportF, days: weeks ? weeks * 7 : 0, limit: 150 }) });
    $("#mapMsg").textContent = T`${r.fetched} new routes.` + (r.remaining ? T` ${r.remaining} are still missing, load again to get them.` : "");
    await loadMap();
  } catch (e) { $("#mapMsg").innerHTML = `<span class="msg err">${e.message}</span>`; }
  finally { btn.disabled = false; }
};

// ---------- activity detail ----------
let detailId = null;                                   // the open activity; late answers for another one are dropped
async function openDetail(id) {
  detailCharts.forEach(c => c.destroy()); detailCharts = []; detailId = id;
  const d = await api(`/api/activity/${id}`).catch(e => ({ error: e.message }));
  if (detailId !== id) return;
  if (d.error) { toast(T`The activity could not be loaded. Please try again.`); return; }
  const big = [[d.distance_km ? `${num(d.distance_km)} km` : "", T`Distance`], [fmtHMS(d.duration_s), T`Time`], [d.pace ? num(d.pace) : "", T`Pace`]]
    .filter(x => x[0]).map(([v, k]) => `<div><b>${v}</b><span>${k}</span></div>`).join("");
  const cells = xs => `<div class="metric-grid">${xs.map(([k, v]) => `<div class="metric-cell"><span>${k}</span><b>${v}</b></div>`).join("")}</div>`;
  const zones = (z, label) => {
    const tot = z.reduce((a, b) => a + b, 0);
    return tot ? `<h3>${label}</h3>${z.map((s, i) => `<div class="zone-row"><span>Zone ${i + 1}</span>
      <span class="zone-track"><span class="zone-fill" style="width:${(s / tot * 100).toFixed(0)}%;background:${ZC[i]}"></span></span><span class="num">${s ? fmtHMS(s) : ""}</span></div>`).join("")}` : "";
  };
  const chart = (cid, t) => `<div class="chart-cap">${t}</div><div class="chart-box"><canvas id="${cid}"></canvas></div>`;
  const splits = Object.entries(d.fastest_splits);
  $("#detailContent").innerHTML = `<div class="muted">${[fmtDate(d.date), TYPE_LABEL[d.sub_type] || SPORT_LABEL[d.sport], d.location, ...d.gear].filter(Boolean).map(esc).join(", ")}${d.is_pr ? T`, personal best` : ""}</div>
    <h2>${esc(d.name || SPORT_LABEL[d.sport])}</h2>
    <div class="detail-big">${big}</div><div id="detailLegs"></div>
    <div id="detailSeries" class="${d.distance_km ? "waiting" : ""}">${d.distance_km ? `<h3>${T`Over time`}</h3><p class="muted" role="status">${T`Loading the curves from Garmin …`}</p>` : ""}</div>
    ${zones(d.hr_zones, T`Heart rate zones`)}${d.has_power_zones ? zones(d.power_zones, T`Power zones`) : ""}
    ${splits.length ? `<h3>${T`Fastest segments`}</h3>${cells(splits)}` : ""}
    ${d.metrics.length ? `<h3>${T`All values`}</h3>${cells(d.metrics.map(m => [m.label, `${num(m.value)}${m.unit ? " " + m.unit : ""}`]))}` : ""}`;
  $("#detailModal").classList.remove("hidden");
  $("#detailModal").scrollTop = 0; $("#detailModal .modal-card").scrollTop = 0;
  // the window is open at once; curves and the parts of a triathlon may have to come from Garmin first
  if (d.sport === "multi") api(`/api/activity/${id}/legs`).then(lg => {
    if (detailId === id && lg.legs?.length) $("#detailLegs").innerHTML = `<h3>${T`Disciplines`}</h3><table><tbody>${lg.legs.map(l => `<tr><td><span class="act-name">${sportIcon(l.sport)}${l.label}</span></td>
        <td class="num">${l.distance_km != null ? num(l.distance_km) + " km" : ""}</td><td class="num"><b>${fmtHMS(l.duration_s)}</b></td><td class="num wide">${l.pace || ""}</td><td class="num wide">${l.avg_hr ? l.avg_hr + " bpm" : ""}</td></tr>`).join("")}</tbody></table>`;
  }).catch(() => {});
  if (!d.distance_km) return;
  const series = await api(`/api/activity/${id}/series`).catch(() => null);
  if (detailId !== id) return;
  const box = $("#detailSeries"), ok = series?.available && series.distance_km?.length > 3;
  box.classList.remove("waiting");
  box.innerHTML = ok ? `<h3>${T`Over time`}</h3>${chart("scPace", d.sport === "bike" ? T`Speed` : T`Pace`)}${chart("scHr", T`Pulse`)}${series.power ? chart("scPw", T`Power`) : ""}${series.elevation ? chart("scEl", T`Elevation`) : ""}` : "";
  if (ok) needChart().then(() => { if (detailId === id) drawSeriesCharts(d, series); }).catch(e => toast(e.message));
}
function drawSeriesCharts(d, s) {
  const mk = (cid, data, color, label, y = {}) => {
    const el = $("#" + cid); if (!el) return;
    const scales = lineScales(7);
    Object.assign(scales.x, { type: "linear", max: s.distance_km[s.distance_km.length - 1] }); scales.x.ticks.callback = v => Number.isInteger(v) ? v + " km" : "";
    Object.assign(scales.y, y, { ticks: { ...scales.y.ticks, ...(y.ticks || {}) } });
    detailCharts.push(new Chart(el, { type: "line", data: { labels: s.distance_km, datasets: [{ data, borderColor: color, tension: .25, borderWidth: 1.8, pointRadius: 0, spanGaps: true }] },
      options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { display: false }, tooltip: { callbacks: { title: c => num((+c[0].parsed.x).toFixed(1)) + " km", label } } }, scales } }));
  };
  const col = SPORT_COLOR[d.sport] || SPORT_COLOR.run;
  if (d.sport !== "bike") {
    // a stop at a traffic light must not squash the whole curve: cut off the slowest 3 %
    const v = s.pace.filter(Boolean).sort((a, b) => a - b), q = f => v[Math.floor((v.length - 1) * f)] || 300;
    const lo = Math.floor(q(.005) / 30) * 30, hi = Math.ceil(q(.97) / 30) * 30 + 30;
    mk("scPace", s.pace, col, c => fmtPaceS(c.parsed.y) + " /km", { reverse: true, min: lo, max: hi, ticks: { stepSize: hi - lo > 180 ? 60 : 30, maxTicksLimit: 8, callback: x => fmtPaceS(x) } });
  }
  else mk("scPace", s.pace.map(p => p ? 3600 / p : null), col, c => num(c.parsed.y.toFixed(1)) + " km/h");
  mk("scHr", s.hr, css("--accent-text") || css("--accent"), c => c.parsed.y + " bpm");
  if (s.power) mk("scPw", s.power, SPORT_COLOR.strength, c => c.parsed.y + " W");
  if (s.elevation) mk("scEl", s.elevation, css("--muted"), c => Math.round(c.parsed.y) + " m");
}
$("#modalClose").onclick = () => { detailId = null; $("#detailModal").classList.add("hidden"); detailCharts.forEach(c => c.destroy()); detailCharts = []; };
$("#detailModal").onclick = e => { if (e.target.id === "detailModal") $("#modalClose").onclick(); };

// ---------- language switch ----------
$("#langSeg").innerHTML = Object.entries(I18N.names).map(([k, name]) => `<button data-l="${k}" lang="${k}" class="${k === I18N.lang ? "active" : ""}">${name}</button>`).join("");
segInit("#langSeg", "l", async l => { if (l === I18N.lang) return; await api("/api/language", { method: "POST", body: JSON.stringify({ language: l }) }); location.reload(); });

// ---------- login / sync ----------
$("#loginForm").onsubmit = async e => {
  e.preventDefault(); const msg = $("#loginMsg"); msg.className = "msg"; msg.textContent = T`Signing in …`;
  const fd = new FormData(e.target);
  try {
    const r = await api("/api/login", { method: "POST", body: JSON.stringify({ email: fd.get("email"), password: fd.get("password") }) });
    if (r.status === "needs_mfa") { $("#mfaBox").classList.remove("hidden"); msg.textContent = T`Garmin has sent you a code.`; }
    else { msg.textContent = ""; toast(T`Connected. You can sync now, at the top right.`); refreshStatus(); }
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; }
};
$("#mfaSubmit").onclick = async () => { const msg = $("#loginMsg");
  try { await api("/api/mfa", { method: "POST", body: JSON.stringify({ code: $("#mfaCode").value }) });
    msg.textContent = ""; $("#mfaBox").classList.add("hidden"); toast(T`Connected. You can sync now, at the top right.`); refreshStatus();
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; } };
async function runSync(body, btn) {
  btn.disabled = true; btn.classList.add("spin"); toast(T`Loading activities …`, 0);
  try {
    const r = await api("/api/sync", { method: "POST", body: JSON.stringify(body) });
    toast(r.fetched ? T`${r.fetched} activities loaded, including ${r.runs} runs and ${r.bikes} rides.` : T`No new activities.`);
    await refreshStatus(); loadDashboard();
    if (activeTab === "events") loadEvents(); else if (activeTab === "analyse") loadAnalyse();
  } catch (err) { toast(err.message, 9000); }
  finally { btn.disabled = false; btn.classList.remove("spin"); }
}
$("#syncNewBtn").onclick = e => runSync({ since_last: true }, e.currentTarget);
$("#syncBtn").onclick = e => runSync({ days: +$("#syncDays").value }, e.currentTarget);
$("#logoutBtn").onclick = async () => { await api("/api/logout", { method: "POST" }); refreshStatus(); };
$("#importBtn").onclick = async () => { const msg = $("#importMsg"); msg.className = "msg"; msg.textContent = T`Importing …`;
  try { const r = await api("/api/import", { method: "POST", body: JSON.stringify({ folder: $("#importFolder").value }) });
    msg.className = "msg ok"; msg.textContent = T`${r.fetched} activities imported.`; await refreshStatus(); loadDashboard();
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; } };

// ---------- ideal-week config editor ----------
const FOCUS = {
  fit: [T`All-round fitness`, T`One hard run and one hard ride a week, and the long session changes between the two.`],
  ftp: [T`Raise bike FTP`, T`Two hard rides a week, running stays easy. With three or more rides there is also a long one.`],
  run: [T`Run faster`, T`Threshold and intervals take turns, plus a long run. From four runs a week both come in the same week. Cycling stays easy.`],
};
function focusText(cfg) {
  const s = cfg.sessions || {}, f = cfg.focus || "fit", none = (f === "ftp" && !s.bike) || (f === "run" && !s.run);
  return (none ? `<span class="cap-warn">${f === "ftp" ? T`This focus needs at least one ride a week.` : T`This focus needs at least one run a week.`}</span>` : FOCUS[f][1])
    + " " + T`Three weeks build up, the fourth is easier. A session only gets harder once you have completed the last one.`;
}
// opts.focus: the week without an event, opts.days: minutes per day of an event plan
function cfgEditorHTML(cfg, opts = {}) {
  const row = (k, label, min, max, val) => `<label class="cfg-row">${label}: <b>${val}</b>
    <input type="range" min="${min}" max="${max}" value="${val}" data-cfg="${k}"
      oninput="this.parentElement.querySelector('b').textContent=this.value; cfgCapacity(this)"></label>`;
  const s = cfg.sessions || {}, days = cfg.profile?.days;
  return (opts.focus ? `<label class="cfg-row cfg-focus">${T`Focus`}<select data-cfg="focus" onchange="cfgCapacity(this)">${Object.entries(FOCUS).map(([k, f]) =>
      `<option value="${k}" ${k === (cfg.focus || "fit") ? "selected" : ""}>${f[0]}</option>`).join("")}</select></label>` : "")
    + row("run", T`Runs`, 0, 7, s.run ?? 2) + row("bike", T`Cycling`, 0, 6, s.bike ?? 2) + row("swim", T`Swimming`, 0, 5, s.swim ?? 1)
    + row("strength", T`Strength`, 0, 2, Math.min(2, s.strength ?? 1)) + row("rest", T`Rest days`, 1, 5, cfg.rest_days ?? 1)
    + `<label class="cfg-row">${T`Day of the long session`}<select data-cfg="long_day">${options(DAYS.map((d, i) => [i, d]).slice(opts.focus ? 5 : 0), cfg.long_day ?? 6)}</select></label>`
    + (opts.build ? `<div class="cfg-note"><b>${T`From the build phase on`}</b><div class="wiz-days">
        <label>${T`Runs`}<select data-cfg="build_run">${options([[0, T`as before`], [1, T`one more, easy`], [2, T`two more, easy`]], cfg.build?.run || 0)}</select></label>
        <label>${T`Rest days`}<select data-cfg="build_rest">${options([[0, T`as before`], [-1, T`one less`]], cfg.build?.rest || 0)}</select></label></div></div>` : "")
    + (days ? `<div class="cfg-note"><b>${T`Time per day`}</b><div class="wiz-days">${DAYS.map((d, i) => `<label>${d}<select data-cfgday="${i}">${options(DAY_MIN.map(m => [m, minText(m)]), days[i] || 0)}</select></label>`).join("")}</div></div>` : "")
    + (opts.focus ? `<div class="cfg-cap" data-cap>${capacityText(cfg)}</div>` : "")
    + `<div class="cfg-note muted" data-note>${opts.focus ? focusText(cfg) : T`The number of hard sessions follows from your goal, your level and the number of sessions. Strength once a week means one full-body session of at least 45 min. Twice adds a short core session as an extra on a training day, which you may skip.`}</div>`;
}
// what fits into the week — and what silently falls off if it doesn't
function capacityText(cfg) {
  const s = cfg.sessions || {};
  const train = 7 - (cfg.rest_days ?? 1);
  const check = runs => {
    const own = runs + (s.bike || 0) + (s.swim || 0), total = own + Math.min(1, s.strength || 0);   // small strength needs no day
    if (own === train && total > train) return `<span class="cap-ok">${T`${own} sessions fit on ${train} training days. Full-body strength is added as a second session.`}</span>`;
    if (total <= train) return `<span class="cap-ok">${T`${total} sessions fit on ${train} training days.`}</span>`;
    const order = [...Array(s.swim || 0).fill(T`Swimming`),
      ...Array(Math.max(0, (s.bike || 0) - 1)).fill(T`easy ride`), ...Array(Math.max(0, runs - 2)).fill(T`easy run`)];
    const drop = order.slice(0, own - train);
    return `<span class="cap-warn">${T`${own} sessions are too many for ${train} training days. This will be dropped: <b>${drop.join(", ") || T`one session`}</b>. One rest day less and it fits.`}</span>`;
  };
  return check(s.run || 0);
}
function cfgCapacity(el) {
  const box = el.closest(".cfg-grid");
  if (!box) return;
  const c = readCfg(box), cap = box.querySelector("[data-cap]");
  if (cap) cap.innerHTML = capacityText(c);
  if (c.focus) box.querySelector("[data-note]").innerHTML = focusText(c);
}
function readCfg(container) {
  const g = k => { const el = container.querySelector(`[data-cfg="${k}"]`); return el ? el.value : null; };
  const cfg = { sessions: { run: +g("run"), bike: +g("bike"), swim: +g("swim"), strength: +g("strength") },
                rest_days: +g("rest"), long_day: +(g("long_day") ?? 6) };
  if (g("focus")) cfg.focus = g("focus");
  if (g("build_run") !== null) cfg.build = { run: +g("build_run"), rest: +g("build_rest") };
  const days = $$("[data-cfgday]", container);
  if (days.length) cfg.profile = { days: Object.fromEntries(days.map(el => [el.dataset.cfgday, +el.value])) };
  return cfg;
}
async function initConfigEditors() {
  const cfg = await api("/api/week-config");
  $("#weekCfgEditor").innerHTML = cfgEditorHTML(cfg, { focus: true });
}
$("#saveWeekCfg").onclick = async () => {
  const msg = $("#weekCfgMsg");
  await api("/api/week-config", { method: "POST", body: JSON.stringify(readCfg($("#weekCfgEditor"))) });
  msg.className = "msg inline ok"; msg.textContent = T`Saved.`;
  loadDashboard(); loadEvents();
};
// ---------- a new plan, step by step ----------
const RUN_KM = [[5, "5 km"], [10, "10 km"], [21.0975, T`Half marathon`], [42.195, "Marathon"], [0, T`Other …`]];
const TRI_KM = [[5, T`Sprint (0.75 / 20 / 5 km)`], [10, T`Olympic (1.5 / 40 / 10 km)`], [21.0975, T`Middle distance (1.9 / 90 / 21.1 km)`], [42.195, T`Long distance (3.8 / 180 / 42.2 km)`]];
const DAYS = [T`Monday`, T`Tuesday`, T`Wednesday`, T`Thursday`, T`Friday`, T`Saturday`, T`Sunday`];
const DAY_MIN = [0, 30, 45, 60, 75, 90, 120, 150, 180, 240, 300, 360];
const options = (xs, sel) => xs.map(([v, t]) => `<option value="${v}" ${+v === +sel ? "selected" : ""}>${t}</option>`).join("");
const minText = m => !m ? T`no time` : m < 90 ? T`${m} min` : `${num(m / 60)} h`;
let wiz = null, facts = null;

async function openWizard() {
  facts = await api("/api/plan-facts");
  wiz ||= { step: 1, sport: "run", preset: 10, km: "", name: "", date: "", timed: false, time: "", climb: "", legs: {}, known: {}, race_km: 10, race: "", nonstop: null, swim: null,
            hurt: false, slow: false, minor: false, days: null, long_day: null, sessions: null };
  drawWizard();
}
const wizKm = () => wiz.sport === "bike" || (wiz.sport === "run" && !+wiz.preset) ? parseFloat(String(wiz.km).replace(",", ".")) : +wiz.preset;
const wizSports = () => ({ run: ["run"], bike: ["bike"], tri: ["swim", "bike", "run"] })[wiz.sport];
// the longest session a race of that size needs, so nobody starts with days that are too short
function wizDays() {
  const km = wizKm() || 10, long = wiz.sport === "run" ? (km < 12 ? 90 : km < 30 ? 120 : 180) : wiz.sport === "bike" ? (km < 80 ? 180 : 300) : km < 15 ? 150 : km < 30 ? 240 : 360;
  return { 0: 60, 1: 60, 2: 60, 3: 60, 4: 60, 5: Math.min(120, long), 6: long };
}
function wizBody(withWeek) {
  const w = wiz, profile = { days: w.days || wizDays(), slow: w.slow, hurt: w.hurt, minor: w.minor };
  if (Object.keys(w.known).length) profile.known = w.known;
  if (parseHMS(w.race)) profile.race = { km: +w.race_km, s: parseHMS(w.race) };
  if (w.nonstop != null) profile.nonstop = +w.nonstop;
  if (w.sport === "tri" && w.swim != null) profile.swim_nonstop = +w.swim;
  if (w.sport !== "run" && parseFloat(w.climb)) profile.climb = parseFloat(w.climb);
  const legs = Object.fromEntries(Object.entries(w.legs).map(([k, v]) => [k, parseHMS(v)]).filter(x => x[1]));
  if (w.sport === "tri" && Object.keys(legs).length) profile.legs = legs;
  const config = { profile };
  if (withWeek && w.sessions) Object.assign(config, { sessions: w.sessions, rest_days: w.rest_days, long_day: w.long_day });
  return { name: w.name, date: w.date, sport: w.sport, target_distance_km: wizKm(), goal_time_s: w.timed ? parseHMS(w.time) : null, config };
}
const wizStep = (n, title, body, next) => `<p class="wiz-no muted">${T`Step ${n} of 4`}</p><h3>${title}</h3>${body}<p class="msg err hidden" id="wizErr" role="alert"></p>
  <div class="wiz-nav">${n > 1 ? `<button type="button" class="ghost" onclick="wizGo(-1)">${T`Back`}</button>` : ""}${next ? `<button type="submit">${next}</button>` : `<button type="button" class="ghost" onclick="wizGo(-3)">${T`Change the goal`}</button>`}</div>`;
const check = (k, text, note) => `<label class="wiz-check"><input type="checkbox" data-w="${k}" ${wiz[k] ? "checked" : ""} /><span>${text}<small>${note}</small></span></label>`;

function wizGoal() {
  const w = wiz, tri = w.sport === "tri", other = w.sport === "bike" || (w.sport === "run" && !+w.preset);
  const leg = (k, t) => `<label>${t}<input data-leg="${k}" value="${esc(w.legs[k] || "")}" placeholder="h:mm:ss" /></label>`;
  return wizStep(1, T`What are you training for?`, `<div class="form-grid">
      <label>${T`Name`}<input data-w="name" required value="${esc(w.name)}" placeholder="${T`e.g. Berlin Half Marathon`}" /></label>
      <label>${T`Date`}<input data-w="date" type="date" required value="${w.date}" /></label>
      <label>${T`Sport`}<select data-w="sport" data-redraw><option value="run" ${w.sport === "run" ? "selected" : ""}>${T`Running`}</option><option value="tri" ${tri ? "selected" : ""}>Triathlon</option><option value="bike" ${w.sport === "bike" ? "selected" : ""}>${T`Cycling`}</option></select></label>
      ${w.sport !== "bike" ? `<label>${T`Distance`}<select data-w="preset" data-redraw>${options(tri ? TRI_KM : RUN_KM, w.preset)}</select></label>` : ""}
      ${other ? `<label>${T`Distance in km`}<input data-w="km" required inputmode="decimal" value="${esc(w.km)}" /></label>` : ""}
      ${w.sport !== "run" ? `<label>${T`Climbing on the bike in m (optional)`}<input data-w="climb" type="number" min="0" max="8000" value="${esc(w.climb)}" /></label>` : ""}
      <label>${T`Your goal`}<select data-w="timed" data-redraw><option value="">${T`Finish it well`}</option><option value="1" ${w.timed ? "selected" : ""}>${T`Reach a certain time`}</option></select></label>
      ${w.timed ? `<label>${T`Goal time`}<input data-w="time" ${tri ? "" : "required"} value="${esc(w.time)}" placeholder="h:mm:ss" /></label>` : ""}</div>
    ${tri && w.timed ? `<p class="muted">${T`Goals for the single parts, if you have any:`}</p><div class="form-grid">${leg("swim", T`Swimming`)}${leg("bike", T`Cycling`)}${leg("run", T`Running`)}</div>` : ""}`, T`Continue`);
}
function wizLevel() {
  const w = wiz, sports = wizSports(), beginner = sports.includes("run") && (w.known.run?.long ?? facts.run.long) < 35;
  const fixed = sports.filter(s => facts[s].recorded), open = sports.filter(s => !facts[s].recorded), top = s => facts[s].recorded ? facts[s].top : 1e9;
  // enough recordings: the data are shown and cannot be talked up
  const read = s => { const f = facts[s], box = (v, t) => `<div><b>${v}</b><span class="muted">${t}</span></div>`;
    return `<fieldset class="wiz-sport wiz-read"><legend>${sportIcon(s, "easy")}${SPORT_LABEL[s]}</legend>${box(`${num(f.n)}×`, T`per week`)}${box(s === "swim" ? `${num(f.km)} km` : `${num(Math.round(f.load / 6) / 10)} h`, T`trained per week`)}${box(`${num(f.long_km)} km`, T`longest session`)}</fieldset>`; };
  const line = s => { if (facts[s].recorded) return read(s);
    const f = { ...facts[s], ...w.known[s] }, unit = s === "swim" ? "m" : "min";
    const box = (k, t, step) => `<label>${t}<input type="number" min="0" step="${step}" data-known="${s}.${k}" value="${f[k] || 0}" /></label>`;
    return `<fieldset class="wiz-sport"><legend>${sportIcon(s, "easy")}${SPORT_LABEL[s]}</legend>${box("n", T`Times per week`, .1)}${box("load", T`Per week in ${unit}`, 1)}${box("long", T`Longest in ${unit}`, 1)}</fieldset>`; };
  const race = facts.race ? `<p class="muted">${T`Your runs so far point to about ${fmtHMS(facts.race.s)} over 10 km. Only enter a race here that was not recorded. It has to fit your runs.`}</p>` : "";
  const names = open.map(s => SPORT_LABEL[s]).join(", ");
  const intro = !facts.any ? T`No training is recorded yet, so tell the app what you did in the last six weeks. An estimate is enough.`
    : !open.length ? T`This is the average of the last six weeks, read from your recordings. It cannot be changed, because the plan is built on what you really train. Is something missing? Load an older period in the settings first.`
    : fixed.length ? T`The app reads your level from your recordings wherever it can. There are too few of them for ${names}, so please tell the app what you did in the last six weeks.`
    : T`There are too few recordings to read your level from them. Please tell the app what you did in the last six weeks.`;
  const connect = facts.any ? "" : `<div class="wiz-connect"><p>${T`The plan gets much better with your real data. Connect Garmin first, then the app reads your level by itself.`}</p><button type="button" class="ghost" onclick="openPage('/settings')">${T`Connect Garmin`}</button></div>`;
  return wizStep(2, T`Where do you stand?`, `${connect}<p class="muted">${intro}</p>
    ${sports.map(line).join("")}
    ${sports.includes("run") ? `<div class="form-grid">${beginner ? `<label>${T`How long can you run without walking?`}<select data-w="nonstop">${options([[1, T`Hardly at all`], [5, T`About 5 min`], [10, T`About 10 min`], [20, T`About 20 min`], [30, T`30 min or more`]].filter(([m]) => m === 1 || m <= top("run") * 1.05), w.nonstop ?? (facts.run.long ? 10 : 1))}</select></label>` : ""}
      <label>${T`A race or fast run from the last months (optional)`}<select data-w="race_km">${options(RUN_KM.slice(0, 4), w.race_km)}</select></label><label>${T`Your time`}<input data-w="race" value="${esc(w.race)}" placeholder="h:mm:ss" /></label></div>${race}` : ""}
    ${w.sport === "tri" ? `<div class="form-grid"><label>${T`How far can you swim crawl without a break?`}<select data-w="swim">${options([[0, T`I cannot swim crawl yet`], [50, "50 m"], [100, "100 m"], [200, "200 m"], [400, "400 m"], [800, "800 m"], [1500, T`1500 m or more`]].filter(([m]) => m <= Math.max(50, top("swim"))), w.swim ?? (facts.swim.long >= 1500 ? 800 : facts.swim.long ? 200 : 50))}</select></label></div>` : ""}
    ${check("hurt", T`I am coming back from an injury or illness`, T`The first three weeks stay easy.`)}
    ${check("slow", T`I need more time to recover`, T`For example from about 50 on, with little sleep or a stressful job. Growth is slower and every third week is easier.`)}
    ${check("minor", T`This is only a stop on the way to a bigger event`, T`The plan for the later event stays in charge, with an easier week around this one.`)}`, T`Continue`);
}
const stepper = (k, label) => `<div class="wiz-step"><span>${label}</span><button type="button" class="ghost sm" aria-label="${T`Less`}" onclick="wizCount('${k}', -1)">−</button><b>${wiz.sessions[k]}</b><button type="button" class="ghost sm" aria-label="${T`More`}" onclick="wizCount('${k}', 1)">+</button></div>`;
function wizWeek() {
  const w = wiz, n = w.sessions, free = Object.values(w.days).filter(x => +x).length, all = n.run + n.bike + n.swim;
  return wizStep(3, T`How much time do you have?`, `<p class="muted">${T`Time per day, without changing and showering. The longest day gets the long session.`}</p>
    <div class="wiz-days">${DAYS.map((d, i) => `<label>${d}<select data-day="${i}">${options(DAY_MIN.map(m => [m, minText(m)]), w.days[i])}</select></label>`).join("")}</div>
    <h4>${T`Sessions per week`}</h4><p class="muted">${w.own ? T`Your own choice. The recommendation was ${w.advice.run} × running, ${w.advice.bike} × cycling, ${w.advice.swim} × swimming.` : T`Recommended for your goal, your level and your days. You can change it.`}</p>
    <div class="wiz-counts">${stepper("run", T`Running`)}${stepper("bike", T`Cycling`)}${stepper("swim", T`Swimming`)}${stepper("strength", T`Strength`)}</div>
    ${all > free ? `<p class="cap-warn">${T`${all} sessions on ${free} days: some days get two sessions, and what does not fit is left out.`}</p>` : ""}`, T`Show the plan`);
}
// a goal that is out of reach gets no plan, but something that works
const offerText = o => o.kind === "time" ? T`Aim for ${fmtHMS(o.value)}` : o.kind === "km" ? T`Take the shorter distance: ${wiz.sport === "tri" ? TRI_KM.find(x => Math.abs(x[0] - o.value) < 1)[1] : distName(o.value)}`
  : o.kind === "date" ? T`Look for a race from ${fmtDate(o.value)} on` : T`Finish it well, without a goal time`;
function wizRefused() {
  const p = wiz.plan, rec = p.recommendation;
  return wizStep(4, T`This goal is out of reach`, `<p class="wiz-verdict verdict ${rec.level}">${rec.verdict}</p><ul class="plain-list">${rec.reasons.map(x => `<li>${x}</li>`).join("")}</ul>
    ${p.offers.length ? `<h4>${T`This works`}</h4><div class="wiz-offers">${p.offers.map((o, i) => `<button type="button" onclick="wizTake(${i})">${offerText(o)}</button>`).join("")}</div>` : ""}`, "");
}
async function wizTake(i) {
  const o = wiz.plan.offers[i];
  if (o.kind === "time") wiz.time = fmtHMS(o.value);
  else { wiz.timed = false; wiz.legs = {}; }
  if (o.kind === "km") { if (wiz.sport === "bike") wiz.km = o.value; else wiz.preset = o.value; }
  if (o.kind === "date") wiz.date = o.value;
  $$("#wizard .wiz-offers button").forEach(b => b.disabled = true);
  try { await wizDraft(); drawWizard(); wizTop(); } catch (x) { drawWizard(); wizError(x.message); }
}
const wizDraft = async () => { wiz.plan = await api("/api/plan-draft", { method: "POST", body: JSON.stringify(wizBody(true)) }); };
function wizPreview() {
  if (wiz.plan.recommendation?.refused) return wizRefused();
  const p = wiz.plan, rec = p.recommendation, maxH = Math.max(...p.weeks.map(x => x.hours)), first = p.weeks.find(x => x.sessions_list.some(s => !s.rest && !s.before)) || p.weeks[0];
  return wizStep(4, T`This is your plan`, `${rec ? `<p class="wiz-verdict verdict ${rec.level}">${rec.verdict}</p><ul class="plain-list">${rec.reasons.map(x => `<li>${x}</li>`).join("")}</ul>` : ""}
    ${p.checks.length ? `<h4>${T`Good to know`}</h4><ul class="plain-list">${p.checks.map(x => `<li>${esc(x.text)}</li>`).join("")}</ul>` : ""}
    <h4>${T`The weeks`}</h4><div class="wiz-bars" role="img" aria-label="${T`${p.weeks.length} weeks, up to ${num(maxH)} h per week`}">${p.weeks.map(x => `<i class="${x.deload ? "easy" : ""}" style="height:${Math.max(4, x.hours / maxH * 100).toFixed(0)}%" title="${T`Week ${x.week}`}: ${num(x.hours)} h${x.long ? `, ${num(x.long.km)} km` : ""}"></i>`).join("")}</div>
    <p class="muted">${T`${p.weeks.length} weeks, up to ${num(maxH)} h per week`}</p>
    <h4>${T`Week ${first.week}`}</h4><div class="stop-days wiz-first">${first.sessions_list.filter(s => !s.rest && !s.before).map(s => `<div class="sess"><span class="dow">${s.second ? "" : s.day}</span>${sportIcon(s.sport, s.kind)}<div><b>${esc(shortTitle(s))}</b> <span class="muted">${[s.dist, s.dur].filter(Boolean).join(", ")}</span><p>${cap(s.text || "")}</p></div></div>`).join("")}</div>`, T`Create event`);
}
function drawWizard() {
  $("#wizard").innerHTML = [wizGoal, wizLevel, wizWeek, wizPreview][wiz.step - 1]();
}
function wizRead() {
  $$("#wizard [data-w]").forEach(el => wiz[el.dataset.w] = el.type === "checkbox" ? el.checked : el.dataset.w === "timed" ? !!el.value : el.value.trim());
  $$("#wizard [data-leg]").forEach(el => wiz.legs[el.dataset.leg] = el.value.trim());
  $$("#wizard [data-known]").forEach(el => { const [s, k] = el.dataset.known.split("."), v = +el.value || 0;
    if (v !== (wiz.known[s]?.[k] ?? facts[s][k] ?? 0)) wiz.known[s] = { n: facts[s].n, load: facts[s].load, long: facts[s].long, ...wiz.known[s], [k]: v }; });
  $$("#wizard [data-day]").forEach(el => wiz.days[el.dataset.day] = +el.value);
}
const wizError = text => { const e = $("#wizErr"); e.textContent = text; e.classList.remove("hidden"); };
const wizTop = () => $("#newEvent").scrollIntoView({ block: "start" });
function wizGo(d) { wizRead(); wiz.step += d; drawWizard(); wizTop(); }
// the recommendation follows the days until you choose the sessions yourself
async function wizAdvice() {
  const c = (await api("/api/plan-setup", { method: "POST", body: JSON.stringify(wizBody(false)) }));
  wiz.advice = c.sessions; wiz.rest_days = c.rest_days; wiz.long_day = c.long_day;
  if (!wiz.own) wiz.sessions = { ...c.sessions };
}
function wizCount(k, d) {
  wizRead(); const top = { run: 7, bike: 6, swim: 5, strength: 2 }[k];
  wiz.sessions[k] = Math.max(0, Math.min(top, wiz.sessions[k] + d)); wiz.own = true; drawWizard();
}
document.addEventListener("change", async e => {
  if (!wiz || !e.target.closest("#wizard")) return;
  if (e.target.dataset.w === "sport") wiz.preset = 10;
  wizRead();
  if (e.target.dataset.w === "sport") { wiz.preset = 10; wiz.days = wiz.sessions = null; wiz.own = false; }
  if (e.target.dataset.w === "preset") { wiz.days = null; wiz.own = false; }
  if ("redraw" in e.target.dataset) drawWizard();
  if ("day" in e.target.dataset) { try { await wizAdvice(); drawWizard(); } catch (x) { wizError(x.message); } }
});
$("#wizard").onsubmit = async e => {
  e.preventDefault(); wizRead();
  const btn = $("#wizard [type=submit]"); btn.disabled = true;
  try {
    for (const v of [wiz.timed && wiz.time, wiz.race, ...Object.values(wiz.legs)]) if (v && !parseHMS(v)) throw new Error(T`Please enter times as h:mm:ss, for example 1:45:00.`);
    if (wiz.step === 4) {
      const r = await api("/api/events", { method: "POST", body: JSON.stringify(wizBody(true)) });
      wiz = null; $("#newEvent").open = false;
      await loadEvents(r.id); scrollTo({ top: 0 }); loadDashboard().catch(() => {});
      return;
    }
    if (wiz.step === 1) await api("/api/plan-setup", { method: "POST", body: JSON.stringify(wizBody(false)) });
    if (wiz.step === 2) { wiz.days ||= wizDays(); await wizAdvice(); }
    if (wiz.step === 3) {
      if (!Object.values(wiz.days).some(x => x)) throw new Error(T`Please keep at least one day free for training.`);
      wiz.rest_days = Math.max(1, 7 - Object.values(wiz.days).filter(x => x).length, Math.min(wiz.rest_days, 7 - wiz.sessions.run - wiz.sessions.bike));
      await wizDraft();
    }
    wiz.step++; drawWizard(); wizTop();
  } catch (x) { wizError(x.message); btn.disabled = false; }
};
$("#newEvent").ontoggle = () => { if ($("#newEvent").open) openWizard().catch(x => toast(x.message)); };

// ---------- events + plan ----------
const daysTo = iso => Math.round((new Date(iso + "T00:00") - new Date().setHours(0, 0, 0, 0)) / 864e5);
async function loadEvents(showId) {
  const evs = await api("/api/events"), list = $("#eventList");
  if (!evs.length) { list.innerHTML = `<p class="muted" style="padding:14px 0">${T`No event yet.`}</p>`; return showFocus(); }
  list.innerHTML = evs.map(ev => { const days = daysTo(ev.date);
    return `<div class="row">${sportIcon(ev.sport === "tri" ? "multi" : ev.sport)}<span class="grow"><b>${esc(ev.name)}</b><br><span class="muted">${fmtDate(ev.date)}, ${days > 0 ? T`in ${days} days` : days ? T`over` : T`today`}</span></span>
      ${evs.length > 1 && days >= 0 ? `<button class="ghost sm" onclick="showPlan(${ev.id}); scrollTo({top:0})">${T`Show plan`}</button>` : ""}<button class="quiet sm" onclick="delEvent(${ev.id}, this)">${T`Delete`}</button></div>`; }).join("");
  // show the requested event's plan (e.g. just created), else the nearest upcoming
  const target = (showId && evs.find(e => e.id === showId))
    || evs.filter(e => daysTo(e.date) >= 0).sort((a, b) => a.date.localeCompare(b.date))[0];
  if (target) await showPlan(target.id); else await showFocus();
}
// the way back after a race, day by day
const stagesHTML = xs => `<div class="panel stages"><h3>${T`After the race`}</h3><div class="rows">${xs.map(x => `<div class="row focus-week"><span class="focus-w"><b>${x.title}</b><span class="muted">${
  !x.to ? T`from ${fmtDateShort(x.from)}` : x.from === x.to ? fmtDateShort(x.from) : T`${fmtDateShort(x.from)} to ${fmtDateShort(x.to)}`}</span></span><span class="grow">${x.text}</span></div>`).join("")}</div></div>`;
// without an event the plan page shows the block of the chosen focus
async function showFocus() {
  const seq = ++planReqSeq, [o, s] = await Promise.all([api("/api/focus"), api("/api/status")]);
  if (seq !== planReqSeq) return;
  if (s.fresh) {
    $("#planView").innerHTML = `<div class="plan-top"><div><h1>${T`Your first plan`}</h1><p class="meta">${T`Four short steps: your goal, where you stand, your time, a preview. With Garmin connected the app reads your level from your training.`}</p></div>
      <div class="wiz-offers"><button onclick="$('#newEvent').open = true; wizTop()">${T`Plan for an event`}</button><button class="ghost" onclick="openPage('/settings')">${T`Connect Garmin`}</button></div></div>`;
    return;
  }
  const now = o.weeks.find(w => w.current), bare = t => t.replace(/^(Rad|Bike) – /, "");
  $("#planView").innerHTML = `<div class="plan-top"><div><h1>${esc(o.name)}</h1>
      <p class="meta">${o.after ? T`Easy after ${esc(o.after.name)}. The first block starts on ${fmtDateShort(o.start)}` : T`Block ${o.block}, week ${now?.no || 1} of ${o.weeks.length}`}</p></div><button onclick="$('#newEvent').open = true; wizTop()">${T`Plan for an event`}</button></div>${o.after ? stagesHTML(o.after.stages) : ""}
    <div class="panel"><div class="rows">${o.weeks.map(w => `<div class="row focus-week ${w.past ? "past" : ""}">
      <span class="focus-w"><b>${T`Week ${w.no}`}</b><span class="muted">${w.current ? T`this week` : T`from ${fmtDateShort(w.date)}`}${w.back ? `, ${T`easy start after the break`}` : w.easy ? `, ${T`easier`}` : ""}</span></span>
      <span class="grow">${w.keys.map(k => `<span class="focus-s">${sportIcon(k.sport, "quality")}<span>${cap(bare(k.title))} <b>${k.step}</b></span>${k.result === "done" ? ic("check") : ""}</span>`).join("")}
        ${w.long ? `<span class="focus-s">${sportIcon(w.long.sport, "long")}<span>${w.long.sport === "run" ? T`Long run` : T`Long bike ride`} <b>${w.long.km} km</b></span></span>` : ""}</span></div>`).join("")}</div>
      <p class="muted">${T`Easy sessions, swimming and strength come on top. The coming weeks assume that you complete the hard sessions before.`}</p></div>
    ${o.progress.length ? `<div class="panel"><h3>${T`Is it working?`}</h3><table><thead><tr><th></th><th class="num">${T`Now`}</th><th class="num">${T`Before`}</th></tr></thead><tbody>${o.progress.map(p =>
      `<tr><td>${p.label}</td><td class="num delta ${p.good === true ? "good" : p.good === false ? "bad" : ""}"><b>${p.now}</b></td><td class="num">${p.before}</td></tr>`).join("")}</tbody></table>
      <p class="muted">${T`The last weeks compared with the weeks before.`}</p></div>` : ""}`;
}
// second click confirms: a plan with all its settings is gone after this
async function delEvent(id, btn) {
  if (!btn.dataset.sure) { btn.dataset.sure = 1; btn.textContent = T`Really delete?`; btn.style.color = "var(--risk)"; setTimeout(() => { delete btn.dataset.sure; btn.textContent = T`Delete`; btn.style.color = ""; }, 4000); return; }
  await api(`/api/events/${id}`, { method: "DELETE" }); loadEvents(); loadDashboard().catch(() => {});
}

const distName = km => ({ 5: "5 km", 10: "10 km", 21.0975: T`Half marathon`, 42.195: "Marathon" }[km] || `${num(km)} km`);
// weak points of the plan: open until you close them, then only new ones open the box again
const checksKey = id => `planChecks_${id}`;
function checksHTML(xs, id) {
  if (!xs.length) return "";
  let seen = []; try { seen = JSON.parse(localStorage.getItem(checksKey(id)) || "[]"); } catch {}
  return `<details class="fold" ${xs.some(x => !seen.includes(x.id)) ? "open" : ""} ontoggle="seenChecks(this, ${id}, '${xs.map(x => x.id).join()}')"><summary>${xs.length === 1 ? T`One note on this plan` : T`${xs.length} notes on this plan`}</summary>
    <ul class="plain-list">${xs.map(x => `<li>${esc(x.text)}</li>`).join("")}</ul></details>`;
}
function seenChecks(box, id, keys) {
  if (!box.open) try { localStorage.setItem(checksKey(id), JSON.stringify(keys.split(","))); } catch {}
}
let planReqSeq = 0;
async function showPlan(id) {
  const seq = ++planReqSeq;
  const p = await api(`/api/plan-overview/${id}`);
  if (seq !== planReqSeq) return;   // a newer showPlan() superseded this one
  const view = $("#planView");
  if (p.error) { view.innerHTML = `<p class="msg err">${p.error}</p>`; return; }
  const ev = p.event, rec = p.recommendation, maxH = Math.max(...p.weeks.map(w => w.hours));
  const days = daysTo(ev.date);
  let phase = null;
  const line = p.weeks.map((w, i) => {
    const n = p.weeks.filter(x => x.phase === w.phase).length;
    const head = w.phase !== phase ? `<div class="phase"><h2>${w.phase}</h2><span class="muted">${n === 1 ? T`1 week` : T`${n} weeks`}</span></div>` : "";
    phase = w.phase;
    const past = p.weeks.findIndex(x => x.current) > i;
    const key = w.is_race_week ? T`Race week` : w.after ? T`Recovery after ${esc(w.after.name)}` : [w.back ? T`Easy start after the break` : w.deload ? T`Recovery week` : "", ...w.key.map(k => k.title.replace(/^(Rad|Bike) – /, "$1: "))].filter(Boolean).join(", ");
    return `${head}<div class="stop ${past ? "done" : ""} ${w.current ? "current" : ""} ${w.deload ? "deload" : ""}">
      <button class="stop-row" aria-expanded="false" onclick="toggleStop(this)">
        <span class="stop-w"><b>${T`Week ${w.week}`}</b><span>${w.current ? T`this week` : T`from ${fmtDateShort(w.date)}`}</span></span>
        <span class="vol" style="--v:${(w.hours / maxH).toFixed(3)}"><i></i>${num(w.hours)} h</span>
        <span class="stop-long">${w.long ? `${w.long.km} km<small>${T` in one go`}</small>` : ""}</span>
        <span class="stop-key">${key}${w.started ? `${key ? ". " : ""}${T`${w.done_count} of ${w.sessions} done`}` : ""}</span>${ic("chev")}</button>
      <div class="stop-days hidden">${w.why.map(x => `<p class="muted">${x}</p>`).join("")}${w.sessions_list.map(s => `<div class="sess ${s.done ? "is-done" : ""}"><span class="dow">${s.second ? "" : s.day}</span>${sportIcon(s.sport, s.rest ? "rest" : s.kind)}
        <div>${s.rest ? `<span class="muted">${T`Rest day`}</span>` : `<b>${esc(shortTitle(s))}</b>${s.done ? ` <span class="sess-done">${T`done`}</span>` : ""} <span class="muted">${[s.dist, s.dur].filter(Boolean).join(", ")}</span><p>${cap(s.text || "")}</p>${exercises(s)}`}</div></div>`).join("")}</div></div>`;
  }).join("");
  view.innerHTML = `<div class="plan-top">
      <div><h1>${esc(ev.name)}</h1><p class="meta">${fmtDate(ev.date)}, ${ev.sport === "run" ? distName(ev.target_distance_km) : `${SPORT_LABEL[ev.sport]}, ${num(ev.target_distance_km)} km`}${ev.goal_time_s ? T`, goal ${fmtHMS(ev.goal_time_s)}` : ""}</p></div>
      ${days > 0 ? `<div class="plan-days"><b>${days}</b><span>${T`days to go`}</span></div>` : ""}</div>
    ${rec ? `<details class="fold" id="goalFold"><summary><span>${T`Goal: `}<span class="verdict ${rec.level}">${rec.verdict}</span></span></summary><ul class="plain-list">${rec.reasons.map(x => `<li>${x}</li>`).join("")}</ul>${trackHTML(p.track)}</details>` : ""}
    ${checksHTML(p.checks, ev.id)}
    ${racePrepHTML(p.race_prep, false)}
    <details class="fold"><summary>${T`Set up your training week`}</summary>
      <div id="evCfgEditor" class="cfg-grid">${cfgEditorHTML(ev.config || {}, { build: ev.sport === "run" })}</div>
      <div><button onclick="saveEventCfg(${ev.id})">${T`Save and replan`}</button><span id="evCfgMsg" class="msg inline"></span></div></details>
    <div class="line" id="line"><div class="rail" aria-hidden="true"><span class="rail-ride"></span><div class="loco"><img class="daylight" src="/static/loco.svg?v=50" alt="" /><img class="night" src="/static/loco-dark.svg?v=50" alt="" /></div></div>${line}
      <div class="terminus"><div class="cap"><h2>${esc(ev.name)}</h2><p>${fmtDate(ev.date)}${ev.goal_time_s ? `, ${fmtHMS(ev.goal_time_s)}` : ""}</p></div></div></div>
    ${stagesHTML(p.stages)}`;
  drawTrack(p.track); $("#goalFold")?.addEventListener("toggle", rideLine); rideLine();
}
function toggleStop(btn) {
  const stop = btn.parentElement, open = stop.classList.toggle("open");
  $(".stop-days", stop).classList.toggle("hidden", !open); btn.setAttribute("aria-expanded", open); rideLine();
}
// the 218 is sticky on the rail, so scrolling moves it along the weeks; here only the red
// track behind it and the week it stands at are updated
let rideQueued = false;
function rideLine() {
  const line = $("#line"); if (!line || activeTab !== "events") return;
  const r = line.getBoundingClientRect(), l = $(".loco", line).getBoundingClientRect(), y = l.top + l.height / 2;
  $(".rail-ride", line).style.setProperty("--ride", Math.min(1, Math.max(0, (y - r.top) / r.height)).toFixed(4));
  let best = null, dist = 1e9;
  $$(".stop", line).forEach(s => { const b = s.getBoundingClientRect(), d = Math.abs(b.top + 30 - y); if (d < dist) { dist = d; best = s; } });
  $$(".stop.at", line).forEach(s => s !== best && s.classList.remove("at")); best?.classList.add("at");
}
addEventListener("scroll", () => { if (!rideQueued) { rideQueued = true; requestAnimationFrame(() => { rideQueued = false; rideLine(); }); } }, { passive: true });
addEventListener("resize", rideLine);

// race-day plan: splits, gels, carb loading, checklist (open on the dashboard in the last 2 weeks)
function racePrepHTML(r, open) {
  if (!r) return "";
  const li = xs => xs.length ? `<ul class="plain-list">${xs.map(x => `<li>${x}</li>`).join("")}</ul>` : "";
  if (r.generic) return `<details class="fold"${open ? " open" : ""}><summary>${T`Race day`}${r.goal ? `: ${r.goal}` : ""}</summary><div class="rp-grid">${r.sections.map(x =>
    `<div><h3>${x.title}</h3>${x.text ? `<p>${x.text}</p>` : ""}${li(x.items)}</div>`).join("")}</div></details>`;
  return `<details class="fold"${open ? " open" : ""}><summary>${T`Race day: ${r.goal} (${r.pace})`}</summary><div class="rp-grid">
      <div><h3>${T`Pace`}</h3><p>${r.pacing}</p><div class="rp-splits">${r.splits.map(s => `<span>km ${num(s.km)} <b>${s.time}</b></span>`).join("")}</div></div>
      <div><h3>${T`Fuelling`}</h3><p>${r.fueling}</p>${r.gels.length ? `<p>${r.gels.map((g, i) => `${T`Gel ${i + 1}: <b>min ${g.min}</b>, around km ${num(g.km)}`}`).join("<br>")}</p>` : ""}${li(r.loading.map(x => `<b>${x.when}:</b> ${x.what}`))}</div>
      <div><h3>${T`Race week`}</h3>${li(r.checklist)}</div></div></details>`;
}
async function saveEventCfg(id) {
  const msg = $("#evCfgMsg");
  try {
    await api(`/api/events/${id}/config`, { method: "PUT", body: JSON.stringify(readCfg($("#evCfgEditor"))) });
    await showPlan(id); loadDashboard(); toast(T`Saved. The plan has been recalculated.`);
  } catch (e) { msg.className = "msg inline err"; msg.textContent = e.message; }
}
function renderFill(f) {
  if (!f || !f.active || !(f.bars || []).length) return "";
  return `<div class="weekfill">${f.bars.map(b => `<div class="wf-row"><span>${SPORT_LABEL[b.sport] || b.sport}</span>
      <span class="wf-track"><i class="wf-fill ${b.sport}" style="width:${Math.min(100, b.pct)}%"></i></span>
      <span class="wf-num">${T`<b>${num(b.done)}</b> of ${num(b.target)} km`}</span></div>`).join("")}</div>`;
}

// ---------- init ----------
(async function init() {
  showNightSwitch(0); api("/api/nights").then(d => showNightSwitch(d.stored)).catch(() => {});
  if (location.pathname !== "/") openPage(location.pathname, false);
  await loadDashboard(); await initConfigEditors();
  // fetch the rest while nothing else is going on, then the other tabs open at once
  (window.requestIdleCallback || setTimeout)(() => { needChart().catch(() => {}); needMap().catch(() => {}); });
})();
