"""Optional: sleep, resting heart rate and HRV of the nights you wore the watch.

Off until it is switched on in the settings. It only shows numbers, the training plan does not use them.
Garmin also reports a resting heart rate for days without a night. That one is measured while you are
up and can be far too high, so only values that belong to a night are kept.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import db

WINDOW = 60           # the usual range comes from the nights of the last 60 days ...
ENOUGH = 14           # ... and needs at least this many of them
STEP = 28             # Garmin answers at most 28 days at once
METRICS = ("sleep", "pulse", "hrv")


def enabled() -> bool:
    return bool(db.get_setting("nights_on", False))


def load(api: Any, days: int | None = None) -> int:
    """Read the nights from Garmin. The first time a year, later the last days again (Garmin corrects them)."""
    today = dt.date.today()
    last = db.get_setting("nights_loaded")
    if days is None:
        days = (today - dt.date.fromisoformat(last)).days + 7 if last else 365
    start, rows = today - dt.timedelta(days=days), []
    while start <= today:
        end = min(today, start + dt.timedelta(days=STEP - 1))
        found = api.connectapi(f"/sleep-service/stats/sleep/daily/{start}/{end}") or {}
        for x in found.get("individualStats") or []:
            v = x.get("values") or {}
            if v.get("totalSleepTimeInSeconds"):
                rows.append((x["calendarDate"], round(v["totalSleepTimeInSeconds"] / 60),
                             v.get("restingHeartRate") or None, v.get("avgOvernightHrv") or None))
        start = end + dt.timedelta(days=1)
    db.set_nights(rows)
    db.set_setting("nights_loaded", today.isoformat())
    return len(rows)


def forget() -> None:
    db.delete_nights()
    db.set_setting("nights_loaded", None)


def _metric(points: list[tuple[dt.date, float]], today: dt.date) -> dict[str, Any]:
    """Every night with the average of its last 7 days and the usual range of the 60 days before it."""
    def around(day: dt.date) -> tuple[list[float], tuple[float, float] | None]:
        week = [v for d, v in points if 0 <= (day - d).days < 7]
        before = [v for d, v in points if 0 < (day - d).days <= WINDOW]
        if len(before) < ENOUGH:
            return week, None
        mean = sum(before) / len(before)
        sd = (sum((v - mean) ** 2 for v in before) / len(before)) ** .5
        return week, (round(mean - sd, 1), round(mean + sd, 1))

    rows = []
    for d, v in points:
        week, band = around(d)
        rows.append([d.isoformat(), v, round(sum(week) / len(week), 1) if len(week) >= 3 else None, *(band or (None, None))])
    week, band = around(today)
    return {"points": rows, "last": rows[-1][:2] if rows else None, "usual": band,
            "week": round(sum(week) / len(week), 1) if week else None, "week_nights": len(week),
            "recent": sum(0 < (today - d).days <= WINDOW for d, _ in points)}


def report() -> dict[str, Any]:
    stored = db.get_nights()
    if not enabled():
        return {"on": False, "stored": len(stored)}
    today = dt.date.today()
    out = {m: _metric([(dt.date.fromisoformat(n["date"]), n[m]) for n in stored if n[m]], today) for m in METRICS}
    return {"on": True, "stored": len(stored), "enough": ENOUGH, "window": WINDOW, **out,
            "today": next((n for n in stored if n["date"] == today.isoformat()), None)}
