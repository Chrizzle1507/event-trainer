"""The sessions themselves: what to run, ride, swim or lift, with paces, watts and exercises.

The watch export (garmin_sync.py) reads repeats, minutes, watts and paces from these texts.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .i18n import apply, tr
from .library import length

BIG_MIN = 45                    # a big strength session is never shorter


def _size(title: str) -> str:
    """'big' / 'small' for a planned strength session (old titles count as big)."""
    t = title.lower()
    return "small" if "core strength" in t or "small" in t or "stabi" in t else "big"


def _scale_detail(det: dict[str, str], f: float) -> dict[str, str]:
    """Scale a session by factor f (shortening). dur/dist scale numerically; the
    workout TEXT scales its *volume* — rep count, or the main block's minutes —
    while intensity targets (watts, paces in parentheses / M:SS) stay untouched."""
    if not f or abs(f - 1.0) < 0.01 or det.get("fixed"):   # strength keeps its length
        return det

    def sc_num(s: str) -> str:
        return re.sub(r"\d+(?:[.,]\d+)?",
                      lambda m: f"{round(float(m.group().replace(',', '.')) * f):g}", s)

    def sc_text(s: str) -> str:
        if not s:
            return s
        holds: list[str] = []

        def stash(m):
            holds.append(m.group())
            return f"\x00{len(holds) - 1}\x00"

        s = re.sub(r"\([^)]*\)", stash, s)   # protect targets like (~204–216 W)
        s = re.sub(r"\d+:\d+", stash, s)      # protect pace/time tokens like 3:56

        reps = re.search(r"\d+(?:[–\-]\d+)?\s*[×x]", s)
        if reps:                              # interval session → scale rep count(s)
            def rep_sub(m):
                a = max(1, round(int(m.group(1)) * f))
                if m.group(2):
                    b = max(a, round(int(m.group(2)) * f))
                    return f"{a}–{b}{m.group(3)}" if b > a else f"{a}{m.group(3)}"
                return f"{a}{m.group(3)}"
            s = re.sub(r"(\d+)(?:[–\-](\d+))?(\s*[×x])", rep_sub, s)
        else:                                 # continuous block → scale its longest minutes
            ranges = list(re.finditer(r"(\d+)[–\-](\d+)(\s*min)", s))
            if ranges:                        # e.g. "20–30 min" → scale both bounds
                top = max(ranges, key=lambda m: int(m.group(2)))
                a = max(1, round(int(top.group(1)) * f))
                b = max(a, round(int(top.group(2)) * f))
                s = s[:top.start()] + f"{a}–{b}{top.group(3)}" + s[top.end():]
            else:
                mins = list(re.finditer(r"(\d+)(\s*min)", s))
                if mins:
                    top = max(mins, key=lambda m: int(m.group(1)))
                    s = s[:top.start()] + f"{max(1, round(int(top.group(1)) * f))}{top.group(2)}" + s[top.end():]

        return re.sub(r"\x00(\d+)\x00", lambda m: holds[int(m.group(1))], s)

    return {"dur": apply(sc_num, det["dur"]), "dist": apply(sc_num, det["dist"]), "text": apply(sc_text, det.get("text", ""))}


def _prescription(sport: str, kind: str, title: str, ctx: dict[str, Any]) -> dict[str, str]:
    """Return {dur, dist, text} — concrete, with explicit duration & distance."""
    p = ctx.get("paces")
    long_km = ctx.get("long_km")
    tl = title.lower()
    if kind == "rest":
        return {"dur": tr("Rest day"), "dist": "", "text": tr("Mobility, stretching, maybe strength or core. Recovery is part of training.")}
    if sport == "strength":
        big, light = _size(title) == "big", bool(ctx.get("light"))
        return {"dur": f"{BIG_MIN}–60 min" if big else "20–30 min", "dist": "", "fixed": True,
                "text": _strength_text(big, light, BIG_MIN), "exercises": _exercises(big, ctx.get("monday"), light)}
    if sport == "run":
        emin = p["easy_min_per_km"] if p else 5.6
        km = lambda mn: round(mn / emin)
        if kind == "long":
            k = max(long_km or 0, 12)  # sensible floor – a longrun is never 3 km
            return {"dur": f"~{round(k * emin)} min", "dist": f"{k:g} km",
                    "text": tr("steady at {a}–{b}/km, zone 2, even effort, able to talk.", a=p['easy_lo'], b=p['easy_hi']) if p else tr("steady long run, zone 2.")}
        if kind == "quality" and ("interval" in tl or "vo" in tl):
            return {"dur": "~60 min", "dist": "~12 km",
                    "text": tr("15 min warm-up · 5–6×1000 m @ {a}/km (10k pace), 2–3 min jog · 10 min cool-down.", a=p['interval']) if p else tr("15 min warm-up · 5–6×1000 m hard · 10 min cool-down.")}
        if kind == "quality":
            return {"dur": "~55 min", "dist": "~11 km",
                    "text": tr("15 min warm-up · 20–30 min at threshold pace {a}–{b}/km · 10 min cool-down.", a=p['tempo_lo'], b=p['tempo_hi']) if p else tr("15 min warm-up · 25 min tempo · 10 min cool-down.")}
        if kind == "recovery":
            return {"dur": "30–40 min", "dist": f"{km(30)}–{km(40)} km",
                    "text": tr("very easy, slower than {a}/km, recovery only.", a=p['easy_hi']) if p else tr("very easy, recovery only.")}
        return {"dur": "45–60 min", "dist": f"{km(45)}–{km(60)} km",
                "text": tr("easy at {a}–{b}/km, zone 2 (you can still chat).", a=p['easy_lo'], b=p['easy_hi']) if p else tr("easy run, zone 2.")}
    if sport == "bike":
        ftp = ctx.get("ftp")
        w = lambda lo, hi: f" (~{round(ftp * lo)}–{round(ftp * hi)} W)" if ftp else ""
        if kind == "long":
            lk = ctx.get("long_km")
            if lk:
                mins = round(lk / 28 * 60)  # ~28 km/h GA1
                dur = length(mins)
                dist = f"~{lk:g} km"
            else:
                dur, dist = "2–3 h", "~60–90 km"
            return {"dur": dur, "dist": dist, "text": tr("steady in zone 2{a}, cadence 85–95, eat and drink every 20–30 min.", a=w(0.56, 0.75))}
        if kind == "opener":
            return {"dur": "~40 min", "dist": "~18 km", "text": tr("20 min easy · 3×2 min brisk / 3 min easy · spin down (wake up the legs).")}
        if kind == "quality" and "sweet" in tl:
            return {"dur": "~75 min", "dist": "~35 km", "text": tr("20 min warm-up · 3×12 min sweet spot{a} / 5 min easy · spin down.", a=w(0.88, 0.93))}
        if kind == "quality":
            return {"dur": "~75 min", "dist": "~38 km", "text": tr("20 min warm-up · 2×20 min threshold{a} (or 5×4 min VO₂max{b}) · spin down.", a=w(0.95, 1.05), b=w(1.06, 1.2))}
        if kind == "recovery":
            return {"dur": "45 min", "dist": "~18 km", "text": tr("very easy spin, zone 1{a}, to loosen the legs.", a=w(0.3, 0.55))}
        return {"dur": "60–90 min", "dist": "~28–42 km", "text": tr("endurance zone 2{a}, even effort, smooth high cadence.", a=w(0.56, 0.75))}
    if sport == "swim":
        if kind == "quality":
            return {"dur": "~45 min", "dist": "~1800 m", "text": tr("200 m warm-up · 8–10×100 m brisk / 20 s rest · 100 m cool-down (keep your form).")}
        return {"dur": "~40 min", "dist": "1500–2500 m", "text": tr("easy with a focus on technique (push-offs, calm body position).")}
    return {"dur": "45 min", "dist": "", "text": tr("Mobility / strength.")}


# ---------- strength: two short programmes per size that take turns by week ----------
# Made for runners and cyclists: legs, hips, back and core, nothing that needs a coach.

# (exercise, sets, repeats, what the repeats are): "" plain, "side" per side, "s" seconds, "s side" seconds per side
BIG = [
    [(tr("Squat"), 3, 6, ""), (tr("Romanian deadlift"), 3, 8, ""), (tr("Bulgarian split squat"), 3, 8, "side"),
     (tr("Standing calf raise"), 3, 12, ""), (tr("Row"), 3, 10, ""), (tr("Plank"), 3, 45, "s")],
    [(tr("Deadlift"), 3, 5, ""), (tr("Step-up onto a box"), 3, 8, "side"), (tr("Hip thrust"), 3, 10, ""),
     (tr("Seated calf raise"), 3, 15, ""), (tr("Pull-up or lat pulldown"), 3, 8, ""), (tr("Side plank"), 3, 30, "s side")],
]
SMALL = [
    [(tr("Single-leg glute bridge"), 3, 10, "side"), (tr("Side plank"), 3, 30, "s side"), (tr("Dead bug"), 3, 10, "side"),
     (tr("Single-leg calf raise"), 2, 15, "side")],
    [(tr("Lunge"), 3, 10, "side"), (tr("Plank"), 3, 45, "s"), (tr("Bird dog"), 3, 10, "side"),
     (tr("Side leg raise with a band"), 2, 15, "side")],
]


def _exercises(big: bool, monday: dt.date | None, light: bool) -> list[dict[str, Any]]:
    """The list for that week. In a light week one set less."""
    plan = (BIG if big else SMALL)[(monday.toordinal() // 7 if monday else 0) % 2]
    out = []
    for name, sets, n, unit in plan:
        sets = max(2, sets - 1) if light else sets
        amount = {"": f"{sets} × {n}", "s": f"{sets} × {n} s", "side": tr("{sets} × {n} per side", sets=sets, n=n),
                  "s side": tr("{sets} × {n} s per side", sets=sets, n=n)}[unit]
        out.append({"name": name, "sets": amount})
    return out


def _strength_text(big: bool, light: bool, minutes: int) -> str:
    if not big:
        return tr("Core, hips and stability, no weights needed. Fine to skip if it does not fit.")
    if light:
        return tr("10 min warm-up, then one set less and clearly lighter weights than usual. At least {minutes} min including mobility.", minutes=minutes)
    return tr("10 min warm-up, then heavy but clean: stop when you could still do two more. 2 min rest between sets, at least {minutes} min. "
              "Dumbbells work just as well.", minutes=minutes)
