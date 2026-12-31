"""What to expect from a plan: which time is realistic, whether goal and preparation fit together, what to watch out for.

An ambitious goal gets a warning. A goal that is out of reach is refused when the plan is made, together with one that works
(see `offers`). A plan that exists already is never taken away.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

from . import analytics, coach, recovery, trend
from .athlete import WEEK, Athlete, facts, longest_ever, recorded
from .i18n import join, num, tr
from .library import pace

hms = analytics._hms
NAME = {5.0: tr("5 km"), 10.0: tr("10 km"), 21.0975: tr("a half marathon"), 42.195: tr("a marathon")}
TRI_NAME = {5.0: tr("a sprint triathlon"), 10.0: tr("an Olympic triathlon"), 21.1: tr("a middle distance"), 42.2: tr("a long distance")}
SPORT = {"run": tr("running"), "bike": tr("cycling"), "swim": tr("swimming")}
CHANGE = {5.0: 5, 10.0: 7, 21.1: 9, 42.2: 13}                     # minutes for both transitions


def name(goal: dict[str, Any]) -> Any:
    km = goal.get("target_km") or 0
    if goal["sport"] == "tri":
        return TRI_NAME.get(round(km, 1), tr("this triathlon"))
    return NAME.get(km, tr("{km} km", km=num(km))) if goal["sport"] == "run" else tr("a {km} km ride", km=num(km))


def _record(km: float) -> float:
    """A bit faster than the world records of all distances, in seconds."""
    return km * (143 + 3.6 * max(0.0, (km / 5) ** .75 - 1)) if km < 43 else km * 172


def refuse(sport: str, km: float, date: str, seconds: float | None, legs: dict[str, float] | None = None) -> Any | None:
    """A goal that can only be a typing error. None = fine."""
    try:
        days = (dt.date.fromisoformat(date) - dt.date.today()).days
    except (TypeError, ValueError):
        return tr("Please enter the date of the event.")
    if days < 0:
        return tr("This date is in the past.")
    if days > 730:
        return tr("This is more than two years away. A plan makes sense from about one year before.")
    if not km or km <= 0 or km > (400 if sport == "bike" else 170 if sport == "run" else 45):
        return tr("Please check the distance.")
    if sport == "run" and seconds:
        if seconds < _record(km):
            return tr("{time} for {km} km would be faster than the world record. Please check the goal time, the format is h:mm:ss.", time=hms(seconds), km=num(km))
        if seconds / km > 15 * 60:
            return tr("{time} for {km} km is slower than walking. Please check the goal time, the format is h:mm:ss.", time=hms(seconds), km=num(km))
    if sport == "bike" and seconds and not 8 <= km / seconds * 3600 <= 55:
        return tr("{time} for {km} km does not fit together. Please check the goal time, the format is h:mm:ss.", time=hms(seconds), km=num(km))
    if sport == "tri":
        swim, ride = coach.tri_legs(km)
        fast = {"swim": swim / 100 * 56, "bike": ride / 52 * 3600, "run": _record(km)}
        for s, sec in (legs or {}).items():
            if sec and s in fast and sec < fast[s]:
                return tr("{time} for the {sport} part would be faster than the world's best. Please check it, the format is h:mm:ss.", time=hms(sec), sport=SPORT[s])
        if seconds and seconds < sum(fast.values()):
            return tr("{time} for this triathlon would be faster than the world's best. Please check the goal time, the format is h:mm:ss.", time=hms(seconds))
        parts = [v for v in (legs or {}).values() if v]
        if seconds and len(parts) == 3 and sum(parts) > seconds:
            return tr("Your three parts add up to {sum}, that is already more than the goal time of {time}.", sum=hms(sum(parts)), time=hms(seconds))
    return None


# ---------- what is possible ----------

def _weeks_on(plan: dict[str, Any]) -> list[dict[str, Any]]:
    now = coach.monday(dt.date.today()).isoformat()
    return [w for w in plan["weeks"] if w["start"] >= now and not w["is_race_week"] and w["phase"] != "Taper"]


def _peak(plan: dict[str, Any], sport: str) -> tuple[float, float]:
    """(minutes, or metres in the water, of the biggest week; the longest session) from now to the race."""
    me = plan["season"].me
    weeks = [me.week(sport, dt.date.fromisoformat(w["start"])) for w in plan["weeks"] if not w["is_race_week"]]
    long = max((w[1] for w in weeks), default=0)
    if sport == "run" and plan["season"].sport == "run":          # km count, a long run with race pace takes fewer minutes for them
        easy = sum(plan["season"].p["easy"]) / 2 / 60
        long = max([long] + [w["long_km"] * easy for w in plan["weeks"] if w["long_km"] and w["long_sport"] == "run" and w["start"] >= me.now.isoformat()])
    return max((w[0] for w in weeks), default=0), long


def _race_day(s: Any, v: float, before: float, good: float, load: float, long: float) -> tuple[float, float]:
    """(fast, slow): seconds on race day for somebody with this form who still has so many good weeks. before = form without
    a break, load and long = minutes of the biggest week and of the longest run on the way."""
    back = min(before, v * (1 + .012 * good))                    # what a break has cost comes back quickly
    left = max(0, good - (back / v - 1) / .012)
    rate, most = next(g[1:] for g in coach.GAIN if v < g[0])
    base = max(30.0, s.me.usual("run", s.start))
    more = min(1.0, .45 + max(0.0, load / base - 1) * .9)        # more training than before brings more than the same again
    if s.n["run"] < 3 and s.sport == "run":
        more *= .7
    gain = min(most, rate * left) * more
    e = sum(s.p["easy"]) / 2
    k, w = long * 60 / e, load * 60 / e
    guess = 1.04 if s.p["source"] == "guess" else 1.02 if s.p["source"] == "runs" else 1.0
    fast, slow = coach.predict(s.me, s.km, back * (1 + gain), k, w), coach.predict(s.me, s.km, back * (1 + gain * .35), k * .92, w * .85) * 1.01 * guess
    return min(fast, slow), slow


def run_forecast(plan: dict[str, Any]) -> dict[str, Any]:
    """Seconds for the running distance: today, and on race day if the plan goes well (fast) or so-so (slow)."""
    s = plan["season"]
    me, v, e = s.me, s.fit["vdot"], sum(s.p["easy"]) / 2
    good = sum(1 for w in _weeks_on(plan) if not w["recovery"])
    fast, slow = _race_day(s, v, s.fit["before"], good, *_peak(plan, "run"))
    now = coach.predict(me, s.km, v, me.longest("run", me.now) * 60 / e, me.level("run", me.now) * 60 / e)
    return {"now": now, "fast": fast, "slow": slow, "guess": s.p["source"] != "race", "fine": s.sport == "run" and s.p["source"] == "race"}


def _level(want: float, f: dict[str, Any], sport: str) -> str:
    """How well a goal time fits the forecast: easy | ok | tight | risk."""
    if want > f["now"] * 1.05 and want > f["slow"] * 1.03:
        return "easy"
    if want >= f["fast"] + .3 * (f["slow"] - f["fast"]):
        return "ok"
    return "tight" if want >= f["fast"] * _SLACK[sport if f["guess"] else "race"] else "risk"


def track(plan: dict[str, Any], weeks: int = 12) -> dict[str, Any] | None:
    """Does the goal come closer or move away? What could be expected on race day, week by week with the form of that time.
    A new judgement needs two Mondays in a row, so a single bad week never changes it."""
    s = plan.get("season")
    if not s or s.sport != "run" or s.p["source"] == "guess" or s.race < s.me.now:
        return None
    line, gone, end, f = trend.curve(), trend.idle("run"), trend.today(), run_forecast(plan)
    if end not in line:
        return None
    peak, want, out = _peak(plan, "run"), s.goal.get("goal_time_s"), []
    ahead = {w["start"]: not w["recovery"] and w["phase"] != "Taper" and not w["is_race_week"] for w in plan["weeks"]}
    first = min(line) + 8 * WEEK
    for k in range(weeks, -1, -1):
        mon = s.me.now - k * WEEK
        day = mon - dt.timedelta(days=1) if k else end
        if day < first or day not in line:
            continue
        v = s.fit["vdot"] * math.exp(line[day][0] - line[end][0])
        good = sum(1 for m, ok in ahead.items() if ok and m >= mon.isoformat())
        good += .75 * max(0, (s.start - max(mon, s.start - 40 * WEEK)).days // 7)      # weeks before the plan began
        fast, slow = _race_day(s, v, v / (1 - gone.get(day, 0)), good, *peak)
        out.append({"day": mon.isoformat(), "fast": round(fast), "slow": round(slow), "level": want and _level(want, {**f, "fast": fast, "slow": slow}, s.sport)})
    if not out:
        return None
    was, steady = out[max(0, len(out) - 5)], None
    for a, b in zip(out, out[1:]):                              # the judgement that held for two weeks
        steady = b["level"] if a["level"] == b["level"] else steady
    before = None
    for a, b in zip(out[:-4], out[1:-4]):
        before = b["level"] if a["level"] == b["level"] else before
    mid = lambda x: (x["fast"] + x["slow"]) / 2
    res = {"goal": want, "line": out, "now": [_round(f["fast"], True), _round(f["slow"], True)], "then": [_round(was["fast"], True), _round(was["slow"], True)] if len(out) > 4 else None,
           "faster_s": round(mid(was) - mid(out[-1])) if len(out) > 4 else None, "level": steady or out[-1]["level"]}
    if want:
        res["verdict"] = LEVEL[res["level"]]
        res["changed"] = before if before and before != res["level"] and res["level"] == out[-1]["level"] else None
        k, w, lo, hi = *(x * 60 / (sum(s.p["easy"]) / 2) for x in (peak[1], peak[0])), 20.0, 85.0
        for _ in range(30):                                     # the form this goal needs on race day
            v = (lo + hi) / 2
            lo, hi = (v, hi) if coach.predict(s.me, s.km, v, k, w) > want else (lo, v)
        res["tempo"] = {"now": pace(coach.pace_at(s.fit["vdot"], .87)), "plan": pace(coach.pace_at(s.fit["vdot"] * (1 + s.gain(s.total - 1)), .87)), "needs": pace(coach.pace_at(lo, .87))}
        res["easier"] = _round(f["fast"]) if res["level"] == "risk" else None
    return res


def news(goal: dict[str, Any], t: dict[str, Any] | None) -> Any | None:
    """One sentence for the start page when the judgement about the goal has changed."""
    if not t or not t.get("changed"):
        return None
    order = ["risk", "tight", "ok", "easy"]
    x = {"goal": hms(t["goal"]), "a": t["now"][0], "b": t["now"][1]}
    if order.index(t["level"]) > order.index(t["changed"]):
        return (tr("Your goal of {goal} has become easy for you. Right now {a} to {b} is to be expected on race day, so you could aim higher.", **x) if t["level"] == "easy" else
                tr("Your goal of {goal} has come closer. Right now {a} to {b} is to be expected on race day.", **x))
    if t["level"] == "risk":
        return tr("With the form of the last weeks your goal of {goal} is no longer realistic. Right now {a} to {b} is to be expected on race day. The plan goes on and trains you at paces you can hold.", **x)
    return tr("Your goal of {goal} has moved further away. Right now {a} to {b} is to be expected on race day.", **x)


def forecast(plan: dict[str, Any]) -> dict[str, Any] | None:
    s = plan["season"]
    if s.sport == "run":
        return run_forecast(plan)
    speed = s.me.ride_speed()
    if s.sport == "bike":
        hours = coach.ride_hours(s.me, s.km, s.prof.get("climb") or 0)
        return {"now": hours * 3600, "fast": hours * 3600 * .92, "slow": hours * 3600 * 1.02, "guess": True}
    swim_m, ride_km = coach.tri_legs(s.km)
    legs = {}
    if s.n["run"]:
        r, off = run_forecast(plan), 1.05 if s.km < 15 else 1.08 if s.km < 30 else 1.14
        legs["run"] = tuple(r[k] * off for k in ("now", "fast", "slow"))
    if s.n["bike"]:
        h = ride_km / speed + (s.prof.get("climb") or 0) / 1500
        legs["bike"] = (h * 3600, h * 3600 * .9, h * 3600)
    if s.n["swim"]:
        sec = swim_m / 100 * s.me.swim_pace() * .97
        legs["swim"] = (sec, sec * .94, sec * 1.05)
    change = CHANGE.get(round(s.km, 1), 7) * 60
    total = [sum(x[i] for x in legs.values()) + change for i in range(3)]
    return {"now": total[0], "fast": total[1], "slow": total[2], "legs": legs, "change": change, "guess": True, "all": len(legs) == 3}


def _round(sec: float, fine: bool = False) -> str:
    """fine = for a range that already says how unsure it is: whole minutes, otherwise progress would stay hidden."""
    step = 30 if sec < 3600 else 60 if fine or sec < 3 * 3600 else 300
    return hms(step * round(sec / step))


def between(f: dict[str, Any]) -> Any:
    a, b = (_round(f[k], f.get("fine", False)) for k in ("fast", "slow"))
    return a if a == b else tr("{a} to {b}", a=a, b=b)


def _needed(sport: str, km: float, e: float) -> dict[str, float]:
    """Longest session that makes the distance a safe thing, minutes (metres in the water)."""
    if sport == "tri":
        i = 0 if km < 8 else 1 if km < 15 else 2 if km < 30 else 3
        return {"run": (35, 60, 90, 130)[i], "bike": (50, 90, 170, 260)[i], "swim": (900, 1600, 2000, 3000)[i]}
    if sport == "bike":
        return {}
    return {"run": min(km * .8 * e / 60, 30 if km < 8 else 65 if km < 15 else 105 if km < 30 else 150 if km < 45 else 200)}


# How much faster than the forecast a goal may be. Without a race the forecast is less certain, and a group makes a ride faster.
_SLACK = {"race": .96, "run": .93, "tri": .93, "bike": .85}
LEVEL = {"ok": tr("Realistic"), "easy": tr("Easily done"), "tight": tr("Ambitious"), "risk": tr("Not realistic"), "early": tr("Too early"), "done": tr("You are ready")}


def verdict(plan: dict[str, Any]) -> dict[str, Any]:
    """{"level", "verdict", "reasons", "forecast"}: the honest answer to “will this work?”."""
    s = plan["season"]
    goal, f, e, what = s.goal, forecast(plan), sum(s.p["easy"]) / 2, name(s.goal)
    want, reasons, level, refused = goal.get("goal_time_s"), [], "ok", None
    weeks = max(0, round((s.race - dt.date.today()).days / 7))
    need = _needed(s.sport, s.km, e)
    if s.sport == "bike":
        need = {"bike": min(270.0, f["now"] / 60 * .65)}
    blind = s.sport == "run" and s.p["source"] == "guess"
    longest = {x: max(_peak(plan, x)[1], s.me.longest(x, s.me.now)) for x in need}
    lacking = {x: longest[x] / v for x, v in need.items() if v and x in s.base}
    weakest = min(lacking, key=lacking.get, default=None)
    ready = lacking.get(weakest, 1.0)

    def far(x: str) -> Any:
        return (tr("{m} m", m=50 * round(longest[x] / 50)) if x == "swim" else tr("{km} km", km=num(max(1, round(longest[x] * 60 / e)))) if x == "run"
                else tr("{km} km", km=num(5 * round(longest[x] / 60 * s.me.ride_speed() / 5))))

    if want and f and f.get("all", True):
        fits = _level(want, f, s.sport)
        if fits == "easy":
            level = "easy"
            reasons.append(tr("You could do this today: your training points to about {now} right now, and to {then} on race day. That is fine if you want to run relaxed or pace "
                              "somebody. If you want to test yourself, choose a faster goal. The training paces follow your fitness, not the slow goal.",
                              now=_round(f["now"]), then=between(f)))
        elif fits == "ok":
            reasons.append(tr("Your training points to about {now} today. With this plan {then} is realistic on race day, so {goal} fits.", now=_round(f["now"]), then=between(f), goal=hms(want)))
        elif blind and analytics.vdot_for_time(want, min(s.km, 42.195)) <= s.p["vdot"] + 14:
            level = "tight"
            reasons.append(tr("The app cannot judge {goal} yet, because it does not know how fast you are. Enter a race or a fast run you remember, or run 5 km as fast as you can in the first weeks.", goal=hms(want)))
        elif fits == "tight":
            level = "tight"
            reasons.append(tr("Your training points to about {now} today and to {then} on race day. {goal} only works if everything goes well: no longer breaks, "
                              "good weather, a flat course.", now=_round(f["now"]), then=between(f), goal=hms(want)))
        else:
            level, refused = "risk", "time"
            years = f["fast"] / want - 1 > .12
            if blind:
                reasons.append(tr("The app does not know any run of yours that makes {goal} plausible. Enter a race or a fast run from the last months, or connect Garmin first.", goal=hms(want)))
            reasons.append(tr("{goal} is not possible by then. Your training points to about {now} today, and with this plan {then} is realistic in {weeks} weeks.",
                              goal=hms(want), now=_round(f["now"]), then=between(f), weeks=weeks))
            reasons.append(tr("The gap is too big for one plan, it takes years of steady training, if it works at all. Choose a step in between, for example {step}.", step=_round(f["fast"]))
                           if years else tr("Take {step} as the goal for this race and the faster time for a later one.", step=_round(f["fast"])))
        if s.p.get("capped") and level not in ("easy", "risk") and s.sport == "run":
            reasons.append(tr("You train at {p}/km instead of the goal pace of {g}/km. That makes you faster than training at a pace you cannot hold yet. The pace moves up as "
                              "soon as your runs show more.", p=pace(s.p["RP"]), g=pace(s.p["want"])))
    elif f and f.get("all", True) and (s.sport != "run" or s.p["source"] != "guess"):
        reasons.append(tr("With this plan about {then} is realistic on race day. That is only for orientation, you have not set a goal time.", then=between(f)))
    if ready < .97 and s.total > 1:
        part = {"run": tr("run"), "bike": tr("ride"), "swim": tr("swim")}[weakest]
        short_days = weakest != "swim" and need[weakest] > max(s.caps) * 1.05 and longest[weakest] > max(s.caps) * .85
        if ready < .7 and short_days:
            level = "early"
            reasons.insert(0, tr("Your longest day has {n} min. That is not enough to prepare for {race}, the longest {part} before it would only be {far}. Free one longer day a week or choose a shorter distance.",
                                 n=max(s.caps), race=what, part=part, far=far(weakest)))
        elif ready < .7:
            level = "early"
            reasons.insert(0, tr("The time is too short to prepare for {race} safely. The longest {part} before it would be {far}, and more would only risk an injury. A shorter "
                                 "distance or a later date is the better choice.", race=what, part=part, far=far(weakest)))
        else:
            level = "tight" if level in ("ok", "easy") else level
            reasons.append(tr("The longest {part} before the race will be {far}. That is short for {race}, so start slowly and plan walking breaks or an easy last part.",
                              part=part, far=far(weakest), race=what) if weakest != "bike" else
                           tr("The longest ride before the race will be {far}. That is short for {race}, so start slowly and stop at the food stations.", far=far(weakest), race=what))
        if ready < .5:                                              # not even half of what the distance needs
            refused = "distance"
    elif weeks <= 2 and level in ("ok", "easy") and not want:
        level = "done"
    if s.total <= 2:
        reasons.append(tr("The race is so close that training cannot change much any more. The plan only keeps you loose, sleep and food matter more now."))
    if s.sport == "tri":
        reasons += _parts(plan, f)
    if f and f["guess"] and s.sport == "run":
        reasons.append(tr("The app does not know a race or a really hard run of yours yet, so this is an estimate from your easy runs. It gets better with your first fast 5 km.")
                       if s.p["source"] == "runs" else tr("The app does not know any run of yours yet, so the paces are a careful guess. Run by feel at first, they adjust themselves."))
    if not reasons:
        reasons.append(tr("The preparation is long enough and grows step by step from what you do now."))
    return {"level": level, "verdict": LEVEL[level], "reasons": reasons, "ambitious": level in ("tight", "risk"), "refused": refused,
            "forecast": {k: round(f[k]) for k in ("now", "fast", "slow")} if f and f.get("all", True) else None}


def _score(sport: str, sec: float, km: float) -> float:
    """0 = just started, 100 = very strong, comparable between the three sports."""
    if sport == "run":
        return (analytics.vdot_for_time(sec, km) - 25) / .32
    if sport == "bike":
        return (km / (sec / 3600) - 20) * 5.5
    return (185 - sec / (km * 10)) * 1.05


def offers(goal: dict[str, Any]) -> list[dict[str, Any]]:
    """What works instead of a refused goal: [{"kind": "time" | "km" | "date" | "finish", "value"}]. Every offer was checked."""
    first = verdict(coach.season(goal))
    cfg = goal.get("config") or {}
    calm = {**goal, "goal_time_s": None, "config": {**cfg, "profile": {**(cfg.get("profile") or {}), "goal": "finish", "legs": None}}}
    works = lambda g: verdict(coach.season(g))["level"] != "early"
    if first["refused"] == "time":
        fast = first["forecast"]["fast"]
        step = 30 if fast < 3600 else 60 if fast < 3 * 3600 else 300
        return [{"kind": "time", "value": step * math.ceil(fast / step)}, {"kind": "finish", "value": None}]
    if first["refused"] != "distance":
        return []
    km, out = goal["target_km"], []
    shorter = (42.195, 21.0975, 10.0, 5.0) if goal["sport"] != "bike" else [10 * round(km * x / 10) for x in (.75, .5, .35)]
    if (less := next((x for x in shorter if 0 < x < km * .98 and works({**calm, "target_km": x})), None)):
        out.append({"kind": "km", "value": less})
    for weeks in (4, 8, 12, 16, 20, 26, 34, 42, 52):
        day = dt.date.fromisoformat(goal["date"]) + weeks * WEEK
        left = (day - dt.date.today()).days
        if left <= 730 and works({**calm, "date": day.isoformat(), "days_left": left}):
            out.append({"kind": "date", "value": day.isoformat()})
            break
    return out


def _parts(plan: dict[str, Any], f: dict[str, Any]) -> list[Any]:
    """The three parts of a triathlon compared with each other and with your own goals for them."""
    s, out = plan["season"], []
    want, legs = {k: v for k, v in (s.prof.get("legs") or {}).items() if v}, f["legs"]
    swim_m, ride_km = coach.tri_legs(s.km)
    dist = {"swim": swim_m / 1000, "bike": ride_km, "run": s.km}
    if len(legs) == 3:
        out.append(tr("Roughly: swimming {a}, cycling {b}, running {c}, plus {d} min for changing.", a=_round(legs["swim"][0]), b=_round(legs["bike"][0]), c=_round(legs["run"][0]),
                      d=round(f["change"] / 60)))
    for x in ("swim", "bike", "run"):
        if x in want and x in legs:
            now, fast, slow = legs[x]
            if want[x] < fast * .94:
                out.append(tr("{sport}: {goal} is far from where you are, {then} is realistic.", sport=_cap(x), goal=hms(want[x]), then=between({"fast": fast, "slow": slow})))
            elif want[x] > now * 1.08:
                out.append(tr("{sport}: {goal} is slower than you already are (about {now}). You can save energy there or aim higher.", sport=_cap(x), goal=hms(want[x]), now=_round(now)))
    score = {x: _score(x, legs[x][0] if s.me.done[x] else want.get(x) or legs[x][0], dist[x]) for x in legs}
    if len(score) == 3:
        best, worst = max(score, key=score.get), min(score, key=score.get)
        if score[best] - score[worst] > 28 and s.known_parts():
            out.append(tr("Your parts are far apart: {best} is your strength, {worst} costs you the most time. An extra session a week is worth more there than anywhere else.",
                          best=SPORT[best], worst=SPORT[worst]))
    return out


def _cap(sport: str) -> Any:
    return {"run": tr("Running"), "bike": tr("Cycling"), "swim": tr("Swimming")}[sport]


# ---------- things to know ----------

def notes(plan: dict[str, Any], weeks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """[{id, text}], most important first."""
    s, out = plan["season"], []
    add = lambda key, text: out.append({"id": key, "text": text})
    me, prof, km = s.me, s.prof, s.km
    ours = [x for x in (("run", "bike", "swim") if s.sport == "tri" else (s.sport,))]
    lacking = [x for x in ours if not s.n[x]]
    if lacking:
        add("missing", tr("Your week has no {sports}, although the event needs it.", sports=join(", ", [SPORT[x] for x in lacking])))
    fresh = all(me.usual(x, s.start) < 45 for x in ("run", "bike"))
    if fresh:
        add("health", tr("You are starting almost from zero. If you have a heart condition, take medication or have not done any sport for years, have a doctor check you first. "
                         "Pain that does not go away after two days is a reason to pause."))
    if s.sport == "tri":
        swim_m = coach.tri_legs(km)[0]
        can = prof.get("swim_nonstop")
        if can is not None and can < 200:
            add("swim", tr("You need to swim {m} m in open water. Learn the crawl with a coach or in a course now, that is the part that decides whether you can start.", m=round(swim_m)))
        else:
            add("water", tr("Swim in open water with your wetsuit at least three times before the race, never alone."))
    if s.sport == "run" and s.n["run"] and s.n["run"] + s.more < (4 if km >= 30 else 3 if km >= 8 else 2):
        add("runs", tr("{runs} runs a week get you to the finish, but for {race} one more short easy run would make the training easier on the legs.", runs=s.n["run"], race=name(s.goal))
            if s.n["run"] > 1 else tr("One run a week is hardly enough to improve. Two or three short ones do more than one long one."))
    roof = max(s.caps)
    if s.prof.get("days") and s.sport != "swim" and "run" in s.base and s.sport == "run" and roof < coach._peaks(s.goal, me, s.p, prof)["run"] * .8:
        add("time", tr("Your longest day has {n} min. For {race} a long run of more than that would help, maybe on a few weekends.", n=roof, race=name(s.goal)))
    left = [x for w in weeks for x in w.get("left", [])]
    if left.count("strength") > len(weeks) * .4:
        add("strength", tr("Strength training does not fit into the minutes you entered, so it is often left out."))
    lost = next((x for x in ("swim", "bike", "run") if s.sport == "tri" and s.n[x] and sum(
        1 for w in plan["weeks"] if not any(d["sport"] == x or (x == "run" and d["kind"] == "brick") for d in [*w["days"].values(), *w["seconds"].values()])) > len(weeks) * .4), None)
    if lost:
        add("lost", tr("{sport} hardly fits into the minutes you entered, and a triathlon needs all three parts. Take out sessions of another sport or free more time.", sport=_cap(lost)))
    if not s.n["strength"]:
        add("strength", tr("There is no strength training in your week. Once a week 20 to 30 min protects knees and back, also at home without equipment."))
    for ev in s.others:
        gap = (s.race - dt.date.fromisoformat(ev["date"])).days
        if 0 < gap <= recovery.limits(ev)[2] + 10:
            add("close", tr("“{name}” is only {gap} days before. You will still be recovering or have hardly any time to train.", name=ev["name"], gap=gap))
            break
    if s.total > 34:
        add("far", tr("The race is still far away. The first months stay easy and build a base, the hard training for it starts about 20 weeks before."))
    if not s.sure and s.ftp and "bike" in s.base and s.sport != "run":
        add("ftp", tr("Your watts are only estimated from easy rides. The 20-minute test in the second week makes them right."))
    return out


# ---------- a sensible week ----------

def suggest(sport: str, km: float, known: dict[str, Any], days: dict[str, int], goal: str = "finish", slow: bool = False, weakest: str | None = None) -> dict[str, Any]:
    """Sessions per week that fit the race, the days and what somebody does now: {"sessions", "rest_days"}."""
    free = sum(1 for v in days.values() if v)
    now = {x: float((known.get(x) or {}).get("n") or 0) for x in ("run", "bike", "swim")}
    timed = goal == "time"
    if sport == "run":
        want = 3 if km < 8 else 3 + timed if km < 15 else 4 if km < 30 else 4 + timed
        want = max(want, round(now["run"]))
        n = {"run": int(min(want, max(3, round(now["run"]) + 2), 6)), "bike": int(min(1, round(now["bike"]))), "swim": int(min(1, round(now["swim"])))}
    elif sport == "bike":
        n = {"run": int(min(1, round(now["run"]))), "bike": int(min(5, max(3, round(now["bike"]) + (now["bike"] >= 2)))), "swim": 0}
    else:
        n = {"run": 2, "bike": 2, "swim": 2} if km < 15 else {"run": 3, "bike": 3, "swim": 2} if km < 30 else {"run": 3, "bike": 3, "swim": 3}
        for x in n:
            n[x] = min(max(n[x], round(now[x])), 5)
        if weakest and free >= 5:
            n[weakest] += 1
    train = max(1, min(free, 6 if not slow else 5))
    if sport == "tri":
        while n["run"] + n["bike"] + max(0, n["swim"] - 1) > train and max(n.values()) > 1:
            n[max(n, key=lambda x: (n[x] - (x == "swim") * .5 - (x == weakest) * .5))] -= 1
    else:
        while sum(n.values()) > train:
            x = next((x for x in ("swim", "bike" if sport == "run" else "run") if n[x]), sport)
            n[x] -= 1
    used = n["run"] + n["bike"] + (n["swim"] if sport != "tri" else max(0, n["swim"] - 1))
    room = sum(1 for v in days.values() if v >= 25) >= 3
    n["strength"] = 1 if room else 0
    rest = 7 - min(free, max(used + (1 if used < train and room else 0), 1))
    return {"sessions": n, "rest_days": max(1, min(5, rest if used < 6 else 1))}


def weakest_part(legs: dict[str, float] | None, km: float) -> str | None:
    """The part of a triathlon that lags behind, from the goals for the parts or from the recorded sessions."""
    swim_m, ride_km = coach.tri_legs(km)
    me, dist = Athlete(), {"swim": swim_m / 1000, "bike": ride_km, "run": km}
    fit, sec = me.fitness(), {}
    if fit["source"] != "guess":
        sec["run"] = analytics.vdot_race_time(fit["vdot"], km)
    if me.done["bike"]:
        sec["bike"] = ride_km / me.ride_speed() * 3600
    if me.done["swim"]:
        sec["swim"] = swim_m / 100 * me.swim_pace()
    sec.update({k: v for k, v in (legs or {}).items() if v})
    if len(sec) < 3:
        return None
    score = {x: _score(x, sec[x], dist[x]) for x in sec}
    low = min(score, key=score.get)
    return low if max(score.values()) - score[low] > 28 else None


# ---------- race day ----------

def race_day(goal: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Sheet for race day for everybody without the marathon sheet of race.py: [{title, text, items}]."""
    s, f = plan["season"], forecast(plan)
    want, e = goal.get("goal_time_s"), s.p
    race = dt.date.fromisoformat(goal["date"])
    out, km = [], s.km
    aim = want if want and want >= f["fast"] * .96 else (f["fast"] + f["slow"]) / 2 if f.get("all", True) else None
    long = (aim or 0) > 75 * 60
    if s.sport == "run":
        p = aim / km
        walk = s.nonstop(s.total - 1, s.start + (s.total - 1) * WEEK) < min(50, aim / 60 * .8)
        head = tr("about {p}/km", p=pace(5 * round(p / 5)))
        text = (tr("Run and walk from the start, as in training. The walking breaks are planned and not a weakness. Start at the very back and do not let the others pull you along.") if walk else
                tr("Run the first km slower than you want to, about {a}/km. Then settle at {b}/km. If you still feel good after two thirds, speed up.", a=pace(5 * round(p * 1.04 / 5)), b=pace(5 * round(p / 5))))
        extra = [tr("Your goal of {goal} would be {p}/km from the start. That is faster than your training shows, so better begin at the pace above.", goal=hms(want), p=pace(want / km))] if want and want < aim else []
        out.append({"title": tr("Pace"), "text": text, "items": extra})
        food = ([tr("The evening before: a normal dinner with noodles, rice or potatoes."), tr("Breakfast 3 h before the start: bread, honey, banana. Nothing you have not tried."),
                 tr("On the way: one gel or a few pieces of banana every 30 min from 40 min on, plus a few sips at every drink station.")] if long else
                [tr("Eat a light breakfast 2 to 3 h before the start. For this distance you do not need to eat on the way."), tr("Drink normally in the hours before, a few sips at a station are enough.")])
    elif s.sport == "bike":
        head = tr("about {h} h", h=num(round(aim / 1800) / 2))
        climb = s.prof.get("climb") or 0
        out.append({"title": tr("Pace"), "text": tr("Ride the first hour so easily that you can talk, even if everybody overtakes you. Stay in a group in the flat parts, that saves a third of your strength."),
                    "items": [tr("Climb in a light gear and at your own pace, never at that of the others.")] if climb >= 300 else []})
        food = [tr("Breakfast 3 h before the start: bread, honey, banana."), tr("On the way: something small every 20 to 30 min from the start, 40 to 60 g of carbohydrates and about half a litre per hour."),
                tr("Do not skip the food stations, a stop costs two minutes, running empty costs twenty.")]
    else:
        swim_m, ride_km = coach.tri_legs(km)
        head = tr("about {a}", a=_round(aim)) if aim else ""
        legs = f["legs"]
        out.append({"title": tr("Swimming"), "text": tr("Line up at the side or at the back. The first 200 m are hectic, swim them slowly and breathe out under water. Look forward every 10 strokes."),
                    "items": [tr("{m} m in about {t}", m=round(swim_m), t=_round(legs["swim"][0]))] if "swim" in legs else []})
        out.append({"title": tr("Cycling"), "text": tr("Start easy until your breathing is calm. Ride so that you could still talk in short sentences, the run comes after it. Shift to a light gear on the last km. "
                                                         "Keep the distance to the rider in front, drafting is usually forbidden."),
                    "items": ([tr("{km} km in about {t}", km=num(ride_km), t=_round(legs["bike"][0]))] if "bike" in legs else []) + ([tr("Watts: {a} to {b}", a=round(s.ftp * lo), b=round(s.ftp * hi))
                               for lo, hi in [(.82, .92) if km < 15 else (.72, .8) if km < 30 else (.65, .72)]] if s.ftp and s.sure else [])})
        out.append({"title": tr("Running"), "text": tr("The first km feels strange, that is normal. Take short quick steps and run it slower than planned, then find your pace."),
                    "items": [tr("about {p}/km", p=pace(5 * round(legs["run"][0] / km / 5)))] if "run" in legs else []})
        out.append({"title": tr("Changing"), "text": tr("Walk through both zones before the start and remember the way to your place."), "items": [
            tr("Swim to bike: wetsuit off, helmet on and closed BEFORE you touch the bike, race number, go. Mount only after the line."),
            tr("Bike to run: get off before the line, hang up the bike, helmet off last, running shoes, cap, go.")]})
        food = ([tr("Breakfast 3 h before the start: bread, honey, banana."), tr("Nearly everything is eaten on the bike: 60 to 80 g of carbohydrates and half a litre or more per hour."),
                 tr("On the run a few sips or a gel at every second station.")] if long and km >= 15 else
                [tr("Breakfast 3 h before the start: bread, honey, banana."), tr("One bottle on the bike, with something sweet in it, is enough for this distance."), tr("On the run a few sips at the stations.")])
    out.append({"title": tr("Food and drink"), "text": "", "items": food})
    day = lambda n: coach.dt.date.fromisoformat(goal["date"]) - dt.timedelta(days=n)
    from .i18n import DAY_NAMES, day as short_day
    when = lambda n: tr("{a} {b}", a=DAY_NAMES[day(n).weekday()], b=short_day(day(n)))
    kit = {"run": tr("race number and pins, shoes you know, something warm for before the start"),
           "bike": tr("bike checked, two bottles, spare tube, pump, rain jacket, race number"),
           "tri": tr("goggles (and a spare pair), wetsuit, helmet, race number with belt, both pairs of shoes, towel, bottles, spare tube")}[s.sport]
    out.append({"title": tr("Race week"), "text": "", "items": [
        tr("{when}: check start time, way there and weather, and pick up your race number if possible.", when=when(3)),
        tr("{when}: lay everything out: {kit}.", when=when(1), kit=kit),
        tr("Sleep well two nights before. The last night is often short, that does no harm."), tr("Nothing new on race day: no new shoes, no new food.")]})
    return {"generic": True, "goal": hms(want) if want and want == aim else _round(aim) if aim else "", "pace": head, "sections": out, "race": race.isoformat()}


