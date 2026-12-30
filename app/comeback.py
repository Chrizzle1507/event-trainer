"""What you really trained decides how fast the plan may go on: the long session grows step by step,
and after a break the hard sessions wait.

Long run: at most about 10 % more than the longest one of the last 30 days (Frandsen et al. 2025, BJSM).
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import db
from .i18n import day as short_day, tr

BREAK = 14                                              # days without training that count as a break
GROWTH = {"run": (1.10, 1.0), "bike": (1.25, 10.0)}     # the long session may grow by this factor, at least by so many km
FIRST = {"run": 8, "bike": 40}                          # the first long one when nothing recent is known
BIKE_KMH = 28                                           # indoor rides often have no distance

Days = list[tuple[dt.date, float]]


def history() -> dict[str, Days]:
    """Date and km of every run and ride, and of all endurance training together ("any"), oldest first."""
    out: dict[str, Days] = {"run": [], "bike": [], "any": []}
    today = dt.date.today()
    for a in reversed(db.get_activities(None)):
        sport, hours, km = a["sport"], (a.get("duration_s") or 0) / 3600, (a.get("distance_m") or 0) / 1000
        day = dt.date.fromisoformat(a["start_time"][:10])
        if day > today or hours < .2 or sport not in ("run", "bike", "swim", "multi"):
            continue
        out["any"].append((day, km))
        if sport in ("run", "bike"):
            out[sport].append((day, max(km, hours * BIKE_KMH) if sport == "bike" else km))
    return out


def easy_until(days: Days, monday: dt.date) -> tuple[int, dt.date] | None:
    """(length of the break, day from which hard sessions are fine again) if the week of `monday` is still an easy one.
    One easy week after two weeks off, two after four, three after eight."""
    today = dt.date.today()
    this_monday = today - dt.timedelta(days=today.weekday())
    seen = [d for d, _ in days if d < monday]
    if not seen:
        return None
    if monday <= this_monday:                           # the same answer all week long
        seen.append(monday)
    elif seen[-1] < this_monday:                        # coming weeks: you start again this week
        seen.append(today)
    for before, back in reversed(list(zip(seen, seen[1:]))):
        off = (back - before).days
        if off >= BREAK:
            end = back + dt.timedelta(weeks=1 if off < 28 else 2 if off < 56 else 3)
            end += dt.timedelta(days=-end.weekday() % 7)
            return (off, end) if end > monday else None
    return None


def easy_sports(hist: dict[str, Days], monday: dt.date) -> dict[str, tuple[int, dt.date]]:
    """Sports without hard sessions in that week. Legs forget running even if you kept cycling, the bike only needs any training."""
    found = {"run": easy_until(hist["run"], monday), "bike": easy_until(hist["any"], monday)}
    return {s: x for s, x in found.items() if x}


def longest(days: Days, monday: dt.date, back: int = 30) -> float:
    return max((km for d, km in days if monday - dt.timedelta(days=back) <= d < monday), default=0.0)


def long_limit(sport: str, days: Days, ahead: Days, monday: dt.date, easy: bool) -> float | None:
    """The longest session that is sensible in the week of `monday`. `ahead` holds the long ones planned
    before it. None = nothing is known about this sport yet."""
    if not days:
        return None
    known = longest(days + ahead, monday)
    restart = longest(days, monday, 120) * .5 or FIRST[sport]
    if not known:
        return restart
    factor, step = GROWTH[sport]
    return max(known * .7, restart) if easy else max(known * factor, known + step, restart)


def text(easy: dict[str, tuple[int, dt.date]]) -> str | None:
    if "bike" in easy:
        off, end = easy["bike"]
        return tr("You had a break of {days} days, so training starts again easy. Hard sessions come back on {date}.", days=off, date=short_day(end))
    if "run" in easy:
        off, end = easy["run"]
        return tr("You did not run for {days} days, so running starts again easy. Hard runs come back on {date}.", days=off, date=short_day(end))
    return None
