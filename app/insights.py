"""What the training data says, in plain words: overview, long runs, comparison with
last year, power curve and race check. Everything is derived from the athlete's own data."""
from __future__ import annotations

import datetime as dt
import json
import re
import statistics as st
from typing import Any

from . import analytics, db
from .athlete import hard_watts, power
from .i18n import num, tr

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
    rows = [{"label": tr("Pace at pulse {pulse}", pulse=pulse), "now": f"{_pace(a)} /km", "then": f"{_pace(b)} /km",
             "delta": tr("no change") if abs(diff) < 2 else tr("{a} s faster", a=abs(diff)) if diff > 0 else tr("{a} s slower", a=abs(diff)),
             "good": None if abs(diff) < CLEAR_S else diff > 0}]
    for label, key, unit, digits, small in (
            (tr("Steps per minute"), "averageRunningCadenceInStepsPerMinute", "", 0, 2),
            (tr("Ground contact time"), "avgGroundContactTime", " ms", 0, 4),
            (tr("Vertical movement per stride length"), "avgVerticalRatio", " %", 1, .2)):
        x, y = mean(now, key), mean(then, key)
        if x is None or y is None:
            continue
        d = x - y
        rows.append({"label": label, "now": num(x, digits) + unit, "then": num(y, digits) + unit, "good": None,
                     "delta": tr("no change") if abs(d) < small else ("+" if d > 0 else "−") + num(abs(d), digits) + unit})
    km = lambda s, e: sum((x.get("distance_m") or 0) for x in _window("run", s, e)) / 1000 / (days / 7)
    k1, k2 = km(today - span, today), km(today - span - year, today - year)
    rows.append({"label": tr("Running km per week"), "now": num(k1, 0), "then": num(k2, 0), "good": None,
                 "delta": tr("no change") if round(k1) == round(k2) else ("+" if k1 > k2 else "−") + num(abs(round(k1) - round(k2)), 0)})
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


# ---------- figures known from Runalyze ----------
# Rebuilt from its public help pages (runalyze.com/help/category/calculations). Where a formula
# is not published there, the comment says what is used instead.


def vo2_trend() -> dict[str, Any]:
    """Garmin's VO2max: every value, the high, and how it compares with earlier."""
    points, today = analytics.vo2_points(), dt.date.today()
    if not points:
        return {"available": False}
    year = [p for p in points if p[0] >= (today - dt.timedelta(days=365)).isoformat()]
    best = max(year or points, key=lambda p: p[1])
    return {"available": True, "points": points, "now": points[-1][1], "date": points[-1][0],
            "month_ago": analytics.vo2_on(points, today - dt.timedelta(weeks=4)),
            "year_ago": analytics.vo2_on(points, today - dt.timedelta(days=365)),
            "best": {"date": best[0], "value": best[1]}, "goal": _goal(points[-1][1])}


def ftp_trend() -> dict[str, Any]:
    """Garmin's FTP: every change, the high, a year ago, and what the plan uses."""
    points, today = db.get_ftp(), dt.date.today()
    if not points:
        return {"available": False}
    since = (today - dt.timedelta(days=365)).isoformat()
    year = [p for p in points if p[0] >= since]
    best = max(year or points, key=lambda p: p[1])
    return {"available": True, "points": points, "now": points[-1][1], "date": points[-1][0], "best": {"date": best[0], "value": best[1]},
            "year_ago": next((v for d, v in reversed(points) if d <= since), None), "own": db.get_setting("ftp_override"), "plan": power()[0]}


def _next_run_event() -> dict[str, Any] | None:
    today = dt.date.today().isoformat()
    return next((e for e in db.get_events() if e["date"] >= today and e["sport"] == "run"), None)


