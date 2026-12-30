"""Makes a session shorter or longer because the athlete asks for it.

The steps are rebuilt until the time fits, the numbers in the text follow, and the watch gets the same steps. The hard
minutes are kept as long as possible, and ten minutes of warm-up stay before anything hard if there is any way.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from itertools import product
from typing import Any

from . import garmin_sync, library
from .i18n import apply

Detail = dict[str, Any]
EASY_RUN, RIDE_KMH = 345, 28                                         # s/km and km/h where a step has no pace of its own
MINUTES = (2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40)            # lengths a repeat may have
METRES = (200, 300, 400, 500, 600, 800, 1000, 1200, 1500, 2000, 3000, 4000, 5000, 6000)
ROLES = {"warmup": "warm", "cooldown": "cool", "recovery": "rest"}
OVER = 1.045                                                         # 55 min may become 57, that is still shown as 55


def minutes(dur: str) -> float:
    """'~75 min' → 75, '~1.5 h' → 90, '60–90 min' → 75."""
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(dur))]
    return sum(nums) / len(nums) * (60 if "h" in str(dur) else 1) if nums else 0.0


def _blocks(steps: list, plain: bool) -> list[dict[str, Any]]:
    """Steps for the watch → blocks as in library.py."""
    out = []
    for s in steps:
        if hasattr(s, "numberOfIterations"):
            out.append({"n": s.numberOfIterations, "of": _blocks(s.workoutSteps, plain)})
            continue
        b: dict[str, Any] = {"r": ROLES.get(s.stepType["stepTypeKey"], "easy" if plain else "work")}
        if s.endCondition["conditionTypeKey"] == "time":
            b["t"] = s.endConditionValue / 60
        else:
            b["m"] = s.endConditionValue
        lo, hi = getattr(s, "targetValueOne", None), getattr(s, "targetValueTwo", None)
        if lo and hi:
            b.update({"p": (1000 / hi, 1000 / lo)} if s.targetType["workoutTargetTypeKey"] == "pace.zone" else {"w": (lo, hi)})
        out.append(b)
    return out


def _measure(blocks: list[dict[str, Any]], sport: str) -> tuple[float, float]:
    return library.measure(blocks, EASY_RUN, RIDE_KMH if sport == "bike" else 0)


def _around(blocks: list[dict[str, Any]], target: float, sport: str) -> tuple[list[dict[str, Any]], Callable[[str], str]]:
    """Warm-up, main part, cool-down. Returns the new blocks and what has to change in the text."""
    now = _measure(blocks, sport)[0]
    warm, cool = blocks[0], blocks[-1] if blocks[-1].get("r") == "cool" else None
    core = blocks[1] if len(blocks) == (3 if cool else 2) else None            # None: a fixed order, e.g. a test
    shorter, group = target < now, bool(core and "of" in core)
    unit = None
    if core and not (group and "of" in core["of"][0]):
        lead = core["of"][0] if group else core
        unit, size = ("t", lead["t"]) if "t" in lead else ("m", lead["m"])
        if group and len(core["of"]) > 1 and core["of"][1]["r"] == "work":     # over-unders belong together
            unit = None
    walk = warm["r"] == "walk"
    ends = lambda b, sizes: [b["t"]] if walk else [b["t"], *(x for x in sizes if x < b["t"])] if shorter else [b["t"], b["t"] + 5]
    # longer: at most 40 % more of the hard part, the rest is easy
    counts = [1] if not group else range(1, core["n"] + 1) if shorter else range(core["n"], round(core["n"] * (2 if walk else 1.4)) + 1)
    sizes = [None]
    if unit:
        steps = MINUTES if unit == "t" else METRES
        sizes = [size, *(x for x in steps if size * .5 <= x < size)] if shorter else [size] if group else [size, *(x for x in steps if size < x <= size * 1.5)]

    def build(w: float, n: int, s: float | None, c: float | None) -> list[dict[str, Any]]:
        out = [{**warm, "t": w}]
        if not core:
            out += blocks[1:-1] if cool else blocks[1:]
        elif group:
            first = core["of"][0] if s is None else {**core["of"][0], unit: s}
            out.append({"n": n, "of": [first, *core["of"][1:]]})
        else:
            out.append(core if s is None else {**core, unit: s})
        return out + ([{**cool, "t": c}] if cool else [])

    def cost(x: tuple) -> float:
        w, n, s, c = x
        took = _measure(build(*x), sport)[0]
        if not shorter:
            return abs(took - target) + .05 * (w - warm["t"] + (c - cool["t"] if cool else 0))
        lost = 1 - (n / core["n"] if group else 1) * (s / size if s else 1)
        return (1000 + took if took > target * OVER else 0) + 4 * lost + .5 * (1 - w / warm["t"]) + (.2 * (1 - c / cool["t"]) if cool else 0) \
            + (1 if w < min(10, warm["t"]) else 0) + (.1 if s and s != size else 0) + (.3 if group and n == 1 < core["n"] else 0) + .3 * abs(target - took) / target

    best = min(product(ends(warm, (15, 10, 5)), counts, sizes, ends(cool, (10, 5)) if cool else [None]), key=cost)
    w, n, s, c = best

    def edit(text: str) -> str:
        parts = text.split(" · ")
        if w != warm["t"]:
            parts[0] = re.sub(r"^\d+(?= min)", f"{w:g}", parts[0])
        if group and len(parts) > 1:
            if n != core["n"]:
                parts[1] = re.sub(r"\d+(?:–\d+)?×", f"{n}×", parts[1], count=1)
                parts[1] = re.sub(r"(?<=\()(or|oder) (\d+)×", lambda m: f"{m[1]} {max(1, round(int(m[2]) * n / core['n']))}×", parts[1])
            if s and s != size:
                parts[1] = re.sub(r"(×)\d+(?= (min|km|m)\b)", lambda m: f"×{s / 1000 if m[2] == 'km' else s:g}", parts[1], count=1)
        elif s and s != size and len(parts) > 1:
            parts[1] = re.sub(r"^\d+(?:–\d+)?(?= (min|km|m)\b)", lambda m: f"{s / 1000 if m[1] == 'km' else s:g}", parts[1])
        if cool and c != cool["t"]:
            parts[-1] = re.sub(r"^\d+(?= min)", f"{c:g}", parts[-1]) if re.match(r"\d+ min", parts[-1]) else f"{c:g} min {parts[-1]}"
        return " · ".join(parts)

    return build(*best), edit


def _steady(blocks: list[dict[str, Any]], target: float, sport: str) -> tuple[list[dict[str, Any]], Callable[[str], str]]:
    """Mostly easy: the easy part takes the change. Only if it got too short, the fast part shrinks as well."""
    first, rest = dict(blocks[0]), [dict(b) for b in blocks[1:]]
    took = lambda: _measure(rest, sport)[0]
    small = lambda b: "of" in b and b["of"][0].get("t", 9) < 1                 # strides
    while target < _measure(blocks, sport)[0] and took() > .7 * target:
        b = max((b for b in rest if not small(b) and (b.get("n", 1) > 1 if "of" in b else b.get("m", 0) > 1000)),
                key=lambda b: _measure([b], sport)[0], default=None)
        if b is None:
            break
        b.update({"n": b["n"] - 1} if "of" in b else {"m": b["m"] - 1000})
    unit = "t" if "t" in first else "m"
    first[unit] = first[unit] * max(5.0, target - took()) / _measure([first], sport)[0]
    first[unit] = round(first[unit]) if unit == "t" else 100 * round(first[unit] / 100)

    def edit(text: str) -> str:
        for old, new in zip(blocks[1:], rest):
            if "of" in new and new["n"] != old["n"]:
                text = re.sub(r"\d+×(?=\d+ (?:km|min)\b)", f"{new['n']}×", text, count=1)
            elif new.get("m") != old.get("m"):
                text = re.sub(r"(last|letzten) \d+(?= km)", lambda m: f"{m[1]} {new['m'] / 1000:g}", text, count=1)
        return text

    return [first, *rest], edit


def _swim(det: Detail, now: float, target: float) -> Detail:
    text, metres = str(det["text"]), [float(x) for x in re.findall(r"\d+", str(det["dist"]))]
    total = sum(metres) / len(metres)
    sets = [[int(m[2] or m[1]), int(m[3])] for m in re.finditer(r"(\d+)(?:–(\d+))?×(\d+) m\b", text)]
    old, one = [n for n, _ in sets], re.search(r" · (\d+) m ", text)
    todo = total * (target * (OVER if target < now else 1) / now - 1)          # metres to add, or to leave out
    new_one, new = int(one[1]) if one and not sets else 0, total * target / now
    if sets:
        new = total
        for s in sorted(sets, key=lambda s: -s[0] * s[1]):                     # the main set first
            n = max(1, s[0] + (int(todo // s[1]) if todo < 0 else round(todo / s[1])))
            new, todo, s[0] = new + (n - s[0]) * s[1], todo - (n - s[0]) * s[1], n
            if todo >= 0 or target > now:
                break
    elif new_one:
        new = max(400, total + todo)
        new_one = max(100, 50 * int((new_one + todo if todo > 0 else min(new_one, new - 300)) // 50))

    def edit(t: str) -> str:
        count = iter(range(len(sets)))

        def put(m: re.Match[str]) -> str:
            i = next(count)
            return m[0] if sets[i][0] == old[i] else f"{sets[i][0]}×{m[3]} m"
        t = re.sub(r"(\d+)(?:–(\d+))?×(\d+) m\b", put, t)
        return re.sub(r"( · )\d+(?= m )", lambda m: f"{m[1]}{new_one}", t, count=1) if new_one else t

    return {**det, "dur": library.length(now * new / total), "dist": f"~{50 * round(new / 50)} m", "text": apply(edit, det["text"]), "fixed": True}


def _brick(det: Detail, now: float, target: float) -> Detail:
    ride, run = (int(re.search(p, str(det["text"]))[1]) for p in (r"^(\d+) min", r"run (\d+) min"))
    new_run = max(5, round(run * target / now))
    new_ride = max(10, 5 * int((target - 3 - new_run) // 5))

    def edit(t: str) -> str:
        t = re.sub(r"^\d+(?= min)", str(new_ride), t)
        t = re.sub(r"(run|sofort) \d+(?= min)", lambda m: f"{m[1]} {new_run}", t)
        return re.sub(r"(last|letzten) 20(?= min)", lambda m: f"{m[1]} 10", t) if new_ride < 40 else t

    share = iter((new_ride / ride, new_run / run))
    dist = apply(lambda t: re.sub(r"\d+(?:[.,]\d+)?", lambda m: str(max(1, round(float(m[0].replace(",", ".")) * f))) if (f := next(share, None)) else m[0], t), str(det["dist"]))
    return {**det, "dur": library.length(new_ride + new_run + 3), "dist": dist, "text": apply(edit, det["text"])}


def resize(det: Detail, sport: str, kind: str, title: str, factor: float, paces: dict[str, Any] | None, ftp: int | None) -> Detail:
    """The session at `factor` times its usual length. Strength stays as it is, it has a minimum length."""
    now = minutes(det.get("dur", ""))
    if abs(factor - 1) < .01 or not now or sport not in ("run", "bike", "swim") or kind in ("rest", "race"):
        return det
    target = now * factor
    if kind == "brick" and re.search(r"run \d+ min", str(det["text"])):
        return _brick(det, now, target)
    if sport == "swim":
        return _swim(det, now, target)
    session = {"sport": sport, "kind": kind, "title": str(title), "detail": det}
    steps = garmin_sync._steps_for_run(session, paces or {}) if sport == "run" else garmin_sync._steps_for_bike(session, ftp)
    old = det.get("blocks") or _blocks(steps, kind not in ("quality", "opener"))
    new, edit = (_around if old[0].get("r") in ("warm", "walk") else _steady)(old, target, sport)
    (before, km_before), (mins, km) = _measure(old, sport), _measure(new, sport)
    if sport == "bike":                                                        # keep the speed this person really rides
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", str(det.get("dist", "")))]
        km = (sum(nums) / len(nums) if nums else km_before) * mins / before
    return {**det, "dur": library.length(mins), "dist": f"~{max(1, round(km))} km", "text": apply(edit, det.get("text", "")), "blocks": new, "fixed": True}
