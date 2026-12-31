"""What the pulse says about the form: the same pace with fewer heartbeats means fitter.

One run proves nothing: heat, sleep and tired legs move the pulse by several beats. So the easy runs of eight weeks are
taken together, looked at once every four weeks, and a change only counts when two looks in a row say the same. The steps
are worked out from the recordings each time, only the ones that were taken back are stored.
"""
from __future__ import annotations

import collections
import datetime as dt
import math
import statistics
from typing import Any

from . import db
from .athlete import sessions

BLOCK, LOOK, NEED = 28, 56, 5               # days between two looks, days each one goes back, easy runs it needs
STEP, NOISE, CLEAR = .03, .045, 2                     # the most one step may change, how much single runs scatter, how far beyond that counts
REST, COOL = 40, 12                         # pulse at which the line pace over pulse starts, °C from which heat costs beats
_cache: dict[str, Any] = {}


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
            speed, pulse = _steady(db.get_series(s["id"]) or {}) or (s["km"] * 1000 / s["min"], s["hr"])
            hills = 1 + min(.2, 2.5 * s["climb"] / (s["km"] * 1000))
            temp = (weather.get(s["id"]) or {}).get("temp_c")
            pulse -= 2.5 * s["min"] / 60 + .25 * max(0, (temp if temp is not None else COOL) - COOL)
            out.append((s["day"], speed * hills / (pulse - REST), s.get("watch"), pulse - REST))
        _cache.update(key=key, rows=out)
    return _cache["rows"]


def _level(rows: list[tuple[dt.date, float, Any, float]], day: dt.date) -> tuple[float, float, int, Any] | None:
    """(level, how sure it is, runs, watch). The newest runs count most, four weeks earlier half as much. Only runs with the
    watch that was used most, because two watches can differ by several beats."""
    near = [(x, .5 ** ((day - d).days / 28), w) for d, x, w, _ in rows if day - dt.timedelta(days=LOOK) <= d < day]
    watch = collections.Counter(w for _, _, w in near).most_common(1)[0][0] if near else None
    near = [(x, k) for x, k, w in near if w == watch]
    if len(near) < NEED:
        return None
    total = sum(w for _, w in near)
    return sum(x * w for x, w in near) / total, NOISE * math.sqrt(sum(w * w for _, w in near)) / total, len(near), watch


def steps(since: dt.date | None) -> list[dict[str, Any]]:
    """The changes since a day on which the form was known, for example a race. Without one they are counted from the first
    recorded runs on."""
    rows, today, undone, out = runs(), dt.date.today(), db.get_setting("pulse_undone") or [], []
    if not rows:
        return []
    seen, before, blind = _level(rows, since + dt.timedelta(days=8)) if since else None, 0, 0
    now, watch, held = seen and seen[0], seen and seen[3], None
    for k in range(((since or rows[0][0]).toordinal() // BLOCK + 1) * BLOCK + 1, today.toordinal() + 1, BLOCK):        # always the same Mondays, so nothing jumps in between
        day = dt.date.fromordinal(k)
        seen = _level(rows, day)
        if not seen:
            before, blind = 0, blind + 1
            continue
        # a new watch is no change of the form, so the comparison starts again. After months without runs, too, if there was no race
        if not now or seen[3] != watch or (not since and blind > 2):
            now, watch, held, before, blind = seen[0], seen[3], None, 0, 0
            continue
        diff, blind = seen[0] / now - 1, 0
        way = 0 if abs(diff) < CLEAR * seen[1] else 1 if diff > 0 else -1
        if way and way == before:
            if day.isoformat() in undone:                       # taken back: what the pulse shows now is the new normal
                now, held, way = seen[0], held or now, 0
                out.append({"day": day, "by": 0.0, "runs": seen[2]})
            else:
                by = max(-STEP, min(STEP, diff))
                now, held = now * (1 + by), None
                out.append({"day": day, "by": by, "runs": seen[2]})
        before = way
    if out:
        out[-1]["level"] = held or now
    return out


def without_last(taken: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same steps as if the last one had not happened."""
    last = taken[-1]
    return taken[:-1] + [{**last, "by": 0.0, "level": last["level"] / (1 + last["by"])}]


def learn(fit: dict[str, Any], seen: float | None, taken: list[dict[str, Any]] | None = None) -> tuple[float, float | None]:
    """(VDOT, usual easy pace in s/km) with what the pulse says.

    With a race: an old race already counts a little less every month. If the pulse shows a loss, the larger of the two
    counts, never both. Without one the paces come from the easy runs of the last five months. Somebody who keeps to them
    would never get faster, so they are moved to the pace that takes the usual effort of the last year with the form of today."""
    taken = steps(fit.get("proof")) if taken is None else taken
    if not taken:
        return fit["vdot"], seen
    if fit.get("proof"):
        k = math.prod(1 + s["by"] for s in taken)
        return (fit["vdot"] * k if k > 1 else min(fit["vdot"], fit["raw"] * k) if k < 1 else fit["vdot"]), seen
    last, today = taken[-1], dt.date.today()
    if fit["source"] != "runs" or not seen or (today - last["day"]).days > 300:
        return fit["vdot"], seen
    rows = [r for r in runs() if (today - r[0]).days <= 365]
    rows = [r for r in rows if r[2] == rows[-1][2]]             # only the watch of today
    speeds = [x * effort for day, x, _, effort in rows if (today - day).days <= 150]
    k = max(.92, min(1.08, last["level"] * statistics.median(r[3] for r in rows) / statistics.median(speeds))) if len(speeds) >= NEED else 1
    return fit["vdot"] * k, seen / k


def undo(day: str, back: bool = True) -> None:
    """Take a step back, or use it after all."""
    db.set_setting("pulse_undone", sorted({d for d in db.get_setting("pulse_undone") or [] if d != day} | ({day} if back else set())))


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
