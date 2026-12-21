// ---------- state ----------
let activeTab = "dashboard";
let allActs = [];
let actFilter = "all", actSort = "date", actDir = -1, dashWeeks = 12;
let volSport = "all", mapSportF = "all";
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

// ---------- tabs ----------
$$(".tabs button").forEach(b => b.onclick = () => {
  $$(".tabs button").forEach(x => x.classList.remove("active"));
  $$(".tab").forEach(x => x.classList.remove("active"));
  b.classList.add("active"); activeTab = b.dataset.tab; $("#" + activeTab).classList.add("active");
  if (activeTab === "analyse") loadAnalyse();
  else if (activeTab === "karte") loadMap();
  else if (activeTab === "events") loadEvents();
});

// ---------- status ----------
async function refreshStatus() {
  const s = await api("/api/status");
  const el = $("#connStatus");
  if (s.logged_in) { el.textContent = "● Verbunden" + (s.last_sync ? ` · Sync ${s.last_sync.slice(0, 10)}` : ""); el.className = "conn-status on"; }
  else { el.textContent = "● Nicht verbunden"; el.className = "conn-status off"; }
  $("#noData").classList.toggle("hidden", s.activity_count > 0);
  return s;
}

// ---------- dashboard ----------
async function loadDashboard() {
  const [sug, form, sum, acts] = await Promise.all([
    api("/api/suggestion").catch(() => null),
    api("/api/form").catch(() => null),
    api(`/api/summary?sport=all&weeks=${dashWeeks}`),
    api("/api/activities?sport=all&limit=500"),
  ]);
  renderSuggest(sug); renderFormMini(form); renderCards(sum);
  allActs = acts; renderActs();
}
$("#dashPeriod").onchange = e => { dashWeeks = +e.target.value; loadDashboard(); };

