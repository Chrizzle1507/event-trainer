"""The plan for race day."""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import analytics, coach, outlook
from .i18n import DAY_NAMES, day as short_day, tr


def race_prep(goal: dict[str, Any]) -> dict[str, Any] | None:
    """Race-day plan. A run with a goal time that fits: even splits, gels, carb loading and a checklist (dates
    relative to the race). Everybody else gets the sheet from outlook.py."""
    km, gt = goal.get("target_km") or 0, goal.get("goal_time_s")
    if goal.get("is_default"):
        return None
    plan = coach.season(goal)
    if plan.get("error"):
        return None
    if goal.get("sport") != "run" or km < 15 or not gt or outlook.verdict(plan)["level"] in ("risk", "early"):
        return outlook.race_day(goal, plan)
    hms, f = analytics._hms, analytics._fmt_pace
    pace = gt / km
    marks = [m for m in range(5, int(km), 5)] + [km]
    splits = [{"km": m, "time": hms(round(pace * m))} for m in marks]
    half = km / 2
    # gels: first after ~35 min, then every ~30 min; none in the last ~15 min
    gels, t = [], 35 * 60
    while t < gt - 15 * 60:
        gels.append({"min": round(t / 60), "km": round(t / pace, 1)})
        t += 30 * 60
    race = dt.date.fromisoformat(goal["date"])
    day = lambda n: short_day(race - dt.timedelta(days=n))
    wd = lambda n: DAY_NAMES[(race - dt.timedelta(days=n)).weekday()]
    long_race = km >= 30
    return {
        "goal": hms(gt), "pace": f(pace) + " /km", "half": hms(round(pace * half)),
        "splits": splits,
        "pacing": (tr("Even {a}/km. Run the first 2–3 km 5 s/km slower on purpose (crowds, pulse), half marathon "
                      "mark at ~{b}. Up to km 30 it may feel too easy.", a=f(pace), b=hms(round(pace * half))) if long_race else
                   tr("Even {a}/km, first 2 km under control, speed up from halfway if you can.", a=f(pace))),
        "gels": gels if long_race else [],
        "fueling": (tr("Aim for 60–90 g of carbs per hour: one gel (~25–30 g) at the times below, plus a few sips "
                       "of water at every station. Only use gels you have tested in training.")
                    if long_race else tr("One gel ~15 min before the start is enough for this distance; on the way, drink water when "
                                         "thirsty.")),
        "loading": ([{"when": wd(2) + " " + day(2) + " + " + wd(1) + " " + day(1),
                      "what": tr("Carb loading: 8–10 g of carbs per kg of body weight (at 70 kg ≈ 600–700 g): rice, pasta, "
                                 "bread, juice. Little fibre and fat, drink as usual.")}]
                    if long_race else []) + [
            {"when": tr("Race day {a} {b}", a=wd(0), b=day(0)),
             "what": tr("Breakfast 3 h before the start: 2–3 g carbs/kg (e.g. white bread with honey, a banana). One "
                        "gel and a sip of water 15 min before the start.")},
        ],
        "checklist": [
            tr("{a} {b}: short run in race kit and race shoes, test one gel.", a=wd(7), b=day(7)),
            tr("{a} {b}: check race number, travel, start block and weather.", a=wd(3), b=day(3)),
            tr("{a} {b}: 15–20 min easy with 3–4 strides, lay out your kit, early to bed.", a=wd(1), b=day(1)),
            tr("On race day, only use shoes, food and gels you know from training."),
        ],
    }
