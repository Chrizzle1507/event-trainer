"""Training without an event: a focus instead of a race date.

Blocks of four weeks, three that build up and one that is easier. Every kind of hard session has a
ladder of steps. The next step comes only after the current one was really done, so the plan follows
the athlete and not the calendar. Nothing about this is stored except the first day: the steps are
read from the recorded sessions each time.
"""
from __future__ import annotations

import datetime as dt
import json
from itertools import permutations
from typing import Any

from . import analytics, comeback, db, insights, recovery
from .i18n import tr

FOCUS = {
    "ftp": {"name": tr("Raise bike FTP"), "sport": "bike",
            "about": tr("Two hard rides a week, running stays easy. With three or more rides there is also a long one.")},
    "run": {"name": tr("Run faster"), "sport": "run",
            "about": tr("Threshold and intervals take turns, plus a long run. From four runs a week both come in the same week. Cycling stays easy.")},
    "fit": {"name": tr("All-round fitness"), "sport": "tri",
            "about": tr("One hard run and one hard ride a week, and the long session changes between the two.")},
}
DEFAULT = "fit"
WEEKS = 4                                       # per block, the last one is easier

# (repeats, minutes): every step is a little more work at the same intensity
LADDER = {
    "sweetspot": [(3, 8), (3, 10), (3, 12), (4, 10), (3, 15), (4, 12), (3, 20)],
    "threshold": [(3, 6), (3, 8), (4, 8), (3, 12), (2, 20), (3, 15), (4, 12)],
    "vo2": [(4, 3), (5, 3), (6, 3), (5, 4), (6, 4), (5, 5)],
    "tempo": [(3, 5), (4, 5), (3, 8), (4, 7), (3, 10), (3, 12), (2, 20)],
    "intervals": [(5, 2), (6, 2), (5, 3), (6, 3), (5, 4), (6, 4), (5, 5)],
}
FAMILY = {"sweetspot": tr("Sweet spot"), "threshold": tr("Threshold (bike)"), "vo2": tr("VO₂max (bike)"),
          "tempo": tr("Threshold (run)"), "intervals": tr("Intervals (run)")}
BIKE = ("sweetspot", "threshold", "vo2")


