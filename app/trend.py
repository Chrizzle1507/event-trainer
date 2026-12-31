"""Your form, day by day. The paces of the plan come from here.

Everything that says something about the form goes into one running estimate (a small Kalman filter):
- the VO2max of the watch,
- the pulse of the easy runs: the same pace with fewer heartbeats means fitter,
- the training of the last weeks with its training effect: a small push up or down until the next measurement,
- days without training: nothing happens for five days, then it starts slowly. Two weeks cost about 2 %, four weeks 7 %,
  half of that if another endurance sport goes on. It comes back about as fast as it went. A gap of a week between two
  runs is hardly visible, otherwise the paces would go up and down all the time.
One run moves the estimate only a little, because heat, sleep and tired legs move the pulse by several beats. A race or a
hard run says how fast somebody was on that day, this curve says what became of it since then.

The curve itself still moves up and down by 1 to 2 % a week. The plan therefore goes only half the way to the new form
every Monday and leaves tiny changes out. In two years of real recordings that took away a third of the up and down, and
it came a little closer to the threshold pace of the watch. A break counts at once.
"""
from __future__ import annotations

import datetime as dt
import math
import statistics
from typing import Any

from . import db
from .athlete import WEEK, monday, sessions

REST, COOL = 40, 12                         # pulse at which the line pace over pulse starts, degrees from which heat costs beats
WALK = .008                                 # how much the form can change in a week without a visible reason
PULSE, WATCH = .045, .02                    # how much single runs and the VO2max of the watch scatter
LOSS, FREE, RAMP, MOST = .0035, 5, 7, .2     # lost per day without training, days that cost nothing, days until the full loss, most that is lost
PUSH, FADE = .0025, .006                    # a week with twice the usual training, a month without any measurement
HALF, TINY = .5, .004                       # share of a change that the plan takes over on a Monday, changes it leaves out
_cache: dict[str, Any] = {}


def _key() -> tuple:
    return str(db.DB_PATH), db.version(), dt.date.today().isoformat()


def _steady(series: dict[str, Any]) -> tuple[float, float] | None:
    """(metres per minute, pulse) without the first eight minutes, in which the pulse still climbs, and without standing."""
    rows = [x for x in zip(series.get("time_s") or [], series.get("distance_km") or [], series.get("hr") or []) if None not in x and x[2]]
    parts = [(t1 - t0, (d1 - d0) * 1000, h) for (t0, d0, _), (t1, d1, h) in zip(rows, rows[1:]) if t1 > 480 and t1 > t0 and (d1 - d0) * 1000 / (t1 - t0) > 1.5]
    sec = sum(p[0] for p in parts)
    return (sum(p[1] for p in parts) / sec * 60, sum(p[0] * p[2] for p in parts) / sec) if sec > 900 else None


def runs() -> list[tuple[dt.date, float, Any, float]]:
    """(day, metres per minute for each heartbeat above REST, watch, heartbeats above REST) of every easy run, oldest first."""
    key = (str(db.DB_PATH), db.version(), dt.date.today().isoformat())
    if _cache.get("key") != key:
        weather, out = db.get_weather_map(), []
        for s in sessions():
            if s["sport"] != "run" or s["hard"] or s["min"] < 25 or s["km"] < 4 or s["hr"] < 90:
                continue
            if s["id"] not in db.steady_cache and (series := db.get_series(s["id"])):
                db.steady_cache[s["id"]] = _steady(series)
            speed, pulse = db.steady_cache.get(s["id"]) or (s["km"] * 1000 / s["min"], s["hr"])
            hills = 1 + min(.2, 2.5 * s["climb"] / (s["km"] * 1000))
            temp = (weather.get(s["id"]) or {}).get("temp_c")
            pulse -= 2.5 * s["min"] / 60 + .25 * max(0, (temp if temp is not None else COOL) - COOL)
            out.append((s["day"], speed * hills / (pulse - REST), s.get("watch"), pulse - REST))
        _cache.update(key=key, rows=out)
    return _cache["rows"]


