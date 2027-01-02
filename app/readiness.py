"""Optional: an easier day when the last nights say that you need it.

Off until it is switched on in the settings, and only together with the recovery data (nights.py). The app only offers a
change, nothing happens without a click. A session never gets harder because of a good night, a day without a measured
night changes nothing, and there is one change a week at most. Only a pulse that stays high may ask for rest again.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import db, nights
from .i18n import canon, tr
from .resize import minutes
from .workouts import _size

STREAK = 3            # nights in a row with a high pulse
LONG = .75            # a long run or ride is cut to this
HARD = ("quality", "opener", "brick")
DAYS = [tr("Monday"), tr("Tuesday"), tr("Wednesday"), tr("Thursday"), tr("Friday"), tr("Saturday"), tr("Sunday")]


def switched_on() -> bool:
    return bool(db.get_setting("nights_adapt", False))


def active() -> bool:
    return nights.enabled() and switched_on()


def signals(stored: list[nights.Night], today: dt.date) -> dict[str, Any]:
    """What stands out after last night: {"pulse": beats, "sleep": minutes, "hrv": True, "streak": True}, empty = nothing."""
    night = next((n for n in stored if n["date"] == today.isoformat()), None)
    if not night:
        return {}
    out: dict[str, Any] = {}
    last = [nights.beats(stored, today - dt.timedelta(days=i)) for i in range(STREAK)]
    if (last[0] or 0) >= nights.BEATS:
        out["pulse"] = last[0]
        if all((x or 0) >= nights.BEATS for x in last):
            out["streak"] = True
    if night["sleep"] < nights.SHORT:
        out["sleep"] = night["sleep"]
    if nights.hrv_week(stored, today) == "low":
        out["hrv"] = True
    return out


def status() -> dict[str, Any]:
    """For the settings: what can be judged so far."""
    stored, today = db.get_nights(), dt.date.today()
    year = (today - dt.timedelta(days=365)).isoformat()
    return {"on": switched_on(), "pulse": sum(1 for n in stored if n["date"] >= year and n["pulse"]) >= nights.KNOWN,
            "hrv": nights.hrv_week(stored, today) is not None, "known": nights.KNOWN, "hrv_nights": nights.HRV_NIGHTS}


def _change(monday: str) -> dict[str, Any] | None:
    """The change of this week, if there was one."""
    c = db.get_setting("recovery_change")
    return c if c and c["week"] == monday else None


def dropped(monday: str) -> int:
    """Hard sessions that were left out this week on the app's advice, so that it does not complain about them."""
    return int((_change(monday) or {}).get("dropped") or 0)


def _spot(week: list[dict[str, Any]], after: list[dict[str, Any]], today: dict[str, Any], spare: dict[str, Any]) -> dict[str, Any] | None:
    """A day later this week that can take today's hard session: no hard or long day next to it, and enough time.
    An easy day if there is one, else a rest day, which then is today."""
    row, need, found = week + after[:1], minutes(today["detail"].get("dur", "")), []
    for i in range(today["weekday"] + 1, len(week)):
        d, near = row[i], row[i - 1:i] + row[i + 1:i + 2]
        if d["kind"] not in ("easy", "endurance", "rest") or d["edited"] or any(x["kind"] in (*HARD, "long", "race") for x in near if x is not today):
            continue
        room = spare.get(str(i))
        if room == 0 or room and need > room * 1.1:
            continue
        heavy = near[0]["sport"] == "strength" and near[0]["kind"] != "rest"
        found.append((d["kind"] == "rest", i == today["weekday"] + 1, heavy, i))         # not tomorrow and not right after strength if there is a choice
    return row[min(found)[-1]] if found else None


def _why(sig: dict[str, Any]) -> list[str]:
    out = []
    if "streak" in sig:
        out.append(tr("Your resting heart rate has been clearly higher than usual for {n} nights.", n=STREAK))
    elif "pulse" in sig:
        out.append(tr("Your resting heart rate was {n} beats higher than usual last night.", n=sig["pulse"]))
    if "sleep" in sig:
        out.append(tr("You slept only {h} hours.", h=f"{sig['sleep'] // 60}:{sig['sleep'] % 60:02d}"))
    if "hrv" in sig:
        out.append(tr("Your HRV has been lower than usual over the last 7 days."))
    return out


