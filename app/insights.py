"""What the training data says, in plain words: overview, long runs, comparison with
last year, power curve and race check. Everything is derived from the athlete's own data."""
from __future__ import annotations

import datetime as dt
import json
import statistics as st
from typing import Any

from . import analytics, db

POWER_DURATIONS = [(5, "5 s"), (60, "1 min"), (300, "5 min"), (1200, "20 min"), (3600, "60 min")]
CLEAR_S = 8           # pace differences below this are noise from run to run
STEADY = 5.0          # drift below this = stable (common rule of thumb for long runs)


def _raw(a: dict[str, Any]) -> dict[str, Any]:
    return json.loads(a["raw"]) if a.get("raw") else {}


def _window(sport: str, start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    """Activities with start <= day < end."""
    return [a for a in db.get_activities(sport, since=start.isoformat())
            if (a.get("start_time") or "")[:10] < end.isoformat()]


def _pace(sec_per_km: float) -> str:
    return analytics._fmt_pace(sec_per_km)


def _de(x: float, digits: int = 1) -> str:
    s = f"{x:.{digits}f}"
    return (s.rstrip("0").rstrip(".") if "." in s else s).replace(".", ",").replace("-", "−")


# ---------- easy runs ----------

def _easy_runs(start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    """Easy runs only (hardly any time in zone 4-5): intervals would blur every comparison."""
    out = []
    for a in _window("run", start, end):
        r, dur, km = _raw(a), a.get("duration_s") or 0, (a.get("distance_m") or 0) / 1000
        hr = a.get("avg_hr") or 0
        zones = [r.get(f"hrTimeInZone_{i}") or 0 for i in range(1, 6)]
        if km < 4 or dur < 1200 or hr < 80 or not sum(zones) or (zones[3] + zones[4]) / dur > 0.1:
            continue
        out.append({"date": a["start_time"][:10], "km": km, "s": dur, "hr": hr,
                    "ef": km * 1000 / (dur / 60) / hr, "raw": r})
    return out


def _ef(runs: list[dict[str, Any]]) -> float:
    """Metres per heartbeat, weighted by duration."""
    return sum(x["ef"] * x["s"] for x in runs) / sum(x["s"] for x in runs)


def pace_at_pulse(weeks: int = 26) -> dict[str, Any]:
    """Pace of easy runs converted to one fixed pulse, per week."""
    today = dt.date.today()
    monday = today - dt.timedelta(days=today.weekday())
    start = monday - dt.timedelta(weeks=weeks - 1)
    runs = _easy_runs(start, today + dt.timedelta(days=1))
    if len(runs) < 4:
        return {"available": False}
    pulse = round(st.median(x["hr"] for x in runs))
    labels, values = [], []
    for i in range(weeks):
        w = start + dt.timedelta(weeks=i)
        xs = [x for x in runs if w.isoformat() <= x["date"] < (w + dt.timedelta(weeks=1)).isoformat()]
        labels.append(w.isoformat())
        values.append(round(60000 / (_ef(xs) * pulse)) if xs else None)
    # trend: the last 4 weeks against the 8 weeks before, not one single week against another
    cut = (today - dt.timedelta(weeks=4)).isoformat()
    old = (today - dt.timedelta(weeks=12)).isoformat()
    now, before = [x for x in runs if x["date"] >= cut], [x for x in runs if old <= x["date"] < cut]
    trend = None
    if len(now) >= 3 and len(before) >= 3:
        a, b = 60000 / (_ef(now) * pulse), 60000 / (_ef(before) * pulse)
        diff = round(b) - round(a)       # positive = faster now
        trend = {"now": _pace(a), "before": _pace(b), "diff_s": diff,
                 "dir": "flat" if abs(diff) < CLEAR_S else "up" if diff > 0 else "down"}
    return {"available": True, "pulse": pulse, "labels": labels, "values": values, "trend": trend}


def run_compare(days: int = 90, pulse: int | None = None) -> dict[str, Any]:
    """Easy runs of the last `days` against the same days a year ago."""
    today = dt.date.today() + dt.timedelta(days=1)
    span, year = dt.timedelta(days=days), dt.timedelta(days=365)
    now, then = _easy_runs(today - span, today), _easy_runs(today - span - year, today - year)
    if len(now) < 5 or len(then) < 5:
        return {"available": False}
    pulse = pulse or round(st.median(x["hr"] for x in now + then))

    def mean(xs, key):
        v = [x["raw"][key] for x in xs if x["raw"].get(key)]
        return st.mean(v) if len(v) >= 3 else None

    a, b = 60000 / (_ef(now) * pulse), 60000 / (_ef(then) * pulse)
    diff = round(b) - round(a)
    rows = [{"label": f"Tempo bei Puls {pulse}", "now": f"{_pace(a)} /km", "then": f"{_pace(b)} /km",
             "delta": "gleich" if abs(diff) < 2 else f"{abs(diff)} s {'schneller' if diff > 0 else 'langsamer'}",
             "good": None if abs(diff) < CLEAR_S else diff > 0}]
    for label, key, unit, digits, small in (
            ("Schritte pro Minute", "averageRunningCadenceInStepsPerMinute", "", 0, 2),
            ("Bodenkontakt", "avgGroundContactTime", " ms", 0, 4),
            ("Auf und ab je Schrittlänge", "avgVerticalRatio", " %", 1, .2)):
        x, y = mean(now, key), mean(then, key)
        if x is None or y is None:
            continue
        d = x - y
        rows.append({"label": label, "now": _de(x, digits) + unit, "then": _de(y, digits) + unit, "good": None,
                     "delta": "gleich" if abs(d) < small else f"{'+' if d > 0 else '−'}{_de(abs(d), digits)}{unit}"})
    km = lambda s, e: sum((x.get("distance_m") or 0) for x in _window("run", s, e)) / 1000 / (days / 7)
    k1, k2 = km(today - span, today), km(today - span - year, today - year)
    rows.append({"label": "Laufkilometer pro Woche", "now": _de(k1, 0), "then": _de(k2, 0), "good": None,
                 "delta": "gleich" if round(k1) == round(k2) else f"{'+' if k1 > k2 else '−'}{_de(abs(round(k1) - round(k2)), 0)}"})
    return {"available": True, "days": days, "runs": [len(now), len(then)], "rows": rows,
            "pulse": pulse, "diff_s": diff, "pace": [_pace(a), _pace(b)]}


# ---------- long runs ----------

def _segments(s: dict[str, Any]) -> list[tuple[float, float, float, float]]:
    """(time at end, seconds, metres, pulse) of every moving piece of a recording."""
    pts = [p for p in zip(s.get("time_s") or [], s.get("distance_km") or [], s.get("hr") or [])
           if None not in p and p[2]]
    out = []
    for (t0, d0, _), (t1, d1, h) in zip(pts, pts[1:]):
        sec, m = t1 - t0, (d1 - d0) * 1000
        if sec > 0 and m / sec > 1.5:          # slower than 11 min/km = standing or walking
            out.append((t1, sec, m, h))
    return out


def _drift(segs: list[tuple[float, float, float, float]]) -> float | None:
    """How much pace per heartbeat drops from the first to the second half, in percent.
    The first 10 minutes are left out: the pulse is still climbing there."""
    segs = [x for x in segs if x[0] > 600]
    total = sum(x[1] for x in segs)
    if total < 2400:
        return None
    halves, acc = ([], []), 0.0
    for x in segs:
        halves[acc >= total / 2].append(x)
        acc += x[1]
    ef = [sum(x[2] for x in h) / sum(x[1] * x[3] for x in h) for h in halves if h]
    return round((ef[0] / ef[1] - 1) * 100, 1) if len(ef) == 2 else None


def long_runs(limit: int = 8) -> dict[str, Any]:
    since = (dt.date.today() - dt.timedelta(days=365)).isoformat()
    rows = []
    for a in db.get_activities("run", since=since):
        km, dur = (a.get("distance_m") or 0) / 1000, a.get("duration_s") or 0
        if dur < 75 * 60 or km < 12:
            continue
        s = db.get_series(a["id"])
        d = _drift(_segments(s)) if s else None
        if d is None:
            continue
        rows.append({"id": a["id"], "date": a["start_time"][:10], "km": round(km, 1), "pace": _pace(dur / km),
                     "hr": round(a["avg_hr"]) if a.get("avg_hr") else None, "drift": d})
        if len(rows) >= limit:
            break
    return {"available": bool(rows), "rows": rows, "steady": STEADY}


# ---------- power curve ----------

def power_curve(days: int = 90) -> dict[str, Any]:
    today = dt.date.today() + dt.timedelta(days=1)
    span = dt.timedelta(days=days)

    def best(end: dt.date) -> list[int | None]:
        rides = [_raw(a) for a in _window("bike", end - span, end)]
        return [round(max((r.get(f"maxAvgPower_{sec}") or 0 for r in rides), default=0)) or None
                for sec, _ in POWER_DURATIONS]

    now, before, year = best(today), best(today - span), best(today - dt.timedelta(days=365))
    if not any(now):
        return {"available": False}
    return {"available": True, "days": days, "labels": [lbl for _, lbl in POWER_DURATIONS],
            "now": now, "before": before, "year": year}


# ---------- race check ----------

def race_check() -> dict[str, Any]:
    """Facts for the next running race: longest run, stability, distance at goal pace."""
    today = dt.date.today()
    ev = next((e for e in db.get_events() if e["date"] >= today.isoformat() and e["sport"] == "run"), None)
    if not ev:
        return {"available": False}
    race = ev["target_distance_km"]
    runs = db.get_activities("run", since=(today - dt.timedelta(weeks=6)).isoformat())
    longest = max(runs, key=lambda a: a.get("distance_m") or 0, default=None)
    items = []
    if longest:
        items.append({"k": "Längster Lauf", "v": f"{_de(longest['distance_m'] / 1000)} km",
                      "s": "in den letzten 6 Wochen"})
    lr = long_runs(1)["rows"] if race >= 15 else []
    if lr:
        items.append({"k": "Letzter Longrun", "v": f"{_de(max(0, lr[0]['drift']))} %",
                      "s": "Tempoverlust hinten raus, " + ("stabil" if lr[0]["drift"] < STEADY else f"unter {STEADY:g} % ist gut")})
    if ev.get("goal_time_s"):
        goal = ev["goal_time_s"] / race
        since = (today - dt.timedelta(weeks=4)).isoformat()
        m = 0.0
        for a in runs:
            if a["start_time"][:10] >= since and (s := db.get_series(a["id"])):
                m += sum(x[2] for x in _segments(s) if goal - 15 <= x[1] / x[2] * 1000 <= goal + 8)
        items.append({"k": "Im Renntempo", "v": f"{_de(m / 1000)} km",
                      "s": f"um {_pace(goal)} /km, letzte 4 Wochen"})
    return {"available": bool(items), "name": ev["name"], "items": items,
            "weeks": max(0, (dt.date.fromisoformat(ev["date"]) - today).days // 7)}


# ---------- overview ----------

def overview() -> dict[str, Any]:
    """The few sentences that matter. dir: up = better, down = worse, flat = unchanged."""
    cards, focus = [], None
    form = analytics.form_curve()
    if form.get("available") and len(form["ctl"]) > 28:
        now, old = form["fitness"], form["ctl"][-29]
        d = now - old
        cards.append({"view": "load", "title": "Fitness",
                      "dir": "flat" if abs(d) < 3 else "up" if d > 0 else "down",
                      "head": "Bleibt gleich" if abs(d) < 3 else "Steigt" if d > 0 else "Sinkt",
                      "text": f"{_de(now, 0)} Punkte, vor vier Wochen waren es {_de(old, 0)}. {form['message']}"})
    pace = pace_at_pulse()
    comp = run_compare(pulse=pace.get("pulse"))
    if pace.get("trend"):
        t = pace["trend"]
        head = {"flat": "Etwa gleich", "up": "Schneller", "down": "Langsamer"}[t["dir"]]
        text = f"Bei Puls {pace['pulse']} läufst du {t['now']} /km, in den acht Wochen davor {t['before']}."
        if comp.get("available") and abs(comp["diff_s"]) >= CLEAR_S:
            text += f" Vor einem Jahr warst du {abs(comp['diff_s'])} s {'langsamer' if comp['diff_s'] > 0 else 'schneller'}."
        cards.append({"view": "run", "title": "Lockeres Lauftempo", "dir": t["dir"], "head": head, "text": text})
    lr = long_runs()["rows"]
    recent = [x for x in lr if x["date"] >= (dt.date.today() - dt.timedelta(weeks=6)).isoformat()]
    if recent:
        x = recent[0]
        ok = x["drift"] < STEADY
        text = (f"Zuletzt {_de(x['km'])} km mit {_de(x['drift'])} % Tempoverlust bei gleichem Puls." if x["drift"] >= .5
                else f"Zuletzt {_de(x['km'])} km ohne Tempoverlust bei gleichem Puls.")
        worst = max(recent, key=lambda y: y["drift"])
        if worst is not x and worst["drift"] >= STEADY:
            text += f" Am {worst['date'][8:10]}.{worst['date'][5:7]}. waren es über {_de(worst['km'])} km {_de(worst['drift'])} %."
        cards.append({"view": "run", "title": "Longrun", "dir": "up" if ok else "down",
                      "head": "Stabil bis zum Ende" if ok else "Hinten raus schwer", "text": text})
        if worst["drift"] >= STEADY:
            focus = ("Lauf den nächsten Longrun in der ersten Hälfte bewusst ruhig und trink unterwegs. "
                     f"Ziel sind unter {STEADY:g} % Tempoverlust.")
    p = power_curve()
    if p["available"]:
        i = 3 if p["now"][3] and p["before"][3] else 2
        a, b = p["now"][i], p["before"][i]
        if a and b:
            d = (a / b - 1) * 100
            cards.append({"view": "bike", "title": f"Rad, beste {p['labels'][i]}",
                          "dir": "flat" if abs(d) < 3 else "up" if d > 0 else "down",
                          "head": f"{a} W", "text": f"In den 90 Tagen davor waren es {b} W"
                          + (f", vor einem Jahr {p['year'][i]} W." if p["year"][i] else ".")})
    if not focus:
        z = analytics.zone_distribution()
        if z.get("available") and z["model"] in ("schwellenbetont", "zonen"):
            focus = z["verdict"]
    return {"cards": cards, "focus": focus, "race": race_check()}