def idle(sport: str) -> dict[dt.date, float]:
    """Share of the form that is lost to days without this sport, for every day since the first session."""
    key = _key()
    if _cache.get(("idle", sport)) and _cache["idle", sport][0] == key:
        return _cache["idle", sport][1]
    rows = [s for s in sessions() if s["min"] >= 15 or s["sport"] == sport]
    mine, others = {s["day"] for s in rows if s["sport"] == sport}, {s["day"] for s in rows if s["sport"] != sport}
    out: dict[dt.date, float] = {}
    if mine:
        day, last, other, lost = min(mine), min(mine), dt.date.min, 0.0
        while day <= dt.date.today():
            last, other = day if day in mine else last, day if day in others else other
            if (day - last).days > FREE:
                lost = min(MOST, lost + LOSS * min(1, ((day - last).days - FREE) / RAMP) * (.5 if (day - other).days <= FREE else 1))
            else:
                lost = max(0.0, lost - LOSS)
            out[day] = lost
            day += dt.timedelta(days=1)
    _cache["idle", sport] = (key, out)
    return out


def lost(sport: str) -> float:
    return idle(sport).get(dt.date.today(), 0.0)


def curve() -> dict[dt.date, tuple[float, float, int]]:
    """For every day: (form the plan works with, metres per minute for each heartbeat, measurements in the last eight weeks).
    Form is a logarithm without a unit, only the difference between two days means something."""
    key = _key()
    if _cache.get("curve") and _cache["curve"][0] == key:
        return _cache["curve"][1]
    gone, seen, out = idle("run"), {}, {}
    for day, value, watch, _ in runs():
        seen.setdefault(day, []).append((1, math.log(value), watch))
    if gone:
        week = None
        for text, value in db.get_vo2max("run"):
            day = dt.date.fromisoformat(text)
            if value > 0 and (week is None or (day - week).days >= 6):       # the value of the watch is smooth, one a week is enough
                seen.setdefault(max(day, min(gone)), []).append((2, math.log(value), None))
                week = day
    push: dict[dt.date, float] = {}
    for s in sessions():
        push[s["day"]] = push.get(s["day"], 0) + max(0.0, s.get("te", 0) - 2)                   # below 2 it does not train anything
    start, total_push = min(gone, default=dt.date.today()), [0.0]                               # added up from day to day, so a sum over weeks is one step
    for k in range(-84, len(gone)):
        total_push.append(total_push[-1] + push.get(start + dt.timedelta(days=k), 0))
    pushed = lambda k, days: total_push[k + 84] - total_push[k + 84 - days]                     # the days before day k
    # state: form, level of the pulse, level of the watch. The levels are different for everybody and found on the way
    x, p = [0.0, 0.0, 0.0], [[.04, 0.0, 0.0], [0.0, 25.0, 0.0], [0.0, 0.0, 25.0]]
    device, before, found, calm = None, 0.0, [], None
    for k, day in enumerate(sorted(gone)):
        p[0][0] += WALK ** 2 / 7
        x[0] -= gone[day] - before
        fresh = max(0.0, gone[day] - before)
        before = gone[day]
        if k >= 84:
            usual = pushed(k, 84) / 3
            if usual > 2:
                x[0] += PUSH / 7 * (min(2.0, pushed(k, 28) / usual) - 1)
        found = [d for d in found if (day - d).days <= 56]
        if not found or (day - found[-1]).days > 28:
            x[0] -= FADE / 30.4
        for kind, value, watch in seen.get(day, []):
            if kind == 1 and watch != device:                       # a new watch counts differently, that is no change of the form
                device = watch
                for i in range(3):
                    p[1][i] = p[i][1] = 0.0
                p[1][1] = 25.0
            h = (1, kind == 1, kind == 2)
            miss = value - sum(a * b for a, b in zip(h, x))
            ph = [sum(a * b for a, b in zip(row, h)) for row in p]
            total = sum(a * b for a, b in zip(h, ph)) + (PULSE if kind == 1 else WATCH) ** 2
            miss = max(-1.5 * total ** .5, min(1.5 * total ** .5, miss))       # a sensor that slips may not count fully
            for i in range(3):
                x[i] += ph[i] / total * miss
            p = [[p[i][j] - ph[i] * ph[j] / total for j in range(3)] for i in range(3)]
            found.append(day)
        if calm is None or k < 56:             # the first weeks, everything is still open
            calm = x[0]
        else:
            calm -= fresh if calm > x[0] else 0.0                   # a break counts at once, but never more than the form itself fell
            if day.weekday() == 6 and abs(x[0] - calm) > TINY:
                calm += HALF * (x[0] - calm)
        out[day] = (calm, math.exp(calm + x[1]), len(found))
    _cache["curve"] = (key, out)
    return out


def today() -> dt.date:
    """The paces of a week come from everything before it, so they do not change between Monday and Sunday. Only a break
    counts at once."""
    now, gone = dt.date.today(), idle("run")
    sunday = monday(now) - dt.timedelta(days=1)
    return now if sunday not in gone or gone.get(now, 0) > gone[sunday] else sunday