# ---------- a new plan ----------

FIT = 1.04                      # a race may be this much better than the recorded runs show


def doubt(profile: dict[str, Any]) -> Any | None:
    """A race result that cannot be right, by itself or next to the recorded runs. None = fine."""
    race = profile.get("race") or {}
    km, seconds = race.get("km"), race.get("s")
    if not km or not seconds:
        return None
    if seconds < _record(km) or seconds / km > 15 * 60:
        return tr("{time} for {km} km cannot be right. Please check your race result, the format is h:mm:ss.", time=hms(seconds), km=num(km))
    if not recorded("run"):
        return None
    best = Athlete().fitness()["before"]
    if analytics.vdot_for_time(seconds, km) <= best * FIT:
        return None
    return tr("{time} for {km} km does not fit your recorded runs. They point to about {best}, and your longest run of the last year has {long} km. The plan goes by the recordings, so leave this field empty. "
              "If the race is missing in the app, load the period with it in the settings first.", time=hms(seconds), km=num(km), best=hms(5 * round(analytics.vdot_race_time(best, km) / 5)), long=num(longest_ever("run")["km"]))


def settle(profile: dict[str, Any]) -> dict[str, Any]:
    """The answers that count. Where enough is recorded, the data are the level and the answers can only lower it."""
    out = dict(profile)
    known = {s: x for s, x in (out.pop("known", None) or {}).items() if not recorded(s)}
    if known:
        out["known"] = known
    if doubt(out):
        out.pop("race")
    if out.get("nonstop") is not None and recorded("run"):
        out["nonstop"] = min(out["nonstop"], round((longest_ever("run", 56, "min") or longest_ever("run", by="min"))["min"]))
    if out.get("swim_nonstop") is not None and recorded("swim"):
        out["swim_nonstop"] = min(out["swim_nonstop"], round(longest_ever("swim")["km"] * 1000))
    return out