def advice(week: list[dict[str, Any]], after: list[dict[str, Any]], spare: dict[str, Any], off: bool) -> dict[str, Any] | None:
    """What the start page says about today. state: ask = how do you feel, offer = a change you can accept, info = only a
    hint, done = changed today. off = race week or the days after a race, where the plan stands above everything."""
    day = next((d for d in week if d["is_today"]), None)
    if not active() or off or not day or day["done"]:
        return None
    today, monday = dt.date.today(), week[0]["date"]
    change = _change(monday)
    if change and change["day"] == day["date"]:
        return {"state": "done", "why": [], "text": _done(change)}
    if day["kind"] in ("rest", "race"):
        return None
    sig, said = signals(db.get_nights(), today), db.get_setting("recovery_said") or {}
    said = said.get("is") if said.get("day") == day["date"] else None
    if not sig or said in ("fine", "keep"):
        return None
    say = lambda state, text, **more: {"state": state, "why": _why(sig), "text": text, **more}
    if "streak" in sig:
        return say("offer", tr("Take a rest day until it is back to normal. If you feel ill, do not train, and see a doctor if it does not get better."), how="rest",
                   changes=[_row(day["date"], "run", "rest", tr("Rest day / mobility"))], dropped=int(day["kind"] in (*HARD, "long")))
    if day["kind"] not in (*HARD, "long"):
        big = day["sport"] == "strength" and _size(day["title"]) == "big"
        return say("info", tr("You can do your strength session, but take less weight today.") if big else tr("Today's session is easy anyway, that fits. Keep it really easy."))
    if change:
        return say("info", tr("You have already had an easier day this week, so the plan stays as it is. Listen to your legs."))
    strong = len(sig) >= 2
    if not strong and said != "bad":
        return say("ask", tr("How do you feel?"))
    if day["kind"] == "long":
        return say("offer", tr("Make the long session a quarter shorter today."), how="short", dropped=0,
                   changes=[_row(day["date"], day["sport"], "long", day["title"], day["intensity"], LONG)])
    to = _spot(week, after, day, spare)
    swap = to or {"sport": "bike" if day["sport"] == "bike" else "run"}
    easy = (_row(day["date"], swap["sport"], to["kind"], to["title"]) if to and (to["sport"] != "run" or to["kind"] == "rest") else
            _row(day["date"], "run", "easy", tr("Easy run")) if swap["sport"] == "run" else _row(day["date"], "bike", "endurance", tr("Bike – endurance (zone 2)")))
    if not to:
        return say("offer", tr("Take it easy today and leave the hard session out. There is no good day left for it this week."), how="easy", changes=[easy], dropped=1)
    text = tr("Rest today and do “{title}” on {day}.", title=day["title"], day=DAYS[to["weekday"]]) if to["kind"] == "rest" else tr("Take it easy today and do “{title}” on {day}.", title=day["title"], day=DAYS[to["weekday"]])
    return say("offer", text, how="moved", dropped=0,
               changes=[easy, _row(to["date"], day["sport"], day["kind"], day["title"], day["intensity"])], to=DAYS[to["weekday"]], title=day["title"])


def _row(date: str, sport: str, kind: str, title: str, intensity: str = "easy", scale: float = 1.0) -> dict[str, Any]:
    return {"date": date, "sport": sport, "kind": kind, "title": title, "intensity": intensity, "scale": scale}


def _done(c: dict[str, Any]) -> str:
    if c["how"] == "moved":
        return tr("Today is easier because of your recovery. “{title}” is on {day} now.", title=canon(c["title"]), day=canon(c["to"]))
    return {"rest": tr("Today is a rest day because of your recovery."), "short": tr("Today is shorter because of your recovery."),
            "easy": tr("Today is easier because of your recovery.")}[c["how"]]


def accept(offer: dict[str, Any], monday: str) -> None:
    """Write the offered change into the plan. What was there before is kept for the way back."""
    days = [x["date"] for x in offer["changes"]]
    before = {d: o for d, o in db.get_overrides(min(days), max(days)).items() if d in days}
    for x in offer["changes"]:
        db.set_override(x["date"], x["sport"], x["kind"], str(x["title"]), x["intensity"], x["scale"])
    db.set_setting("recovery_change", {"week": monday, "day": days[0], "how": offer["how"], "dropped": offer["dropped"], "before": {d: before.get(d) for d in days},
                                       "to": str(offer.get("to") or ""), "title": str(offer.get("title") or "")})


def undo() -> None:
    """Back to the plan as it was before today's change."""
    c = db.get_setting("recovery_change")
    if c and c["day"] == dt.date.today().isoformat():
        db.restore_overrides(c["before"])
        db.set_setting("recovery_change", None)
        said("keep")


def said(what: str) -> None:
    db.set_setting("recovery_said", {"day": dt.date.today().isoformat(), "is": what})