let lastSuggest = null, lastAnchorDate = null;
function renderSuggest(s) {
  const box = $("#suggestBox");
  if (!s) { box.innerHTML = ""; return; }
  lastSuggest = s;
  const t = s.today, g = s.goal;
  const ht = $("#heroTitle");
  if (ht && g) ht.textContent = g.is_default ? "Dein Training. Dein Ziel." : `Noch ${g.days_left} Tage bis ${g.name}`;
  const rw = s.run_week ? ` · Laufwoche ${s.run_week.done}/${s.run_week.target} km` : "";
  // hints can be dismissed for the rest of the week — they come back next Monday
  const hidden = warnHidden(s.week[0].date);
  const shown = (s.warnings || []).filter(w => !hidden.includes(w));
  const warns = shown.length
    ? `<div class="warn-box"><span class="wt">⚠ Hinweis zur Anpassung</span>
        <button class="warn-x" title="Für diese Woche ausblenden" onclick="hideWarns('${s.week[0].date}')">✕</button>
        <ul>${shown.map(w => `<li>${w}</li>`).join("")}</ul></div>` : "";
  box.innerHTML = `<div class="suggest">
    <div class="suggest-top">
      <div>
        <div class="eyebrow">Vorschlag für heute (${t.weekday})</div>
        <div class="today-title"><span class="dot ${t.sport}"></span>${t.title}
          <span class="i-${t.intensity}" style="font-size:14px">· ${t.intensity}</span></div>
        ${t.detail ? `<div class="today-detail"><b>${t.detail.dur}${t.detail.dist ? ' · ' + t.detail.dist : ''}</b> — ${t.detail.text}</div>` : ""}
        ${t.note ? `<div class="today-note">${t.note}</div>` : ""}
      </div>
      <div class="goal-chip">Ziel${g.is_default ? " (Default)" : ""}<br><b>${g.name}</b><br>in ${g.days_left} Tagen</div>
    </div>
    ${renderFill(s.fill)}
    ${warns}
    ${racePrepHTML(s.race_prep, true)}
    <details open><summary style="cursor:pointer;margin-top:12px;color:var(--accent);font-weight:500">Diese Woche (Mo–So)${phaseHead(s.phase)} – zum Anpassen antippen</summary>
      <div class="week7">${s.week.map(dayCard).join("")}</div>
      <div class="rebal-bar">
        <button class="ghost" onclick="rebalanceWeek('${s.week[0].date}')">🔄 Rest dieser Woche anpassen</button>
        <button class="ghost" onclick="pushWeek('${s.week[0].date}', this)">⌚ Woche an Garmin senden</button>
        <button class="ghost" onclick="resetWeek('${s.week[0].date}')">↺ Auto-Plan</button>
        <span class="muted">★ = Schlüsseleinheit${s.has_event ? " (wird bei Event geschützt)" : ""}</span>
      </div>
      <div class="msg push-week-msg"></div>
    </details>
    ${s.next_week ? `<details open style="margin-top:6px"><summary style="cursor:pointer;color:var(--accent);font-weight:500">Kommende Woche (Mo–So)${phaseHead(s.next_phase)}</summary>
      <div class="week7">${s.next_week.map(dayCard).join("")}</div>
      <div class="rebal-bar"><button class="ghost" onclick="rebalanceWeek('${s.next_week[0].date}')">🔄 Diese Woche anpassen</button>
        <button class="ghost" onclick="pushWeek('${s.next_week[0].date}', this)">⌚ Woche an Garmin senden</button></div>
      <div class="msg push-week-msg"></div></details>` : ""}
    <p class="muted" style="margin-top:8px">Tippe einen Tag an (tauschen, kürzen, Pausentag). „Rest dieser Woche anpassen" ordnet nur die Tage <b>nach</b> dem bearbeiteten Tag neu – nie rückwirkend.</p>
  </div>`;
}
function warnHidden(monday) {
  try { return JSON.parse(localStorage.getItem(`hideWarn_${monday}`) || "[]"); } catch { return []; }
}
function hideWarns(monday) {
  try { localStorage.setItem(`hideWarn_${monday}`, JSON.stringify(lastSuggest.warnings || [])); } catch {}
  renderSuggest(lastSuggest);
}
// phase · week · recovery-week / extra-run badges for the week headers
function phaseHead(ph) {
  if (!ph) return "";
  return ` · <span class="phase-badge phase-${ph.phase}">${ph.phase}</span> Wo ${ph.week_no}/${ph.total}`
    + (ph.deload ? ' <span class="deload-tag">🔋 Entlastungswoche</span>' : "")
    + (ph.ramp_start ? ` <span class="ramp-tag">＋1 Lauf ab dieser Woche (${ph.runs} Läufe)</span>` : "");
}
function dayCard(d) {
  const marks = (d.edited ? '<span class="edit-dot" title="angepasst">✎</span>' : '')
    + (d.important && !d.done ? '<span class="key-star" title="Schlüsseleinheit">★</span>' : '');
  const keyTag = d.important && !d.done ? '<div class="key-tag">★ Schlüssel</div>'
    : d.skipped ? '<div class="skip-tag">😴 pausiert</div>'
    : d.moved ? '<div class="moved-tag">↪ verschoben ✓</div>'
    : d.moved_from ? `<div class="moved-tag">↩ statt ${d.moved_from}</div>` : '';
  return `<div class="day ${d.is_today ? 'today' : ''} ${d.edited ? 'edited' : ''} ${d.past ? 'past' : ''} ${d.skipped ? 'skipped' : ''} ${d.important && !d.done ? 'important' : ''}" onclick="openDayEditor('${d.date}')" title="${((d.detail && d.detail.text) || '').replace(/"/g, '&quot;')}">
      ${marks}
      <div class="dn">${d.day} ${fmtDateShort(d.date)}${d.done ? ' ✓' : ''}</div>
      ${keyTag}
      <div class="ds"><span class="dot ${d.sport}"></span>${d.skipped ? '<s>' + d.title + '</s>' : d.title}</div>
      <div class="dmeta">${d.detail ? d.detail.dur + (d.detail.dist ? ' · ' + d.detail.dist : '') : ''}</div>
      <div class="i-${d.intensity}" style="font-size:11px">${d.skipped ? 'stattdessen Ruhetag' : d.moved ? '' : d.intensity}</div>
      ${d.check ? `<div class="chk chk-${d.check.ok === true ? "ok" : d.check.ok === false ? "warn" : "neutral"}" title="${d.check.text.replace(/"/g, '&quot;')}">${d.check.ok === true ? "✓" : d.check.ok === false ? "⚠" : "≈"} ${d.check.short}</div>` : ""}</div>`;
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
    { kind: "strength", title: "Kraft / Gym", intensity: "mittel" },
    { kind: "strength", title: "Core / Stabi", intensity: "leicht" },
  ],
};
function openDayEditor(date) {
  const d = [...(lastSuggest?.week || []), ...(lastSuggest?.next_week || [])].find(x => x.date === date);
  const opt = (sp, o) => `<div class="day-opt" onclick='applyOverride("${date}",${JSON.stringify({ sport: sp, ...o })})'>
    <span><span class="dot ${sp}"></span>${o.title}</span><span class="oi i-${o.intensity}">${o.intensity}</span></div>`;
  let html = `<h3 style="margin:0 0 2px">${fmtDate(date)} anpassen</h3>
    <div class="muted" style="margin-bottom:6px">Aktuell: <b>${d ? d.title : "–"}</b>${d && d.detail ? `<br><b>${d.detail.dur}${d.detail.dist ? ' · ' + d.detail.dist : ''}</b> — ${d.detail.text}` : ""}</div>`;
  if (d && !d.done && (d.sport === "run" || d.sport === "bike")
      && ["easy", "recovery", "endurance", "long", "quality"].includes(d.kind)) {
    html += `<button id="pushWorkoutBtn" onclick="pushWorkout('${date}')">⌚ An Garmin-Uhr senden</button>
      <div id="pushMsg" class="muted" style="margin:4px 0 8px;font-size:12px"></div>`;
  }
  if (d && !d.past && !d.done && d.kind !== "rest") {
    html += `<div class="day-opt-group">Dauer dieser Einheit</div>
      <div class="scale-row">
        <button class="ghost" onclick='shortenTo("${date}",40)'>unter 45 min</button>
        <button class="ghost" onclick='shortenTo("${date}",55)'>unter 1 h</button>
        <button class="ghost" onclick='applyScale("${date}",1)'>normal</button>
        <button class="ghost" onclick='applyScale("${date}",1.3)'>länger</button>
      </div>`;
  }
  html += `<div class="day-opt-group">Andere Einheit</div>`;
  ["run", "bike", "swim", "strength"].forEach(sp => {
    html += `<div class="day-opt-group">${SPORT_LABEL[sp] || sp}</div>` + SESSION_MENU[sp].map(o => opt(sp, o)).join("");
  });
  html += `<div class="day-opt-group">Sonstiges</div>
    <div class="day-opt" onclick='applyOverride("${date}",${JSON.stringify({ sport: "run", kind: "rest", title: "Ruhetag / Pause", intensity: "leicht" })})'>
      <span>🛌 Pausentag</span></div>
    <div class="day-opt" onclick="resetOverride('${date}')"><span>↺ Auf Standard zurücksetzen</span></div>`;
  $("#dayModalContent").innerHTML = html;
  $("#dayModal").classList.remove("hidden");
}
async function pushWorkout(date) {
  const btn = $("#pushWorkoutBtn"), msg = $("#pushMsg");
  if (btn) btn.disabled = true;
  if (msg) { msg.className = "muted"; msg.textContent = "Sende an Garmin…"; }
  try {
    const r = await api("/api/workout/push", { method: "POST", body: JSON.stringify({ date }) });
    if (msg) { msg.className = "msg ok"; msg.textContent = r.scheduled
      ? `✓ „${r.name}" auf ${fmtDateShort(date)} geplant – erscheint beim nächsten Uhr-Sync.`
      : `✓ „${r.name}" hochgeladen (Planung fehlgeschlagen – manuell in Connect terminieren).`; }
  } catch (e) {
    if (msg) { msg.className = "msg err"; msg.textContent = e.message; }
  } finally { if (btn) btn.disabled = false; }
}
async function applyOverride(date, o) {
  lastAnchorDate = date;
  const r = await api("/api/plan/override", { method: "POST", body: JSON.stringify({ date, ...o }) });
  $("#dayModal").classList.add("hidden");
  renderSuggest(r);
}
async function shortenTo(date, targetMin) {
  const d = [...(lastSuggest?.week || []), ...(lastSuggest?.next_week || [])].find(x => x.date === date);
  if (!d) return;
  lastAnchorDate = date;
  const r = await api("/api/plan/override", { method: "POST", body: JSON.stringify({
    date, sport: d.sport, kind: d.kind, title: d.title, intensity: d.intensity, target_min: targetMin }) });
  $("#dayModal").classList.add("hidden");
  renderSuggest(r);
}
async function applyScale(date, scale) {
  const d = [...(lastSuggest?.week || []), ...(lastSuggest?.next_week || [])].find(x => x.date === date);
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
async function pushWeek(monday, btn) {
  const msg = btn.closest(".rebal-bar").nextElementSibling;
  btn.disabled = true; msg.className = "msg push-week-msg"; msg.textContent = "Sende an Garmin …";
  try {
    const r = await api("/api/workout/push-week", { method: "POST", body: JSON.stringify({ week_monday: monday }) });
    let t = r.sent.length
      ? `✓ ${r.sent.length} Einheit${r.sent.length === 1 ? "" : "en"} im Garmin-Kalender: ${r.sent.map(x => `${x.day} ${x.title}`).join(" · ")}`
      : "Keine offenen Lauf-/Rad-Einheiten in dieser Woche.";
    if (r.removed.length) t += ` · alte Einträge entfernt: ${r.removed.join(", ")}`;
    if (r.errors.length) t += ` · ⚠ Fehler bei: ${r.errors.map(e => e.day).join(", ")}`;
    msg.className = "msg " + (r.errors.length ? "err" : "ok") + " push-week-msg";
    msg.textContent = t + (r.sent.length ? " – sichtbar in Garmin Connect (Kalender) und nach dem Sync auf der Uhr." : "");
  } catch (e) { msg.className = "msg err push-week-msg"; msg.textContent = e.message; }
  finally { btn.disabled = false; }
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

function renderFormMini(f) {
  const box = $("#formMini");
  if (!f || !f.available) { box.innerHTML = `<p class="muted">Noch nicht genug Daten.</p>`; return; }
  box.innerHTML = `<div class="form-mini">
    <div class="form-nums">
      <div class="fn"><div class="fv" style="color:var(--fitness)">${f.fitness}</div><div class="fk">Fitness</div></div>
      <div class="fn"><div class="fv" style="color:var(--fatigue)">${f.fatigue}</div><div class="fk">Ermüdung</div></div>
      <div class="fn"><div class="fv" style="color:${f.form >= 0 ? 'var(--form)' : 'var(--fatigue)'}">${f.form > 0 ? '+' : ''}${f.form}</div><div class="fk">Form</div></div>
    </div>
    <div><span class="form-state state-${f.state}">${f.message}</span></div>
  </div>${FORM_EXPLAIN}`;
}
const FORM_EXPLAIN = `<details class="explain"><summary>Was bedeuten diese Werte?</summary><div class="explain-body">
  Modell aus dem Ausdauersport (Fitness-/Ermüdungs-Modell, auch „PMC"). Jede Einheit erzeugt eine <b>Trainingslast</b> (aus Garmins Training Load bzw. Dauer × Intensität).<br>
  • <b>Fitness (CTL)</b> = gleitender 42-Tage-Schnitt deiner Last. Steigt langsam, spiegelt deine <b>Grundform</b>. Hoch = viel trainiert über Wochen.<br>
  • <b>Ermüdung (ATL)</b> = 7-Tage-Schnitt. Reagiert schnell, spiegelt <b>aktuelle Müdigkeit</b>.<br>
  • <b>Form (TSB)</b> = Fitness − Ermüdung. <b>Positiv</b> (frisch/erholt, gut für Wettkampf), <b>negativ</b> (im Aufbau, ermüdet). Faustregel: für ein Rennen willst du die Form vorher ins Plus bringen (Taper), im Aufbau ist −10 bis −25 normal und produktiv.
</div></details>`;

const SPORT_LABEL = { run: "Laufen", bike: "Rad", swim: "Schwimmen", strength: "Kraft", hike: "Wandern", multi: "Multisport", other: "Sonstiges" };
// Garmin activity type → readable label (Yoga etc. are stored as sport "other")
const TYPE_LABEL = { yoga: "Yoga", hiit: "HIIT", strength_training: "Kraft", indoor_cardio: "Cardio", elliptical: "Crosstrainer",
  fitness_equipment: "Fitness", cross_country_skiing_ws: "Langlauf", badminton: "Badminton", hiking: "Wandern" };
function renderCards(s) {
  const c = (l, v, sub, cls) => `<div class="card ${cls}"><div class="label">${l}</div><div class="value">${v}</div><div class="sub">${sub}</div></div>`;
  const cards = [
    c("Aktivitäten", s.run.count + s.bike.count + s.swim.count, `letzte ${s.weeks} Wochen`, "accent"),
    c("Volumen / Woche", `${s.weekly_hours} h`, `${s.weekly_km} km Lauf+Rad`, "accent"),
    c("Laufen", `${s.run.km} km`, `${s.run.count}× · längster ${s.run.longest_km} km`, "run"),
    c("Rad", `${s.bike.km} km`, `${s.bike.count}× · längster ${s.bike.longest_km} km`, "bike"),
  ];
  if (s.swim.count) cards.push(c("Schwimmen", `${(s.swim.meters / 1000).toFixed(1)} km`, `${s.swim.count}× · ${s.swim.hours} h`, "swim"));
  if (s.avg_run_pace_min_km) { const p = s.avg_run_pace_min_km; cards.push(c("Ø Lauf-Pace", `${~~p}:${pad(Math.round((p - ~~p) * 60))}`, "min/km", "run")); }
  $("#statCards").innerHTML = cards.join("");
}

const ACT_VAL = { date: a => a.start_time || "", sport: a => a.sport || "", name: a => (a.name || "").toLowerCase(),
  dist: a => a.distance_m || 0, dur: a => a.duration_s || 0, hr: a => a.avg_hr || 0, pace: a => paceSecPerKm(a) ?? 1e9 };
function renderActs() {
  const cutoff = new Date(Date.now() - dashWeeks * 7 * 864e5).toISOString().slice(0, 10);
  let list = allActs.filter(a => (actFilter === "all" || a.sport === actFilter) && (a.start_time || "").slice(0, 10) >= cutoff);
  list = list.slice().sort((x, y) => {
    const vx = ACT_VAL[actSort](x), vy = ACT_VAL[actSort](y);
    const cmp = typeof vx === "string" ? vx.localeCompare(vy) : vx - vy;
    return cmp * actDir;
  }).slice(0, 50);
  const tb = $("#actTable tbody");
  tb.innerHTML = list.length ? list.map(a => `<tr onclick="openDetail(${a.id})">
    <td>${fmtDate(a.start_time)}</td>
    <td><span class="pill ${a.sport}">${TYPE_LABEL[a.type_key] || SPORT_LABEL[a.sport] || a.sport}</span></td>
    <td>${a.name || "–"}</td><td>${a.distance_m > 50 ? (a.distance_m / 1000).toFixed(1) : "–"}</td>
    <td>${fmtHMS(a.duration_s)}</td><td>${a.avg_hr ? Math.round(a.avg_hr) : "–"}</td>
    <td>${paceStr(a)}</td></tr>`).join("") : `<tr><td colspan="7" class="muted">Keine Aktivitäten.</td></tr>`;
  $$("#actTable th.sortable").forEach(th => {
    th.querySelector(".arrow")?.remove();
    if (th.dataset.key === actSort) { const sp = document.createElement("span"); sp.className = "arrow"; sp.textContent = actDir < 0 ? " ▼" : " ▲"; th.appendChild(sp); }
  });
}
$$("#actSport button").forEach(b => b.onclick = () => { $$("#actSport button").forEach(x => x.classList.remove("active")); b.classList.add("active"); actFilter = b.dataset.s; renderActs(); });
$$("#actTable th.sortable").forEach(th => th.onclick = () => {
  const k = th.dataset.key;
  if (actSort === k) actDir *= -1;
  else { actSort = k; actDir = (k === "name" || k === "sport" || k === "pace") ? 1 : -1; }
  renderActs();
});

// ---------- analyse ----------
async function loadAnalyse() {
  const [wv, form, ins, pred, bests, bike] = await Promise.all([
    api(`/api/weekly?sport=${volSport}&weeks=${wcfg.weeks}&metric=${wcfg.metric}`),
    api("/api/form"), api("/api/insights"),
    api("/api/predictions?sport=run"), api("/api/bests?sport=run"), api("/api/bike"),
  ]);
  renderVolume(wv); renderFormChart(form); renderEfficiency(ins.efficiency);
  renderZones(ins.zones); renderHeat(ins.heat); renderPredictions(pred); renderBests(bests); renderBike(bike);
}
$("#loadWeatherBtn").onclick = async () => {
  const btn = $("#loadWeatherBtn"), msg = $("#weatherMsg"); btn.disabled = true;
  msg.textContent = "Lade Wetterdaten von Garmin… (kann dauern)";
  try {
    const r = await api("/api/weather/sync", { method: "POST", body: JSON.stringify({ sport: "run", days: 0, limit: 150 }) });
    msg.textContent = `${r.fetched} Läufe mit Temperatur (${r.total} gesamt).` + (r.remaining ? ` Noch ${r.remaining} – nochmal klicken.` : "");
    loadAnalyse();
  } catch (e) { msg.innerHTML = `<span class="msg err">${e.message}</span>`; }
  finally { btn.disabled = false; }
};
function renderHeat(h) {
  const box = $("#heatBox");
  if (!h || !h.available) { box.innerHTML = `<span class="muted">Noch zu wenig Läufe mit Temperaturdaten – „Wetterdaten laden“.</span>`; return; }
  // compact: one-line per-band pace + the predictive verdict
  const bands = h.bands.map(b => `<span class="heat-chip"><b>${b.label}</b> ${fmtPaceS(b.pace_s)}/km</span>`).join("");
  box.innerHTML = `<div class="heat-line">${bands}</div>
    ${h.verdict ? `<div class="heat-verdict">${h.verdict}</div>` : '<span class="muted">Kein klarer Hitze-Effekt.</span>'}`;
}

let bikeSpeedChart, bikePowerChart;
function renderBike(b) {
  $("#ftpInput").value = b.ftp || "";
  const st = b.stats;
  const c = (l, v, s) => `<div class="card bike"><div class="label">${l}</div><div class="value">${v}</div><div class="sub">${s}</div></div>`;
  $("#bikeStats").innerHTML = [
    c("FTP", (b.ftp || "–") + " W", "Schwellenleistung"),
    c("Gesamt", st.km + " km", `${st.count}× · ${st.hours} h`),
    c("Längste", st.longest_km + " km", `${st.elevation} Hm max`),
    c("Bester NP", (st.best_power || "–") + " W", "stärkste Ausfahrt"),
  ].join("");
  $("#bikeZones").innerHTML = b.zones.length
    ? `<div class="muted" style="font-size:12px;margin-bottom:4px">Leistungszonen (Coggan, aus FTP)</div>
       <div class="pz-grid">${b.zones.map((z, i) => `<div class="pz" style="background:${ZC[Math.min(i, 4)]}22;border-color:${ZC[Math.min(i, 4)]}">
         <b>${z.name}</b><span>${z.lo}–${z.hi} W</span></div>`).join("")}</div>`
    : `<p class="muted">Keine FTP – gib sie oben ein.</p>`;
  const mk = (ch, id, data, color) => {
    if (ch) ch.destroy();
    return new Chart($("#" + id), { type: "line", data: { labels: b.labels, datasets: [{ data, borderColor: color, backgroundColor: color + "22", fill: true, tension: .3, spanGaps: true, pointRadius: 2 }] },
      options: { plugins: { legend: { display: false } }, scales: { x: { ticks: { ...AX, autoSkip: true, maxTicksLimit: 8 }, grid: { display: false } }, y: { ticks: AX, grid: GRID } } } });
  };
  bikeSpeedChart = mk(bikeSpeedChart, "bikeSpeedChart", b.speed, "#1f9d63");
  bikePowerChart = mk(bikePowerChart, "bikePowerChart", b.power, "#7b52d6");
}
$("#ftpSave").onclick = async () => { const v = parseInt($("#ftpInput").value) || null; await api("/api/ftp", { method: "POST", body: JSON.stringify({ value: v }) }); loadAnalyse(); loadDashboard(); };
$("#ftpReset").onclick = async () => { await api("/api/ftp", { method: "POST", body: JSON.stringify({ value: null }) }); loadAnalyse(); loadDashboard(); };

const AX = { color: "#6b7684" }, GRID = { color: "#e4e9f0" };
let curWv = null;
function renderVolume(wv) {
  curWv = wv;
  if (volumeChart) volumeChart.destroy();
  let datasets;
  if (wcfg.stacked && wv.series.length > 1)
    datasets = wv.series.map(s => ({ label: s.label, data: s.data, backgroundColor: s.color, stack: "v", borderRadius: 3 }));
  else if (wv.series.length === 1)
    datasets = [{ label: wv.series[0].label, data: wv.series[0].data, backgroundColor: wv.series[0].color, borderRadius: 3 }];
  else datasets = [{ label: "Gesamt", data: wv.total, backgroundColor: "#2f6fed", borderRadius: 3 }];
  volumeChart = new Chart($("#volumeChart"), {
    type: "bar", data: { labels: wv.labels, datasets },
    options: { onClick: (e, els) => { if (els.length) showWeekDetail(els[0].index); },
      plugins: { legend: { display: datasets.length > 1, labels: { color: "#1f2a37" } },
        tooltip: { callbacks: { label: c => `${c.dataset.label}: ${c.parsed.y} ${wv.unit}` } } },
      scales: { x: { stacked: wcfg.stacked, ticks: { ...AX, maxRotation: 0, autoSkip: true, maxTicksLimit: 16 }, grid: { display: false } },
        y: { stacked: wcfg.stacked, ticks: AX, grid: GRID, beginAtZero: true, title: { display: true, text: wv.unit === "h" ? "Stunden" : "km", color: "#6b7684" } } } },
  });
}
const ZC2 = ["#8fbcff", "#4a90e2", "#f0a830", "#ec7a3c", "#e0453e"];
async function showWeekDetail(index) {
  const start = curWv && curWv.week_starts[index];
  if (!start) return;
  const box = $("#volumeDetail");
  box.innerHTML = `<p class="muted">Lade…</p>`;
  const d = await api(`/api/week-detail?start=${start}`);
  const wk = "KW " + new Date(start).toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
  const zoneBar = d.has_zones ? `<div class="zonebar" style="margin-top:6px">${d.zone_pct.map((p, i) => p > 0 ? `<span style="width:${p}%;background:${ZC2[i]}">${p >= 8 ? "Z" + (i + 1) : ""}</span>` : "").join("")}</div>
    <div class="muted" style="font-size:11px">Locker Z1–2: ${d.zone_pct[0] + d.zone_pct[1]}% · Mitte Z3: ${d.zone_pct[2]}% · Hart Z4–5: ${d.zone_pct[3] + d.zone_pct[4]}%</div>` : "";
  const acts = d.activities.length ? d.activities.map(a => `<div class="pw-sess">
      <span class="pw-day">${fmtDateShort(a.date)}</span> <span class="pill ${a.sport}">${SPORT_LABEL[a.sport] || a.sport}</span>
      <b onclick="openDetail(${a.id})" style="cursor:pointer">${a.name || a.sport}</b>
      <span class="muted">· ${a.km} km · ${fmtHMS(a.duration_s)}${a.avg_hr ? ' · ' + Math.round(a.avg_hr) + ' bpm' : ''}</span></div>`).join("")
    : `<p class="muted">Keine Aktivitäten in dieser Woche.</p>`;
  box.innerHTML = `<div class="week-detail-box">
    <div class="wdh"><b>Woche ab ${fmtDate(start)}</b> — ${d.count} Einheiten · ${d.hours} h · ${d.km} km
      <button class="ghost" style="float:right;padding:3px 9px" onclick="document.getElementById('volumeDetail').innerHTML=''">✕</button></div>
    ${acts}${zoneBar}</div>`;
}
$$("#volSport button").forEach(b => b.onclick = () => { $$("#volSport button").forEach(x => x.classList.remove("active")); b.classList.add("active"); volSport = b.dataset.s; loadAnalyse(); });
$$("#metricToggle button").forEach(b => b.onclick = () => { $$("#metricToggle button").forEach(x => x.classList.remove("active")); b.classList.add("active"); wcfg.metric = b.dataset.metric; loadAnalyse(); });
$("#horizon").onchange = e => { wcfg.weeks = +e.target.value; loadAnalyse(); };
$("#stacked").onchange = e => { wcfg.stacked = e.target.checked; loadAnalyse(); };

function renderFormChart(f) {
  if (formChart) formChart.destroy();
  if (!f.available) { $("#formLegend").textContent = "Noch nicht genug Daten."; return; }
  const labels = f.labels.map(d => `${d.slice(8, 10)}.${d.slice(5, 7)}.`);   // TT.MM.
  formChart = new Chart($("#formChart"), {
    type: "line", data: { labels, datasets: [
      { label: "Fitness (CTL)", data: f.ctl, borderColor: "#2b3a67", backgroundColor: "rgba(43,58,103,.08)", fill: true, tension: .3, pointRadius: 0, borderWidth: 2 },
      { label: "Ermüdung (ATL)", data: f.atl, borderColor: "#c0392b", tension: .3, pointRadius: 0, borderWidth: 1.5 },
      { label: "Form (TSB)", data: f.tsb, borderColor: "#0e8a86", borderDash: [5, 4], tension: .3, pointRadius: 0, borderWidth: 1.5 },
    ] },
    options: { interaction: { intersect: false, mode: "index" }, plugins: { legend: { labels: { color: "#1f2a37" } } },
      scales: { x: { ticks: { ...AX, autoSkip: true, maxTicksLimit: 10 }, grid: { display: false } }, y: { ticks: AX, grid: GRID } } },
  });
  $("#formLegend").innerHTML = `Aktuell: Fitness <b>${f.fitness}</b> · Ermüdung <b>${f.fatigue}</b> · Form <b>${f.form > 0 ? '+' : ''}${f.form}</b> — ${f.message}${FORM_EXPLAIN}`;
}

function renderEfficiency(e) {
  if (effChart) effChart.destroy();
  effChart = new Chart($("#effChart"), {
    type: "line", data: { labels: e.labels, datasets: [{ label: e.unit, data: e.values, borderColor: "#2f6fed",
      backgroundColor: "rgba(47,111,237,.08)", fill: true, tension: .3, spanGaps: true, pointRadius: 2 }] },
    options: { plugins: { legend: { display: false } },
      scales: { x: { ticks: { ...AX, autoSkip: true, maxTicksLimit: 8 }, grid: { display: false } }, y: { ticks: AX, grid: GRID } } },
  });
  $("#effNote").innerHTML = (e.direction
    ? `Trend: <b>${e.direction}</b> — ${e.direction === "steigend" ? "du wirst bei gleicher HF schneller. 👍" : "bei gleicher HF aktuell etwas langsamer."}`
    : "Mehr Läufe nötig für einen belastbaren Trend.")
    + `<details class="explain"><summary>Wie ist das zu lesen?</summary><div class="explain-body">
      Wert = <b>zurückgelegte Meter pro Minute je Herzschlag</b> (Geschwindigkeit ÷ Herzfrequenz), wochenweise gemittelt über deine Läufe.
      Bei besserer Ausdauer schaffst du <b>mehr Tempo bei gleicher Herzfrequenz</b> — die Kurve <b>steigt</b>. Fällt sie, kann das Ermüdung, Hitze
      oder viele harte/kurze Einheiten bedeuten (die den Wert drücken). Am aussagekräftigsten bei lockeren Dauerläufen; einzelne Wochen schwanken.
    </div></details>`;
}

const ZC = ["#8fbcff", "#4a90e2", "#f0a830", "#ec7a3c", "#e0453e"];
function renderZones(z) {
  const box = $("#zoneBox");
  if (!z.available) { box.innerHTML = `<p class="muted">Noch keine Zonendaten.</p>`; return; }
  const bar = z.pct.map((p, i) => p > 0 ? `<span onclick="showZoneActivities(${i})" title="Zone ${i + 1} – klicken für Läufe" style="width:${p}%;background:${ZC[i]};cursor:pointer">${p >= 8 ? "Z" + (i + 1) : ""}</span>` : "").join("");
  box.innerHTML = `<div class="zonebar">${bar}</div>
    <div class="muted" style="font-size:12px">Locker (Z1–2): <b>${z.easy}%</b> · Mitte (Z3): <b>${z.mid}%</b> · Hart (Z4–5): <b>${z.hard}%</b> · ${z.hours} h</div>
    <div class="insight-verdict"><b style="text-transform:capitalize">${z.model}</b> — ${z.verdict}</div>
    <div class="muted" style="font-size:11px;margin-top:6px">${z.note} · <b>Tipp:</b> Zone anklicken zeigt die passenden Läufe.</div>
    <div id="zoneResults"></div>`;
}
async function showZoneActivities(zone) {
  const el = $("#zoneResults");
  el.innerHTML = `<p class="muted" style="margin-top:10px">Lade…</p>`;
  const acts = await api(`/api/zone/${zone}/activities`);
  if (!acts.length) { el.innerHTML = `<p class="muted" style="margin-top:10px">Keine Läufe mit Zone ${zone + 1} als Schwerpunkt.</p>`; return; }
  el.innerHTML = `<div class="zone-res-head">Läufe mit Schwerpunkt <b>Zone ${zone + 1}</b> (${acts.length})</div>
    <div class="bests" style="margin-top:6px">${acts.slice(0, 12).map(a => `<div class="best-item" onclick="openDetail(${a.id})">
      <div><div class="bl">${a.name || 'Lauf'} · ${fmtDate(a.date)}</div><div class="bd">${a.km} km · ${fmtHMS(a.duration_s)}</div></div>
      <div class="bv">${a.pct}%</div></div>`).join("")}</div>`;
}

function renderPredictions(p) {
  const box = $("#predBox");
  if (!p.supported) { box.innerHTML = `<p class="muted">${p.message}</p>`; return; }
  // race-now = current form if we have it, else recent-most projection
  const race = p.current || p.potential;
  if (!race && !(p.triathlon && p.triathlon.available)) {
    box.innerHTML = `<p class="muted">${p.message || "Keine Daten."}</p>`; return;
  }
  const grid = (data) => `<div class="pred-grid">${data.predictions.map(x => `<div class="pred-item">
      <div class="d">${x.label}</div><div class="t">${fmtHMS(x.time_s)}</div>
      <div class="r">${fmtHMS(x.time_opt)}–${fmtHMS(x.time_safe)}</div>
      <div class="p">${x.pace}</div></div>`).join("")}</div>`;
  const basisLine = b => `<div class="pred-anchor" style="cursor:pointer" onclick="openDetail(${b.activity_id})">
      ${b.model}: ${b.from}${b.cs_pace ? ` · Critical Speed ${b.cs_pace}` : ""}</div>`;

  let html = "";
  if (race) {
    html += `<div class="pot-divider" style="border:0;margin:0 0 6px;padding:0">Wenn du jetzt startest — realistisch machbar</div>
      ${basisLine(race.basis)}${grid(race)}`;
  }
  const t = p.triathlon;
  if (t && t.available) {
    html += `<div class="pot-divider">Triathlon-Finisher (flache Radstrecke)</div>`;
    if (t.missing_note) html += `<div class="muted" style="margin-bottom:6px">${t.missing_note}</div>`;
    html += `<div class="tri-grid">${t.predictions.map(x => {
      const L = x.legs, part = (s, lbl) => s == null ? "" : `<span class="tri-leg"><span>${lbl}</span>${fmtHMS(s)}</span>`;
      const incomplete = x.missing && x.missing.length;
      return `<div class="tri-item${incomplete ? " tri-partial" : ""}">
        <div class="tri-head"><b>${x.label}</b> <span class="muted">${x.swim_km} · ${x.bike_km} · ${x.run_km} km</span></div>
        <div class="tri-total">${incomplete ? "—" : fmtHMS(x.total_s)}</div>
        <div class="tri-legs">${part(L.swim, "Swim")}${part(L.bike, "Bike")}${part(L.run, "Run")}${part(L.transition, "T1+T2")}</div>
        ${incomplete ? `<div class="muted" style="font-size:11px">fehlt: ${x.missing.join(", ")}</div>` : ""}
      </div>`;
    }).join("")}</div>
      <div class="muted" style="margin-top:6px">${t.note}${t.swim_pace ? ` · Schwimmen ${t.swim_pace}` : ""}${t.bike_speed ? ` · Rad ${t.bike_speed} km/h` : ""}</div>`;
  }
  const v = p.vo2;
  if (v) {
    const de = x => String(x).replace(".", ",");
    const dy = v.delta_year == null ? "" : ` · ${v.delta_year > 0 ? "+" : ""}${de(v.delta_year)} ggü. Vorjahr`;
    html += `<div class="pot-divider">Motor laut Garmin-VO₂max ${de(v.value)}${dy}</div>
      <div class="vo2-row">${v.predictions.map(x => `<div><span class="muted">${x.label}</span> <b>${fmtHMS(x.time_s)}</b></div>`).join("")}</div>
      <div class="muted" style="margin:4px 0 6px">Obergrenze bei perfekt trainierter Ausdauer (Daniels-Formel).${v.perf_vdot && v.perf_vdot < v.value - 1.5
        ? ` Deine Bestzeiten entsprechen erst VO₂max ${de(v.perf_vdot)} – die Lücke ist Laufökonomie/Tempohärte, nicht der Motor.` : ""}</div>
      <div style="height:120px"><canvas id="vo2Chart"></canvas></div>`;
  }
  if (p.form_trend && p.form_trend.available)
    html += `<div class="muted" style="margin-top:8px">Ø-Pace-Trend: letzte 4 Wo <b>${p.form_trend.recent_pace}</b> vs. davor ${p.form_trend.prev_pace} /km (${p.form_trend.direction})</div>`;
  html += `<p class="muted" style="margin-top:10px">Prognose aus deinen besten Teilstrecken der letzten ${p.window || "Wochen"} — Marathon mit realistischem Ermüdungsaufschlag.</p>`;
  box.innerHTML = html;
  if (v && v.trend.values.length > 1) {
    if (window._vo2Chart) window._vo2Chart.destroy();
    window._vo2Chart = new Chart($("#vo2Chart"), {
      type: "line",
      data: { labels: v.trend.labels, datasets: [{ data: v.trend.values, borderColor: "#7c5cff",
        borderWidth: 2, pointRadius: 0, tension: .3, stepped: false }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } },
        scales: { x: { ticks: { maxTicksLimit: 6 } }, y: { ticks: { precision: 0 } } } },
    });
  }
}

function renderBests(bests) {
  const box = $("#bestsBox");
  box.innerHTML = bests.length ? bests.map(b => `<div class="best-item" onclick="openDetail(${b.id})">
    <div><div class="bl">${b.label}</div><div class="bd">${b.detail} · ${b.date}</div></div>
    <div class="bv">${b.value}</div></div>`).join("") : `<p class="muted">Keine Bestleistungen.</p>`;
}

// ---------- karte ----------
function ensureMap() {
  if (map) return;
  map = L.map("map", { zoomControl: true }).setView([48.13, 11.55], 11);
  // CARTO basemaps now require an API key (tiles render "API KEY REQUIRED") →
  // keyless OpenStreetMap tiles, desaturated via CSS (.leaflet-tile-pane) so the
  // colourful heatmap keeps its contrast
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
    { maxZoom: 19, attribution: "© OpenStreetMap-Mitwirkende" }).addTo(map);
}
async function loadMap() {
  ensureMap(); setTimeout(() => map.invalidateSize(), 120);
  const weeks = +$("#mapHorizon").value;
  const data = await api(`/api/routes?sport=${mapSportF}&weeks=${weeks}`);
  const away = drawHeat(data.routes) || 0;
  $("#mapMsg").innerHTML = data.total === 0
    ? `Noch keine GPS-Routen geladen. Klick auf <b>„Routen laden"</b>.`
    : `${data.count} Strecken angezeigt · ${data.total} gecacht.`
      + (away ? ` · ${away} weitere auf Reisen – rauszoomen, um sie zu sehen.` : "");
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
  const col = s => ({ bike: "#1f9d63", run: "#2f6fed", hike: "#b45309", multi: "#7b52d6", swim: "#0e8fb5" }[s] || "#6b7280");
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
$$("#mapSport button").forEach(b => b.onclick = () => { $$("#mapSport button").forEach(x => x.classList.remove("active")); b.classList.add("active"); mapSportF = b.dataset.s; loadMap(); });
$("#mapHorizon").onchange = () => loadMap();
$("#loadRoutesBtn").onclick = async () => {
  const btn = $("#loadRoutesBtn"); btn.disabled = true;
  const weeks = +$("#mapHorizon").value;
  $("#mapMsg").textContent = "Lade GPS-Routen von Garmin… (kann dauern)";
  try {
    const r = await api("/api/routes/sync", { method: "POST", body: JSON.stringify({ sport: mapSportF, days: weeks ? weeks * 7 : 0, limit: 150 }) });
    $("#mapMsg").textContent = `${r.fetched} neue Routen (${r.total_routes} gesamt).` + (r.remaining ? ` Noch ${r.remaining} – nochmal klicken.` : "");
    await loadMap();
  } catch (e) { $("#mapMsg").innerHTML = `<span class="msg err">${e.message}</span>`; }
  finally { btn.disabled = false; }
};

// ---------- detail modal ----------
const HRC = ["#8fbcff", "#4a90e2", "#f0a830", "#ec7a3c", "#e0453e"];
async function openDetail(id) {
  detailCharts.forEach(c => c.destroy()); detailCharts = [];
  const [d, series] = await Promise.all([api(`/api/activity/${id}`), api(`/api/activity/${id}/series`).catch(() => ({ available: false }))]);
  if (d.error) return;
  const big = [`<div class="b">${d.distance_km} km</div><div class="k">Distanz</div>`,
    `<div class="b">${fmtHMS(d.duration_s)}</div><div class="k">Zeit</div>`,
    d.pace ? `<div class="b">${d.pace}</div><div class="k">Tempo</div>` : ""].filter(Boolean).map(x => `<div>${x}</div>`).join("");
  const metrics = d.metrics.length ? `<div class="subhead">Metriken</div><div class="metric-grid">${
    d.metrics.map(m => `<div class="metric-cell"><div class="ml">${m.label}</div><div class="mv">${m.value}${m.unit ? " " + m.unit : ""}</div></div>`).join("")}</div>` : "";
  const zoneBars = (zones, label) => {
    const tot = zones.reduce((a, b) => a + b, 0);
    if (!tot) return `<div class="subhead">${label}</div><p class="muted">Keine Zonendaten für diese Aktivität.</p>`;
    return `<div class="subhead">${label}</div><div class="zone-bars">${zones.map((z, i) =>
      `<div class="zone-row"><span class="zlabel">Zone ${i + 1}</span>
        <span class="zone-track"><span class="zone-fill" style="width:${(z / tot * 100).toFixed(0)}%;background:${HRC[i]}"></span></span>
        <span class="zval">${fmtHMS(z)}</span></div>`).join("")}</div>`;
  };
  const splits = Object.keys(d.fastest_splits).length ? `<div class="subhead">Schnellste Splits</div><div class="metric-grid">${
    Object.entries(d.fastest_splits).map(([k, v]) => `<div class="metric-cell"><div class="ml">${k}</div><div class="mv">${v}</div></div>`).join("")}</div>` : "";

  // multisport (triathlon) → per-discipline breakdown
  let legsHtml = "";
  if (d.sport === "multi") {
    try {
      const lg = await api(`/api/activity/${id}/legs`);
      if (lg.legs && lg.legs.length) {
        legsHtml = `<div class="subhead">Disziplinen</div><div class="legs">${lg.legs.map(l => `
          <div class="leg leg-${l.sport}">
            <span class="leg-name"><span class="dot ${l.sport}"></span>${l.label}</span>
            <span class="leg-dist">${l.distance_km != null ? l.distance_km + " km" : "—"}</span>
            <span class="leg-time">${fmtHMS(l.duration_s)}</span>
            <span class="leg-pace">${l.pace || ""}</span>
            <span class="leg-hr">${l.avg_hr ? l.avg_hr + " bpm" : ""}</span>
          </div>`).join("")}</div>`;
      }
    } catch (e) { /* legs unavailable */ }
  }

  const hasSeries = series && series.available && series.distance_km && series.distance_km.length > 3;
  const charts = hasSeries ? `<div class="subhead">Verlauf über die Distanz</div>
    <div class="chart-box"><canvas id="scPace"></canvas></div>
    <div class="chart-box" style="margin-top:12px"><canvas id="scHr"></canvas></div>
    ${series.power ? `<div class="chart-box" style="margin-top:12px"><canvas id="scPw"></canvas></div>` : ""}
    ${series.elevation ? `<div class="chart-box" style="margin-top:12px"><canvas id="scEl"></canvas></div>` : ""}` : "";

  $("#detailContent").innerHTML = `
    <div class="detail-head"><h3>${d.name || d.sub_type} ${d.is_pr ? '<span class="badge optimal">PR 🏅</span>' : ""}</h3>
      <div class="muted">${d.date} · <span class="pill ${d.sport}">${d.sub_type || d.sport}</span>${d.location ? " · " + d.location : ""}${d.training_effect_label ? " · " + d.training_effect_label : ""}</div></div>
    <div class="detail-big">${big}</div>${legsHtml}${metrics}
    ${zoneBars(d.hr_zones, "Herzfrequenz-Zonen")}
    ${d.has_power_zones ? zoneBars(d.power_zones, "Leistungs-Zonen") : ""}
    ${splits}${charts}`;
  $("#detailModal").classList.remove("hidden");
  if (hasSeries) drawSeriesCharts(d, series);
}

function drawSeriesCharts(d, s) {
  const labels = s.distance_km;
  const base = (extra = {}) => ({ interaction: { intersect: false, mode: "index" },
    plugins: { legend: { display: false }, tooltip: { callbacks: extra.tt } },
    scales: { x: { type: "linear", ticks: { ...AX, maxTicksLimit: 8, callback: v => v + " km" }, grid: { display: false } },
      y: Object.assign({ ticks: AX, grid: GRID }, extra.y || {}) }, elements: { point: { radius: 0 } } });
  const mk = (cid, data, color, opts) => {
    const el = $("#" + cid); if (!el) return;
    detailCharts.push(new Chart(el, { type: "line", data: { labels, datasets: [{ data, borderColor: color, backgroundColor: color + "22", fill: true, tension: .25, borderWidth: 1.5, spanGaps: true }] }, options: opts }));
  };
  if (d.sport !== "bike") mk("scPace", s.pace, "#2f6fed", base({ y: { reverse: true, ticks: { color: "#6b7684", callback: v => fmtPaceS(v) } }, tt: { label: c => "Pace " + fmtPaceS(c.parsed.y) + " /km" } }));
  else mk("scPace", s.pace.map(p => p ? 3600 / p : null), "#2f6fed", base({ tt: { label: c => c.parsed.y.toFixed(1) + " km/h" } }));
  mk("scHr", s.hr, "#e0453e", base({ tt: { label: c => c.parsed.y + " bpm" } }));
  if (s.power) mk("scPw", s.power, "#7b52d6", base({ tt: { label: c => c.parsed.y + " W" } }));
  if (s.elevation) mk("scEl", s.elevation, "#1f9d63", base({ tt: { label: c => Math.round(c.parsed.y) + " m" } }));
  addTitles(d);
}
function addTitles(d) {
  const titleMap = { scPace: d.sport === "bike" ? "Geschwindigkeit" : "Pace", scHr: "Herzfrequenz", scPw: "Leistung", scEl: "Höhenprofil" };
  Object.entries(titleMap).forEach(([id, t]) => { const el = $("#" + id); if (el) { const lbl = document.createElement("div"); lbl.className = "muted"; lbl.style.cssText = "font-size:11px;margin-bottom:2px"; lbl.textContent = t; el.parentElement.insertBefore(lbl, el); } });
}
$("#modalClose").onclick = () => { $("#detailModal").classList.add("hidden"); detailCharts.forEach(c => c.destroy()); detailCharts = []; };
$("#detailModal").onclick = e => { if (e.target.id === "detailModal") $("#modalClose").onclick(); };

// ---------- auth / sync ----------
$("#loginForm").onsubmit = async e => {
  e.preventDefault(); const msg = $("#loginMsg"); msg.className = "msg"; msg.textContent = "Melde an…";
  const fd = new FormData(e.target);
  try {
    const r = await api("/api/login", { method: "POST", body: JSON.stringify({ email: fd.get("email"), password: fd.get("password") }) });
    if (r.status === "needs_mfa") { $("#mfaBox").classList.remove("hidden"); msg.textContent = "2FA erforderlich – Code eingeben."; }
    else { msg.className = "msg ok"; msg.textContent = "Verbunden! Jetzt synchronisieren."; refreshStatus(); }
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; }
};
$("#mfaSubmit").onclick = async () => { const msg = $("#loginMsg");
  try { await api("/api/mfa", { method: "POST", body: JSON.stringify({ code: $("#mfaCode").value }) });
    msg.className = "msg ok"; msg.textContent = "Verbunden!"; $("#mfaBox").classList.add("hidden"); refreshStatus();
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; } };
async function runSync(body, btn) {
  const msg = $("#syncMsg"); msg.className = "msg"; msg.textContent = "Synchronisiere…"; btn.disabled = true;
  try {
    const r = await api("/api/sync", { method: "POST", body: JSON.stringify(body) });
    msg.className = "msg ok";
    msg.textContent = r.fetched ? `${r.fetched} Aktivitäten aktualisiert (${r.runs} Läufe, ${r.bikes} Rad).`
                                : "Alles aktuell – keine neuen Aktivitäten.";
    await refreshStatus(); loadDashboard();
  } catch (err) { msg.className = "msg err"; msg.textContent = err.message; }
  finally { btn.disabled = false; }
}
$("#syncNewBtn").onclick = e => runSync({ since_last: true }, e.currentTarget);
$("#syncBtn").onclick = e => runSync({ days: +$("#syncDays").value }, e.currentTarget);
$("#logoutBtn").onclick = async () => { await api("/api/logout", { method: "POST" }); refreshStatus(); };
$("#importBtn").onclick = async () => { const msg = $("#importMsg"); msg.className = "msg"; msg.textContent = "Importiere…";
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
  let html = row("hours", "Wochenstunden", 3, 20, cfg.weekly_hours ?? 8)
    + row("run", "Läufe / Woche", 0, 6, s.run ?? 2)
    + row("bike", "Rad / Woche", 0, 6, s.bike ?? 2)
    + row("swim", "Schwimmen / Woche", 0, 4, s.swim ?? 1)
    + row("strength", "Kraft / Woche", 0, 4, s.strength ?? 1)
    + row("rest", "Pausentage / Woche", 1, 4, cfg.rest_days ?? 1)
    + `<label class="cfg-row">Longrun-Tag
        <select data-cfg="long_day"><option value="6" ${ld === 6 ? "selected" : ""}>Sonntag</option>
          <option value="5" ${ld === 5 ? "selected" : ""}>Samstag</option></select></label>`;
  if (opts.event) {
    const to = +(cfg.run_ramp_to || 0), frm = String(cfg.run_ramp_from || "build");
    const opt = (v, t) => `<option value="${v}" ${frm === String(v) ? "selected" : ""}>${t}</option>`;
    html += `<label class="cfg-row">Läufe später (Steigerung): <b>${to > (s.run ?? 0) ? to : "keine"}</b>
        <input type="range" min="0" max="6" value="${to}" data-cfg="ramp_to"
          oninput="const r=+this.closest('.cfg-grid').querySelector('[data-cfg=run]').value;
                   this.parentElement.querySelector('b').textContent=(+this.value>r?this.value:'keine'); cfgCapacity(this)"></label>
      <label class="cfg-row">… ab
        <select data-cfg="ramp_from" onchange="cfgCapacity(this)">${opt("build", "Beginn Build-Phase")}${opt("peak", "Beginn Peak-Phase")}
          ${(opts.weeks || []).map(w => opt(w.week, `Woche ${w.week} · ${fmtDateShort(w.date)} · ${w.phase}${w.deload ? " · 🔋" : ""}`)).join("")}</select></label>`;
  }
  return html + `<div class="cfg-cap" data-cap>${capacityText(cfg, opts.event)}</div>
    <div class="cfg-note muted">Harte Einheiten stellst du nicht ein, die ergeben sich aus der Phase: 1 harte Laufeinheit
      + 1 harte Radeinheit (Rolle), sobald du Rad hast. In Entlastungswochen 🔋 entfällt die harte Laufeinheit.</div>`;
}
// what fits into the week — and what silently falls off if it doesn't
function capacityText(cfg, isEvent) {
  const s = cfg.sessions || {};
  const train = 7 - (cfg.rest_days ?? 1);
  const check = (runs, label) => {
    const total = runs + (s.bike || 0) + (s.swim || 0) + (s.strength || 0);
    if (total <= train) return `<span class="cap-ok">✓ ${label}${total} Einheiten auf ${train} Trainingstage</span>`;
    const order = [...Array(s.strength || 0).fill("Kraft"), ...Array(s.swim || 0).fill("Schwimmen"),
      ...Array(Math.max(0, (s.bike || 0) - 1)).fill("lockeres Rad"), ...Array(Math.max(0, runs - 2)).fill("lockerer Lauf")];
    const drop = order.slice(0, total - train);
    return `<span class="cap-warn">⚠ ${label}${total} Einheiten auf ${train} Trainingstage → fällt weg: <b>${drop.join(", ") || "eine Einheit"}</b>
      (oder 1 Pausentag weniger)</span>`;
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
  const msg = $("#weekCfgMsg"); msg.className = "msg";
  await api("/api/week-config", { method: "POST", body: JSON.stringify(readCfg($("#weekCfgEditor"))) });
  msg.className = "msg ok"; msg.textContent = "Gespeichert – Wochenplan aktualisiert.";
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

// ---------- events ----------
$("#eventForm").onsubmit = async e => {
  e.preventDefault(); const fd = new FormData(e.target);
  const body = { name: fd.get("name"), date: fd.get("date"), sport: fd.get("sport"),
    target_distance_km: parseFloat(fd.get("target_distance_km")), goal_time_s: parseHMS(fd.get("goal_time")),
    config: readCfg($("#eventCfgEditor")) };
  const r = await api("/api/events", { method: "POST", body: JSON.stringify(body) });
  e.target.reset(); $("#triPresetWrap").classList.add("hidden");
  await loadEvents(r.id);                 // show the NEW event's plan first (robust)
  $("#planView").scrollIntoView({ behavior: "smooth" });
  loadDashboard().catch(() => {});        // refresh dashboard in the background
};
async function loadEvents(showId) {
  const evs = await api("/api/events"); const list = $("#eventList");
  if (!evs.length) { list.innerHTML = `<p class="muted">Noch keine Events angelegt.</p>`; $("#planView").classList.add("hidden"); return; }
  const today = new Date();
  list.innerHTML = evs.map(ev => { const days = Math.ceil((new Date(ev.date) - today) / 864e5); const dt = days >= 0 ? `${days} T` : "vorbei";
    return `<div class="event-item"><div><div><b>${ev.name}</b> <span class="pill ${ev.sport}">${SPORT_LABEL[ev.sport] || ev.sport}</span></div>
      <div class="meta">${fmtDate(ev.date)} · ${ev.target_distance_km} km${ev.goal_time_s ? " · Ziel " + fmtHMS(ev.goal_time_s) : ""}</div></div>
      <div class="event-actions"><div class="days" style="color:${days < 0 ? 'var(--muted)' : 'var(--accent)'}">${dt}</div>
        <button onclick="showPlan(${ev.id})">Plan</button><button class="ghost" onclick="delEvent(${ev.id})">✕</button></div></div>`; }).join("");
  // show the requested event's plan (e.g. just created), else the nearest upcoming
  const target = (showId && evs.find(e => e.id === showId))
    || evs.filter(e => new Date(e.date) >= today).sort((a, b) => a.date.localeCompare(b.date))[0];
  if (target) await showPlan(target.id);
  else $("#planView").classList.add("hidden");
}
async function delEvent(id) { await api(`/api/events/${id}`, { method: "DELETE" }); $("#planView").classList.add("hidden"); loadEvents(); }

let planReqSeq = 0;
async function showPlan(id) {
  const seq = ++planReqSeq;
  const [p, tw] = await Promise.all([api(`/api/plan-overview/${id}`), api(`/api/plan/${id}/thisweek`)]);
  if (seq !== planReqSeq) return;   // a newer showPlan() superseded this one
  const view = $("#planView"); view.classList.remove("hidden");
  if (p.error) { view.innerHTML = `<p class="msg err">${p.error}</p>`; return; }
  const ev = p.event;
  const rec = p.recommendation;
  const warns = rec ? `<div class="rec-box rec-${rec.level}">
    <div class="rec-head"><span class="rec-badge rec-${rec.level}">${rec.verdict}</span> Einschätzung zum Ziel</div>
    <ul>${[...rec.reasons, ...rec.actions].map(x => `<li>${x}</li>`).join("")}</ul></div>` : "";
  const pill = s => `<span class="pill ${s}">${SPORT_LABEL[s] || s}</span>`;
  const cur = p.weeks.find(w => w.current);
  view.innerHTML = `<h3>Trainingsplan · ${ev.name}</h3>${renderFill(tw)}
    <div class="plan-header">
      <div class="stat"><div class="v">${cur ? `Wo ${cur.week}` : "–"}<span class="muted" style="font-size:14px"> / ${p.weeks_total}</span></div><div class="k">${cur ? cur.phase + (cur.deload ? " · 🔋 Entlastung" : "") : "Plan"}</div></div>
      <div class="stat"><div class="v">${ev.target_distance_km} km</div><div class="k">Zieldistanz (${SPORT_LABEL[ev.sport] || ev.sport})</div></div>
      <div class="stat"><div class="v">${p.peak_hours} h</div><div class="k">Peak-Umfang/Woche</div></div>
      ${ev.goal_time_s ? `<div class="stat"><div class="v">${fmtHMS(ev.goal_time_s)}</div><div class="k">Zielzeit</div></div>` : ""}
    </div>${warns}
    ${racePrepHTML(p.race_prep, false)}
    <details class="evcfg"><summary>⚙ Wochen-Einstellungen für dieses Event</summary>
      <div id="evCfgEditor" class="cfg-grid">${cfgEditorHTML(ev.config || {}, { event: true, weeks: p.weeks })}</div>
      <button onclick="saveEventCfg(${ev.id})">Speichern &amp; Plan neu berechnen</button> <span id="evCfgMsg" class="msg"></span>
    </details>
    <p class="muted" style="margin:0 0 8px">Volumen = Wochen-<b>Zeitaufwand</b> über alle Sportarten. Zeile anklicken zeigt die Einheiten der Woche.
      <b>🔋</b> = Entlastungswoche (jede 4., ~25 % weniger, keine harte Laufeinheit) · <b>＋1</b> = ab hier ein Lauf mehr.</p>
    <div class="table-wrap"><table><thead><tr><th></th><th>Wo</th><th>ab</th><th>Phase</th><th>Läufe</th><th>Volumen</th><th>Longeinheit</th><th>Schlüssel-Einheiten</th></tr></thead>
      <tbody>${p.weeks.map((w, i) => `<tr class="plan-week ${w.deload ? "pw-deload" : ""} ${w.current ? "pw-current" : ""}" onclick="togglePlanWeek(${i})">
        <td class="pw-caret" id="pwc${i}">▸</td>
        <td><b>${w.week}</b>${w.current ? ' <span class="now-tag">jetzt</span>' : ""}</td><td>${fmtDateShort(w.date)}</td>
        <td><span class="phase-tag phase-${w.phase}">${w.phase}</span>${w.is_race_week ? " 🏁" : ""}${w.deload ? ' <span class="deload-tag">🔋 Entlastung</span>' : ""}</td>
        <td><b>${w.runs}</b>${w.ramp_start ? ' <span class="ramp-tag">＋1</span>' : ""}</td>
        <td><b>${w.hours} h</b><div class="muted" style="font-size:11px">${w.sessions} Einh. · ${w.rest_days} Ruhetag${w.rest_days === 1 ? '' : 'e'}${w.started ? ` · <span class="done-badge">${w.done_count}/${w.sessions} ✓</span>` : ''}</div></td>
        <td>${w.long ? `${pill(w.long.sport)} <b>${w.long.km} km</b>` : '<span class="muted">—</span>'}</td>
        <td>${w.key.length ? w.key.map(k => `${pill(k.sport)} ${k.title}`).join("<br>") : '<span class="muted">—</span>'}</td>
      </tr>
      <tr class="plan-detail hidden" id="pw${i}"><td></td><td colspan="7">
        ${w.sessions_list.map(s => s.rest
          ? `<div class="pw-sess"><span class="pw-day">${s.day}</span> <span class="muted">🛌 Ruhetag – ${s.text || 'Erholung'}</span></div>`
          : `<div class="pw-sess ${s.done ? 'pw-done' : ''}"><span class="pw-check">${s.done ? '✓' : ''}</span><span class="pw-day">${s.day}</span> ${pill(s.sport)} <b>${s.title}</b>${s.important ? ' <span class="key-tag">★</span>' : ''} <span class="muted">· ${s.dur}${s.dist ? ' · ' + s.dist : ''}</span>${s.text ? `<div class="pw-text">${s.text}</div>` : ''}</div>`).join("")}
      </td></tr>`).join("")}</tbody></table></div>`;
  view.scrollIntoView({ behavior: "smooth" });
}
// race-day plan: splits, gels, carb loading, checklist (open on the dashboard in the last 2 weeks)
function racePrepHTML(r, open) {
  if (!r) return "";
  const li = xs => `<ul>${xs.map(x => `<li>${x}</li>`).join("")}</ul>`;
  return `<details class="race-prep"${open ? " open" : ""}><summary>🏁 Renntag-Plan · Ziel ${r.goal} (${r.pace})</summary>
    <div class="rp-grid">
      <div><div class="rp-h">Pacing</div><p>${r.pacing}</p>
        <div class="rp-splits">${r.splits.map(s => `<span><span class="muted">km ${String(s.km).replace(".", ",")}</span> <b>${s.time}</b></span>`).join("")}</div></div>
      <div><div class="rp-h">Verpflegung</div><p>${r.fueling}</p>
        ${r.gels.length ? `<div class="rp-gels">${r.gels.map((g, i) => `<span>Gel ${i + 1}: <b>min ${g.min}</b> · ~km ${String(g.km).replace(".", ",")}</span>`).join("")}</div>` : ""}
        ${li(r.loading.map(x => `<b>${x.when}:</b> ${x.what}`))}</div>
      <div><div class="rp-h">Rennwoche</div>${li(r.checklist)}</div>
    </div></details>`;
}
async function saveEventCfg(id) {
  const msg = $("#evCfgMsg");
  try {
    await api(`/api/events/${id}/config`, { method: "PUT", body: JSON.stringify(readCfg($("#evCfgEditor"))) });
    await showPlan(id);
    loadDashboard();
  } catch (e) { if (msg) { msg.className = "msg err"; msg.textContent = e.message; } }
}
function togglePlanWeek(i) {
  const row = $("#pw" + i), caret = $("#pwc" + i);
  const hidden = row.classList.toggle("hidden");
  if (caret) caret.textContent = hidden ? "▸" : "▾";
}
function renderFill(f) {
  if (!f || !f.active || !(f.bars || []).length) return "";
  const bars = f.bars.map(b => `<div class="wf-row">
      <span class="wf-lbl"><span class="dot ${b.sport}"></span>${SPORT_LABEL[b.sport] || b.sport}</span>
      <div class="wf-track"><i class="wf-fill ${b.sport}" style="width:${Math.min(100, b.pct)}%"></i></div>
      <span class="wf-num">${b.done} / ${b.target} km</span>
    </div>`).join("");
  return `<div class="weekfill">${bars}</div>`;
}

// ---------- init ----------
(async function init() { await refreshStatus(); await loadDashboard(); await loadEvents(); await initConfigEditors(); })();
