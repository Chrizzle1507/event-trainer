"""Optional: sleep, resting heart rate and HRV of the nights you wore the watch.

Off until it is switched on in the settings. It only shows numbers. Advice for the day is a second switch, see readiness.py.
Garmin also reports a resting heart rate for days without a night. That one is measured while you are
up and can be far too high, so only values that belong to a night are kept.
"""
from __future__ import annotations

import datetime as dt
from statistics import mean, median
from typing import Any

from . import db
from .i18n import join, tr

WINDOW = 60           # the usual range comes from the nights of the last 60 days ...
ENOUGH = 14           # ... and needs at least this many of them
STEP = 28             # Garmin answers at most 28 days at once
METRICS = ("sleep", "pulse", "hrv")
BEATS = 5             # resting heart rate so much above your own normal value stands out
NORMAL = 20           # the normal value is the middle of the last 20 nights ...
KNOWN = 10            # ... and needs at least this many of them
SHORT = 300           # minutes of sleep, less is a short night
HRV_NIGHTS = 4        # one night says little about the HRV, only the average of a week with this many nights counts
Night = dict[str, Any]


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


def _normal(stored: list[Night], day: dt.date, metric: str) -> float | None:
    """The value you usually have, from the nights before this day. None = too few nights to know."""
    first = (day - dt.timedelta(days=365)).isoformat()
    before = [n[metric] for n in stored if first <= n["date"] < day.isoformat() and n[metric]][-NORMAL:]
    return median(before) if len(before) >= KNOWN else None


def beats(stored: list[Night], day: dt.date) -> int | None:
    """Beats above the normal value in the night to this day. None = no night, or too few to know."""
    own, usual = next((n["pulse"] for n in stored if n["date"] == day.isoformat()), None), _normal(stored, day, "pulse")
    return round(own - usual) if own and usual else None


def hrv_week(stored: list[Night], today: dt.date) -> str | None:
    """The HRV of the last 7 days against the usual range: low, ok or high. None = too few nights to say."""
    hrv = _metric([(dt.date.fromisoformat(n["date"]), n["hrv"]) for n in stored if n["hrv"]], today)
    if not hrv["usual"] or hrv["week_nights"] < HRV_NIGHTS:
        return None
    mid = median(n["hrv"] for n in stored if n["hrv"] and 0 <= (today - dt.date.fromisoformat(n["date"])).days < 7)
    lo, hi = hrv["usual"]                                       # average and middle, so that a single odd night is not enough
    return "low" if max(hrv["week"], mid) < lo else "high" if min(hrv["week"], mid) > hi else "ok"


def _hours(minutes: float) -> str:
    return f"{round(minutes) // 60}:{round(minutes) % 60:02d}"


def _say_sleep(stored: list[Night], today: dt.date) -> list[str]:
    near = [n["sleep"] for n in stored if 0 <= (today - dt.date.fromisoformat(n["date"])).days < 28]
    out = []
    if stored[-1]["date"] == today.isoformat() and stored[-1]["sleep"] < SHORT:
        out.append(tr("Last night was very short. Long and hard sessions will feel harder today, above all in the afternoon and evening."))
    if len(near) < 3:
        return out + [tr("There are too few nights from the last 4 weeks to say more about your sleep.")]
    avg = mean(near)
    x = {"h": _hours(avg), "n": len(near)}
    return out + [tr("You slept {h} hours on average in the {n} measured nights of the last 4 weeks. That is enough for most adults.", **x) if avg >= 420 else
                  tr("You slept {h} hours on average in the {n} measured nights of the last 4 weeks. That is a little short, most adults need at least 7.", **x) if avg >= 360 else
                  tr("You slept {h} hours on average in the {n} measured nights of the last 4 weeks. That is clearly too little. More sleep would help your training more than another session.", **x)]


def _say_pulse(stored: list[Night], today: dt.date) -> list[str]:
    rows = [n for n in stored if n["pulse"]]
    day = dt.date.fromisoformat(rows[-1]["date"])
    usual, over, out = _normal(stored, day, "pulse"), beats(stored, day), []
    if over is None:
        return [tr("After {n} nights the app knows what is normal for you and can judge the value.", n=KNOWN)]
    x = {"v": round(rows[-1]["pulse"]), "u": round(usual), "n": abs(over)}
    if over >= BEATS:
        out.append(tr("With {v} beats it was {n} higher than usual in the last measured night. Common reasons are hard training, little sleep, alcohol, heat or an infection that is starting. "
                      "One night does not matter. If it stays high for several days, take it easy.", **x))
    elif over <= -BEATS:
        out.append(tr("With {v} beats it was {n} lower than usual in the last measured night. That is usually nothing to worry about and often a sign that you are rested.", **x))
    else:
        out.append(tr("With {v} beats it was normal for you in the last measured night, you usually have about {u}. A few beats more or less mean nothing.", **x))
    ago = lambda a, b: [n["pulse"] for n in rows if a <= (today - dt.date.fromisoformat(n["date"])).days < b]
    new, old = ago(0, 90), ago(180, 365)
    if len(new) >= 8 and len(old) >= 8 and abs(median(new) - median(old)) >= 2:
        x = {"a": round(median(old)), "b": round(median(new))}
        out.append(tr("Over the last year it has fallen from about {a} to {b}. That is typical when endurance grows.", **x) if x["b"] < x["a"] else
                   tr("Over the last year it has risen from about {a} to {b}. That can come from less training, more stress or other nights than back then.", **x))
    return out


