// ---------- state ----------
let activeTab = "dashboard";
let allActs = [];
let actFilter = "all", actSort = "date", actDir = -1, dashWeeks = 12, actAll = false;
let volSport = "all", mapSportF = "all", anaView = "overview", weekView = "this";
const wcfg = { metric: "km", weeks: 12, stacked: true };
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
const pad = n => String(n).padStart(2, "0");
function fmtHMS(sec) { if (!sec) return "–"; sec = Math.round(sec); const h = ~~(sec / 3600), m = ~~((sec % 3600) / 60), s = sec % 60; return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`; }
function fmtDate(s) { if (!s) return ""; const p = String(s).slice(0, 10).split("-"); return p.length === 3 ? `${p[2]}.${p[1]}.${p[0]}` : s; }
function fmtDateShort(s) { if (!s) return ""; const p = String(s).slice(0, 10).split("-"); return p.length === 3 ? `${p[2]}.${p[1]}.` : s; }
function parseHMS(str) { if (!str) return null; const p = str.split(":").map(Number); if (p.some(isNaN)) return null; while (p.length < 3) p.unshift(0); return p[0] * 3600 + p[1] * 60 + p[2]; }
function paceSecPerKm(a) { const km = (a.distance_m || 0) / 1000, d = a.duration_s || 0; return (km < .1 || !d) ? null : d / km; }
function paceStr(a) {
  const m = a.distance_m || 0, d = a.duration_s || 0;
  if (m < 30 || !d) return "–";
  if (a.sport === "swim") { const p = d / (m / 100); return `${~~(p / 60)}:${pad(Math.round(p % 60))}/100m`; }
  if (a.sport === "bike") return (m / 1000 / (d / 3600)).toFixed(1) + " km/h";
  if (a.sport === "strength" || a.sport === "other") return "–";
  const p = d / (m / 1000); return `${~~(p / 60)}:${pad(Math.round(p % 60))}/km`;
}
function fmtPaceS(s) { return `${~~(s / 60)}:${pad(Math.round(s % 60))}`; }

// ---------- shared bits ----------
const ic = name => `<svg class="ic" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const SPORT_LABEL = { run: "Laufen", bike: "Rad", swim: "Schwimmen", strength: "Kraft", hike: "Wandern", multi: "Multisport", tri: "Triathlon", other: "Sonstiges" };
// colours live in style.css and change with the theme, so they are read when they are needed
const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const SPORT_COLOR = {};
["run", "bike", "swim", "strength", "hike", "multi", "other"].forEach(k => Object.defineProperty(SPORT_COLOR, k, { enumerable: true, get: () => css("--" + k) }));
// Garmin activity type → readable label (Yoga etc. are stored as sport "other")
const TYPE_LABEL = { yoga: "Yoga", hiit: "HIIT", strength_training: "Kraft", indoor_cardio: "Cardio", elliptical: "Crosstrainer",
  fitness_equipment: "Fitness", cross_country_skiing_ws: "Langlauf", badminton: "Badminton", hiking: "Wandern" };
const sportIcon = (sp, kind) => { const k = kind === "rest" ? "rest" : (SPORT_LABEL[sp] && sp !== "tri" ? sp : "other"); return `<span class="s-${k}" style="display:inline-flex">${ic(k)}</span>`; };
const LEVEL = { leicht: 1, mittel: 2, hart: 3 };
const lvl = i => LEVEL[i] ? `<span class="lvl lvl-${LEVEL[i]}" role="img" aria-label="Intensität ${i}" title="${i}"><i></i><i></i><i></i></span>` : "";
const esc = s => String(s ?? "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
const de = x => String(x).replace(".", ",");
// the icon already says which sport it is
const shortTitle = d => d.kind === "rest" ? "Ruhetag" : d.title.replace(/^Rad – /, "");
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
// the first page stands), so "Heute" does not wait for them
const libs = {};
const loadLib = src => libs[src] ||= new Promise((ok, fail) => {
  const css = src.endsWith(".css"), el = document.createElement(css ? "link" : "script");
  if (css) { el.rel = "stylesheet"; el.href = src; } else el.src = src;
  el.onload = ok; el.onerror = () => { delete libs[src]; fail(new Error("Eine Bibliothek konnte nicht geladen werden. Bist du online?")); };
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
  b.title = dark ? "Hell" : "Dunkel"; b.setAttribute("aria-label", dark ? "Zu heller Ansicht wechseln" : "Zu dunkler Ansicht wechseln");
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
// scroll engine (vendor/scrollcraft): drives the photo depth in the today card
let sc = null;
function scMount() { if (!window.ScrollCraft) return; if (sc) sc.destroy(); sc = ScrollCraft.mount(document); }

// ---------- tabs ----------
$$("[data-tab]").forEach(b => b.onclick = () => {
  $$("[data-tab]").forEach(x => x.classList.toggle("active", x === b));
  $$(".tab").forEach(x => x.classList.remove("active"));
  activeTab = b.dataset.tab; $("#" + activeTab).classList.add("active");
  scrollTo({ top: 0, behavior: "instant" });
  if (activeTab === "dashboard") sc?.layout();
  else if (activeTab === "analyse") loadAnalyse();
  else if (activeTab === "karte") loadMap();
  else if (activeTab === "events") loadEvents();
});

// ---------- status ----------
async function refreshStatus() {
  const s = await api("/api/status");
  const lab = $("#syncLabel"), btn = $("#syncNewBtn"), el = $("#connStatus");
  const days = s.last_sync ? Math.round((new Date().setHours(0, 0, 0, 0) - new Date(s.last_sync).setHours(0, 0, 0, 0)) / 864e5) : null;
  lab.innerHTML = days == null ? "Sync" : `<span class="wide">Zuletzt </span>${days === 0 ? "heute" : days === 1 ? "gestern" : `vor ${days} Tagen`}`;
  btn.title = "Neue Aktivitäten von Garmin holen";
  btn.classList.toggle("stale", days != null && days >= 2);
  btn.classList.toggle("hidden", !s.logged_in);
  el.textContent = s.logged_in ? `Verbunden.${s.last_sync ? ` Letzter Abgleich am ${fmtDate(s.last_sync)}, ${s.activity_count} Aktivitäten.` : ""}` : "Nicht verbunden.";
  $("#loginWrap").classList.toggle("hidden", s.logged_in);
  $("#logoutBtn").classList.toggle("hidden", !s.logged_in);
  $("#noData").classList.toggle("hidden", s.activity_count > 0);
  return s;
}

// ---------- today ----------
async function loadDashboard() {
  // every part appears as soon as its own answer is there
  await Promise.all([
    api("/api/suggestion").catch(() => null).then(renderSuggest).finally(() => $("#dashboard").classList.remove("loading")),
    api(`/api/summary?sport=all&weeks=${dashWeeks}`).then(renderCards),
    api("/api/activities?sport=all&limit=500").then(acts => { allActs = acts; renderActs(); }),
  ]);
}
$("#dashPeriod").onchange = e => { dashWeeks = +e.target.value; loadDashboard(); };

let lastSuggest = null, lastAnchorDate = null;
const PUSHABLE = ["easy", "recovery", "endurance", "long", "quality"];
const canPush = d => d && !d.done && (d.sport === "run" || d.sport === "bike") && PUSHABLE.includes(d.kind);
function renderSuggest(s) {
  if (!s) return;
  lastSuggest = s;
  renderToday(s); renderHints(s); renderWeek();
  $("#prepBox").innerHTML = racePrepHTML(s.race_prep, true);
  sc?.layout();
  return api("/api/home").then(renderGauges).catch(() => {});
}
// one ring per sport, like the rings on a watch: full circle = everything planned for the week is done
function ringsSvg(rings) {
  const W = rings.length > 3 ? 14 : 18, body = rings.map((r, i) => {
    const R = 92 - i * (W + 3), len = 2 * Math.PI * R, part = Math.min(1, r.pct / 100);
    return `<g class="s-${r.sport}"><circle class="ring-bg" cx="110" cy="110" r="${R}" stroke-width="${W}"/>
      ${part ? `<circle class="ring" cx="110" cy="110" r="${R}" stroke-width="${W}" stroke-dasharray="${(len * part).toFixed(1)} ${len.toFixed(1)}" style="--len:${(len * part).toFixed(1)}"/>` : ""}
      <svg class="ring-ic${part ? " on" : ""}" x="${110 - W * .36}" y="${110 - R - W * .36}" width="${W * .72}" height="${W * .72}" viewBox="0 0 24 24"><use href="#i-${r.sport}"/></svg></g>`; }).join("");
  return `<svg class="gauge" viewBox="0 0 220 220" role="img" aria-label="${rings.map(r => `${SPORT_NAME[r.sport]} ${r.pct} Prozent`).join(", ")}">${body}</svg>`;
}
// open arc with a colour run and a dot, no scale
function arcSvg(value, min, max, text) {
  const a = -130 + 260 * (Math.max(min, Math.min(max, value)) - min) / (max - min), pt = d => { const t = (d - 90) * Math.PI / 180; return `${(110 + 88 * Math.cos(t)).toFixed(1)} ${(110 + 88 * Math.sin(t)).toFixed(1)}`; };
  // short pieces, each a bit further along the colours: an SVG gradient cannot follow a curve
  const stops = [[0, "--g-tired"], [.32, "--g-build"], [.58, "--g-even"], [.8, "--g-fresh"], [1, "--g-fresh"]], N = 52;
  const color = t => { const k = Math.max(1, stops.findIndex(s => t <= s[0])), [a0, c0] = stops[k - 1], [a1, c1] = stops[k]; return `color-mix(in oklab, var(${c1}) ${Math.round((t - a0) / (a1 - a0) * 100)}%, var(${c0}))`; };
  const parts = Array.from({ length: N }, (_, i) => `<path class="arc${i === 0 || i === N - 1 ? " end" : ""}" style="stroke:${color(i / (N - 1))}" d="M${pt(-130 + 260 * i / N)}A88 88 0 0 1 ${pt(-130 + 260 * (i + 1) / N + (i < N - 1 ? .6 : 0))}"/>`);
  return `<svg class="gauge" viewBox="0 0 220 220" role="img" aria-label="Form ${text}">${parts[0] + parts[N - 1] + parts.slice(1, -1).join("")}
    <g class="arc-dot" style="--a:${a.toFixed(1)}deg"><circle cx="110" cy="22" r="13"/></g><text x="110" y="112">${text}</text></svg>`;
}
const SPORT_NAME = { run: "Laufen", bike: "Rad", swim: "Schwimmen", strength: "Kraft" };
const FORM_WORD = { fresh: "Frisch", balanced: "Ausgeglichen", building: "Im Aufbau", overload: "Stark ermüdet" };
const FORM_SUB = { fresh: "Gut erholt, bereit für ein Rennen", balanced: "Belastung und Erholung passen", building: "Normal in harten Wochen", overload: "Plan bald Erholung ein" };
let gaugesKey = "";
function renderGauges(h) {
  const key = JSON.stringify(h);
  if (key === gaugesKey) return;                      // same numbers: do not swing the needles again
  gaugesKey = key;
  const w = h.week, f = h.form, trained = h.days.filter(d => d.level).length;
  const card = (title, body, big, sub) => `<div class="panel gauge-card"><h3>${title}</h3>${body}<div class="g-value"><b>${big}</b><span class="muted">${sub}</span></div></div>`;
  $("#gauges").innerHTML = card("Wochenvolumen", ringsSvg(w.rings), `${w.pct} %`, `${de(w.done_h)} von ${de(w.total_h)} h`)
    + (f ? card("Form", arcSvg(f.value, -40, 30, signed(f.value)), FORM_WORD[f.state], FORM_SUB[f.state]) : "")
    + `<div class="panel gauge-card cal-card"><h3>Letzte 12 Wochen</h3><div class="cal" role="img" aria-label="${trained} Trainingstage in den letzten 12 Wochen">
        ${["Mo", "", "Mi", "", "Fr", "", "So"].map(d => `<span class="cal-day">${d}</span>`).join("")}${h.days.map(d => `<i class="l${d.level}${d.future ? " future" : ""}" title="${fmtDate(d.date)}: ${d.min ? `${d.min} min` : "Pause"}"></i>`).join("")}</div>
        <div class="g-value"><b>${trained}</b><span class="muted">Trainingstage</span></div></div>`;
}
function renderToday(s) {
  const t = s.today, g = s.goal, rest = t.kind === "rest", det = t.detail || {};
  const facts = rest ? [] : [det.dist, det.dur].filter(x => x && /\d/.test(x));
  const act = t.done ? "" : (canPush(t) ? `<button onclick="pushWorkout('${t.date}', this, 'todayMsg')">${ic("watch")}An Uhr senden</button>` : "");
  $("#todayBox").innerHTML = `<div class="today-main">
      <div class="today-date">Heute, ${t.weekday} ${fmtDateShort(t.date)}</div>
      <h1>${esc(shortTitle(t))}</h1>
      ${facts.length || !rest ? `<div class="today-facts">${facts.map(f => `<span>${f}</span>`).join("")}
        ${rest ? "" : `<span class="lvl-t">${lvl(t.intensity)}${cap(t.intensity)}</span>`}</div>` : ""}
      ${det.text ? `<p class="today-text">${cap(det.text)}</p>` : ""}
      ${t.second ? `<p class="today-second">${t.second.done ? ic("check") : sportIcon(t.second.sport, t.second.kind)}<span>${t.done && !t.second.done ? "Noch offen" : "Dazu"}: <b>${esc(shortTitle(t.second))}</b>${t.second.detail.dur ? `, ${t.second.detail.dur}` : ""}</span></p>` : ""}
      ${t.note ? `<p class="today-note">${t.note}</p>` : ""}
      <div class="today-actions">${act}<button class="ghost" onclick="openDayEditor('${t.date}')">Ändern</button></div>
      <div id="todayMsg" class="msg"></div>
    </div>
    ${g && !g.is_default ? `<div class="countdown"><b>${g.days_left}</b><span>Tage bis ${esc(g.name)}</span></div>` : ""}`;
}
// hints can be dismissed for the rest of the week, they come back next Monday
function renderHints(s) {
  const monday = s.week[0].date, hidden = warnHidden(monday);
  const shown = (s.warnings || []).filter(w => !hidden.includes(w));
  const missed = s.missed && !hidden.includes(s.missed) ? s.missed : null;
  $("#hintBox").innerHTML = (missed ? `<div class="hint"><div><p>${esc(missed)}</p><button class="ghost sm" onclick="rebalanceWeek('${monday}')">Rest der Woche neu verteilen</button></div>
    <button class="quiet" title="Für diese Woche ausblenden" aria-label="Hinweis für diese Woche ausblenden" onclick="hideWarns('${monday}', lastSuggest.missed)">${ic("x")}</button></div>` : "") + (shown.length ? `<div class="hint"><div>${shown.map(w => `<p>${w}</p>`).join("")}</div>
    <button class="quiet" title="Für diese Woche ausblenden" aria-label="Hinweis für diese Woche ausblenden" onclick="hideWarns('${monday}', ...lastSuggest.warnings)">${ic("x")}</button></div>` : "");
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
  const days = cur ? s.week : s.next_week, ph = cur ? s.phase : s.next_phase, monday = days[0].date;
  const item = (icon, title, text, fn) => `<button onclick="this.closest('details').open=false; ${fn}">${ic(icon)}<span>${title}<small>${text}</small></span></button>`;
  $("#weekBox").innerHTML = `<div class="sec-head">
      <div><h2>${cur ? "Diese Woche" : "Nächste Woche"}</h2>${phaseLine(ph)}</div>
      <div class="controls">
        ${s.next_week ? `<div class="seg"><button class="${cur ? "active" : ""}" onclick="setWeek('this')">Diese</button><button class="${cur ? "" : "active"}" onclick="setWeek('next')">Nächste</button></div>` : ""}
        <details class="menu"><summary>Woche ändern</summary><div class="menu-pop">
          ${item("watch", "An Garmin senden", "Lauf- und Radeinheiten in deinen Garmin-Kalender", `pushWeek('${monday}')`)}
          ${item("sync", "Rest der Woche neu verteilen", "Ab dem zuletzt geänderten Tag, frühere Tage bleiben", `rebalanceWeek('${monday}')`)}
          ${cur ? item("x", "Meine Änderungen verwerfen", "Zurück zum Plan dieser Woche", `resetWeek('${monday}')`) : ""}
        </div></details>
      </div></div>
    ${cur ? renderFill(s.fill) : ""}
    <div class="week">${days.map(dayCard).join("")}</div>
    <div class="msg" id="weekMsg"></div>`;
}
// phase, week number, recovery week / extra run
function phaseLine(ph) {
  if (!ph) return "";
  return `<p class="muted week-sub">${ph.phase}, Woche ${ph.week_no} von ${ph.total}${ph.deload ? ". Entlastungswoche" : ""}${ph.ramp_start ? `. Ab jetzt ${ph.runs} Läufe` : ""}</p>`;
}
function dayCard(d) {
  const rest = d.kind === "rest", det = d.detail || {};
  const meta = rest || d.skipped || d.moved ? "" : [det.dist, det.dur].filter(Boolean).join("<br>");
  let state;
  if (d.check) state = `<span class="d-state ${d.check.ok === true ? "ok" : d.check.ok === false ? "warn" : "plain"}" title="${esc(d.check.text)}">${d.check.ok === true ? ic("check") : ""}${esc(cap(d.check.short))}</span>`;
  else if (d.done) state = `<span class="d-state ok">${ic("check")}${d.moved_from ? `statt ${d.moved_from}` : "Erledigt"}</span>`;
  else if (d.skipped) state = `<span class="d-state plain">Pausiert</span>`;
  else if (d.moved) state = `<span class="d-state plain">Verschoben</span>`;
  else state = rest ? "<span class=\"d-state\"></span>" : `<span class="d-state plain">${lvl(d.intensity)}</span>`;
  return `<button class="day ${d.is_today ? "today-col" : ""} ${rest ? "rest" : ""} ${d.skipped || d.moved ? "skipped" : ""}" onclick="openDayEditor('${d.date}')">
      <span class="d-date"><b>${d.is_today ? "Heute" : d.day}</b> ${fmtDateShort(d.date)}${d.edited ? `<span title="von dir geändert" style="margin-left:auto">${ic("edit")}</span>` : ""}</span>
      <span class="d-ic">${sportIcon(d.sport, d.kind)}</span>
      <span class="d-title" lang="de">${esc(shortTitle(d))}</span>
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
    { kind: "easy", title: "Lockerer Dauerlauf", intensity: "leicht" },
    { kind: "long", title: "Longrun", intensity: "mittel" },
    { kind: "quality", title: "Intervalle (VO₂max)", intensity: "hart" },
    { kind: "quality", title: "Tempo-/Schwellenlauf", intensity: "hart" },
    { kind: "recovery", title: "Regenerationslauf", intensity: "leicht" },
  ],
  bike: [
    { kind: "endurance", title: "Grundlage (GA1)", intensity: "leicht" },
    { kind: "long", title: "Lange Ausfahrt", intensity: "mittel" },
    { kind: "quality", title: "Sweetspot / Schwelle", intensity: "hart" },
    { kind: "quality", title: "VO₂max-Intervalle", intensity: "hart" },
  ],
  swim: [
    { kind: "easy", title: "Lockeres Schwimmen", intensity: "leicht" },
    { kind: "quality", title: "Schwimm-Intervalle", intensity: "hart" },
  ],
  strength: [
    { kind: "strength", title: "Kraft groß", intensity: "mittel" },
    { kind: "strength", title: "Kraft klein", intensity: "leicht" },
  ],
};
const SECOND_MENU = [["strength", 0], ["strength", 1], ["run", 0], ["bike", 0], ["swim", 0]].map(([sp, i]) => ({ sport: sp, ...SESSION_MENU[sp][i] }));
const findDay = date => [...(lastSuggest?.week || []), ...(lastSuggest?.next_week || [])].find(x => x.date === date);
function openDayEditor(date) {
  const d = findDay(date), det = d?.detail || {};
  const opt = (sp, o) => `<button onclick='applyOverride("${date}",${JSON.stringify({ sport: sp, ...o })})'>${sportIcon(sp, o.kind)}${o.title}${o.kind === "rest" ? "" : lvl(o.intensity)}</button>`;
  let html = `<div class="muted">${d ? d.day + " " : ""}${fmtDate(date)}</div><h2>${d ? esc(shortTitle(d)) : "Tag"}</h2>`;
  if (d) {
    const facts = d.kind === "rest" ? "" : [det.dist, det.dur].filter(Boolean).join(", ");
    html += `<p class="day-now">${facts ? `<b>${facts}</b><br>` : ""}${cap(det.text || "")}</p>`;
    if (d.check) html += `<p class="day-now muted">${esc(d.check.text)}</p>`;
  }
  if (canPush(d)) html += `<button class="wide-btn" onclick="pushWorkout('${date}', this, 'pushMsg')">${ic("watch")}An Uhr senden</button><div id="pushMsg" class="msg"></div>`;
  if (d && !d.past && !d.done && d.kind !== "rest" && d.sport !== "strength") {
    html += `<h3>Dauer</h3><div class="scale-row">
        <button class="ghost" onclick='shortenTo("${date}",40)'>unter 45 min</button>
        <button class="ghost" onclick='shortenTo("${date}",55)'>unter 1 h</button>
        <button class="ghost" onclick='applyScale("${date}",1)'>normal</button>
        <button class="ghost" onclick='applyScale("${date}",1.3)'>länger</button></div>`;
  }
  if (d && (d.second || !d.past)) {
    const x = d.second, set = (o, inner) => `<button onclick='setSecond("${date}",${JSON.stringify(o)})'>${inner}</button>`;
    html += `<h3>Zweite Einheit</h3>${x ? `<p class="day-now"><b>${esc(shortTitle(x))}</b>${x.detail.dur ? `, ${x.detail.dur}` : ""}<br>${esc(x.check?.text || x.detail.text || "")}</p>` : ""}`;
    if (!d.past && !x?.done) html += `<div class="opts">${SECOND_MENU.filter(o => o.sport !== d.sport && o.title !== x?.title)
      .map(o => set(o, sportIcon(o.sport, o.kind) + o.title + lvl(o.intensity))).join("")}${x ? set({ kind: "none" }, ic("x") + "Keine zweite Einheit") : ""}</div>`;
  }
  html += `<h3>Stattdessen</h3><div class="opts">${opt("run", { kind: "rest", title: "Ruhetag / Pause", intensity: "leicht" })}
    ${["run", "bike", "swim", "strength"].map(sp => SESSION_MENU[sp].map(o => opt(sp, o)).join("")).join("")}</div>
    ${d?.edited || d?.second?.edited ? `<button class="ghost wide-btn" onclick="resetOverride('${date}')">Zurück zum Plan</button>` : ""}`;
  $("#dayModalContent").innerHTML = html;
  $("#dayModal").classList.remove("hidden");
  $("#dayModal .modal-card").scrollTop = 0;
}
async function pushWorkout(date, btn, msgId) {
  const msg = $("#" + msgId);
  btn.disabled = true; msg.className = "msg"; msg.textContent = "Wird gesendet …";
  try {
    const r = await api("/api/workout/push", { method: "POST", body: JSON.stringify({ date }) });
    msg.className = "msg ok"; msg.textContent = r.scheduled
      ? `„${r.name}“ steht am ${fmtDateShort(date)} im Garmin-Kalender. Auf der Uhr nach dem nächsten Sync.`
      : `„${r.name}“ ist hochgeladen, aber ohne Termin. Leg ihn in Garmin Connect fest.`;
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
async function shortenTo(date, targetMin) {
  const d = findDay(date);
  if (!d) return;
  lastAnchorDate = date;
  const r = await api("/api/plan/override", { method: "POST", body: JSON.stringify({
    date, sport: d.sport, kind: d.kind, title: d.title, intensity: d.intensity, target_min: targetMin }) });
  $("#dayModal").classList.add("hidden");
  renderSuggest(r);
}
async function applyScale(date, scale) {
  const d = findDay(date);
  if (!d) return;
  lastAnchorDate = date;
  const r = await api("/api/plan/override", { method: "POST", body: JSON.stringify({
    date, sport: d.sport, kind: d.kind, title: d.title, intensity: d.intensity, scale }) });
  $("#dayModal").classList.add("hidden");
  renderSuggest(r);
}
async function rebalanceWeek(weekMonday) {
  const r = await api("/api/plan/rebalance", { method: "POST", body: JSON.stringify({ week_monday: weekMonday, anchor_date: lastAnchorDate }) });
  renderSuggest(r);
}
async function pushWeek(monday) {
  const msg = $("#weekMsg");
  msg.className = "msg"; msg.textContent = "Wird an Garmin gesendet …";
  try {
    const r = await api("/api/workout/push-week", { method: "POST", body: JSON.stringify({ week_monday: monday }) });
    let t = r.sent.length
      ? `Im Garmin-Kalender: ${r.sent.map(x => `${x.day} ${x.title}`).join(", ")}.`
      : "In dieser Woche ist keine Lauf- oder Radeinheit mehr offen.";
    if (r.removed.length) t += ` Alte Einträge entfernt: ${r.removed.join(", ")}.`;
    if (r.errors.length) t += ` Nicht geklappt: ${r.errors.map(e => e.day).join(", ")}.`;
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
const signed = n => (n > 0 ? "+" : n < 0 ? "−" : "") + de(Math.abs(n));
function renderCards(s) {
  const cards = [
    stat("Pro Woche", `${de(s.weekly_hours)} <small>h</small>`, `${de(s.weekly_km)} km Laufen und Rad`),
    stat("Laufen", `${de(s.run.km)} <small>km</small>`, `${s.run.count}×, längster ${de(s.run.longest_km)} km`, sportIcon("run")),
    stat("Rad", `${de(s.bike.km)} <small>km</small>`, `${s.bike.count}×, längste ${de(s.bike.longest_km)} km`, sportIcon("bike")),
  ];
  if (s.swim.count) cards.push(stat("Schwimmen", `${de((s.swim.meters / 1000).toFixed(1))} <small>km</small>`, `${s.swim.count}×`, sportIcon("swim")));
  $("#statCards").innerHTML = cards.join("");
}

const ACT_VAL = { date: a => a.start_time || "", sport: a => a.sport || "", name: a => (a.name || "").toLowerCase(),
  dist: a => a.distance_m || 0, dur: a => a.duration_s || 0, hr: a => a.avg_hr || 0, pace: a => actFilter === "bike" ? -(a.power_w || 0) : paceSecPerKm(a) ?? 1e9 };
// rides: watts (speed only if the ride was recorded without power), everything else: pace
const effortStr = a => a.sport === "bike" && a.power_w ? `${a.power_w} W` : paceStr(a) === "–" ? "" : de(paceStr(a));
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
  $("#actMore").textContent = total > 10 ? (actAll ? "Weniger anzeigen" : `${Math.min(total, 50)} anzeigen`) : "";
  $("#actMore").classList.toggle("hidden", total <= 10);
  $("#actPace").textContent = { all: "Tempo / Watt", bike: "Watt (NP)" }[actFilter] || "Tempo";
  const tb = $("#actTable tbody");
  tb.innerHTML = list.length ? list.map(a => `<tr onclick="openDetail(${a.id})">
    <td>${fmtDateShort(a.start_time)}<span class="wide">${String(a.start_time).slice(0, 4)}</span></td>
    <td><button class="act-name" title="${TYPE_LABEL[a.type_key] || SPORT_LABEL[a.sport] || a.sport}">${sportIcon(a.sport)}<span>${esc(a.name) || TYPE_LABEL[a.type_key] || SPORT_LABEL[a.sport]}</span></button></td>
    <td class="num">${a.distance_m > 50 ? de((a.distance_m / 1000).toFixed(1)) : ""}</td>
    <td class="num">${fmtHMS(a.duration_s)}</td>
    <td class="num wide">${effortStr(a)}</td>
    <td class="num wide">${a.avg_hr ? Math.round(a.avg_hr) : ""}</td></tr>`).join("") : `<tr><td colspan="6" class="muted">Keine Aktivitäten in diesem Zeitraum.</td></tr>`;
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
  if (view === "run") { const [r] = await get("/api/run-analysis"); renderVo2(r.vo2); renderRoad(r.road); renderPace(r.pace); renderLongRuns(r.long); renderCompare(r.compare); renderHeat(r.heat); }
  else if (view === "bike") { const [b, c] = await get("/api/bike", "/api/power-curve"); renderBike(b); renderCurve(c); }
  else if (view === "load") {
    const [f, ins, vol] = await get("/api/form", "/api/insights", `/api/weekly?sport=${volSport}&weeks=${wcfg.weeks}&metric=${wcfg.metric}`);
    renderFormChart(f); renderZones(ins.zones); renderVolume(vol);
  } else { const [pred, bests] = await get("/api/predictions?sport=run", "/api/bests?sport=run"); renderPredictions(pred); renderBests(bests); }
}
function showAna(v) { $(`#anaView [data-v=${v}]`).click(); scrollTo({ top: 0 }); }
const DIR = { up: "besser", down: "schlechter", flat: "gleich" };
function renderOverview(o) {
  $("#ovCards").innerHTML = o.cards.map(c => `<button class="ov-card" onclick="showAna('${c.view}')"><span class="ov-k">${c.title}</span>
      <span class="ov-h ${c.dir}"><i role="img" aria-label="${DIR[c.dir]}">${ic("arrow")}</i>${c.head}</span><span class="ov-t">${c.text}</span></button>`).join("")
    || `<div class="panel"><p class="muted">Noch nicht genug Daten. Nach ein paar Wochen Training steht hier, was besser und was schlechter wird.</p></div>`;
  $("#ovFocus").innerHTML = o.focus ? `<div class="panel ov-focus"><h3>Worauf du achten kannst</h3><p>${o.focus}</p></div>` : "";
  $("#ovFigures").innerHTML = o.figures.map(f => stat(f.k, f.v, f.s)).join("");
  $("#ovFigures").classList.toggle("hidden", !o.figures.length);
}
segInit("#anaView", "v", v => { anaView = v; $(`#anaView [data-v=${v}]`).scrollIntoView({ block: "nearest", inline: "center" }); loadAnalyse(); });
$("#loadWeatherBtn").onclick = async () => {
  const btn = $("#loadWeatherBtn"), msg = $("#weatherMsg"); btn.disabled = true;
  msg.textContent = "Temperaturen werden geladen, das kann dauern …";
  try {
    const r = await api("/api/weather/sync", { method: "POST", body: JSON.stringify({ sport: "run", days: 0, limit: 150 }) });
    msg.textContent = `${r.total} Läufe mit Temperatur, ${r.fetched} davon neu.` + (r.remaining ? ` ${r.remaining} fehlen noch, dafür noch einmal laden.` : "");
    loadAnalyse();
  } catch (e) { msg.textContent = e.message; }
  finally { btn.disabled = false; }
};
function renderHeat(h) {
  const box = $("#heatBox");
  if (!h || !h.available) { box.innerHTML = `<p class="muted">Dafür fehlen noch Läufe mit Temperatur.</p>`; return; }
  box.innerHTML = `<table><thead><tr><th>Temperatur</th><th class="num">Tempo</th><th class="num">Ø Puls</th><th class="num">Läufe</th></tr></thead><tbody>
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
  if (!c.available) { $("#curveBox").innerHTML = `<p class="muted">Dafür fehlen Fahrten mit Leistungsmesser aus den letzten 90 Tagen.</p>`; return; }
  const ds = (label, data, color, w) => ({ label, data, borderColor: color, backgroundColor: color, borderWidth: w, pointRadius: 4 });
  const opt = lineScales(); Object.assign(opt.y, { type: "logarithmic", min: 100, max: 1600 });   // sprint and hour in one picture
  opt.y.ticks = { ...AX, autoSkip: false, callback: v => [100, 200, 400, 800, 1600].includes(v) ? v : null }; opt.y.afterBuildTicks = a => { a.ticks = [100, 200, 400, 800].map(value => ({ value })); };
  const all = [...c.now, ...c.before].filter(Boolean); opt.y.max = Math.max(...all) * 1.15; opt.y.min = Math.min(100, ...all);
  curveChart = new Chart($("#curveChart"), { type: "line", data: { labels: c.labels, datasets: [ds("Letzte 90 Tage", c.now, SPORT_COLOR.bike, 3), ds("90 Tage davor", c.before, css("--other"), 2)] },
    options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { align: "start" }, tooltip: { callbacks: { label: x => `${x.dataset.label}: ${x.parsed.y} W` } } }, scales: opt } });
  const w = v => v ? `${v} W` : "–";
  $("#curveBox").innerHTML = `<table><thead><tr><th>Dauer</th><th class="num">Letzte 90 Tage</th><th class="num">Davor</th><th class="num">Vor einem Jahr</th></tr></thead><tbody>
    ${c.labels.map((l, i) => `<tr><td>${l}</td><td class="num"><b>${w(c.now[i])}</b></td><td class="num">${w(c.before[i])}</td><td class="num muted">${w(c.year[i])}</td></tr>`).join("")}</tbody></table>
    <p class="muted" style="margin-top:12px">Das sind Bestwerte aus normalen Fahrten. Ohne harte Einheit über genau diese Dauer fällt der Wert niedriger aus, als du könntest.</p>`;
}
function renderBike(b) {
  $("#ftpInput").value = b.ftp || "";
  const st = b.stats;
  $("#bikeStats").innerHTML = [
    stat("FTP", `${b.ftp || "–"} <small>W</small>`, "Schwellenleistung"),
    stat("Gesamt", `${st.km} <small>km</small>`, `${st.count} Fahrten, ${st.hours} h`),
    stat("Längste Fahrt", `${de(st.longest_km)} <small>km</small>`, `höchstens ${st.elevation} Hm`),
    stat("Beste Leistung", `${st.best_power || "–"} <small>W</small>`, "NP einer Fahrt"),
  ].join("");
  $("#bikeZones").innerHTML = b.zones.length ? `<table><tbody>${b.zones.map(z => `<tr><td>${z.name}</td><td class="num"><b>${z.lo}–${z.hi}</b> W</td></tr>`).join("")}</tbody></table>`
    : `<p class="muted">Trag oben deine FTP ein, dann erscheinen hier die Zonen.</p>`;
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
        tooltip: { filter: c => c.parsed.y > 0, callbacks: { label: c => `${c.dataset.label}: ${de(c.parsed.y)} ${wv.unit}` } } }, scales: sc2 } });
}
const zoneBar = (pct, click) => `<div class="zonebar">${pct.map((p, i) => p > 0 ? `<button class="z${i}" ${click ? `onclick="showZoneActivities(${i})"` : "tabindex=-1"} title="Zone ${i + 1}: ${p} %" style="width:${p}%;background:${ZC[i]}">${p >= 7 ? "Z" + (i + 1) : ""}</button>` : "").join("")}</div>`;
const zoneTrio = (a, b, c) => `<div class="trio"><span><b>${a} %</b> locker (Z1–2)</span><span><b>${b} %</b> mittel (Z3)</span><span><b>${c} %</b> hart (Z4–5)</span></div>`;
async function showWeekDetail(index) {
  const start = curWv && curWv.week_starts[index];
  if (!start) return;
  const box = $("#volumeDetail");
  const d = await api(`/api/week-detail?start=${start}`);
  box.innerHTML = `<div class="week-detail-box"><div class="wdh"><h3>Woche ab ${fmtDate(start)}</h3>
      <button class="quiet icon-only" aria-label="Schließen" onclick="document.getElementById('volumeDetail').innerHTML=''">${ic("x")}</button></div>
    <p class="muted">${d.count} Einheiten, ${de(d.hours)} h, ${de(d.km)} km</p>
    <div class="rows">${d.activities.map(a => `<button class="row" onclick="openDetail(${a.id})">${sportIcon(a.sport)}<span class="grow">${esc(a.name || SPORT_LABEL[a.sport])}<br><span class="muted">${fmtDateShort(a.date)}${a.avg_hr ? `, Ø Puls ${Math.round(a.avg_hr)}` : ""}</span></span>
      <span class="num">${a.km ? de(a.km) + " km<br>" : ""}<span class="muted">${fmtHMS(a.duration_s)}</span></span></button>`).join("") || `<p class="muted">Keine Aktivitäten.</p>`}</div>
    ${d.has_zones ? zoneBar(d.zone_pct) + zoneTrio(d.zone_pct[0] + d.zone_pct[1], d.zone_pct[2], d.zone_pct[3] + d.zone_pct[4]) : ""}</div>`;
}
segInit("#volSport", "s", v => { volSport = v; loadAnalyse(); });
segInit("#metricToggle", "metric", v => { wcfg.metric = v; loadAnalyse(); });
$("#horizon").onchange = e => { wcfg.weeks = +e.target.value; loadAnalyse(); };

const FORM_EXPLAIN = `<details class="explain"><summary>Was bedeuten die Werte?</summary><div class="explain-body">
  <p>Jede Einheit erzeugt eine Trainingslast (Garmin Training Load, sonst Dauer mal Intensität).</p>
  <p><b>Fitness</b> ist der Schnitt deiner Last über 42 Tage und ändert sich langsam. <b>Ermüdung</b> ist der Schnitt über 7 Tage.</p>
  <p><b>Form</b> ist Fitness minus Ermüdung. Vor einem Rennen soll sie im Plus sein, im Aufbau sind −10 bis −25 normal.</p></div></details>`;
// named areas behind the curve, so a value explains itself (limits as in form_curve)
const FORM_BANDS = [[8, Infinity, "--form-fresh", "Frisch"], [-10, 8, "--form-even", "Ausgeglichen"], [-25, -10, "--form-build", "Im Aufbau"], [-Infinity, -25, "--form-tired", "Stark ermüdet"]];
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
  if (!f.available) { $("#formLegend").innerHTML = `<p class="muted">Noch nicht genug Daten.</p>`; $("#formStats").innerHTML = ""; return; }
  $("#formStats").innerHTML = stat("Form", signed(f.form), f.message) + stat("Fitness", de(f.fitness), "Schnitt über 42 Tage") + stat("Ermüdung", de(f.fatigue), "Schnitt über 7 Tage");
  const line = (id, data, color, name, extra = {}, plugins = []) => { const sc2 = lineScales(10); Object.assign(sc2.y, extra);
    return new Chart($(id), { type: "line", plugins, data: { labels: f.labels.map(fmtDateShort), datasets: [{ label: name, data, borderColor: color, borderWidth: 2.5, tension: .3, pointRadius: 0, pointHoverRadius: 5, pointBackgroundColor: color }] },
      options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { display: false }, tooltip: { callbacks: { label: c => `${name}: ${de(c.parsed.y)}` } } }, scales: sc2 } }); };
  formChart = line("#formChart", f.tsb, css("--sc-ink"), "Form", { grid: { display: false }, suggestedMin: -30, suggestedMax: 15 }, [formBands]);
  const two = (label, data, color) => ({ label, data, borderColor: color, backgroundColor: color, borderWidth: 2.5, tension: .3, pointRadius: 0, pointHoverRadius: 5 });
  const sc3 = lineScales(10); sc3.y.beginAtZero = true;
  fitChart = new Chart($("#fitChart"), { type: "line", data: { labels: f.labels.map(fmtDateShort), datasets: [two("Fitness (42 Tage)", f.ctl, SPORT_COLOR.run), two("Ermüdung (7 Tage)", f.atl, css("--fatigue"))] },
    options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { align: "start" }, tooltip: { callbacks: { label: c => `${c.dataset.label}: ${de(c.parsed.y)}` } } }, scales: sc3 } });
  $("#formLegend").innerHTML = FORM_EXPLAIN;
}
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
  if (!v.available) { $("#vo2Stats").innerHTML = ""; $("#vo2Note").innerHTML = `<p class="muted">Garmin hat noch keinen Wert geliefert. Er kommt nach ein paar Läufen mit Puls und GPS.</p>`; return; }
  const today = dayNo(new Date().toISOString().slice(0, 10)), g = v.goal, one = x => de(x.toFixed(1));
  let from = vo2Months ? today - Math.round(vo2Months * 30.44) : dayNo(v.points[0][0]);
  const pts = v.points.map(([d, y]) => ({ x: dayNo(d), y })).filter(p => p.x >= from);
  const st = (k, val, sub) => `<div><span class="muted">${k}</span><b>${val}</b><span class="muted">${sub}</span></div>`;
  $("#vo2Stats").innerHTML = st("Aktuell", one(v.now), fmtDate(v.date)) + st("Höchster Wert in 12 Monaten", one(v.best.value), fmtDate(v.best.date))
    + (v.year_ago ? st("Vor einem Jahr", one(v.year_ago), `heute ${signed(+(v.now - v.year_ago).toFixed(1))}`) : "") + (g ? st(`Nötig für ${g.time}`, one(g.needs), v.now >= g.needs ? "erreicht" : `es fehlen ${one(g.needs - v.now)}`) : "");
  const col = SPORT_COLOR.run, sc = lineScales(), ys = pts.map(p => p.y).concat(g ? [g.needs] : []);
  Object.assign(sc.y, { min: 2 * Math.floor((Math.min(...ys) - .5) / 2), max: 2 * Math.ceil((Math.max(...ys) + .5) / 2) }); sc.y.ticks = { ...AX, stepSize: 2, precision: 0 };
  const span = today - from, step = span < 250 ? 1 : span < 500 ? 2 : span < 1100 ? 4 : 12;
  sc.x = { type: "linear", min: from, max: today + 2, grid: { display: false }, border: NOBORDER, ticks: { ...AX, maxRotation: 0, autoSkip: false, callback: n => { const d = dayIso(n); return `${d.slice(5, 7)}/${d.slice(2, 4)}`; } },
    afterBuildTicks: ax => { const t = [], d = new Date(dayIso(from) + "T00:00Z"); d.setUTCDate(1); d.setUTCMonth(d.getUTCMonth() + 1); while (d.getUTCMonth() % step) d.setUTCMonth(d.getUTCMonth() + 1);
      for (; dayNo(d.toISOString().slice(0, 10)) <= today; d.setUTCMonth(d.getUTCMonth() + step)) t.push({ value: dayNo(d.toISOString().slice(0, 10)) }); ax.ticks = t; } };
  const fill = ({ chart: { ctx, chartArea: a } }) => { if (!a) return "transparent"; const h = ctx.createLinearGradient(0, a.top, 0, a.bottom); h.addColorStop(0, col + "40"); h.addColorStop(1, col + "00"); return h; };
  vo2Chart = new Chart($("#vo2Chart"), { type: "line", plugins: [goalLine],
    data: { datasets: [{ data: pts, borderColor: col, backgroundColor: fill, fill: "start", borderWidth: 2.5, cubicInterpolationMode: "monotone", pointRadius: pts.length > 160 ? 0 : 3, pointHoverRadius: 6, pointBackgroundColor: col }] },
    options: { interaction: { intersect: false, mode: "nearest", axis: "x" }, scales: sc, plugins: { legend: { display: false }, goalLine: g ? { value: g.needs, text: `${one(g.needs)} für ${g.time}` } : {},
      tooltip: { displayColors: false, callbacks: { title: c => fmtDate(dayIso(c[0].parsed.x)), label: c => `VO₂max ${one(c.parsed.y)}` } } } } });
  $("#vo2Note").innerHTML = `<p class="muted">Alle Werte kommen direkt von Garmin.</p>`;
}
let roadChart;
function renderRoad(r) {
  roadChart?.destroy(); roadChart = null;
  $("#roadPanel").classList.toggle("hidden", !r.available);
  if (!r.available) return;
  $("#roadTitle").textContent = `Dein Weg zum ${r.name}`;
  const st = (k, val, sub) => `<div><span class="muted">${k}</span><b>${val}</b><span class="muted">${sub}</span></div>`;
  $("#roadStats").innerHTML = st("Kilometer pro Woche", `${r.avg} km`, "Schnitt der letzten 4 Wochen") + st("Längster Lauf", `${r.longest} km`, "in den letzten 6 Wochen")
    + (r.peak_km ? st("Höchste Woche im Plan", `${r.peak_km} km`, "so weit geht es noch hoch") + st("Längster Lauf im Plan", `${r.peak_long} km`, "vor dem Rennen") : "");
  const run = SPORT_COLOR.run, w = r.weeks, gap = css("--panel");
  const ds = (label, data, color) => ({ label, data, backgroundColor: color, stack: "w", borderColor: gap, borderWidth: { top: 2 }, borderRadius: 4, maxBarThickness: 34 });
  const sc = lineScales(10); sc.x.stacked = sc.y.stacked = true; sc.y.beginAtZero = true;
  roadChart = new Chart($("#roadChart"), { type: "bar", data: { labels: w.map(x => x.race ? "Rennen" : fmtDateShort(x.date)),
      datasets: [ds("Longrun", w.map(x => x.long), run), ds("Weitere Läufe", w.map(x => +(x.done - x.long).toFixed(1)), run + "80"), ds("Geplant", w.map(x => x.open), css("--track"))] },
    options: { interaction: { intersect: false, mode: "index" }, scales: sc, plugins: { legend: { align: "start" }, tooltip: { filter: c => c.parsed.y > 0,
      callbacks: { title: c => w[c[0].dataIndex].race ? "Rennwoche" : `Woche ab ${c[0].label}`, label: c => `${c.dataset.label}: ${de(c.parsed.y)} km${c.datasetIndex === 2 && w[c.dataIndex].plan_long ? `, längster Lauf ${w[c.dataIndex].plan_long} km` : ""}` } } } } });
}
function renderPace(e) {
  effChart?.destroy(); effChart = null;
  $("#effChart").parentElement.classList.toggle("hidden", !e.available);
  if (!e.available) { $("#effNote").innerHTML = `<p class="muted">Dafür fehlen noch lockere Läufe mit Puls.</p>`; return; }
  $("#paceTitle").textContent = `Lockeres Tempo bei Puls ${e.pulse}`;
  effChart = simpleLine("effChart", e.labels.map(fmtDateShort), e.values, SPORT_COLOR.run);
  const o = effChart.options; o.scales.y.reverse = true; o.scales.y.ticks.callback = v => fmtPaceS(v); o.scales.y.ticks.stepSize = 15;
  o.plugins.tooltip.callbacks = { title: c => `Woche ab ${c[0].label}`, label: c => `${fmtPaceS(c.parsed.y)} /km` }; effChart.update();
  const t = e.trend, word = t && { up: "Du bist schneller geworden", down: "Du bist langsamer geworden", flat: "Das ist etwa gleich geblieben" }[t.dir];
  $("#effNote").innerHTML = `<p>${t ? `${word}: ${t.now} /km in den letzten vier Wochen, ${t.before} /km in den acht Wochen davor.` : "Für einen Trend fehlen noch lockere Läufe."}</p>
    <details class="explain"><summary>Wie wird das gerechnet?</summary><div class="explain-body"><p>Es zählen nur lockere Läufe. Ihr Tempo wird auf Puls ${e.pulse} umgerechnet, deinen üblichen Puls dabei. Weiter oben heißt schneller.
      Hitze und müde Beine drücken den Wert, deshalb zählt der Verlauf über Wochen und nicht der einzelne Punkt.</p></div></details>`;
}
function renderLongRuns(l) {
  $("#longBox").innerHTML = l.available ? `<p>So viel Tempo hast du in der zweiten Hälfte bei gleichem Puls verloren. Unter ${l.steady} % gilt als stabil.</p>
    <div class="rows">${l.rows.map(r => { const v = Math.max(0, r.drift), ok = v < l.steady;
      return `<button class="row long-row" onclick="openDetail(${r.id})"><span class="grow"><b>${de(r.km)} km</b><br><span class="muted">${fmtDate(r.date)}, ${r.pace} /km${r.hr ? `, Puls ${r.hr}` : ""}</span></span>
        <span class="drift ${ok ? "ok" : "warn"}"><i><u style="width:${Math.min(100, v * 10)}%"></u></i><b>${v < .5 ? "kein Verlust" : `${de(v.toFixed(1))} %`}</b></span></button>`; }).join("")}</div>
    <details class="explain"><summary>Wie wird das gerechnet?</summary><div class="explain-body"><p>Meter pro Herzschlag in der ersten und zweiten Hälfte. Die ersten 10 Minuten und Pausen zählen nicht mit. Läufe ab 75 min und 12 km aus den letzten 12 Monaten.</p></div></details>`
    : `<p class="muted">Dafür fehlen Läufe ab 75 min mit Pulsverlauf.</p>`;
}
function renderCompare(c) {
  $("#compareBox").innerHTML = c.available ? `<table><thead><tr><th></th><th class="num">Letzte ${c.days} Tage</th><th class="num">Vor einem Jahr</th><th class="num">Unterschied</th></tr></thead><tbody>
    ${c.rows.map(r => `<tr><td>${r.label}</td><td class="num"><b>${r.now}</b></td><td class="num">${r.then}</td><td class="num delta ${r.good === true ? "good" : r.good === false ? "bad" : "muted"}">${r.delta}</td></tr>`).join("")}</tbody></table>
    <p class="muted" style="margin-top:12px">${c.runs[0]} lockere Läufe gegen ${c.runs[1]} im gleichen Zeitraum des Vorjahres.</p>`
    : `<p class="muted">Dafür braucht es mindestens fünf lockere Läufe in beiden Zeiträumen.</p>`;
}
function renderZones(z) {
  const box = $("#zoneBox");
  if (!z.available) { box.innerHTML = `<p class="muted">Noch keine Zonendaten.</p>`; return; }
  box.innerHTML = `${zoneBar(z.pct, true)}${zoneTrio(z.easy, z.mid, z.hard)}
    <p>${z.verdict}</p><p class="muted" style="margin-top:8px">${de(z.hours)} h ausgewertet, nach Herzfrequenz. Zone antippen zeigt die Läufe dazu.</p><div id="zoneResults"></div>`;
}
async function showZoneActivities(zone) {
  const el = $("#zoneResults"), acts = await api(`/api/zone/${zone}/activities`);
  el.innerHTML = `<div class="week-detail-box"><h3>${acts.length ? `Läufe vor allem in Zone ${zone + 1}` : `Kein Lauf lag vor allem in Zone ${zone + 1}`}</h3><div class="rows">${acts.slice(0, 12).map(a =>
    `<button class="row" onclick="openDetail(${a.id})"><span class="grow">${esc(a.name || "Lauf")}<br><span class="muted">${fmtDate(a.date)}, ${de(a.km)} km, ${fmtHMS(a.duration_s)}</span></span><span class="big">${a.pct} %</span></button>`).join("")}</div></div>`;
}

function renderPredictions(p) {
  const box = $("#predBox");
  if (!p.supported) { box.innerHTML = `<p class="muted">${p.message}</p>`; return; }
  const best = p.potential, now = p.current, race = best || now, v = p.vo2, t = p.triathlon;
  if (!race && !(t && t.available)) { box.innerHTML = `<p class="muted">${p.message || "Keine Daten."}</p>`; return; }
  let html = "";
  if (race) {
    const at = (src, lab) => src?.predictions.find(x => x.label === lab);
    html += `<table><thead><tr><th>Distanz</th>${best ? `<th class="num">Bestzeiten</th><th class="num wide">Tempo</th>` : ""}${now ? `<th class="num"><span class="wide">Letzte </span>${p.window}</th>` : ""}${v ? `<th class="num">Obergrenze</th>` : ""}</tr></thead><tbody>
      ${race.predictions.map(x => `<tr><td>${x.label}</td>${best ? `<td class="num"><b>${fmtHMS(x.time_s)}</b></td><td class="num wide">${x.pace}</td>` : ""}
        ${now ? `<td class="num">${fmtHMS(at(now, x.label)?.time_s)}</td>` : ""}${v ? `<td class="num muted">${fmtHMS(at(v, x.label)?.time_s)}</td>` : ""}</tr>`).join("")}</tbody></table>
      <ul class="plain-list muted" style="margin-top:14px">
        ${best ? `<li><b>Bestzeiten:</b> hochgerechnet aus deinen schnellsten Abschnitten aller Jahre, ${best.basis.from}. Damit rechnet auch der Plan.</li>` : ""}
        ${now ? `<li><b>Letzte ${p.window}:</b> ${now.basis.from}. Das waren Trainingsläufe. Im Rennen bist du schneller, solange du hier nicht voll gelaufen bist.</li>` : ""}
        ${v ? `<li><b>Obergrenze:</b> was deine VO₂max von ${de(v.value)} bei perfekter Ausdauer hergibt.</li>` : ""}</ul>`;
  }
  if (p.form_trend && p.form_trend.available)
    html += `<p class="muted" style="margin-top:10px">Ø Tempo der letzten 4 Wochen: ${p.form_trend.recent_pace} /km, davor ${p.form_trend.prev_pace} /km.</p>`;
  if (t && t.available) html += `<details class="explain"><summary>Triathlon-Zeiten</summary><table style="margin-top:8px"><thead><tr><th>Distanz</th><th class="num">Gesamt</th><th class="num wide">Schwimmen</th><th class="num wide">Rad</th><th class="num wide">Lauf</th></tr></thead><tbody>
      ${t.predictions.map(x => { const L = x.legs, miss = x.missing && x.missing.length;
        return `<tr><td>${x.label}</td><td class="num">${miss ? `<span class="muted">fehlt: ${x.missing.join(", ")}</span>` : `<b>${fmtHMS(x.total_s)}</b>`}</td><td class="num wide">${L.swim ? fmtHMS(L.swim) : ""}</td><td class="num wide">${L.bike ? fmtHMS(L.bike) : ""}</td><td class="num wide">${L.run ? fmtHMS(L.run) : ""}</td></tr>`; }).join("")}</tbody></table>
      <p class="muted" style="margin-top:8px">${[t.missing_note, t.note].filter(Boolean).join(" ")}</p></details>`;
  box.innerHTML = html;
}
function renderBests(bests) {
  $("#bestsBox").innerHTML = bests.length ? bests.map(b => `<button class="row" onclick="openDetail(${b.id})"><span class="grow">${b.label}<br><span class="muted">${fmtDate(b.date)}, ${b.detail.replace(" (beste Teilstrecke)", "")}</span></span>
    <span class="big">${de(b.value)}</span></button>`).join("") : `<p class="muted">Keine Bestleistungen.</p>`;
}

// ---------- karte ----------
function ensureMap() {
  if (map) return;
  map = L.map("map", { zoomControl: true, preferCanvas: true }).setView([51.2, 10.4], 6);
  // CARTO basemaps now require an API key (tiles render "API KEY REQUIRED") →
  // keyless OpenStreetMap tiles, desaturated via CSS (.leaflet-tile-pane) so the
  // colourful heatmap keeps its contrast
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    { maxZoom: 19, attribution: "© OpenStreetMap-Mitwirkende" }).addTo(map);
}
async function loadMap() {
  try { await needMap(); } catch (e) { $("#mapMsg").textContent = e.message; return; }
  ensureMap(); map.invalidateSize({ animate: false });      // measure now: the window may have changed while the map was hidden
  const weeks = +$("#mapHorizon").value;
  const data = await api(`/api/routes?sport=${mapSportF}&weeks=${weeks}`);
  const away = drawHeat(data.routes) || 0;
  $("#mapMsg").innerHTML = data.total === 0
    ? "Noch keine Strecken da. „Neue Strecken laden“ holt sie von Garmin."
    : `${data.count} Strecken.`
      + (away ? ` ${away} davon liegen weiter weg, zoom raus, um sie zu sehen.` : "");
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
    pl.bindTooltip(`<b>${r.name || (r.sport === "bike" ? "Radfahrt" : "Lauf")}</b> · ${fmtDate(r.date)}<br>${r.km} km · ${fmtHMS(r.duration_s)}`, { sticky: true });
    pl.on("mouseover", () => pl.setStyle({ opacity: 0.95, weight: 4 }));
    pl.on("mouseout", () => pl.setStyle({ opacity: 0.12, weight: 2 }));
    pl.on("click", () => openDetail(r.id));
    routeLayer.addLayer(pl);
  });
  routeLayer.addTo(map);
  // zoom to the HOME area (where most activities start), not the bounding box of
  // everything — one holiday in Patagonia used to zoom the map out to the whole world
  const starts = routes.filter(r => r.points && r.points.length).map(r => r.points[0]);
  if (!starts.length) return 0;
  const med = a => a.slice().sort((x, y) => x - y)[Math.floor(a.length / 2)];
  const cLat = med(starts.map(p => p[0])), cLng = med(starts.map(p => p[1]));
  const home = p => Math.abs(p[0] - cLat) < 1.4 && Math.abs(p[1] - cLng) < 2.1;   // ~150 km
  let minLa = 90, maxLa = -90, minLo = 180, maxLo = -180, away = 0;
  routes.forEach(r => {
    if (!r.points || !r.points.length) return;
    if (!home(r.points[0])) { away++; return; }
    r.points.forEach(([la, lo]) => {        // plain loop: spread on 100k+ points can blow the stack
      if (la < minLa) minLa = la; if (la > maxLa) maxLa = la;
      if (lo < minLo) minLo = lo; if (lo > maxLo) maxLo = lo;
    });
  });
  if (maxLa >= minLa) map.fitBounds([[minLa, minLo], [maxLa, maxLo]], { padding: [20, 20] });
  return away;
}
segInit("#mapSport", "s", v => { mapSportF = v; loadMap(); });
$("#mapHorizon").onchange = () => loadMap();
$("#loadRoutesBtn").onclick = async () => {
  const btn = $("#loadRoutesBtn"); btn.disabled = true;
  const weeks = +$("#mapHorizon").value;
  $("#mapMsg").textContent = "Strecken werden geladen, das kann dauern …";
  try {
    const r = await api("/api/routes/sync", { method: "POST", body: JSON.stringify({ sport: mapSportF, days: weeks ? weeks * 7 : 0, limit: 150 }) });
    $("#mapMsg").textContent = `${r.fetched} neue Strecken.` + (r.remaining ? ` ${r.remaining} fehlen noch, dafür noch einmal laden.` : "");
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
  if (d.error) { toast("Die Aktivität ließ sich nicht laden. Versuch es noch einmal."); return; }
  const big = [[d.distance_km ? `${de(d.distance_km)} km` : "", "Distanz"], [fmtHMS(d.duration_s), "Zeit"], [d.pace ? de(d.pace) : "", "Tempo"]]
    .filter(x => x[0]).map(([v, k]) => `<div><b>${v}</b><span>${k}</span></div>`).join("");
  const cells = xs => `<div class="metric-grid">${xs.map(([k, v]) => `<div class="metric-cell"><span>${k}</span><b>${v}</b></div>`).join("")}</div>`;
  const zones = (z, label) => {
    const tot = z.reduce((a, b) => a + b, 0);
    return tot ? `<h3>${label}</h3>${z.map((s, i) => `<div class="zone-row"><span>Zone ${i + 1}</span>
      <span class="zone-track"><span class="zone-fill" style="width:${(s / tot * 100).toFixed(0)}%;background:${ZC[i]}"></span></span><span class="num">${s ? fmtHMS(s) : ""}</span></div>`).join("")}` : "";
  };
  const chart = (cid, t) => `<div class="chart-cap">${t}</div><div class="chart-box"><canvas id="${cid}"></canvas></div>`;
  const splits = Object.entries(d.fastest_splits);
  $("#detailContent").innerHTML = `<div class="muted">${[fmtDate(d.date), TYPE_LABEL[d.sub_type] || SPORT_LABEL[d.sport], d.location].filter(Boolean).map(esc).join(", ")}${d.is_pr ? ", persönliche Bestleistung" : ""}</div>
    <h2>${esc(d.name || SPORT_LABEL[d.sport])}</h2>
    <div class="detail-big">${big}</div><div id="detailLegs"></div>
    <div id="detailSeries" class="${d.distance_km ? "waiting" : ""}">${d.distance_km ? `<h3>Verlauf</h3><p class="muted" role="status">Verlauf wird von Garmin geladen …</p>` : ""}</div>
    ${zones(d.hr_zones, "Pulszonen")}${d.has_power_zones ? zones(d.power_zones, "Leistungszonen") : ""}
    ${splits.length ? `<h3>Schnellste Abschnitte</h3>${cells(splits)}` : ""}
    ${d.metrics.length ? `<h3>Alle Werte</h3>${cells(d.metrics.map(m => [m.label, `${de(m.value)}${m.unit ? " " + m.unit : ""}`]))}` : ""}`;
  $("#detailModal").classList.remove("hidden");
  $("#detailModal").scrollTop = 0; $("#detailModal .modal-card").scrollTop = 0;
  // the window is open at once; curves and the parts of a triathlon may have to come from Garmin first
  if (d.sport === "multi") api(`/api/activity/${id}/legs`).then(lg => {
    if (detailId === id && lg.legs?.length) $("#detailLegs").innerHTML = `<h3>Disziplinen</h3><table><tbody>${lg.legs.map(l => `<tr><td><span class="act-name">${sportIcon(l.sport)}${l.label}</span></td>
        <td class="num">${l.distance_km != null ? de(l.distance_km) + " km" : ""}</td><td class="num"><b>${fmtHMS(l.duration_s)}</b></td><td class="num wide">${l.pace || ""}</td><td class="num wide">${l.avg_hr ? l.avg_hr + " bpm" : ""}</td></tr>`).join("")}</tbody></table>`;
  }).catch(() => {});
  if (!d.distance_km) return;
  const series = await api(`/api/activity/${id}/series`).catch(() => null);
  if (detailId !== id) return;
  const box = $("#detailSeries"), ok = series?.available && series.distance_km?.length > 3;
  box.classList.remove("waiting");
  box.innerHTML = ok ? `<h3>Verlauf</h3>${chart("scPace", d.sport === "bike" ? "Geschwindigkeit" : "Tempo")}${chart("scHr", "Puls")}${series.power ? chart("scPw", "Leistung") : ""}${series.elevation ? chart("scEl", "Höhe") : ""}` : "";
  if (ok) needChart().then(() => { if (detailId === id) drawSeriesCharts(d, series); }).catch(e => toast(e.message));
}
function drawSeriesCharts(d, s) {
  const mk = (cid, data, color, label, y = {}) => {
    const el = $("#" + cid); if (!el) return;
    const scales = lineScales(7);
    Object.assign(scales.x, { type: "linear", max: s.distance_km[s.distance_km.length - 1] }); scales.x.ticks.callback = v => Number.isInteger(v) ? v + " km" : "";
    Object.assign(scales.y, y, { ticks: { ...scales.y.ticks, ...(y.ticks || {}) } });
    detailCharts.push(new Chart(el, { type: "line", data: { labels: s.distance_km, datasets: [{ data, borderColor: color, tension: .25, borderWidth: 1.8, pointRadius: 0, spanGaps: true }] },
      options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { display: false }, tooltip: { callbacks: { title: c => de((+c[0].parsed.x).toFixed(1)) + " km", label } } }, scales } }));
  };
  const col = SPORT_COLOR[d.sport] || SPORT_COLOR.run;
  if (d.sport !== "bike") {
    // a stop at a traffic light must not squash the whole curve: cut off the slowest 3 %
    const v = s.pace.filter(Boolean).sort((a, b) => a - b), q = f => v[Math.floor((v.length - 1) * f)] || 300;
    const lo = Math.floor(q(.005) / 30) * 30, hi = Math.ceil(q(.97) / 30) * 30 + 30;
    mk("scPace", s.pace, col, c => fmtPaceS(c.parsed.y) + " /km", { reverse: true, min: lo, max: hi, ticks: { stepSize: hi - lo > 180 ? 60 : 30, maxTicksLimit: 8, callback: x => fmtPaceS(x) } });
  }
  else mk("scPace", s.pace.map(p => p ? 3600 / p : null), col, c => de(c.parsed.y.toFixed(1)) + " km/h");
  mk("scHr", s.hr, css("--accent-text") || css("--accent"), c => c.parsed.y + " bpm");
  if (s.power) mk("scPw", s.power, SPORT_COLOR.strength, c => c.parsed.y + " W");
  if (s.elevation) mk("scEl", s.elevation, css("--muted"), c => Math.round(c.parsed.y) + " m");
}
$("#modalClose").onclick = () => { detailId = null; $("#detailModal").classList.add("hidden"); detailCharts.forEach(c => c.destroy()); detailCharts = []; };
$("#detailModal").onclick = e => { if (e.target.id === "detailModal") $("#modalClose").onclick(); };

// ---------- login / sync ----------
$("#loginForm").onsubmit = async e => {
  e.preventDefault(); const msg = $("#loginMsg"); msg.className = "msg"; msg.textContent = "Anmeldung läuft …";
  const fd = new FormData(e.target);
  try {
    const r = await api("/api/login", { method: "POST", body: JSON.stringify({ email: fd.get("email"), password: fd.get("password") }) });
    if (r.status === "needs_mfa") { $("#mfaBox").classList.remove("hidden"); msg.textContent = "Garmin hat dir einen Code geschickt."; }
    else { msg.textContent = ""; toast("Verbunden. Oben rechts kannst du jetzt synchronisieren."); refreshStatus(); }
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; }
};
$("#mfaSubmit").onclick = async () => { const msg = $("#loginMsg");
  try { await api("/api/mfa", { method: "POST", body: JSON.stringify({ code: $("#mfaCode").value }) });
    msg.textContent = ""; $("#mfaBox").classList.add("hidden"); toast("Verbunden. Oben rechts kannst du jetzt synchronisieren."); refreshStatus();
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; } };
async function runSync(body, btn) {
  btn.disabled = true; btn.classList.add("spin"); toast("Aktivitäten werden geladen …", 0);
  try {
    const r = await api("/api/sync", { method: "POST", body: JSON.stringify(body) });
    toast(r.fetched ? `${r.fetched} Aktivitäten geladen, davon ${r.runs} Läufe und ${r.bikes} Radfahrten.` : "Keine neuen Aktivitäten.");
    await refreshStatus(); loadDashboard();
    if (activeTab === "events") loadEvents(); else if (activeTab === "analyse") loadAnalyse();
  } catch (err) { toast(err.message, 9000); }
  finally { btn.disabled = false; btn.classList.remove("spin"); }
}
$("#syncNewBtn").onclick = e => runSync({ since_last: true }, e.currentTarget);
$("#syncBtn").onclick = e => runSync({ days: +$("#syncDays").value }, e.currentTarget);
$("#logoutBtn").onclick = async () => { await api("/api/logout", { method: "POST" }); refreshStatus(); };
$("#importBtn").onclick = async () => { const msg = $("#importMsg"); msg.className = "msg"; msg.textContent = "Import läuft …";
  try { const r = await api("/api/import", { method: "POST", body: JSON.stringify({ folder: $("#importFolder").value }) });
    msg.className = "msg ok"; msg.textContent = `${r.fetched} Aktivitäten importiert.`; await refreshStatus(); loadDashboard();
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; } };

// ---------- ideal-week config editor ----------
// opts.event → show the run ramp; opts.weeks → plan weeks for the "ab Woche" picker
function cfgEditorHTML(cfg, opts = {}) {
  const row = (k, label, min, max, val) => `<label class="cfg-row">${label}: <b>${val}</b>
    <input type="range" min="${min}" max="${max}" value="${val}" data-cfg="${k}"
      oninput="this.parentElement.querySelector('b').textContent=this.value; cfgCapacity(this)"></label>`;
  const s = cfg.sessions || {};
  const ld = +(cfg.long_day ?? 6);
  let html = row("hours", "Stunden pro Woche", 3, 20, cfg.weekly_hours ?? 8)
    + row("run", "Läufe", 0, 6, s.run ?? 2)
    + row("bike", "Rad", 0, 6, s.bike ?? 2)
    + row("swim", "Schwimmen", 0, 4, s.swim ?? 1)
    + row("strength", "Kraft", 0, 2, Math.min(2, s.strength ?? 1))
    + row("rest", "Pausentage", 1, 4, cfg.rest_days ?? 1)
    + `<label class="cfg-row">Longrun-Tag
        <select data-cfg="long_day"><option value="6" ${ld === 6 ? "selected" : ""}>Sonntag</option>
          <option value="5" ${ld === 5 ? "selected" : ""}>Samstag</option></select></label>`;
  if (opts.event) {
    const to = +(cfg.run_ramp_to || 0), frm = String(cfg.run_ramp_from || "build");
    const opt = (v, t) => `<option value="${v}" ${frm === String(v) ? "selected" : ""}>${t}</option>`;
    html += `<label class="cfg-row">Läufe später: <b>${to > (s.run ?? 0) ? to : "keine"}</b>
        <input type="range" min="0" max="6" value="${to}" data-cfg="ramp_to"
          oninput="const r=+this.closest('.cfg-grid').querySelector('[data-cfg=run]').value;
                   this.parentElement.querySelector('b').textContent=(+this.value>r?this.value:'keine'); cfgCapacity(this)"></label>
      <label class="cfg-row">Mehr Läufe ab
        <select data-cfg="ramp_from" onchange="cfgCapacity(this)">${opt("build", "Beginn Build-Phase")}${opt("peak", "Beginn Peak-Phase")}
          ${(opts.weeks || []).map(w => opt(w.week, `Woche ${w.week} · ${fmtDateShort(w.date)} · ${w.phase}${w.deload ? " · Entlastung" : ""}`)).join("")}</select></label>`;
  }
  return html + `<div class="cfg-cap" data-cap>${capacityText(cfg, opts.event)}</div>
    <div class="cfg-note muted">Pro Woche plant der Trainer eine harte Laufeinheit und, wenn Rad dabei ist, eine harte auf der Rolle.
      In Entlastungswochen entfällt die harte Laufeinheit.
      Kraft einmal heißt eine große Einheit mit mindestens 45 min an einem eigenen Tag. Bei zweimal kommt eine kleine als zweite Einheit an einem Trainingstag dazu, die ausfallen darf.</div>`;
}
// what fits into the week — and what silently falls off if it doesn't
function capacityText(cfg, isEvent) {
  const s = cfg.sessions || {};
  const train = 7 - (cfg.rest_days ?? 1);
  const check = (runs, label) => {
    const own = runs + (s.bike || 0) + (s.swim || 0), total = own + Math.min(1, s.strength || 0);   // small strength needs no day
    if (own === train && total > train) return `<span class="cap-ok">${label}${own} Einheiten passen auf ${train} Trainingstage. Kraft groß kommt als zweite Einheit dazu.</span>`;
    if (total <= train) return `<span class="cap-ok">${label}${total} Einheiten passen auf ${train} Trainingstage.</span>`;
    const order = [...Array(s.swim || 0).fill("Schwimmen"),
      ...Array(Math.max(0, (s.bike || 0) - 1)).fill("lockeres Rad"), ...Array(Math.max(0, runs - 2)).fill("lockerer Lauf")];
    const drop = order.slice(0, own - train);
    return `<span class="cap-warn">${label}${own} Einheiten sind zu viel für ${train} Trainingstage. Es fällt weg: <b>${drop.join(", ") || "eine Einheit"}</b>. Mit einem Pausentag weniger passt es.</span>`;
  };
  let out = check(s.run || 0, "");
  const to = +(cfg.run_ramp_to || 0);
  if (isEvent && to > (s.run || 0)) out += `<br>${check(to, `ab Steigerung (${to} Läufe): `)}`;
  return out;
}
function cfgCapacity(el) {
  const box = el.closest(".cfg-grid");
  if (!box) return;
  const c = readCfg(box), cap = box.querySelector("[data-cap]");
  if (cap) cap.innerHTML = capacityText(c, !!box.querySelector('[data-cfg="ramp_to"]'));
}
function readCfg(container) {
  const g = k => { const el = container.querySelector(`[data-cfg="${k}"]`); return el ? el.value : null; };
  const cfg = { sessions: { run: +g("run"), bike: +g("bike"), swim: +g("swim"), strength: +g("strength") },
                long: 1, weekly_hours: +g("hours"), rest_days: +g("rest"), long_day: +(g("long_day") || 6) };
  const to = +(g("ramp_to") || 0);
  if (to > cfg.sessions.run) { cfg.run_ramp_to = to; cfg.run_ramp_from = g("ramp_from") || "build"; }
  return cfg;
}
async function initConfigEditors() {
  const cfg = await api("/api/week-config");
  $("#weekCfgEditor").innerHTML = cfgEditorHTML(cfg);
  $("#eventCfgEditor").innerHTML = cfgEditorHTML(cfg, { event: true });
}
$("#saveWeekCfg").onclick = async () => {
  const msg = $("#weekCfgMsg");
  await api("/api/week-config", { method: "POST", body: JSON.stringify(readCfg($("#weekCfgEditor"))) });
  msg.className = "msg inline ok"; msg.textContent = "Gespeichert.";
  loadDashboard();
};
function setDistFromPreset(sel) {
  const v = $(sel).value;
  if (v === "custom") { $("#distWrap").classList.remove("hidden"); $("#distWrap input").required = true; }
  else { $("#distWrap input").value = v; $("#distWrap input").required = false; $("#distWrap").classList.add("hidden"); }
}
function updateEventForm() {
  const sp = $("#eventSport").value;
  $("#triPresetWrap").classList.toggle("hidden", sp !== "tri");
  $("#runPresetWrap").classList.toggle("hidden", sp !== "run");
  if (sp === "tri") setDistFromPreset("#triPreset");
  else if (sp === "run") setDistFromPreset("#runPreset");
  else { $("#distWrap").classList.remove("hidden"); $("#distWrap input").required = true; }  // bike: manual
}
$("#eventSport").onchange = updateEventForm;
$("#runPreset").onchange = () => setDistFromPreset("#runPreset");
$("#triPreset").onchange = () => setDistFromPreset("#triPreset");
updateEventForm();

// ---------- events + plan ----------
$("#eventForm").onsubmit = async e => {
  e.preventDefault(); const fd = new FormData(e.target);
  const body = { name: fd.get("name"), date: fd.get("date"), sport: fd.get("sport"),
    target_distance_km: parseFloat(fd.get("target_distance_km")), goal_time_s: parseHMS(fd.get("goal_time")),
    config: readCfg($("#eventCfgEditor")) };
  const r = await api("/api/events", { method: "POST", body: JSON.stringify(body) });
  e.target.reset(); updateEventForm(); $("#newEvent").open = false;
  await loadEvents(r.id);
  scrollTo({ top: 0 });
  loadDashboard().catch(() => {});
};
async function loadEvents(showId) {
  const evs = await api("/api/events"), list = $("#eventList");
  if (!evs.length) { list.innerHTML = `<p class="muted" style="padding:14px 0">Noch kein Event angelegt.</p>`; $("#planView").innerHTML = ""; $("#newEvent").open = true; return; }
  const today = new Date();
  list.innerHTML = evs.map(ev => { const days = Math.ceil((new Date(ev.date) - today) / 864e5);
    return `<div class="row">${sportIcon(ev.sport === "tri" ? "multi" : ev.sport)}<span class="grow"><b>${esc(ev.name)}</b><br><span class="muted">${fmtDate(ev.date)}, ${days >= 0 ? `in ${days} Tagen` : "vorbei"}</span></span>
      ${evs.length > 1 ? `<button class="ghost sm" onclick="showPlan(${ev.id}); scrollTo({top:0})">Plan zeigen</button>` : ""}<button class="quiet sm" onclick="delEvent(${ev.id}, this)">Löschen</button></div>`; }).join("");
  // show the requested event's plan (e.g. just created), else the nearest upcoming
  const target = (showId && evs.find(e => e.id === showId))
    || evs.filter(e => new Date(e.date) >= today).sort((a, b) => a.date.localeCompare(b.date))[0];
  if (target) await showPlan(target.id); else $("#planView").innerHTML = "";
}
// second click confirms: a plan with all its settings is gone after this
async function delEvent(id, btn) {
  if (!btn.dataset.sure) { btn.dataset.sure = 1; btn.textContent = "Wirklich löschen?"; btn.style.color = "var(--risk)"; setTimeout(() => { delete btn.dataset.sure; btn.textContent = "Löschen"; btn.style.color = ""; }, 4000); return; }
  await api(`/api/events/${id}`, { method: "DELETE" }); loadEvents(); loadDashboard().catch(() => {});
}

const distName = km => ({ 5: "5 km", 10: "10 km", 21.0975: "Halbmarathon", 42.195: "Marathon" }[km] || `${de(km)} km`);
let planReqSeq = 0;
async function showPlan(id) {
  const seq = ++planReqSeq;
  const p = await api(`/api/plan-overview/${id}`);
  if (seq !== planReqSeq) return;   // a newer showPlan() superseded this one
  const view = $("#planView");
  if (p.error) { view.innerHTML = `<p class="msg err">${p.error}</p>`; return; }
  const ev = p.event, rec = p.recommendation, maxH = Math.max(...p.weeks.map(w => w.hours));
  const days = Math.ceil((new Date(ev.date) - new Date()) / 864e5);
  let phase = null;
  const line = p.weeks.map((w, i) => {
    const head = w.phase !== phase ? `<div class="phase"><h2>${w.phase}</h2><span class="muted">${p.weeks.filter(x => x.phase === w.phase).length} Wochen</span></div>` : "";
    phase = w.phase;
    const past = p.weeks.findIndex(x => x.current) > i;
    const key = w.is_race_week ? "Rennwoche" : [w.deload ? "Entlastungswoche" : "", w.ramp_start ? `ab jetzt ${w.runs} Läufe` : "", ...w.key.map(k => k.title.replace(/^Rad – /, "Rad: "))].filter(Boolean).join(", ");
    return `${head}<div class="stop ${past ? "done" : ""} ${w.current ? "current" : ""} ${w.deload ? "deload" : ""}">
      <button class="stop-row" aria-expanded="false" onclick="toggleStop(this)">
        <span class="stop-w"><b>Woche ${w.week}</b><span>${w.current ? "diese Woche" : `ab ${fmtDateShort(w.date)}`}</span></span>
        <span class="vol" style="--v:${(w.hours / maxH).toFixed(3)}"><i></i>${de(w.hours)} h</span>
        <span class="stop-long">${w.long ? `${w.long.km} km<small> am Stück</small>` : ""}</span>
        <span class="stop-key">${key}${w.started ? `${key ? ". " : ""}${w.done_count} von ${w.sessions} erledigt` : ""}</span>${ic("chev")}</button>
      <div class="stop-days hidden">${w.sessions_list.map(s => `<div class="sess ${s.done ? "is-done" : ""}"><span class="dow">${s.second ? "" : s.day}</span>${sportIcon(s.sport, s.rest ? "rest" : s.kind)}
        <div>${s.rest ? `<span class="muted">Ruhetag</span>` : `<b>${esc(s.title.replace(/^Rad – /, ""))}</b> <span class="muted">${[s.dist, s.dur].filter(Boolean).join(", ")}</span><p>${cap(s.text || "")}</p>`}</div></div>`).join("")}</div></div>`;
  }).join("");
  view.innerHTML = `<div class="plan-top">
      <div><h1>${esc(ev.name)}</h1><p class="meta">${fmtDate(ev.date)}, ${ev.sport === "run" ? distName(ev.target_distance_km) : `${SPORT_LABEL[ev.sport]}, ${de(ev.target_distance_km)} km`}${ev.goal_time_s ? `, Ziel ${fmtHMS(ev.goal_time_s)}` : ""}</p></div>
      ${days >= 0 ? `<div class="plan-days"><b>${days}</b><span>Tage noch</span></div>` : ""}</div>
    ${rec ? `<details class="fold"><summary><span>Ziel: <span class="verdict ${rec.level}">${rec.verdict}</span></span></summary><ul class="plain-list">${[...rec.reasons, ...rec.actions].map(x => `<li>${x}</li>`).join("")}</ul></details>` : ""}
    ${racePrepHTML(p.race_prep, false)}
    <details class="fold"><summary>Trainingswoche einstellen</summary>
      <div id="evCfgEditor" class="cfg-grid">${cfgEditorHTML(ev.config || {}, { event: true, weeks: p.weeks })}</div>
      <div><button onclick="saveEventCfg(${ev.id})">Speichern und neu planen</button><span id="evCfgMsg" class="msg inline"></span></div></details>
    <div class="line" id="line"><div class="rail" aria-hidden="true"><span class="rail-ride"></span><div class="loco"><img class="daylight" src="/static/loco.svg?v=49" alt="" /><img class="night" src="/static/loco-dark.svg?v=49" alt="" /></div></div>${line}
      <div class="terminus"><img src="/static/foto-ziel.jpg?v=49" alt="" onerror="this.remove()" /><div class="cap"><h2>${esc(ev.name)}</h2><p>${fmtDate(ev.date)}${ev.goal_time_s ? `, ${fmtHMS(ev.goal_time_s)}` : ""}</p></div></div></div>`;
  rideLine();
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
  const li = xs => `<ul class="plain-list">${xs.map(x => `<li>${x}</li>`).join("")}</ul>`;
  return `<details class="fold"${open ? " open" : ""}><summary>Renntag: ${r.goal} (${r.pace})</summary><div class="rp-grid">
      <div><h3>Tempo</h3><p>${r.pacing}</p><div class="rp-splits">${r.splits.map(s => `<span>km ${de(s.km)} <b>${s.time}</b></span>`).join("")}</div></div>
      <div><h3>Verpflegung</h3><p>${r.fueling}</p>${r.gels.length ? `<p>${r.gels.map((g, i) => `Gel ${i + 1}: <b>min ${g.min}</b>, etwa km ${de(g.km)}`).join("<br>")}</p>` : ""}${li(r.loading.map(x => `<b>${x.when}:</b> ${x.what}`))}</div>
      <div><h3>Rennwoche</h3>${li(r.checklist)}</div></div></details>`;
}
async function saveEventCfg(id) {
  const msg = $("#evCfgMsg");
  try {
    await api(`/api/events/${id}/config`, { method: "PUT", body: JSON.stringify(readCfg($("#evCfgEditor"))) });
    await showPlan(id); loadDashboard(); toast("Gespeichert. Der Plan ist neu gerechnet.");
  } catch (e) { msg.className = "msg inline err"; msg.textContent = e.message; }
}
function renderFill(f) {
  if (!f || !f.active || !(f.bars || []).length) return "";
  return `<div class="weekfill">${f.bars.map(b => `<div class="wf-row"><span>${SPORT_LABEL[b.sport] || b.sport}</span>
      <span class="wf-track"><i class="wf-fill ${b.sport}" style="width:${Math.min(100, b.pct)}%"></i></span>
      <span class="wf-num"><b>${de(b.done)}</b> von ${de(b.target)} km</span></div>`).join("")}</div>`;
}

// ---------- init ----------
(async function init() {
  await Promise.all([refreshStatus(), loadDashboard()]); scMount(); await initConfigEditors();
  // fetch the rest while nothing else is going on, then the other tabs open at once
  (window.requestIdleCallback || setTimeout)(() => { needChart().catch(() => {}); needMap().catch(() => {}); });
})();
