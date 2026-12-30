"""The days after a race: rest first, then loosen up without running, then short easy sessions.

Decided day by day, so it also works in the middle of a week and when the next event is already planned.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import db
from .i18n import tr

# (sport, from this distance on, last day of rest, last day without running, last easy day). Triathlon counts its run.
RULES = [("run", 30, 3, 7, 14), ("run", 15, 2, 3, 7), ("run", 8, 1, 1, 3), ("run", 0, 1, 1, 2),
         ("tri", 40, 4, 10, 21), ("tri", 20, 3, 6, 14), ("tri", 8, 1, 2, 7), ("tri", 0, 1, 1, 4),
         ("bike", 100, 1, 1, 5), ("bike", 0, 1, 1, 2)]

REST = ("rest", "run", tr("Rest day / mobility"), "easy")
EASY = {"run": ("recovery", "run", tr("Recovery run"), "easy"), "bike": ("recovery", "bike", tr("Bike – recovery ride"), "easy"),
        "swim": ("easy", "swim", tr("Easy swim"), "easy")}


def limits(ev: dict[str, Any]) -> tuple[int, int, int]:
    km = ev.get("target_distance_km") or 0
    return next((r[2:] for r in RULES if r[0] == ev["sport"] and km >= r[1]), (1, 1, 2))


def weeks(ev: dict[str, Any]) -> int:
    """Whole easy weeks before a new training block begins."""
    return round(limits(ev)[2] / 7)


def after(day: dt.date, events: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], int] | None:
    """The race this day still belongs to, and how many days ago it was."""
    hits = [(ev, n) for ev in (db.get_events() if events is None else events)
            if 1 <= (n := (day - dt.date.fromisoformat(ev["date"])).days) <= limits(ev)[2]]
    return max(hits, key=lambda x: limits(x[0])[2] - x[1], default=None)


def rows(monday: dt.date, plan: dict[int, tuple], sessions: dict[str, int], draft: dict[str, Any] | None = None) -> dict[int, tuple]:
    """Weekday → session for race days and the days after a race. All other days are left out.
    `draft` = an event that is not saved yet."""
    events = db.get_events() + ([draft] if draft else [])
    race = {ev["date"]: ev for ev in events}
    out: dict[int, tuple] = {}
    for wd in range(7):
        day = monday + dt.timedelta(days=wd)
        if ev := race.get(day.isoformat()):
            out[wd] = ("race", "multi" if ev["sport"] == "tri" else ev["sport"], ev["name"], "hard")
            continue
        hit = after(day, events)
        if not hit:
            continue
        (rest, no_run, _), n = limits(hit[0]), hit[1]
        kind, sport = plan[wd][:2]
        other = "bike" if sessions.get("bike") else "swim" if sessions.get("swim") else None
        if n <= rest or (n > no_run and kind == "rest"):
            out[wd] = REST
        elif n <= no_run:                               # every other day, whatever the plan said
            out[wd] = EASY[other] if other and (n - rest) % 2 else REST
        elif sport == "strength":
            out[wd] = plan[wd]
        elif sport == "run" and out.get(wd - 1, REST)[:2] == ("recovery", "run"):      # no two runs in a row yet
            out[wd] = EASY[other] if other else REST
        else:
            out[wd] = EASY.get(sport, REST)
    return out


def week_info(monday: dt.date) -> dict[str, Any] | None:
    """For the line above a week that begins while a race is still in the legs."""
    hit = after(monday)
    if not hit:
        return None
    ev, n = hit
    rest, no_run, end = limits(ev)
    text = (tr("First rest, then loosen up on the bike or in the water. Running can wait.") if n <= no_run and no_run > rest
            else tr("Short and very easy. No intervals and no long sessions yet."))
    return {"name": ev["name"], "until": (dt.date.fromisoformat(ev["date"]) + dt.timedelta(days=end)).isoformat(), "text": text}


def stages(ev: dict[str, Any]) -> list[dict[str, Any]]:
    """The whole way back as a short list for the plan page."""
    race = dt.date.fromisoformat(ev["date"])
    rest, no_run, end = limits(ev)
    span = lambda a, b: {"from": (race + dt.timedelta(days=a)).isoformat(), "to": (race + dt.timedelta(days=b)).isoformat()}
    out = [{**span(1, rest), "title": tr("Rest"), "text": tr("No training. Sleep, eat well, go for a walk.")}]
    if no_run > rest:
        out.append({**span(rest + 1, no_run), "title": tr("Loosen up"),
                    "text": tr("Every other day about 45 min very easy on the bike or in the water. No running yet.")})
    if end > no_run:
        out.append({**span(no_run + 1, end), "title": tr("Easy again"),
                    "text": tr("Runs and rides of 30 to 45 min, very easy. No intervals, no long sessions, strength with light weights.")})
    out.append({**span(end + 1, end + 1), "to": None, "title": tr("Back to training"),
                "text": tr("The plan for your next event or your focus takes over. If your legs are still heavy, stay easy for a few more days.")})
    return out
