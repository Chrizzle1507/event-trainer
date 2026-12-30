"""Training analytics computed from stored activities."""
from __future__ import annotations

import datetime as dt
import math
import json
from collections import defaultdict
from functools import lru_cache
from typing import Any

from . import db


@lru_cache(maxsize=8192)
def _parse_dt(s: str | None) -> dt.date | None:
    if not s:
        return None
    s = s.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return dt.datetime.strptime(s[:len(fmt) + 4], fmt).date()
        except ValueError:
            continue
    try:
        return dt.datetime.fromisoformat(s).date()
    except ValueError:
        return None


def _iso_week_start(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def _load_of(a: dict[str, Any]) -> float:
    """Session training load: use Garmin load if present, else km-equivalent."""
    if a.get("training_load"):
        return float(a["training_load"])
    dist = (a.get("distance_m") or 0) / 1000.0
    if a.get("sport") == "bike":
        return dist * 0.35  # weight bike km lower than run km
    return dist


SPORT_META = {
    "run": ("Laufen", "#f97316"),
    "bike": ("Rad", "#22c55e"),
    "other": ("Sonstiges", "#64748b"),
}


def weekly_volume(sport: str = "all", weeks: int = 12, metric: str = "km") -> dict[str, Any]:
    """Per-week volume split by sport. metric = 'km' or 'hours'."""
    acts = db.get_activities(None)  # all sports; filter into buckets below
    today = dt.date.today()
    start = _iso_week_start(today) - dt.timedelta(weeks=weeks - 1)

    week_starts: list[dt.date] = [start + dt.timedelta(weeks=i) for i in range(weeks)]
    index = {ws: i for i, ws in enumerate(week_starts)}
    show = ["run", "bike", "other"] if sport == "all" else [sport]

    data = {s: [0.0] * weeks for s in show}
    for a in acts:
        d = _parse_dt(a.get("start_time"))
        if not d:
            continue
        wk = _iso_week_start(d)
        i = index.get(wk)
        if i is None:
            continue
        s = a["sport"] if a["sport"] in show else ("other" if "other" in show else None)
        if s is None:
            continue
        val = (a.get("distance_m") or 0) / 1000.0 if metric == "km" \
            else (a.get("duration_s") or 0) / 3600.0
        data[s][i] += val

    labels = [f"KW {ws.isocalendar()[1]}" for ws in week_starts]
    series = []
    for s in show:
        name, color = SPORT_META.get(s, (s, "#888"))
        series.append({"sport": s, "label": name, "color": color,
                       "data": [round(v, 1) for v in data[s]]})
    total = [round(sum(series[j]["data"][i] for j in range(len(series))), 1) for i in range(weeks)]
    return {
        "labels": labels,
        "week_starts": [ws.isoformat() for ws in week_starts],
        "metric": metric,
        "unit": "km" if metric == "km" else "h",
        "series": series,
        "total": total,
    }


def week_detail(start: str) -> dict[str, Any]:
    """All activities in the ISO week starting `start`, plus its HR-zone split."""
    d0 = dt.date.fromisoformat(start)
    d1 = d0 + dt.timedelta(days=7)
    acts, zones = [], [0.0] * 5
    for a in db.get_activities(None, since=start):
        d = _parse_dt(a.get("start_time"))
        if not d or not (d0 <= d < d1):
            continue
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        for i in range(5):
            zones[i] += raw.get(f"hrTimeInZone_{i + 1}") or 0
        acts.append({"id": a["id"], "date": (a.get("start_time") or "")[:10], "sport": a["sport"],
                     "name": a.get("name"), "km": round((a.get("distance_m") or 0) / 1000.0, 1),
                     "duration_s": a.get("duration_s"), "avg_hr": a.get("avg_hr")})
    acts.sort(key=lambda x: x["date"])
    tot = sum(zones)
    pct = [round(z / tot * 100) for z in zones] if tot > 0 else [0] * 5
    hours = round(sum((a["duration_s"] or 0) for a in acts) / 3600.0, 1)
    km = round(sum(a["km"] for a in acts), 1)
    return {"start": start, "activities": acts, "zone_pct": pct,
            "has_zones": tot > 0, "hours": hours, "km": km, "count": len(acts)}


def acwr(sport: str = "all") -> dict[str, Any]:
    """Acute:Chronic Workload Ratio — a simple injury-risk / form indicator."""
    acts = db.get_activities(sport if sport != "all" else None)
    today = dt.date.today()
    daily: dict[dt.date, float] = defaultdict(float)
    for a in acts:
        d = _parse_dt(a.get("start_time"))
        if d:
            daily[d] += _load_of(a)

    acute = sum(daily.get(today - dt.timedelta(days=i), 0.0) for i in range(7))
    chronic28 = sum(daily.get(today - dt.timedelta(days=i), 0.0) for i in range(28))
    chronic_weekly = chronic28 / 4.0
    ratio = (acute / chronic_weekly) if chronic_weekly > 0 else 0.0

    if ratio == 0:
        status, msg = "none", "Zu wenig Daten"
    elif ratio < 0.8:
        status, msg = "detrain", "Unterbelastung – Volumen kann steigen"
    elif ratio <= 1.3:
        status, msg = "optimal", "Optimaler Bereich (Sweet Spot)"
    elif ratio <= 1.5:
        status, msg = "caution", "Erhöht – vorsichtig steigern"
    else:
        status, msg = "risk", "Zu schnelle Steigerung – Verletzungsrisiko"

    return {"acute": round(acute, 1), "chronic_weekly": round(chronic_weekly, 1),
            "ratio": round(ratio, 2), "status": status, "message": msg}


def summary(sport: str = "all", weeks: int = 12) -> dict[str, Any]:
    since = (dt.date.today() - dt.timedelta(weeks=weeks)).isoformat()
    acts = db.get_activities(None, since=since)
    runs = [a for a in acts if a["sport"] == "run"]
    bikes = [a for a in acts if a["sport"] == "bike"]
    swims = [a for a in acts if a["sport"] == "swim"]

    def _stats(items):
        if not items:
            return {"count": 0, "km": 0.0, "hours": 0.0, "longest_km": 0.0, "meters": 0}
        return {
            "count": len(items),
            "km": round(sum((a.get("distance_m") or 0) for a in items) / 1000.0, 1),
            "meters": int(sum((a.get("distance_m") or 0) for a in items)),
            "hours": round(sum((a.get("duration_s") or 0) for a in items) / 3600.0, 1),
            "longest_km": round(max((a.get("distance_m") or 0) for a in items) / 1000.0, 1),
        }

    # avg pace (run) over last 6 sessions, min/km
    def _avg_pace(items):
        paces = []
        for a in items[:8]:
            dist = (a.get("distance_m") or 0) / 1000.0
            dur = a.get("duration_s") or 0
            if dist > 1 and dur > 0:
                paces.append((dur / 60.0) / dist)
        return round(sum(paces) / len(paces), 2) if paces else None

    total_hours = round(sum((a.get("duration_s") or 0) for a in acts) / 3600.0, 1)
    total_km = round(sum((a.get("distance_m") or 0) for a in runs + bikes) / 1000.0, 1)
    return {
        "run": _stats(runs),
        "bike": _stats(bikes),
        "swim": _stats(swims),
        "avg_run_pace_min_km": _avg_pace(runs),
        "weeks": weeks,
        "weekly_hours": round(total_hours / weeks, 1),
        "weekly_km": round(total_km / weeks, 1),
    }


COGGAN_ZONES = [
    ("Z1 Aktive Erholung", 0.0, 0.55), ("Z2 Grundlage", 0.56, 0.75),
    ("Z3 Tempo", 0.76, 0.90), ("Z4 Schwelle", 0.91, 1.05),
    ("Z5 VO₂max", 1.06, 1.20), ("Z6 Anaerob", 1.21, 1.50),
]


def bike_analysis(weeks: int = 16) -> dict[str, Any]:
    ftp = estimate_ftp()
    zones = []
    if ftp:
        for name, lo, hi in COGGAN_ZONES:
            zones.append({"name": name, "lo": round(ftp * lo),
                          "hi": round(ftp * hi) if hi < 2 else "+"})

    today = dt.date.today()
    start = _iso_week_start(today) - dt.timedelta(weeks=weeks - 1)
    spd: dict[dt.date, list] = defaultdict(list)
    pwr: dict[dt.date, list] = defaultdict(list)
    rides = db.get_activities("bike", since=start.isoformat())
    best_power = 0
    for a in rides:
        d = _parse_dt(a.get("start_time"))
        if not d:
            continue
        dist = a.get("distance_m") or 0
        dur = a.get("duration_s") or 0
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        if dist > 3000 and dur > 600:
            spd[_iso_week_start(d)].append(dist / 1000.0 / (dur / 3600.0))
        np_ = raw.get("normPower") or raw.get("avgPower")
        if np_ and dur > 900:
            pwr[_iso_week_start(d)].append(np_)
            best_power = max(best_power, np_)

    labels, speed, power = [], [], []
    wk = start
    while wk <= _iso_week_start(today):
        labels.append(f"KW {wk.isocalendar()[1]}")
        speed.append(round(sum(spd[wk]) / len(spd[wk]), 1) if spd.get(wk) else None)
        power.append(round(sum(pwr[wk]) / len(pwr[wk])) if pwr.get(wk) else None)
        wk += dt.timedelta(weeks=1)

    allrides = db.get_activities("bike")
    stats = {
        "count": len(allrides),
        "km": round(sum((a.get("distance_m") or 0) for a in allrides) / 1000.0),
        "hours": round(sum((a.get("duration_s") or 0) for a in allrides) / 3600.0),
        "longest_km": round(max((a.get("distance_m") or 0) for a in allrides) / 1000.0, 1) if allrides else 0,
        "best_power": round(best_power) if best_power else None,
        "elevation": round(max((a.get("elevation_m") or 0) for a in allrides)) if allrides else 0,
    }
    return {"ftp": ftp, "zones": zones, "labels": labels, "speed": speed,
            "power": power, "stats": stats}


def week_progress(sport: str) -> dict[str, Any]:
    """Km and session count already completed in the current ISO week."""
    today = dt.date.today()
    monday = _iso_week_start(today)
    acts = db.get_activities(sport if sport != "all" else None, since=monday.isoformat())
    done_km, sessions, items = 0.0, 0, []
    for a in acts:
        d = _parse_dt(a.get("start_time"))
        if not d or d < monday:
            continue
        km = (a.get("distance_m") or 0) / 1000.0
        done_km += km
        sessions += 1
        items.append({"date": (a.get("start_time") or "")[:10], "sport": a["sport"],
                      "name": a.get("name"), "km": round(km, 1),
                      "duration_s": a.get("duration_s")})
    return {"done_km": round(done_km, 1), "sessions": sessions, "items": items}


def current_weekly_km(sport: str, lookback_weeks: int = 4) -> float:
    """Average weekly km for a sport over recent weeks — planner input."""
    wv = weekly_volume(sport, weeks=lookback_weeks + 1, metric="km")
    ser = next((s for s in wv["series"] if s["sport"] == sport), None)
    recent = (ser["data"] if ser else wv["total"])[-lookback_weeks:]
    recent = [x for x in recent if x is not None]
    return round(sum(recent) / len(recent), 1) if recent else 0.0


# ---------- activity detail ----------

def _fmt_pace(sec_per_km: float) -> str:
    m = int(sec_per_km // 60); s = int(round(sec_per_km % 60))
    if s == 60:
        m, s = m + 1, 0
    return f"{m}:{s:02d}"


def activity_detail(activity_id: int) -> dict[str, Any]:
    row = db.get_activity_by_id(activity_id)
    if not row:
        return {"error": "Aktivität nicht gefunden"}
    raw = json.loads(row["raw"]) if row.get("raw") else {}

    def g(k):
        return raw.get(k)

    dist_km = (row.get("distance_m") or 0) / 1000.0
    dur = row.get("duration_s") or 0
    sport = row["sport"]

    pace = None
    if dist_km > 0.1 and dur:
        if sport == "bike":
            pace = f"{dist_km / (dur / 3600):.1f} km/h"
        else:
            pace = f"{_fmt_pace(dur / dist_km)} /km"

    hr_zones = [g(f"hrTimeInZone_{i}") or 0 for i in range(1, 6)]
    pw_zones = [g(f"powerTimeInZone_{i}") or 0 for i in range(1, 6)]

    metrics = []

    def add(label, value, unit=""):
        if value not in (None, "", 0) or value == 0 and label in ("Höhenmeter",):
            metrics.append({"label": label, "value": value, "unit": unit})

    add("Ø Herzfrequenz", _num(g("averageHR")), "bpm")
    add("Max. Herzfrequenz", _num(g("maxHR")), "bpm")
    add("Kalorien", _num(g("calories")), "kcal")
    add("Höhenmeter ↑", _num(g("elevationGain")), "m")
    add("Höhenmeter ↓", _num(g("elevationLoss")), "m")
    add("VO₂max", _num(g("vO2MaxValue")), "")
    add("Ø Leistung", _num(g("avgPower")), "W")
    add("Max. Leistung", _num(g("maxPower")), "W")
    add("Norm. Leistung (NP)", _num(g("normPower")), "W")
    add("Ø Schrittfrequenz", _num(g("averageRunningCadenceInStepsPerMinute")), "spm")
    add("Max. Schrittfrequenz", _num(g("maxRunningCadenceInStepsPerMinute")), "spm")
    tmin, tmax = g("minTemperature"), g("maxTemperature")
    if tmax is not None:
        add("Temperatur", f"{round(tmin)}–{round(tmax)}" if tmin is not None else round(tmax), "°C")
    add("Schritte", _num(g("steps")), "")
    add("Aerober Trainingseffekt", _num(g("aerobicTrainingEffect")), "")
    add("Anaerober Trainingseffekt", _num(g("anaerobicTrainingEffect")), "")

    fastest = {}
    if g("fastestSplit_1000"):
        fastest["1 km"] = _fmt_pace(g("fastestSplit_1000")) + " min"
    if g("fastestSplit_1609"):
        fastest["1 Meile"] = _fmt_pace(g("fastestSplit_1609")) + " min"

    return {
        "id": activity_id,
        "name": row.get("name"),
        "sport": sport,
        "sub_type": row.get("sub_type"),
        "date": (row.get("start_time") or "")[:16],
        "distance_km": round(dist_km, 2),
        "duration_s": dur,
        "moving_s": row.get("moving_s"),
        "pace": pace,
        "location": g("locationName"),
        "training_effect_label": g("trainingEffectLabel"),
        "metrics": metrics,
        "hr_zones": hr_zones,
        "power_zones": pw_zones,
        "has_power_zones": any(pw_zones),
        "fastest_splits": fastest,
        "is_pr": bool(g("isPR")),
        "has_route": activity_id in db.route_ids(),
    }


def _num(v):
    if v is None:
        return None
    try:
        f = float(v)
        return round(f, 2) if f % 1 else int(f)
    except (TypeError, ValueError):
        return v


# ---------- predictions & personal bests ----------

STD_DISTANCES = [("5 km", 5.0), ("10 km", 10.0), ("Halbmarathon", 21.0975),
                 ("Marathon", 42.195)]


def _run_efforts(days: int, min_km: float = 0.0) -> list[dict[str, Any]]:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    out = []
    for a in db.get_activities("run", since=since):
        km = (a.get("distance_m") or 0) / 1000.0
        dur = a.get("duration_s") or 0
        if km >= max(1.5, min_km) and dur > 0:
            out.append({"km": km, "s": dur, "date": (a.get("start_time") or "")[:10],
                        "name": a.get("name"), "pace": dur / km})
    return out


def _riegel(t1: float, d1: float, d2: float) -> float:
    return t1 * (d2 / d1) ** 1.06


def _best_10k_equiv(efforts: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The effort implying the fastest 10k (i.e. best current shape)."""
    cands = [e for e in efforts if e["km"] >= 3.0] or efforts
    if not cands:
        return None
    return min(cands, key=lambda e: _riegel(e["s"], e["km"], 10.0))


def predictions(sport: str = "run") -> dict[str, Any]:
    if sport != "run":
        return {"supported": False,
                "message": "Prognosen sind aktuell für Laufen verfügbar."}

    # CURRENT FORM: best real rolling efforts in the recent window (near-maximal
    # segments — a controlled training run still contributes its hardest stretch)
    window_days, window = 56, "8 Wochen"
    recent = best_efforts(window_days)
    if not recent:
        recent = best_efforts(112); window = "16 Wochen"
    current = _project(recent) if recent else None
    potential = _project(best_efforts())  # all-time / season

    if not current and not potential:
        return {"supported": True, "message": "Noch keine Laufdaten mit Details für Prognosen. "
                "Lade unter „Karte → Routen laden“ die Aktivitäts-Details."}

    return {
        "supported": True,
        "window": window,
        "current": current,
        "potential": potential,
        "vo2max": _latest_vo2(),
        "vo2": vo2max_info(),
        "form_trend": _pace_trend(),
        "note": "Beide basieren auf deinen besten Teilstrecken (near-maximal). "
                f"Aktuelle Form: letzte {window}. Renn-Potenzial: gesamte Saison.",
    }


# --- Triathlon finisher estimate --------------------------------------------
# (Schwimm-Dist km, Rad km, Lauf km)
TRI_DISTANCES = [("Sprint", 0.75, 20.0, 5.0), ("Olympisch", 1.5, 40.0, 10.0)]
TRANSITION_S = 5 * 60  # langsamer Wechsel, je 5 min (T1 + T2)


def _swim_pace_100m() -> float | None:
    """Nachhaltiges Schwimm-Renntempo (s/100m) aus Schwimm-Einheiten >= 300 m."""
    paces = []
    for a in db.get_activities("swim"):
        dist = a.get("distance_m") or 0
        dur = a.get("duration_s") or 0
        if dist >= 300 and dur > 0:
            paces.append(dur / (dist / 100.0))
    if not paces:
        return None
    paces.sort()
    return paces[len(paces) // 4]  # ~schnelleres Viertel = Renntempo


def _bike_flat_speed() -> float | None:
    """Repräsentatives flaches Renn-Tempo (km/h) aus Rad-Einheiten >= 10 km."""
    spds = []
    for a in db.get_activities("bike"):
        dist = a.get("distance_m") or 0
        dur = a.get("duration_s") or 0
        if dist >= 10000 and dur > 600:
            spds.append(dist / 1000.0 / (dur / 3600.0))
    if not spds:
        return None
    spds.sort()
    return spds[min(len(spds) - 1, int(len(spds) * 0.75))]  # ~oberes Viertel


def tri_finisher() -> dict[str, Any]:
    """Finisher-Zeiten für Sprint & Olympisch: flache Radstrecke, langsame
    Wechsel (2×5 min), Lauf ~5 % langsamer (aus dem Rad), Schwimmen +5 %
    (Freiwasser). Jede Teildisziplin nur, wenn dafür Daten vorliegen."""
    swim = _swim_pace_100m()
    bike = _bike_flat_speed()
    proj = _project(best_efforts())
    have = {"swim": swim is not None, "bike": bike is not None, "run": proj is not None}
    if not proj:
        return {"available": False, "have": have,
                "message": "Für die Lauf-Splits fehlen Aktivitäts-Details "
                           "(unter „Karte → Routen laden“ nachladen)."}
    pred = {p["label"]: p for p in proj["predictions"]}
    out = []
    for name, sw_km, bk_km, rn_km in TRI_DISTANCES:
        legs, total, missing = {}, 0.0, []
        if swim:
            swim_t = swim * (sw_km * 1000 / 100.0) * 1.05
            legs["swim"] = round(swim_t); total += swim_t
        else:
            missing.append("Schwimmen")
        if bike:
            bike_t = bk_km / bike * 3600.0
            legs["bike"] = round(bike_t); total += bike_t
        else:
            missing.append("Rad")
        rlabel = "5 km" if rn_km <= 5 else "10 km"
        rpace = pred[rlabel]["time_s"] / (rn_km)
        run_t = rpace * rn_km * 1.05
        legs["run"] = round(run_t); total += run_t
        legs["transition"] = 2 * TRANSITION_S; total += 2 * TRANSITION_S
        out.append({"label": name, "swim_km": sw_km, "bike_km": bk_km, "run_km": rn_km,
                    "legs": legs, "total_s": round(total),
                    "complete": not missing, "missing": missing})
    sp = None
    if swim:
        m, s = divmod(round(swim), 60)
        sp = f"{m}:{s:02d} /100m"
    return {"available": True, "have": have, "swim_pace": sp,
            "bike_speed": round(bike, 1) if bike else None,
            "predictions": out,
            "note": "Flache Radstrecke, Wechsel je 5 min, Lauf ~5 % langsamer "
                    "(aus dem Rad), Schwimmen im Freiwasser +5 %."}


EFFORT_DISTANCES = [("1 km", 1.0), ("5 km", 5.0), ("10 km", 10.0), ("Halbmarathon", 21.0975)]


def _rolling_best(dist_km: list, time_s: list, D: float) -> float | None:
    """Fastest continuous D-km segment within one activity's series."""
    n = len(dist_km)
    if n < 2 or not time_s:
        return None
    best = None
    j = 0
    for i in range(n):
        if dist_km[i] is None or time_s[i] is None:
            continue
        if j <= i:
            j = i + 1
        while j < n and (dist_km[j] is None or time_s[j] is None or dist_km[j] - dist_km[i] < D):
            j += 1
        if j >= n:
            break
        dd = dist_km[j] - dist_km[i]
        dt = time_s[j] - time_s[i]
        if dd > 0 and dt > 0:
            t = dt * (D / dd)  # scale to exactly D km
            if best is None or t < best:
                best = t
    return best


def _activity_splits(activity_id: int) -> dict[str, float]:
    """Best split per standard distance for one activity. Cached: reading and scanning
    every series took a second per call, and a page load calls this several times."""
    if activity_id not in db.split_cache:
        s = db.get_series(activity_id) or {}
        dist, tim = s.get("distance_km"), s.get("time_s")
        found = {lbl: _rolling_best(dist, tim, D) for lbl, D in EFFORT_DISTANCES} if dist and tim else {}
        db.split_cache[activity_id] = {lbl: t for lbl, t in found.items() if t}
    return db.split_cache[activity_id]


def best_efforts(window_days: int | None = None) -> list[dict[str, Any]]:
    """Real best efforts (fastest rolling splits) across runs with a series.

    window_days limits to recent activities (for current form); None = all-time.
    """
    since = (dt.date.today() - dt.timedelta(days=window_days)).isoformat() if window_days else None
    results: dict[str, dict[str, Any]] = {}
    for a in db.get_activities("run", since=since):
        splits = _activity_splits(a["id"])
        total_km = (a.get("distance_m") or 0) / 1000.0
        for label, D in EFFORT_DISTANCES:
            if total_km < D * 0.98:
                continue
            t = splits.get(label)
            if t and (label not in results or t < results[label]["time"]):
                results[label] = {"label": label, "distance": D, "time": round(t),
                                  "activity_id": a["id"], "date": (a.get("start_time") or "")[:10],
                                  "name": a.get("name")}
    order = {lbl: i for i, (lbl, _) in enumerate(EFFORT_DISTANCES)}
    return sorted(results.values(), key=lambda e: order[e["label"]])


def _longest_run_km(days: int | None = 84) -> float:
    """Longest single run in the last `days` (default 12 weeks; None = ever) —
    the endurance you have NOW, not one you had once."""
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat() if days else None
    longest = 0.0
    for a in db.get_activities("run", since=since):
        longest = max(longest, (a.get("distance_m") or 0) / 1000.0)
    return round(longest, 1)


def _durability(dkm: float, longest_km: float, assume_endurance: bool = False,
                weekly_km: float | None = None) -> float:
    """Time-multiplier for a race longer than the anchor efforts.

    Three parts: (a) a small physiological fade that grows with distance,
    (b) an ENDURANCE-SHORTFALL penalty — your recent longest run vs ~72 % of the
    race, and (c) a VOLUME penalty — recent weekly km vs ~1.3× the race distance
    (≈55 km for a marathon). Short-distance speed alone overstates a marathon.
    `assume_endurance` drops (b)+(c) — the training-goal projection assumes the
    plan builds long runs and volume."""
    if dkm < 15:
        return 1.0
    base = 0.012 if dkm < 30 else 0.03                 # baseline late-race fade
    if assume_endurance:
        return 1.0 + base
    w = dkm / 42.195
    ref = 0.72 * dkm                                   # long run you'd want first
    cov = min(1.0, (longest_km or 0) / ref) if ref > 0 else 1.0
    pen = 0.13 * (1.0 - cov) * w
    if weekly_km is not None:
        pen += 0.10 * max(0.0, 1.0 - weekly_km / (1.3 * dkm)) * w
    return 1.0 + base + pen


def _project(efforts: list[dict[str, Any]], assume_endurance: bool = False) -> dict[str, Any] | None:
    """Project race times from real best efforts.

    Preferred: 2-parameter Critical-Speed model from best 5k + 10k (CS = aerobic
    ceiling, D' = anaerobic reserve) — robust across 5k–HM. Falls back to Riegel
    from the best single effort. Long races get an endurance-aware durability
    penalty (see `_durability`). Inputs are near-maximal ROLLING segments, so a
    controlled training run still contributes its hardest stretch.
    """
    efforts = list(efforts)
    if not efforts:
        return None
    be = {e["label"]: e for e in efforts}
    e5, e10 = be.get("5 km"), be.get("10 km")
    longest = _longest_run_km()                      # last 12 weeks
    weekly = current_weekly_km("run", 6)              # last 6 weeks

    def rows(fn):
        out = []
        for label, dkm in STD_DISTANCES:
            dur = _durability(dkm, longest, assume_endurance, weekly)
            t = fn(dkm) * dur
            short = (not assume_endurance) and dkm > 30
            out.append({"label": label, "distance_km": dkm, "time_s": round(t),
                        "time_opt": round(t * 0.985), "time_safe": round(t * 1.03),
                        "pace": _fmt_pace(t / dkm) + " /km",
                        "note": (f"bei {weekly:g} km/Wo & längstem Lauf {longest:g} km (12 Wo)"
                                 if short else None)})
        return out

    # CS is only valid if BOTH anchors are near-maximal. Guard: the 10k must be
    # close to what the 5k implies (else it's just an easy run's 10k segment).
    cs_ok = (e5 and e10 and e10["time"] > e5["time"]
             and e10["time"] <= _riegel(e5["time"], 5.0, 10.0) * 1.06)

    if cs_ok:
        cs = (10000 - 5000) / (e10["time"] - e5["time"])
        d_prime = 5000 - cs * e5["time"]
        preds = rows(lambda dkm: (dkm * 1000 - d_prime) / cs)
        basis = {"model": "Critical Speed", "cs_pace": _fmt_pace(1000 / cs) + " /km",
                 "from": f"beste 5k ({_hms(e5['time'])}) + 10k ({_hms(e10['time'])})",
                 "activity_id": e10["activity_id"]}
    else:
        # strongest single effort = the one implying the fastest 10k
        anchor = min(efforts, key=lambda e: _riegel(e["time"], e["distance"], 10.0))
        preds = rows(lambda dkm: _riegel(anchor["time"], anchor["distance"], dkm))
        basis = {"model": "Riegel", "from": f"stärkste Einheit: beste {anchor['label']} ({_hms(anchor['time'])})",
                 "activity_id": anchor["activity_id"]}
    return {"basis": basis, "predictions": preds}


def estimate_ftp() -> int | None:
    """FTP: user override > Garmin's stored FTP > estimate from best power."""
    override = db.get_setting("ftp_override")
    if override:
        return int(override)
    garmin = db.get_setting("garmin_ftp")
    if garmin:
        return int(garmin)
    best = 0.0
    for a in db.get_activities("bike"):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        dur = a.get("duration_s") or 0
        pw = raw.get("normPower") or raw.get("avgPower") or 0
        if 1200 <= dur <= 7200 and pw:
            best = max(best, pw)
    return round(best * 0.95) if best else None


def _latest_vo2() -> float | None:
    for a in db.get_activities("run"):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        if raw.get("vO2MaxValue"):
            return raw["vO2MaxValue"]
    return None


def vdot_race_time(vdot: float, dist_km: float) -> float:
    """Race time (s) that a given VO2max/VDOT supports over dist_km — Daniels &
    Gilbert: oxygen cost of running vs. the fraction of VO2max sustainable for
    the race duration. Solved by bisection on the duration. This is the ENGINE's
    potential; it ignores endurance, so it's a ceiling for long races."""
    d = dist_km * 1000.0

    def ratio(t_min: float) -> float:
        v = d / t_min                                            # m/min
        vo2 = -4.60 + 0.182258 * v + 0.000104 * v * v
        pct = 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)
        return vo2 / pct

    lo, hi = d / 600.0, d / 80.0                                 # 36 km/h … 4.8 km/h
    for _ in range(60):
        mid = (lo + hi) / 2
        if ratio(mid) > vdot:
            lo = mid                                             # still too fast → longer
        else:
            hi = mid
    return (lo + hi) / 2 * 60.0


def vdot_for_time(time_s: float, dist_km: float) -> float:
    """Inverse of vdot_race_time: the VO2max a race time requires."""
    lo, hi = 20.0, 90.0
    for _ in range(50):
        mid = (lo + hi) / 2
        if vdot_race_time(mid, dist_km) > time_s:
            lo = mid                                             # too slow → needs more engine
        else:
            hi = mid
    return round((lo + hi) / 2, 1)


def performance_vdot(efforts: list[dict[str, Any]]) -> float | None:
    """VDOT your actual best efforts (5k–HM) prove — Daniels' race-equivalent
    tables assume full endurance training, so this is the 'trained' marathon."""
    vals = [vdot_for_time(e["time"], e["distance"]) for e in efforts if 4.9 <= e["distance"] <= 21.2]
    return max(vals) if vals else None


def vo2max_info() -> dict[str, Any] | None:
    """Garmin's VO2max (running) — current value, race times it implies, and the
    weekly trend over the last 2 years."""
    pts: list[tuple[str, float]] = []
    since = (dt.date.today() - dt.timedelta(days=730)).isoformat()
    for a in db.get_activities("run", since=since):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        if raw.get("vO2MaxValue"):
            pts.append(((a.get("start_time") or "")[:10], float(raw["vO2MaxValue"])))
    if not pts:
        return None
    pts.sort()
    current = pts[-1][1]
    weekly: dict[str, float] = {}
    for d, v in pts:                                             # last value per ISO week
        day = dt.date.fromisoformat(d)
        weekly[(day - dt.timedelta(days=day.weekday())).isoformat()] = v
    weeks = sorted(weekly)
    year_ago = [v for d, v in pts if d <= (dt.date.today() - dt.timedelta(days=365)).isoformat()]
    return {
        "value": current,
        "perf_vdot": performance_vdot(best_efforts()),
        "delta_year": round(current - year_ago[-1], 1) if year_ago else None,
        "predictions": [{"label": lbl, "distance_km": km, "time_s": round(vdot_race_time(current, km)),
                         "pace": _fmt_pace(vdot_race_time(current, km) / km) + " /km"}
                        for lbl, km in STD_DISTANCES],
        "trend": {"labels": [f"{w[8:10]}.{w[5:7]}.{w[2:4]}" for w in weeks], "values": [weekly[w] for w in weeks]},
    }


# ---------- fitness / fatigue / form (CTL / ATL / TSB) ----------

def _session_load(a: dict[str, Any]) -> float:
    if a.get("training_load"):
        return float(a["training_load"])
    # fallback estimate: minutes scaled by relative HR intensity
    dur_min = (a.get("duration_s") or 0) / 60.0
    hr = a.get("avg_hr") or 0
    factor = max(0.5, min(1.6, hr / 130.0)) if hr else 0.7
    return dur_min * factor


def form_curve(days: int = 120) -> dict[str, Any]:
    """Fitness (CTL, 42d), Fatigue (ATL, 7d) and Form (TSB) — the standard model."""
    acts = db.get_activities(None)
    if not acts:
        return {"available": False}
    daily: dict[dt.date, float] = defaultdict(float)
    first = None
    for a in acts:
        d = _parse_dt(a.get("start_time"))
        if not d:
            continue
        daily[d] += _session_load(a)
        first = d if first is None or d < first else first

    today = dt.date.today()
    start = today - dt.timedelta(days=days + 42)  # warm-up period before window
    ctl = atl = 0.0
    labels, ctl_s, atl_s, tsb_s = [], [], [], []
    d = max(first or start, start)
    while d <= today:
        load = daily.get(d, 0.0)
        ctl += (load - ctl) / 42.0
        atl += (load - atl) / 7.0
        tsb = ctl - atl            # same day as the number shown above the chart
        if d >= today - dt.timedelta(days=days):
            labels.append(d.isoformat())
            ctl_s.append(round(ctl, 1)); atl_s.append(round(atl, 1)); tsb_s.append(round(tsb, 1))
        d += dt.timedelta(days=1)

    tsb_now = round(ctl - atl, 1)
    if tsb_now > 8:
        state, msg = "fresh", "Frisch und erholt, gut für einen Wettkampf."
    elif tsb_now > -10:
        state, msg = "balanced", "Belastung und Erholung halten sich die Waage."
    elif tsb_now > -25:
        state, msg = "building", "Im Aufbau, mäßig ermüdet."
    else:
        state, msg = "overload", "Stark ermüdet, plan bald Erholung ein."

    return {"available": True, "labels": labels, "ctl": ctl_s, "atl": atl_s, "tsb": tsb_s,
            "fitness": round(ctl, 1), "fatigue": round(atl, 1), "form": tsb_now,
            "state": state, "message": msg}


# ---------- deeper insights ----------

def heat_impact(months: int = 18) -> dict[str, Any]:
    """How temperature affects running — avg pace & HR per temperature band."""
    since = (dt.date.today() - dt.timedelta(days=months * 30)).isoformat()
    bands = [("<15 °C", -100, 15), ("15–22 °C", 15, 22), ("22–28 °C", 22, 28), (">28 °C", 28, 100)]
    buckets = {b[0]: {"pace": [], "hr": [], "temp": []} for b in bands}
    wmap = db.get_weather_map()
    for a in db.get_activities("run", since=since):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        temp = (wmap.get(a["id"]) or {}).get("temp_c")
        if temp is None:
            tmin, tmax = raw.get("minTemperature"), raw.get("maxTemperature")
            temp = ((tmin + tmax) / 2 if tmin is not None else tmax) if tmax is not None else None
        if temp is None:
            continue
        km = (a.get("distance_m") or 0) / 1000.0
        dur = a.get("duration_s") or 0
        hr = a.get("avg_hr") or 0
        if km < 2 or dur < 300:
            continue
        for label, lo, hi in bands:
            if lo <= temp < hi:
                buckets[label]["pace"].append((dur / 60) / km)
                if hr:
                    buckets[label]["hr"].append(hr)
                buckets[label]["temp"].append(temp)
                break
    out = []
    for label, _, _ in bands:
        b = buckets[label]
        if not b["pace"]:
            continue
        out.append({"label": label, "count": len(b["pace"]),
                    "pace_s": round(sum(b["pace"]) / len(b["pace"]) * 60),
                    "hr": round(sum(b["hr"]) / len(b["hr"])) if b["hr"] else None})
    if len(out) < 2:
        return {"available": False}
    solid = [b for b in out if b["count"] >= 3]      # one hot run is no pattern
    if len(solid) < 2:
        return {"available": True, "bands": out, "verdict": None}
    cool = solid[0]; hot = solid[-1]
    dp = hot["pace_s"] - cool["pace_s"]  # seconds/km slower when hot
    verdict = None
    if dp > 8:
        pct = round(dp / cool["pace_s"] * 100)
        verdict = (f"Bei {hot['label']} läufst du im Schnitt <b>{_fmt_pace(dp)} /km langsamer</b> "
                   f"(~{pct} %) als bei {cool['label']}.")
    return {"available": True, "bands": out, "verdict": verdict}


def _zones_too_low() -> tuple[int, int, str] | None:
    """(usual pulse, race pulse, km of that race effort) when the usual pulse is clearly easy
    compared with the hardest long effort of the last year, else None."""
    since = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    runs = [a for a in db.get_activities("run", since=since)
            if (a.get("avg_hr") or 0) > 80 and (a.get("duration_s") or 0) >= 1200]
    hard = [a for a in runs if a["duration_s"] >= 2400]
    if len(runs) < 8 or not hard:
        return None
    pulses = sorted(a["avg_hr"] for a in runs)
    usual, top = pulses[len(pulses) // 2], max(hard, key=lambda a: a["avg_hr"])
    if usual / top["avg_hr"] > 0.85:
        return None
    return round(usual), round(top["avg_hr"]), f"{(top.get('distance_m') or 0) / 1000:.0f}"


def zone_distribution(weeks: int = 8) -> dict[str, Any]:
    """Intensity distribution over recent weeks, classified by the 3-zone model
    (Seiler) and interpreted phase-aware — NOT as a dogmatic 80/20 target.

    Literature: pyramidal distribution (much easy, some threshold, little hard)
    is the most common structure among well-trained/elite endurance athletes and
    fits base building; polarized (much easy + notable hard, little middle) suits
    high volume and race-specific phases. Athletes typically shift pyramidal ->
    polarized from base to peak. So we classify, we don't prescribe 80/20.
    """
    since = (dt.date.today() - dt.timedelta(weeks=weeks)).isoformat()
    zones = [0.0] * 5
    for a in db.get_activities("run", since=since):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        for i in range(5):
            zones[i] += raw.get(f"hrTimeInZone_{i + 1}") or 0
    total = sum(zones)
    if total <= 0:
        return {"available": False}
    pct = [round(z / total * 100) for z in zones]
    # 3-zone model (approx. via Garmin HR zones): easy <LT1, mid ~threshold, hard >LT2
    easy = pct[0] + pct[1]      # Z1-2  (low intensity)
    mid = pct[2]               # Z3    (threshold / "gray zone")
    hard = pct[3] + pct[4]      # Z4-5  (high intensity)

    if easy >= 70 and hard >= 15 and mid <= hard:
        model, verdict = "polarisiert", (
            "Du trainierst viel locker und gezielt hart, mit wenig dazwischen. "
            "Das passt zu den letzten Wochen vor dem Rennen.")
    elif easy >= 60 and mid >= hard:
        model, verdict = "pyramidal", (
            "Du trainierst überwiegend locker, etwas an der Schwelle und wenig ganz hart. "
            "Das ist die übliche Verteilung für die Base-Phase.")
    elif mid >= 35:
        model, verdict = "schwellenbetont", (
            "Du bist viel im mittleren Bereich unterwegs. Das ermüdet auf Dauer. "
            "Lauf die lockeren Einheiten langsamer, dann hast du an harten Tagen mehr Kraft.")
    else:
        model, verdict = "gemischt", (
            "Bisher ist kein klares Muster zu sehen. Je näher das Rennen kommt, desto mehr "
            "sollte sich auf locker und hart verteilen und weniger auf den mittleren Bereich.")

    # Garmin's default zones follow the maximum pulse. If normal easy runs land in zone 3
    # although they are far below the athlete's race pulse, the zones are off, not the runs.
    if mid >= 35 and (z := _zones_too_low()):
        model, verdict = "zonen", (
            f"Deine Pulszonen in Garmin sind vermutlich zu niedrig eingestellt. Lockere Läufe bei Puls {z[0]} "
            f"landen in Zone 3, dabei bist du {z[2]} km schon mit Puls {z[1]} im Schnitt gelaufen. "
            "Prüf die Zonen in Garmin Connect, sonst sehen lockere Läufe hier zu hart aus.")

    return {"available": True, "pct": pct, "easy": easy, "mid": mid, "hard": hard,
            "hours": round(total / 3600, 1), "model": model, "verdict": verdict,
            "note": "HF-Zonen sind eine Näherung der Belastungszonen (nicht laktatbasiert)."}


def _pace_trend() -> dict[str, Any]:
    today = dt.date.today()
    def avg_pace(w0, w1):
        lo = today - dt.timedelta(weeks=w1)
        hi = today - dt.timedelta(weeks=w0)
        paces = []
        for a in db.get_activities("run", since=lo.isoformat()):
            d = _parse_dt(a.get("start_time"))
            if not d or d > hi:
                continue
            km = (a.get("distance_m") or 0) / 1000.0
            dur = a.get("duration_s") or 0
            if km >= 2 and dur:
                paces.append((dur / 60) / km)
        return sum(paces) / len(paces) if paces else None
    recent = avg_pace(0, 4)
    prev = avg_pace(4, 8)
    if recent is None or prev is None:
        return {"available": False}
    delta = recent - prev  # negative = faster
    return {"available": True, "recent_pace": _fmt_pace(recent * 60),
            "prev_pace": _fmt_pace(prev * 60),
            "direction": "schneller" if delta < 0 else "langsamer",
            "delta_s_per_km": round(abs(delta) * 60)}


def activities_in_zone(zone: int, weeks: int = 52) -> list[dict[str, Any]]:
    """Runs whose dominant HR zone is `zone` (0-based Z1..Z5)."""
    since = (dt.date.today() - dt.timedelta(weeks=weeks)).isoformat()
    out = []
    for a in db.get_activities("run", since=since):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        zones = [raw.get(f"hrTimeInZone_{i + 1}") or 0 for i in range(5)]
        tot = sum(zones)
        if tot <= 0:
            continue
        if zones.index(max(zones)) == zone:
            out.append({"id": a["id"], "name": a.get("name"),
                        "date": (a.get("start_time") or "")[:10],
                        "km": round((a.get("distance_m") or 0) / 1000.0, 1),
                        "duration_s": a.get("duration_s"),
                        "pct": round(zones[zone] / tot * 100)})
    return sorted(out, key=lambda x: x["date"], reverse=True)


def personal_bests(sport: str = "run") -> list[dict[str, Any]]:
    acts = db.get_activities(sport if sport != "all" else None)
    bests = []

    if sport in ("run", "all"):
        # real best efforts (fastest rolling split within any run) — needs series
        efforts = best_efforts()
        if efforts:
            for e in efforts:
                lbl = "Schnellster 1 km" if e["label"] == "1 km" else f"Schnellste {e['label']}"
                bests.append({"label": lbl, "value": _hms(e["time"]),
                              "detail": f"{_fmt_pace(e['time'] / e['distance'])} /km (beste Teilstrecke)",
                              "date": e["date"], "id": e["activity_id"]})
        else:
            bests.append({"label": "Bestleistungen", "value": "—",
                          "detail": "Lade unter „Karte → Routen laden“ die Details, dann echte Bestzeiten",
                          "date": "", "id": 0})

    # longest + most elevation (per selected sport)
    pool = [a for a in acts if (sport == "all" or a["sport"] == sport)] or acts
    if pool:
        longest = max(pool, key=lambda a: a.get("distance_m") or 0)
        bests.append({"label": "Längste Einheit", "value": f"{(longest['distance_m'] or 0)/1000:.1f} km",
                      "detail": longest.get("name") or longest["sport"],
                      "date": (longest.get("start_time") or "")[:10], "id": longest["id"]})
        climb = max(pool, key=lambda a: a.get("elevation_m") or 0)
        if (climb.get("elevation_m") or 0) > 0:
            bests.append({"label": "Meiste Höhenmeter", "value": f"{int(climb['elevation_m'])} m",
                          "detail": climb.get("name") or climb["sport"],
                          "date": (climb.get("start_time") or "")[:10], "id": climb["id"]})
    return bests


def _hms(sec: float) -> str:
    sec = int(round(sec))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