def since(day: dt.date, until: dt.date | None = None) -> float:
    """What the form of a day is worth now: 1.02 = 2 % fitter than then. A few days more are taken into account, because one
    run alone says little about a day."""
    line, until = curve(), until or today()
    if not line:
        return max(.8, 1 - FADE * max(0.0, (until - day).days / 30.4 - 1))
    first = min(line)
    day = min(max(day + dt.timedelta(days=8), first + dt.timedelta(days=14)), until)
    return math.exp(line[until][0] - line[day][0]) if day in line and until in line else 1.0


def easy_now(pace: float | None) -> float | None:
    """The usual easy pace (s/km of the last five months) with the form of today. Somebody who keeps to their paces would
    never get faster otherwise. With pulse: the pace that takes the usual effort of the last year."""
    line, day = curve(), today()
    if not pace or day not in line:
        return pace
    rows = [r for r in runs() if 0 <= (day - r[0]).days <= 365]
    rows = [r for r in rows if r[2] == rows[-1][2]]
    speeds = [x * effort for d, x, _, effort in rows if (day - d).days <= 150]
    if len(speeds) >= 5 and line[day][2] >= 5:
        k = line[day][1] * statistics.median(r[3] for r in rows) / statistics.median(speeds)
    else:
        own = [line[s["day"]][0] for s in sessions() if s["sport"] == "run" and not s["hard"] and 0 <= (day - s["day"]).days <= 150]
        k = math.exp(line[day][0] - statistics.mean(own)) if own else 1
    return pace / max(.85, min(1.12, k))


def reasons(days: int = 28) -> dict[str, Any]:
    """What the last weeks did to the form, for the page: change in %, VO2max, pulse at the same pace, training, days off."""
    line, end = curve(), today()
    begin = end - dt.timedelta(days=days)
    if begin not in line or end not in line:
        return {"available": False}
    rows = [r for r in runs() if r[0] > end - dt.timedelta(days=365)]
    beats = None
    if len(rows) >= 5 and line[end][2] >= 5:
        effort = statistics.median(r[3] for r in rows)
        beats = round(effort * (math.exp(line[begin][0] - line[end][0]) - 1))
    vo2 = [(dt.date.fromisoformat(d), v) for d, v in db.get_vo2max("run")]
    at = lambda day: next((round(v, 1) for d, v in reversed(vo2) if d <= day and (day - d).days <= 45), None)
    good = lambda a, b: sum(1 for s in sessions() if a < s["day"] <= b and s.get("te", 0) >= 3)
    return {"available": True, "change": round(100 * (math.exp(line[end][0] - line[begin][0]) - 1), 1), "vo2": [at(begin), at(end)], "beats": beats,
            "good": [round(good(begin - dt.timedelta(days=3 * days), begin) / 3, 1), good(begin, end)], "off": lost("run") > .001, "measured": line[end][2]}


def bike_blocks(ftp: int | None, days: int = 365, most: int = 10) -> list[dict[str, Any]]:
    """Long steady blocks near the threshold with their pulse, newest first. Only shown: from ride to ride the pulse at the
    same watts differs too much to change anything in the plan."""
    out, since = [], dt.date.today() - dt.timedelta(days=days)
    for s in reversed(sessions()):
        if not ftp or s["sport"] != "bike" or s["day"] < since or s["min"] < 25 or len(out) >= most:
            continue
        series = db.get_series(s["id"]) or {}
        rows = [x for x in zip(series.get("time_s") or [], series.get("power") or [], series.get("hr") or []) if x[0] is not None and x[0] >= 300 and x[1] and x[2]]
        blocks, i = [], 0
        while i < len(rows):
            j, total = i, rows[i][1]
            while j + 1 < len(rows) and abs(rows[j + 1][1] - total / (j - i + 1)) < .1 * ftp:
                j += 1
                total += rows[j][1]
            if rows[j][0] - rows[i][0] >= 300 and .84 <= total / (j - i + 1) / ftp <= 1.08:
                blocks.append(rows[i:j + 1])
            i = j + 1
        late = [r for b in blocks for r in b if r[0] - b[0][0] >= 180]              # the pulse needs three minutes to follow
        if late:
            out.append({"id": s["id"], "date": s["day"].isoformat(), "min": round(sum(b[-1][0] - b[0][0] for b in blocks) / 60),
                        "watts": round(sum(r[1] for b in blocks for r in b) / sum(len(b) for b in blocks)), "hr": round(sum(r[2] for r in late) / len(late))})
    return out
