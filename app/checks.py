"""Weak points of a plan, told once on the plan page. They inform, nothing is changed: how much you train is your decision."""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import db, recovery
from .i18n import join, num, tr

RACE_NAME = {21.0975: tr("a half marathon"), 42.195: tr("a marathon")}
SPORT = {"run": tr("running"), "bike": tr("cycling"), "swim": tr("swimming")}


def runs_needed(race: float) -> int:
    return 4 if race >= 30 else 3 if race >= 18 else 2


def _weeks_needed(sport: str, race: float) -> int:
    if sport == "tri":
        return 20 if race >= 30 else 14 if race >= 18 else 8 if race >= 8 else 6
    if sport == "bike":
        return 12 if race >= 100 else 8
    return 12 if race >= 30 else 8 if race >= 15 else 6 if race >= 8 else 4


def average_hours(weeks: list[dict[str, Any]]) -> float:
    """Hours of a normal week in the second half of the build-up."""
    hours = [w["hours"] for w in weeks if w["phase"] in ("Build", "Peak") and not w["recovery"]] or [w["hours"] for w in weeks if not w["is_race_week"]]
    return round(sum(hours) / len(hours), 1) if hours else 0.0


def _run_share(weeks: list[dict[str, Any]], km) -> int:
    """Share of the long run in the running km of a normal week, in percent."""
    shares = []
    for w in weeks:
        runs = [(x["kind"], km(x["dist"])) for x in w["sessions_list"] if x["sport"] == "run" and x["kind"] not in ("rest", "race")]
        long, total = sum(k for kind, k in runs if kind == "long"), sum(k for _, k in runs)
        if long and w["phase"] in ("Build", "Peak"):
            shares.append(long / total)
    return round(100 * sum(shares) / len(shares)) if shares else 0


def plan_checks(ev: dict[str, Any], cfg: dict[str, Any], weeks: list[dict[str, Any]], km, guessed: bool, ambitious: bool) -> list[dict[str, Any]]:
    """[{id, text}], most important first. `km` reads the kilometres of a session."""
    out: list[dict[str, Any]] = []
    add = lambda key, text: out.append({"id": key, "text": text})
    s, sport, race = cfg.get("sessions") or {}, ev["sport"], ev["target_distance_km"]
    runs = s.get("run", 0)
    later = max(runs, int(cfg.get("run_ramp_to") or 0))
    hours, share = average_hours(weeks), _run_share(weeks, km)
    name = RACE_NAME.get(race, f"{race:g} km")

    lacking = [x for x in (("run", "bike", "swim") if sport == "tri" else (sport,)) if not (later if x == "run" else s.get(x))]
    if lacking:
        add("missing", tr("Your week has no {sports}, although the event needs it.", sports=join(", ", [SPORT[x] for x in lacking])))
    if sport == "run" and 0 < later < runs_needed(race):
        text = tr("{runs} runs per week are not much for {a}. {n} or more spread the load better.", runs=later, a=name, n=runs_needed(race))
        add("runs", text + (tr(" The long run alone makes up about {share} % of your kilometres.", share=share) if share >= 45 else ""))
    elif sport == "run" and share >= 50:
        add("share", tr("The long run makes up about {share} % of your kilometres. Another short easy run would spread the load better.", share=share))
    if sport == "tri" and not lacking and (runs < 2 or s.get("bike", 0) < 2):
        add("tri", tr("For a triathlon, at least 2 run and 2 bike sessions make sense (plus 1 brick)."))

    if guessed and sport != "bike":
        add("paces", tr("The app does not know a fast run of 5 km or more yet, so the paces are a rough guess. They get better with your first hard run."))
    today = dt.date.today()
    lately = [a for a in db.get_activities("run", since=(today - dt.timedelta(days=42)).isoformat())]
    if runs >= 3 and lately and len(lately) / 6 <= runs - 1.5 and weeks and weeks[0]["date"] >= (today - dt.timedelta(days=28)).isoformat():
        add("jump", tr("Lately you ran about {a} times a week, the plan starts with {runs} runs. Starting with fewer and adding one later "
                       "(“More runs from”) is easier on the legs.", a=num(len(lately) / 6), runs=runs))

    if len(weeks) < _weeks_needed(sport, race):
        add("time", tr("{n} weeks are short for {a}. {need} or more would be better.", n=len(weeks), a=name if sport == "run" else tr("this event"), need=_weeks_needed(sport, race)))
    best = max((w["long"]["km"] for w in weeks if w["long"] and w["long"]["sport"] == "run"), default=0)
    wanted = 28 if race >= 30 else 16 if race >= 18 else 0
    if sport == "run" and 0 < best < wanted:
        add("long", tr("The longest run before the race will be {best} km, {wanted} or more would be better. It cannot grow faster, because it "
                       "builds on what you ran lately.", best=best, wanted=wanted))

    days = 7 - max(1, int(cfg.get("rest_days", 1)))
    endurance = sum(v for k, v in s.items() if k != "strength")
    if endurance > days:
        add("days", tr("{endurance} endurance sessions do not fit on {days} training days, so some are left out. One rest day less or fewer "
                       "sessions solve it.", endurance=endurance, days=days))
    want = cfg.get("weekly_hours") or 0
    least = 7 if race >= 30 else 5 if race >= 18 else 4
    if ambitious and hours < least:
        add("hours", tr("Your week adds up to about {hours} h. For this goal time {least} to {most} h would be better.", hours=num(hours), least=least, most=least + 3))
    elif want and hours and (want >= hours * 1.4 or want <= hours * .75):
        add("budget", tr("You set {want} h per week, the sessions add up to about {hours} h. The number of sessions decides, so change it if you want "
                         "more or less.", want=num(want), hours=num(hours)))
    if not s.get("strength"):
        add("strength", tr("There is no strength training in your week. One session makes your stride more economical."))

    race_day = dt.date.fromisoformat(ev["date"])
    for other in db.get_events():
        gap = (race_day - dt.date.fromisoformat(other["date"])).days
        if other["id"] != ev["id"] and 0 < gap <= recovery.limits(other)[2] + 14:
            add("close", tr("“{name}” is only {gap} days before. You will still be recovering or have hardly any time to train.", name=other["name"], gap=gap))
            break
    return out