ANSWERS = ("known", "race", "days", "slow", "hurt", "climb", "nonstop", "swim_nonstop", "legs", "minor")


def setup(sport: str, km: float, seconds: float | None, config: dict[str, Any] | None) -> dict[str, Any]:
    """The complete setup of an event from the answers given so far. Whatever is missing is suggested."""
    cfg = config or {}
    given = settle(cfg.get("profile") or {})
    prof = {"created": given.get("created") or dt.date.today().isoformat(), "goal": "time" if seconds else "finish", **{k: given[k] for k in ANSWERS if given.get(k) not in (None, "", {})}}
    days = {str(i): int((prof.get("days") or {}).get(str(i), 0)) for i in range(7)} if prof.get("days") else {}
    week = cfg if cfg.get("sessions") else suggest(sport, km, {**facts(), **(prof.get("known") or {})}, days or {str(i): 60 for i in range(7)}, prof["goal"], bool(prof.get("slow")),
                                                   weakest_part(prof.get("legs"), km) if sport == "tri" else None)
    # the longest day is the day of the long session, on a tie the weekend
    long_day = cfg.get("long_day")
    if long_day is None:
        long_day = max(range(7), key=lambda i: (days.get(str(i), 0), i >= 5, i)) if days else 6
    parts = ("swim", "bike", "run") if sport == "tri" else (sport,)
    n = {k: int(week["sessions"].get(k) or 0) for k in ("run", "bike", "swim", "strength")}
    n.update({k: max(1, n[k]) for k in parts})                  # nobody gets ready for a race without its sport
    return {"sessions": n, "rest_days": max(1, int(week.get("rest_days") or 1)), "long_day": int(long_day), "profile": prof, **({"build": week["build"]} if week.get("build") else {})}