def _hrv_hint(stored: list[Night], today: dt.date) -> dict[str, int] | None:
    """The few nights of this week next to the normal value, as long as a real judgement is not possible."""
    week = [n["hrv"] for n in stored if n["hrv"] and 0 <= (today - dt.date.fromisoformat(n["date"])).days < 7]
    usual = _normal(stored, today - dt.timedelta(days=6), "hrv")
    return {"v": round(mean(week)), "u": round(usual)} if week and usual and not hrv_week(stored, today) else None


def _say_hrv(stored: list[Night], today: dt.date) -> list[str]:
    rows = [n for n in stored if n["hrv"]]
    week = [n["hrv"] for n in rows if 0 <= (today - dt.date.fromisoformat(n["date"])).days < 7]
    level = hrv_week(stored, today)
    if level:
        return [{"low": tr("This week your HRV is below your usual range. Your body is under more strain than usual, for example from hard training, stress, little sleep, alcohol or an infection. "
                           "A few easy days usually bring it back."),
                 "ok": tr("This week your HRV is in your usual range. Your body copes well with your training."),
                 "high": tr("This week your HRV is above your usual range. Mostly that means that you are well rested.")}[level]]
    out = [tr("For a judgement the app needs at least {a} nights in a week and {b} in two months. Nights so far: {n} in the last 7 days, {m} in the last two months.", a=HRV_NIGHTS, b=ENOUGH, n=len(week),
              m=sum(0 < (today - dt.date.fromisoformat(n["date"])).days <= WINDOW for n in rows))]
    if x := _hrv_hint(stored, today):
        out.append(tr("Over the last 7 days it is {v} ms on average, you usually have about {u}. That is lower, but with so few nights it is only a hint.", **x) if x["v"] < .9 * x["u"] else
                   tr("Over the last 7 days it is {v} ms on average, you usually have about {u}. Nothing stands out.", **x) if x["v"] <= 1.1 * x["u"] else
                   tr("Over the last 7 days it is {v} ms on average, you usually have about {u}. That is higher, but with so few nights it says little.", **x))
    return out


def _sum_up(stored: list[Night], today: dt.date) -> str:
    """The three values together, in one sentence."""
    last = dt.date.fromisoformat(stored[-1]["date"])
    if (today - last).days > 1:
        return tr("The last night with the watch on was {n} days ago, so the values say nothing about today.", n=(today - last).days)
    odd = [name for name, on in ((tr("your resting heart rate"), (beats(stored, last) or 0) >= BEATS), (tr("your sleep"), stored[-1]["sleep"] < SHORT),
                                 (tr("your HRV"), hrv_week(stored, today) == "low")) if on]
    if not odd and (x := _hrv_hint(stored, today)) and x["v"] < .9 * x["u"]:
        return tr("Your resting heart rate and your sleep are fine. Your HRV is a little low, with so few nights that is only a hint. You can train as planned.")
    if not odd:
        return tr("Nothing stands out. Judging by your nights you can train as planned.")
    if len(odd) == 1:
        return tr("Only {a} stands out. That is no reason to worry, see how you feel during the warm-up.", a=odd[0])
    return tr("Several values stand out: {a}. Your body needs rest, an easy day would be good.", a=join(", ", odd))


def words(stored: list[Night], today: dt.date) -> dict[str, Any]:
    """What the numbers mean. Has nothing to do with the advice for the plan, it is there for everybody who sees the page."""
    say = {"sleep": _say_sleep, "pulse": _say_pulse, "hrv": _say_hrv}
    return {"sum": _sum_up(stored, today) if stored else None, **{m: say[m](stored, today) if any(n[m] for n in stored) else [] for m in METRICS}}


def report() -> dict[str, Any]:
    stored = db.get_nights()
    if not enabled():
        return {"on": False, "stored": len(stored)}
    today = dt.date.today()
    out = {m: _metric([(dt.date.fromisoformat(n["date"]), n[m]) for n in stored if n[m]], today) for m in METRICS}
    return {"on": True, "stored": len(stored), "enough": ENOUGH, "window": WINDOW, **out, "says": words(stored, today),
            "today": next((n for n in stored if n["date"] == today.isoformat()), None)}