def _goal(vo2: float | None) -> dict[str, Any] | None:
    """VO2max that the goal time of the next race asks for."""
    ev = _next_run_event()
    if not ev or not ev.get("goal_time_s") or not vo2:
        return None
    s = int(ev["goal_time_s"])
    return {"name": ev["name"], "needs": analytics.vdot_for_time(s, ev["target_distance_km"]),
            "time": f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"}


def _longest_at(dist: list, secs: list, pace: float) -> float:
    """Longest part of a run (km) with an average of `pace` seconds per km or faster."""
    pts = [(d, t - pace * d) for d, t in zip(dist, secs) if d is not None and t is not None]
    starts: list[tuple[float, float]] = []               # only starts with more time in hand than all before them
    for p in pts:
        if not starts or p[1] > starts[-1][1]:
            starts.append(p)
    best = 0.0
    for d, f in reversed(pts):
        while starts and starts[-1][1] >= f:
            best = max(best, d - starts.pop()[0])
    return best


def at_pace(pace: float, weeks: int = 8) -> dict[str, Any]:
    """How far you got in one go at that pace: in the last weeks and ever."""
    since = (dt.date.today() - dt.timedelta(weeks=weeks)).isoformat()
    now, best = None, None
    for a in db.get_activities("run"):
        k = (a["id"], round(pace * 10))
        if k not in db.stretch_cache:
            s = db.get_series(a["id"]) or {}
            db.stretch_cache[k] = _longest_at(s.get("distance_km") or [], s.get("time_s") or [], pace)
        hit = {"km": round(db.stretch_cache[k], 1), "date": a["start_time"][:10]}
        if hit["km"] < 1:
            continue
        best = max(best or hit, hit, key=lambda x: x["km"])
        if hit["date"] >= since:
            now = max(now or hit, hit, key=lambda x: x["km"])
    return {"now": now, "best": best, "weeks": weeks}


def road(plan: dict[str, Any] | None) -> dict[str, Any]:
    """The way to the race in running km per week: what was run and what the own plan still holds."""
    if not plan or not plan.get("weeks"):
        return {"available": False}
    today = dt.date.today()
    monday = today - dt.timedelta(days=today.weekday())
    first = dt.date.fromisoformat(plan["weeks"][0]["date"])
    runs: dict[dt.date, list[float]] = {}
    for a in db.get_activities("run", since=min(first, monday - dt.timedelta(weeks=8)).isoformat()):
        d = dt.date.fromisoformat(a["start_time"][:10])
        runs.setdefault(d - dt.timedelta(days=d.weekday()), []).append((a.get("distance_m") or 0) / 1000)
    weeks = []
    for w in plan["weeks"]:
        start = dt.date.fromisoformat(w["date"])
        kms = [_middle(x["dist"]) for x in w["sessions_list"] if x["sport"] == "run" and x["kind"] not in ("rest", "race")]
        planned, done = sum(kms), sum(runs.get(start, []))
        weeks.append({"date": w["date"], "done": round(done, 1), "long": round(max(runs.get(start, [0])), 1),
                      "open": round(max(0, planned - done)) if start >= monday else 0,
                      "plan_long": round(max(kms, default=0)) if start >= monday else 0, "race": bool(w.get("is_race_week"))})

    def average(offset):          # four full weeks, the running one does not count yet
        return sum(sum(runs.get(monday - dt.timedelta(weeks=i + offset), [])) for i in range(1, 5)) / 4

    ahead = [w for w in weeks if w["open"] and not w["race"]]       # the race itself is no training
    recent = [km for i in range(0, 7) for km in runs.get(monday - dt.timedelta(weeks=i), [])]
    ev = plan["event"]
    race, goal = ev["target_distance_km"], ev.get("goal_time_s")
    longs = [_middle(x["dist"]) for w in plan["weeks"] if w["date"] >= monday.isoformat()
             for x in w["sessions_list"] if x["kind"] == "long" and x["sport"] == "run" and not x.get("done")]
    big = 25 if race >= 30 else round(race * .7)
    return {"available": True, "name": ev["name"], "weeks": weeks, "race_km": race,
            "pace": {"pace": _pace(goal / race), **at_pace(goal / race * 1.004)} if goal else None,       # a second of grace
            "longs": {"left": len(longs), "big": sum(1 for km in longs if km >= big), "from": big, "next": round(longs[0])} if longs else None,
            "avg": round(average(0)), "avg_before": round(average(4)), "longest": round(max(recent, default=0)),
            "peak_km": max((round(w["done"] + w["open"]) for w in ahead), default=None),
            "peak_long": max((w["plan_long"] for w in ahead), default=None)}


def form_now(form: dict[str, Any]) -> dict[str, Any]:
    """Form today, a week ago and as a line over the last six weeks."""
    line = [round(x) for x in form["tsb"][-42:]]
    return {"value": round(form["form"]), "state": form["state"], "line": line, "week_ago": line[-8] if len(line) > 7 else None}


def load_figures(form: dict[str, Any]) -> list[dict[str, Any]]:
    """Workload ratio and monotony with the limits Runalyze publishes."""
    out = []
    if form["fitness"] > 5:
        r = form["fatigue"] / form["fitness"]
        out.append({"id": "ratio", "k": tr("Workload ratio"), "x": round(r, 2), "v": num(round(r, 2), 2),
                    "word": tr("Little stimulus") if r < .8 else tr("Good range") if r <= 1.3
                    else tr("High") if r <= 1.5 else tr("Very high"),
                    "s": tr("Fatigue {a}, fitness {b}. 0.8 to 1.3 is good.", a=num(form["fatigue"], 0), b=num(form["fitness"], 0))})
    today = dt.date.today()
    day: dict[str, float] = {}
    for a in db.get_activities(None, since=(today - dt.timedelta(days=8)).isoformat()):
        k = a["start_time"][:10]
        day[k] = day.get(k, 0) + analytics._session_load(a)
    end = today if day.get(today.isoformat()) else today - dt.timedelta(days=1)     # today may still be open
    loads = [day.get((end - dt.timedelta(days=i)).isoformat(), 0.0) for i in range(7)]
    if m := st.mean(loads):
        mono = m / (st.pstdev(loads) + m)
        out.append({"id": "mono", "k": tr("Monotony"), "x": round(mono * 100), "v": f"{round(mono * 100)} %",
                    "word": tr("Varied") if mono < .6 else tr("Rather monotonous") if mono <= .67 else tr("Too monotonous"),
                    "s": tr("How alike the last 7 days were. Below 60 % is good.")})
    return out


# ---------- overview ----------

def overview(plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """The figures that matter, each with a sentence. dir: up = better, down = worse, flat = unchanged."""
    cards, figures, focus = [], [], None

    def trend(d, limit):
        return "flat" if abs(d) < limit else "up" if d > 0 else "down"

    v = vo2_trend()
    if v.get("now"):
        month, year = v["month_ago"], v["year_ago"]
        text = tr("From Garmin.")
        if month and year:
            text += tr(" {a} four weeks ago, {b} a year ago.", a=num(month), b=num(year))
        elif month or year:
            text += tr(" {a} four weeks ago.", a=num(month)) if month else tr(" {a} a year ago.", a=num(year))
        if g := v["goal"]:
            text += tr(" For {a} you need about {b}.", a=g['time'], b=num(g['needs']))
        cards.append({"view": "run", "title": "VO₂max", "head": num(v["now"]), "text": text,
                      "dir": trend(v["now"] - (v["month_ago"] or v["now"]), .5)})
    r = road(plan)
    if r["available"] and r["avg"]:
        text = tr("Weekly average over four weeks, your longest run was {a} km.", a=r['longest'])
        if r["peak_km"]:
            text += tr(" Your plan builds up to {a} km per week and {b} km in one go.", a=r['peak_km'], b=r['peak_long'])
        cards.append({"view": "run", "title": tr("Running distance"), "head": f"{r['avg']}\u00a0km", "text": text,
                      "dir": trend(r["avg"] - r["avg_before"], 3)})
    form = analytics.form_curve()
    if form.get("available") and len(form["ctl"]) > 28:
        now, old = form["fitness"], form["ctl"][-29]
        cards.append({"view": "load", "title": "Fitness", "dir": trend(now - old, 3), "head": num(now, 0),
                      "text": tr("Your training load over 42 days, all sports. Four weeks ago it was {a}.", a=num(old, 0))})
        figures = [{"id": "form", **form_now(form)}] + load_figures(form)
    p = power_curve()
    if p["available"]:
        i = 3 if p["now"][3] and p["before"][3] else 2
        a, b = p["now"][i], p["before"][i]
        if a and b:
            cards.append({"view": "bike", "title": tr("Cycling, best {a}", a=p['labels'][i]), "dir": trend((a / b - 1) * 100, 3),
                          "head": f"{a}\u00a0W", "text": tr("In the 90 days before it was {b}\u00a0W", b=b)
                          + (tr(", a year ago {a}\u00a0W.", a=p['year'][i]) if p["year"][i] else ".")})
    z = analytics.zone_distribution()
    if z.get("available") and z["model"] in ("threshold", "zones"):
        focus = z["verdict"]
    return {"cards": cards, "figures": figures, "focus": focus}


# ---------- home: gauges ----------

def _middle(text: str) -> float:
    """'7–10 km' → 8.5"""
    nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", text or "")][:2]
    return sum(nums) / len(nums) if nums else 0


def _minutes(text: str) -> float:
    """Planned duration of a session text like '45–60 min' or '~1:35 h', in minutes."""
    if m := re.search(r"(\d+):(\d\d)", text or ""):
        return int(m[1]) * 60 + int(m[2])
    nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:,\d+)?", text or "")][:2]
    return sum(nums) / len(nums) * (60 if re.search(r"\bh\b", text) else 1) if nums else 0


HARD = {"LACTATE_THRESHOLD", "VO2MAX", "ANAEROBIC_CAPACITY", "SPEED"}


def gear() -> list[dict[str, Any]]:
    """Shoes and bikes: how far, how much is left and what they are used for."""
    today, out = dt.date.today(), []
    acts = {a["id"]: a for a in db.get_activities() if a.get("start_time")}
    recent = (today - dt.timedelta(weeks=8)).isoformat()
    for g in db.get_gear():
        mine = sorted((acts[i] for i in g.pop("activities") if i in acts), key=lambda a: a["start_time"])
        km = lambda xs: sum(a.get("distance_m") or 0 for a in xs) / 1000
        week = km([a for a in mine if a["start_time"][:10] >= recent]) / 8
        half = [a for a in mine if a["start_time"][:10] >= (today - dt.timedelta(days=182)).isoformat()]
        runs = [a for a in half if a["sport"] == "run" and (a.get("distance_m") or 0) > 1000 and a.get("duration_s")]
        limit = g["max_km"] if g["type"] == "shoes" else None        # Garmin puts a meaningless limit on bikes
        left = limit - g["km"] if limit else None
        out.append({**{k: g[k] for k in ("type", "name", "model", "active", "km", "count", "since")}, "max_km": limit,
                    "left_km": round(left) if left is not None else None, "week_km": round(week, 1),
                    "weeks_left": round(left / week) if left and left > 0 and week >= 1 else None,
                    "pct": round(g["km"] / limit * 100) if limit else None,
                    "last": mine[-1]["start_time"][:10] if mine else None,
                    "pace": _pace(sum(a["duration_s"] for a in runs) / km(runs)) if runs else None,
                    "avg_km": round(km(half) / len(half), 1) if half else None})
    return sorted(out, key=lambda g: (not g["active"], -(g["week_km"]), -g["km"]))


def hardness(a: dict[str, Any], hr_max: float) -> int:
    """1 easy, 2 moderate, 3 hard. Taken from the main effect Garmin gives a session, because that does not
    depend on the heart rate zones, which are often set wrong. On the bike the watts count, too. Long runs count as moderate, as in the plan."""
    raw = _raw(a)
    label = raw.get("trainingEffectLabel")
    minutes = (a.get("duration_s") or 0) / 60
    if a["sport"] == "strength":
        return 2 if label in HARD else 1
    if label in HARD or hard_watts(a, raw):
        return 3
    if label == "TEMPO":                     # intervals often get this label too, their load per minute gives them away
        return 3 if minutes and (a.get("training_load") or 0) / minutes >= 3 else 2
    long_run = a["sport"] == "run" and minutes >= 80
    if label and label != "UNKNOWN":
        return 2 if long_run or (raw.get("aerobicTrainingEffect") or 0) >= 3.8 else 1
    share = (a.get("avg_hr") or 0) / hr_max if hr_max and a["sport"] in ("run", "bike", "swim") else 0      # imported files
    return 3 if share >= .87 else 2 if share >= .8 or long_run else 1


def home(plan: dict[str, Any]) -> dict[str, Any]:
    """Small pictures for the start page: how full the week is, the form and the last 12 weeks."""
    today = dt.date.today()
    monday = today - dt.timedelta(days=today.weekday())
    acts = [a for a in db.get_activities(None, since=(monday - dt.timedelta(weeks=11)).isoformat()) if a.get("start_time")]
    done: dict[str, float] = {}
    for a in acts:
        if a["start_time"][:10] >= monday.isoformat() and a["sport"] != "other":
            done[a["sport"]] = done.get(a["sport"], 0) + (a.get("duration_s") or 0) / 60
    todo: dict[str, float] = {}
    for d in plan["week"]:
        for x in (d, d.get("second")):
            if x and x["kind"] != "rest" and not x.get("skipped") and not x.get("done") and d["date"] >= today.isoformat():
                todo[x["sport"]] = todo.get(x["sport"], 0) + _minutes((x.get("detail") or {}).get("dur"))
    done_min, total = sum(done.values()), sum(done.values()) + sum(todo.values())
    order = ["run", "bike", "swim", "strength"]
    rings = [{"sport": sp, "pct": round(100 * done.get(sp, 0) / (done.get(sp, 0) + todo.get(sp, 0)))}
             for sp in order if done.get(sp, 0) + todo.get(sp, 0) > 0]
    hard: dict[str, int] = {}
    mins: dict[str, float] = {}
    hr_max = max((a["max_hr"] for a in acts if a.get("max_hr")), default=0)
    for a in acts:
        k = a["start_time"][:10]
        hard[k] = max(hard.get(k, 0), hardness(a, hr_max))         # the hardest session gives the day its colour
        mins[k] = mins.get(k, 0) + (a.get("duration_s") or 0) / 60
    days = [(monday - dt.timedelta(weeks=11) + dt.timedelta(days=i)) for i in range(84)]
    form = analytics.form_curve()
    return {"week": {"done_h": round(done_min / 60, 1), "total_h": round(total / 60, 1),
                     "pct": round(100 * done_min / total) if total else 0, "rings": rings},
            "form": form_now(form) if form.get("available") else None,
            "days": [{"date": d.isoformat(), "min": round(mins.get(d.isoformat(), 0)), "future": d > today,
                      "level": hard.get(d.isoformat(), 0)} for d in days]}