def _monday(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def key(cfg: dict[str, Any] | None) -> str:
    k = (cfg or {}).get("focus")
    return k if k in FOCUS else DEFAULT


def usual_week() -> dict[str, Any]:
    """The week somebody trains anyway. It is used until you set up one of your own."""
    from .athlete import facts
    known = facts(8)
    n = {s: min(5, round(known[s]["n"] + .15)) for s in ("run", "bike", "swim")}
    if not any(n.values()):
        n["run"] = 3
    if n["run"] == 1 and not n["bike"]:
        n["run"] = 2
    n["strength"] = 1
    return {"sessions": n, "rest_days": max(1, min(4, 7 - n["run"] - n["bike"] - n["swim"] - 1)), "long_day": 6,
            "focus": "ftp" if n["bike"] and not n["run"] else "run" if not n["bike"] else DEFAULT}


def goal(cfg: dict[str, Any] | None) -> dict[str, Any]:
    """Stands in for the event as long as there is none."""
    k = key(cfg)
    return {"name": FOCUS[k]["name"], "date": None, "sport": FOCUS[k]["sport"], "target_km": None,
            "days_left": None, "is_default": True, "config": None, "focus": k}


# ---------- which week is it ----------

def _start(today: dt.date) -> tuple[dt.date, dict[str, Any] | None]:
    """First Monday of the first block, and the event before `today` that is still to recover from."""
    saved = db.get_setting("focus_start")
    if not saved:
        restart()
        saved = _monday(today).isoformat()
    start, after = dt.date.fromisoformat(saved), None
    for ev in db.get_events():
        d = dt.date.fromisoformat(ev["date"])
        if d >= today:
            continue
        first = _monday(d) + dt.timedelta(weeks=1 + recovery.weeks(ev))
        if first > start:
            start, after = first, ev
    return start, after


def restart() -> None:
    today = dt.date.today()
    db.set_setting("focus_start", _monday(today).isoformat())
    db.set_setting("focus_from", today.isoformat())     # the days before were not part of this plan


def note_ftp() -> None:
    """Remember when the FTP changed. More watts make the same session harder, see _replay."""
    ftp = analytics.estimate_ftp(rested=True)
    seen = db.get_setting("ftp_history") or []
    if ftp and (not seen or seen[-1][1] != ftp):
        db.set_setting("ftp_history", [x for x in seen if x[0] != dt.date.today().isoformat()] + [[dt.date.today().isoformat(), ftp]])


def shape(k: str, sessions: dict[str, int], idx: int) -> dict[str, Any]:
    """Hard sessions (per sport, in weekly order) and the sport of the long one in week `idx`."""
    run, bike = sessions.get("run") or 0, sessions.get("bike") or 0
    block, pos = divmod(idx, WEEKS)
    easy = pos == WEEKS - 1
    n = block * (WEEKS - 1) + min(pos, WEEKS - 2)       # counts the building weeks only
    hard: dict[str, list[str]] = {"run": [], "bike": []}
    long = None
    if (k == "ftp" and not bike) or (k == "run" and not run):
        k = "fit"                                       # a focus without its sport cannot work
    if k == "ftp":
        pair = (("sweetspot", "vo2"), ("threshold", "sweetspot"), ("vo2", "threshold"))[block % 3]
        both = bike >= 3 or (bike == 2 and run)
        hard["bike"] = list(pair) if both else [pair[n % 2]]
        long = "bike" if bike > len(hard["bike"]) else "run" if run else None
    elif k == "run":
        two = ["tempo", "intervals"]
        hard["run"] = two if run >= 4 else [two[n % 2]]
        long = "run" if run >= 2 else "bike" if bike else None
    elif run + bike == 1:                               # one session a week: hard and long take turns
        sport = "run" if run else "bike"
        if n % 2:
            long = sport
        else:
            hard[sport] = [("tempo", "intervals")[n // 2 % 2] if run else BIKE[n // 2 % 3]]
    elif run + bike:
        want = [s for s, c in (("run", run), ("bike", bike)) if c]
        if run + bike == 2 and len(want) == 2:          # one of each: one is hard, the other one long
            want = [want[n % 2]]
        if "run" in want:
            hard["run"] = [("tempo", "intervals")[n % 2]]
        if "bike" in want:
            hard["bike"] = [BIKE[n % 3]]
        left = [s for s, c in (("bike", bike), ("run", run)) if c > len(hard[s])]
        long = left[n % len(left)] if left else None
    if easy:                                            # one short hard session keeps the feeling
        keep = "run" if hard["run"] and (k == "run" or not hard["bike"]) else "bike"
        hard = {s: (h[:1] if s == keep else []) for s, h in hard.items()}
    return {"hard": hard, "long": long, "easy": easy, "block": block, "pos": pos}


# ---------- was it really done ----------

def _credit(a: dict[str, Any], raw: dict[str, Any], family: str, hr_max: float) -> tuple[float, bool]:
    """(share of the planned hard minutes per 1 min of work, hard at all). Power counts first, the heart
    rate zones are often set wrong, so Garmin's own label for the session is accepted as well."""
    zone = lambda kind, lo: sum(raw.get(f"{kind}TimeInZone_{i}") or 0 for i in range(lo, 8)) / 60
    label, hr = raw.get("trainingEffectLabel"), zone("hr", 4)
    hard = insights.hardness(a, hr_max) == 3 or hr >= 8
    if family in BIKE and any(raw.get(f"powerTimeInZone_{i}") for i in range(1, 8)):
        z4, z5 = zone("power", 4), zone("power", 5)
        return (zone("power", 3) if family == "sweetspot" else z4 if family == "threshold" else z5 + (z4 - z5) / 2), hard or z4 >= 10
    accept = {"vo2": ("VO2MAX", "ANAEROBIC_CAPACITY"), "intervals": ("VO2MAX", "ANAEROBIC_CAPACITY", "LACTATE_THRESHOLD")}.get(
        family, ("LACTATE_THRESHOLD", "VO2MAX", "TEMPO"))
    if label in accept and hr >= 8:
        return 99.0, True
    return hr, hard


def _outcomes(families: list[str], levels: dict[str, int], acts: list[tuple], hr_max: float) -> dict[str, str]:
    """family → 'done', 'short' (hard, but not enough of it) or 'missed'."""
    work = {f: LADDER[f][levels[f]][0] * LADDER[f][levels[f]][1] for f in families}
    table = {(f, i): _credit(a, raw, f, hr_max) for f in families for i, (a, raw) in enumerate(acts)}
    best, best_score = {}, (-1.0,)
    for combo in permutations(list(range(len(acts))) + [None] * len(families), len(families)):
        out, score = {}, 0.0
        for f, i in zip(families, combo):
            minutes, hard = table[(f, i)] if i is not None else (0.0, False)
            share = min(1.0, minutes / work[f])
            out[f] = "done" if share >= .7 else "short" if hard else "missed"
            score += {"done": 10.0, "short": 3.0, "missed": 0.0}[out[f]] + share
        if (score,) > best_score:
            best, best_score = out, (score,)
    return best


def _first_level(sport: str, start: dt.date, acts: list[dict[str, Any]]) -> int:
    """Someone who already trains a lot does not begin at the bottom."""
    since = (start - dt.timedelta(days=42)).isoformat()
    hours = sum(a.get("duration_s") or 0 for a in acts
                if a["sport"] == sport and since <= a["start_time"][:10] < start.isoformat()) / 3600 / 6
    return 0 if hours < 1 else 1 if hours < 3 else 2


def _replay(k: str, sessions: dict[str, int], start: dt.date, monday: dt.date) -> dict[str, Any]:
    """Walk through the weeks since the start. → levels before every week, up to the one after `monday`."""
    acts = [a for a in db.get_activities(None, since=(start - dt.timedelta(days=42)).isoformat())
            if a["sport"] in ("run", "bike") and a.get("start_time")]
    hr_max = max((a["max_hr"] for a in acts if a.get("max_hr")), default=0)
    level = {f: _first_level("bike" if f in BIKE else "run", start, acts) for f in LADDER}
    misses = dict.fromkeys(LADDER, 0)
    last: dict[str, tuple[int, str]] = {}               # family → (level, outcome) of the last time
    ftps = db.get_setting("ftp_history") or []
    ftp_at = lambda d: next((v for day, v in reversed(ftps) if day <= d.isoformat()), None)
    weeks, mon, ftp = [], start, ftp_at(start)
    while mon <= monday + dt.timedelta(weeks=1):
        now = ftp_at(mon)
        if now and ftp and now >= ftp * 1.03:           # stronger: same minutes, more watts
            for f in BIKE:
                if last.get(f) and level[f]:
                    level[f] -= 1
                    last[f] = (last[f][0], "ftp")
        ftp = now or ftp
        sh = shape(k, sessions, (mon - start).days // 7)
        week = {**sh, "monday": mon, "levels": dict(level), "before": dict(last), "result": {}}
        weeks.append(week)
        if mon <= monday and not sh["easy"]:
            end = (mon + dt.timedelta(weeks=1)).isoformat()
            for sport, families in sh["hard"].items():
                if not families:
                    continue
                mine = [(a, json.loads(a["raw"]) if a.get("raw") else {}) for a in acts
                        if a["sport"] == sport and mon.isoformat() <= a["start_time"][:10] < end]
                for f, res in _outcomes(families, level, sorted(mine, key=lambda x: -(x[0].get("training_load") or 0))[:6], hr_max).items():
                    if mon == monday and res == "missed":
                        continue                        # the week is not over yet
                    week["result"][f] = res
                    last[f] = (level[f], res)
                    misses[f] = misses[f] + 1 if res == "missed" else 0
                    if res == "done":
                        level[f] = min(level[f] + 1, len(LADDER[f]) - 1)
                    elif misses[f] == 2:
                        level[f], misses[f] = max(0, level[f] - 1), 0
        mon += dt.timedelta(weeks=1)
    return {"weeks": weeks, "acts": acts}


# ---------- the sessions ----------

def _step(f: str, level: int) -> str:
    n, m = LADDER[f][level]
    return f"{n}×{m} min"


def workout(family: str, level: int, easy: bool, week: int, paces: dict[str, Any] | None, ftp: int | None) -> dict[str, str]:
    """The concrete session. The watch export reads repeats, minutes, watts and pace from the text."""
    n, m = LADDER[family][level]
    if easy:
        n = max(2, round(n * .6))
    if family in BIKE:
        w = lambda lo, hi: f" (~{round(ftp * lo)}–{round(ftp * hi)} W)" if ftp else ""
        rest = 5 if family != "vo2" else min(m, 4)
        if family == "sweetspot":
            title, text = tr("Bike – sweet spot"), tr("15 min warm-up · {n}×{m} min sweet spot{a} ({rest} min easy) · cool-down.", n=n, m=m, a=w(.88, .93), rest=rest)
        elif family == "threshold" and week % 2 and m % 3 == 0:
            title, text = tr("Bike – over-unders"), tr("15 min warm-up · {n}×{m} min (2 min over{a} / 1 min under{b}), 3 min easy in between · cool-down.", n=n, m=m, a=w(1.0, 1.05), b=w(.88, .92))
        elif family == "threshold":
            title, text = tr("Bike – threshold"), tr("15 min warm-up · {n}×{m} min at threshold{a} ({rest} min easy) · cool-down.", n=n, m=m, a=w(.95, 1.02), rest=rest)
        elif week % 2 and not easy:                     # same minutes, in small bites
            reps, rest = round(n * m * 2 / 3), 5
            title, text = tr("Bike – 30/30"), tr("15 min warm-up · 3×{a}×(30 s hard{b} / 30 s easy), 5 min between sets · cool-down.", a=reps, b=w(1.15, 1.25))
            mins = 25 + reps * 3 + 10
            return {"dur": f"~{5 * round(mins / 5)} min", "dist": f"~{round(mins * .45)} km", "text": text, "_title": title, "step": f"3×{reps}×30 s"}
        else:
            title, text = tr("Bike – VO₂max"), tr("15 min warm-up · {n}×{m} min VO₂max{a} ({rest} min easy) · cool-down.", n=n, m=m, a=w(1.06, 1.15), rest=rest)
        mins = 25 + n * m + (n - 1) * rest
        return {"dur": f"~{5 * round(mins / 5)} min", "dist": f"~{round(mins * .45)} km", "text": text, "_title": title, "step": f"{n}×{m} min"}
    e_min = (paces or {}).get("e_min") or 6.5
    if family == "tempo":
        rest, title = 2, tr("Threshold intervals")
        text = (tr("15 min warm-up · {n}×{m} min @ {p}/km, {rest} min jog · 10 min cool-down.", n=n, m=m, p=paces["T"], rest=rest) if paces
                else tr("15 min warm-up · {n}×{m} min brisk, you can still say a short sentence, {rest} min jog · 10 min cool-down.", n=n, m=m, rest=rest))
    else:
        rest, title = 2 if m <= 3 else 3, tr("VO₂max intervals")
        text = (tr("15 min warm-up · {n}×{m} min @ {p}/km, {rest} min jog · 10 min cool-down.", n=n, m=m, p=paces["I"], rest=rest) if paces
                else tr("15 min warm-up · {n}×{m} min hard, a few words at most, {rest} min jog · 10 min cool-down.", n=n, m=m, rest=rest))
    mins = 25 + n * m + (n - 1) * rest
    km = (25 + (n - 1) * rest) / e_min + n * m / (e_min * .8)
    return {"dur": f"~{5 * round(mins / 5)} min", "dist": f"~{round(km)} km", "text": text, "_title": title, "step": f"{n}×{m} min"}


def _long(sport: str, k: str, easy: bool, monday: dt.date, acts: list[dict[str, Any]], e_min: float) -> int:
    """Kilometres of the long session, taken from what was really done in the last five weeks."""
    since = (monday - dt.timedelta(days=35)).isoformat()
    speed = 1 / e_min if sport == "run" else 28 / 60                    # km per minute, bike as in the event plan
    kms = sorted(((a.get("distance_m") or 0) / 1000 or (a.get("duration_s") or 0) / 60 * speed for a in acts
                  if a["sport"] == sport and since <= a["start_time"][:10] < monday.isoformat()), reverse=True)[:2]
    base, cap, top = (x * speed for x in ((45, 120 if k == "run" else 90, 180) if sport == "run" else (75, 210 if k == "ftp" else 180, 300)))
    now = max(base, sum(kms) / len(kms)) if kms else base
    target = min(now, top) if now >= cap else min(cap, now * 1.05 + .25)     # never less than usual, no growth beyond the cap
    return max(3, round(target * (.7 if easy else 1)))


def _why(week: dict[str, Any]) -> list[str]:
    """What changed compared with the last time, in one sentence per hard session."""
    out = []
    for f in [f for h in week["hard"].values() for f in h]:
        if week["easy"] or f not in week["before"]:
            continue
        old, res = week["before"][f]
        new, name = week["levels"][f], FAMILY[f]
        if res == "ftp":
            out.append(tr("{name}: {new}. Your FTP went up, so the watts rise and the minutes go down a little.", name=name, new=_step(f, new)))
        elif new > old:
            out.append(tr("{name}: now {new}, because you completed {old}.", name=name, new=_step(f, new), old=_step(f, old)))
        elif new < old:
            out.append(tr("{name}: back to {new}, because it was left out twice.", name=name, new=_step(f, new)))
        elif res == "done":
            out.append(tr("{name}: stays at {new}, that is the top step. From here on only the pace or the watts go up.", name=name, new=_step(f, new)))
        else:
            out.append(tr("{name}: stays at {new} until you have completed it.", name=name, new=_step(f, new)))
    return out


def _info(k: str, cfg: dict[str, Any], week: dict[str, Any], monday: dt.date, acts: list[dict[str, Any]], e_min: float) -> dict[str, Any]:
    long = week["long"]
    return {"phase": None, "focus": k, "name": FOCUS[k]["name"], "scale": .75 if week["easy"] else 1.0, "rel": .8,
            "long_sport": long, "long_km": _long(long, k, week["easy"], monday, acts, e_min) if long else None,
            "recovery": week["easy"], "deload": week["easy"], "note": "", "week_no": week["pos"] + 1, "total": WEEKS,
            "block": week["block"] + 1, "week_idx": week["block"] * WEEKS + week["pos"], "is_race_week": False,
            "runs": (cfg.get("sessions") or {}).get("run", 0), "ramp_start": False, "ramp_week": None,
            "hard": {s: [(f, week["levels"][f]) for f in h] for s, h in week["hard"].items()}, "why": _why(week)}


def _after_event(k: str, cfg: dict[str, Any]) -> dict[str, Any]:
    return {"phase": None, "focus": k, "name": FOCUS[k]["name"], "scale": .6, "rel": .5, "long_sport": None, "long_km": None,
            "recovery": True, "deload": True, "note": "", "week_no": 0, "total": WEEKS, "block": 0, "week_idx": 0,
            "is_race_week": False, "runs": (cfg.get("sessions") or {}).get("run", 0), "ramp_start": False, "ramp_week": None,
            "hard": {"run": [], "bike": []}, "why": []}


def _after_break(info: dict[str, Any], hist: dict[str, Any], monday: dt.date) -> dict[str, Any]:
    """No hard sessions right after a break."""
    easy = comeback.easy_sports(hist, monday)
    hit = {s: x for s, x in easy.items() if info["hard"].get(s)}
    if not hit:
        return info
    return {**info, "easy": list(easy), "hard": {s: [] if s in easy else h for s, h in info["hard"].items()}, "scale": min(info["scale"], .75),
            "why": [comeback.text(easy)]}


def context(cfg: dict[str, Any], monday: dt.date, e_min: float | None) -> dict[str, Any]:
    """This week and the next one, in the same form as the phases of an event plan."""
    k, today = key(cfg), dt.date.today()
    start, _ = _start(max(today, monday))               # also asked for the week after an event that is still to come
    this_monday = _monday(today)
    played = _replay(k, cfg.get("sessions") or {}, start, max(start, this_monday))
    by, hist = {w["monday"]: w for w in played["weeks"]}, comeback.history()

    def info(mon: dt.date) -> dict[str, Any]:
        if mon < start:
            return _after_event(k, cfg)
        week = by.get(mon) or {**shape(k, cfg.get("sessions") or {}, (mon - start).days // 7), "levels": played["weeks"][-1]["levels"], "before": {}}
        return _after_break(_info(k, cfg, week, min(mon, this_monday), played["acts"], e_min or 6.5), hist, mon)

    return {"this": info(monday), "next": info(monday + dt.timedelta(weeks=1))}


def week_config(cfg: dict[str, Any], ph: dict[str, Any]) -> dict[str, Any]:
    q = [s for s, h in ph["hard"].items() for _ in h]
    return {**cfg, "quality_sports": q, "quality": len(q), "long": 1 if ph["long_sport"] else 0, "long_sport": ph["long_sport"]}


def session(ph: dict[str, Any], sport: str, role: str, paces: dict[str, Any] | None, ftp: int | None) -> dict[str, str] | None:
    """The workout behind role q1/q2 of that sport in the week `ph`."""
    todo = ph["hard"].get(sport) or []
    i = int(role[1]) - 1 if role in ("q1", "q2") else 9
    return workout(*todo[i], ph["deload"], ph["week_idx"], paces, ftp) if i < len(todo) else None


# ---------- overview for the plan page ----------

def _trend(label: str, now: float, before: float, text: Any, up_is_good: bool, small: float) -> dict[str, Any]:
    diff = now - before
    return {"label": label, "now": text(now), "before": text(before),
            "good": None if abs(diff) < small else (diff > 0) == up_is_good}


def progress(k: str) -> list[dict[str, Any]]:
    """Does it work? The last six weeks against the six before."""
    today, out = dt.date.today(), []
    if k in ("ftp", "fit"):
        best = [0.0, 0.0]
        for a in db.get_activities("bike", since=(today - dt.timedelta(days=84)).isoformat()):
            v = (json.loads(a["raw"]) if a.get("raw") else {}).get("maxAvgPower_1200") or 0
            old = a["start_time"][:10] < (today - dt.timedelta(days=42)).isoformat()
            best[old] = max(best[old], v)
        if all(best):
            out.append(_trend(tr("Best 20 min on the bike"), best[0], best[1], lambda x: f"{round(x)} W", True, 3))
    if k in ("run", "fit"):
        p = insights.pace_at_pulse()
        if p.get("trend"):
            t = p["trend"]
            out.append({"label": tr("Easy pace at pulse {pulse}", pulse=p["pulse"]), "now": f"{t['now']} /km", "before": f"{t['before']} /km",
                        "good": {"up": True, "down": False}.get(t["dir"])})
    return out


def overview(cfg: dict[str, Any], paces: dict[str, Any] | None, ftp: int | None) -> dict[str, Any]:
    """The current block with all four weeks. Coming weeks assume that the sessions before are done."""
    k, today = key(cfg), dt.date.today()
    sessions, this_monday = cfg.get("sessions") or {}, _monday(today)
    start, after = _start(today)
    out = {"focus": k, "name": FOCUS[k]["name"], "about": FOCUS[k]["about"], "progress": progress(k), "weeks": [], "block": 0,
           "after": {"name": after["name"], "stages": recovery.stages(after)} if after and start > this_monday else None, "start": start.isoformat(),
           "missing": "bike" if k == "ftp" and not sessions.get("bike") else "run" if k == "run" and not sessions.get("run") else None}
    played = _replay(k, sessions, start, max(start, this_monday))
    by = {w["monday"]: w for w in played["weeks"]}
    idx = max(0, (this_monday - start).days // 7)
    first = start + dt.timedelta(weeks=idx // WEEKS * WEEKS)
    out["block"] = idx // WEEKS + 1
    level, hist = {}, comeback.history()
    for i in range(WEEKS):
        mon = first + dt.timedelta(weeks=i)
        week = by[mon] if mon <= max(start, this_monday) else {**shape(k, sessions, idx // WEEKS * WEEKS + i), "levels": dict(level), "result": {}}
        easy = comeback.easy_sports(hist, mon) if mon >= this_monday else {}
        keys = []
        for sport, families in week["hard"].items():
            for f in families if sport not in easy else []:
                wo = workout(f, week["levels"][f], week["easy"], idx // WEEKS * WEEKS + i, paces, ftp)
                keys.append({"sport": sport, "title": wo["_title"], "step": wo["step"], "result": week["result"].get(f)})
        level = dict(week["levels"])
        if not week["easy"]:
            for f in [f for h in week["hard"].values() for f in h]:
                if mon >= this_monday or week["result"].get(f) == "done":
                    level[f] = min(level[f] + 1, len(LADDER[f]) - 1)
        km = _long(week["long"], k, week["easy"], min(mon, this_monday), played["acts"], (paces or {}).get("e_min") or 6.5) if week["long"] else None
        out["weeks"].append({"no": i + 1, "date": mon.isoformat(), "easy": week["easy"], "current": mon == this_monday, "past": mon < this_monday,
                             "back": any(week["hard"].get(s) for s in easy),
                             "keys": keys, "long": {"sport": week["long"], "km": km} if week["long"] else None})
    return out
