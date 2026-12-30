"""The race itself: is the goal realistic, and the plan for race day."""
from __future__ import annotations

import datetime as dt
from typing import Any

from . import analytics
from .i18n import DAY_NAMES, day as short_day, num, tr

RACE_NAME = {21.0975: tr("a half marathon"), 42.195: tr("a marathon")}


def race_prep(goal: dict[str, Any]) -> dict[str, Any] | None:
    """Race-day plan for a run race with goal time: even 5 km splits, gel
    timing, carb loading and race-week checklist (dates relative to the race)."""
    km, gt = goal.get("target_km") or 0, goal.get("goal_time_s")
    if goal.get("is_default") or goal.get("sport") != "run" or km < 15 or not gt:
        return None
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


def recommendation(goal: dict[str, Any], cfg: dict[str, Any]) -> dict[str, Any] | None:
    """Honest, data-driven verdict for a goal — separates FITNESS potential (from
    all historical best efforts) from TRAINING adequacy (the configured week).
    Every plan gets one. Levels: ok(realistic) / tight(ambitious) / risk(unrealistic)."""
    if goal.get("is_default"):
        return None
    hms = analytics._hms
    race = goal.get("target_km") or 0
    gt = goal.get("goal_time_s")
    days = goal.get("days_left") or 30
    weeks = max(1, days / 7)
    sessions = cfg.get("sessions") or {}
    runs, bikes = sessions.get("run", 0), sessions.get("bike", 0)
    hours = cfg.get("weekly_hours", 8)
    is_tri = goal.get("sport") == "tri"

    def _pred_for(projection):
        if not projection:
            return None
        return next((p["time_s"] for p in projection["predictions"]
                     if abs(p["distance_km"] - race) < 0.6), None)

    if is_tri:
        # a triathlon goal time is a FULL finisher time — compare against the
        # swim+bike+run+transition estimate, NOT a bare 10 km run split.
        tf = analytics.tri_finisher()
        m = next((p for p in tf.get("predictions", [])
                  if p.get("complete") and abs(p["run_km"] - race) < 0.6), None) if tf.get("available") else None
        pred = pred_trained = m["total_s"] if m else None
    else:
        efforts = analytics.best_efforts()
        pred = _pred_for(analytics._project(efforts))                       # today, endurance-limited
        pred_trained = _pred_for(analytics._project(efforts, assume_endurance=True))  # with long runs built
        pv = analytics.performance_vdot(efforts)
        if pred_trained and pv and race >= 5:        # Daniels equivalent = fully trained; never rosier
            pred_trained = max(pred_trained, round(analytics.vdot_race_time(pv, race)))

    reasons, actions, level = [], [], "ok"

    # ---- 1) goal time vs current fitness potential ----
    if gt and pred and race >= 5:
        gain = (pred - gt) / pred                    # fraction faster than potential
        feasible = min(0.10, 0.006 * weeks)          # ~0.6 %/week improvable, capped 10 %
        if gain <= 0:
            reasons.append(tr("Fitness: your goal {a} is slower than your best efforts so far suggest (~{b}).", a=hms(gt), b=hms(pred)))
        elif gain <= feasible * 0.6:
            reasons.append(tr("Fitness: {a} is ~{b:.0f}% faster than your best efforts so far suggest ({c}). In "
                              "{weeks:.0f} weeks that is realistic.", a=hms(gt), b=gain * 100, c=hms(pred), weeks=weeks))
        elif gain <= feasible:
            level = "tight"
            reasons.append(tr("Fitness: {a} is ~{b:.0f}% faster than your best efforts so far suggest ({c}). Ambitious, "
                              "but doable with regular training.", a=hms(gt), b=gain * 100, c=hms(pred)))
        elif gain <= feasible * 1.4:
            level = "tight"
            reasons.append(tr("Fitness: very ambitious. In {weeks:.0f} weeks you would have to get {a:.0f}% faster than "
                              "your best efforts so far ({b}).", weeks=weeks, a=gain * 100, b=hms(pred)))
        else:
            level = "risk"
            reasons.append(tr("Fitness: hardly possible in {weeks:.0f} weeks, {a} is {b:.0f}% faster than where you are "
                              "today. More realistic would be ~{c}.", weeks=weeks, a=hms(gt), b=gain * 100, c=hms(round(pred * (1 - feasible)))))
    elif pred and race >= 5:
        if is_tri:
            reasons.append(tr("Without a goal time: based on your data you would finish in ~{a} (flat bike course, 5 min "
                              "per transition).", a=hms(pred)))
        else:
            reasons.append(tr("Without a goal time: based on your data you could run ~{a} today ({b}/km).", a=hms(pred), b=analytics._fmt_pace(pred / race)))

    # ---- 1a) engine check: does Garmin's VO2max carry the goal pace? ----
    vo2 = None if is_tri else analytics._latest_vo2()
    if vo2 and race >= 5:
        engine = round(analytics.vdot_race_time(vo2, race))
        pv = analytics.performance_vdot(analytics.best_efforts())
        gap = (tr(" Your best times match a value of {a}, so there is still room in running economy and speed "
                  "endurance.", a=num(pv)) if pv and pv < vo2 - 1.5 else "")
        if gt:
            need = analytics.vdot_for_time(gt, race)
            if need <= vo2 - 2:
                reasons.append(tr("Engine: on paper {a} needs a VO₂max of ≈ {b}, Garmin puts you at {c}. That is enough (upper "
                                  "limit ~{d}). What you still need is endurance and volume.{gap}", a=hms(gt), b=num(need), c=num(vo2), d=hms(engine), gap=gap))
            elif need <= vo2:
                level = "tight" if level == "ok" else level
                reasons.append(tr("Engine: {a} needs a VO₂max of ≈ {b}, you have {c}. That leaves hardly any reserve, your "
                                  "endurance would have to be nearly perfect.{gap}", a=hms(gt), b=num(need), c=num(vo2), gap=gap))
            else:
                level = "risk"
                reasons.append(tr("Engine: {a} needs a VO₂max of ≈ {b}, you have {c}. Even with perfect endurance the upper "
                                  "limit is ~{d}.", a=hms(gt), b=num(need), c=num(vo2), d=hms(engine)))
        else:
            reasons.append(tr("Engine: on paper your VO₂max of {a} is good for ~{b} (upper limit with perfect "
                              "endurance).{gap}", a=num(vo2), b=hms(engine), gap=gap))

    # ---- 1b) projected race-day time: current fitness + the configured block ----
    # goes BEYOND today's number two ways: it credits the ENDURANCE the plan will
    # build (pred_trained, long runs the athlete lacks today) AND a modest,
    # conservative speed gain over the weeks — scaled down if the block is thin.
    if pred and pred_trained and race >= 5:
        _need = 4 if race >= 30 else 3 if race >= 18 else 2
        _minh = 7 if race >= 30 else 5 if race >= 18 else 4
        speed_gain = min(0.04, 0.0035 * weeks)       # ~0.35 %/week, capped 4 %
        qfac = 1.0
        runs_late = max(runs, int(cfg.get("run_ramp_to") or 0))   # the ramp counts
        if not is_tri and runs_late < _need:
            qfac *= 0.55                             # too few runs → much less gain
        elif not is_tri and runs < _need:
            qfac *= 0.85                             # ramp reaches it, but only later
        if hours < _minh:
            qfac *= 0.75
        projected = round(pred_trained * (1 - speed_gain * qfac))
        vo2 = None if is_tri else analytics._latest_vo2()
        if vo2:                                      # can't race faster than the engine allows
            projected = max(projected, round(analytics.vdot_race_time(vo2, race)))
        rr = f"{runs}→{runs_late}" if runs_late > runs else f"{runs}"
        block = (tr("{weeks:.0f} weeks with {rr} run / {bikes} bike sessions", weeks=weeks, rr=rr, bikes=bikes)
                 if is_tri else tr("{weeks:.0f} weeks with {rr} runs", weeks=weeks, rr=rr) + (f", {hours} h" if hours else ""))
        endur = tr(" (including the endurance from the long runs)") if pred_trained < pred - 30 else ""
        reasons.append(tr("Training goal: with the planned block ({block}), ~{a} would be possible on race day at "
                          "best{endur}. Your best efforts so far point to ~{b}.", block=block, a=hms(projected), endur=endur, b=hms(pred)))

    # ---- 2) training adequacy for the goal ----
    need_runs = 4 if race >= 30 else 3 if race >= 18 else 2
    ramp_to = int(cfg.get("run_ramp_to") or 0)
    if not is_tri and runs < need_runs:
        if ramp_to >= need_runs:
            reasons.append(tr("Runs: {runs}/week now, an increase to {ramp_to} is planned. That is enough for the goal.", runs=runs, ramp_to=ramp_to))
        else:
            level = "tight" if level == "ok" else level
            actions.append(tr("{runs} runs per week are not much for {a}. {need_runs} or more would be better, for example "
                              "by adding one from the build phase on.", runs=runs, a=RACE_NAME.get(race, f"{race:g} km"), need_runs=need_runs))
    min_hours = 7 if race >= 30 else 5 if race >= 18 else 4
    ambitious = bool(gt and pred and (pred - gt) / pred > (min(0.10, 0.006 * weeks) * 0.6))
    if ambitious and hours < min_hours:
        level = "tight" if level == "ok" else level
        actions.append(tr("{hours} h per week are tight for this goal time. {min_hours}–{a} h would be better.", hours=hours, min_hours=min_hours, a=min_hours + 3))
    if is_tri and (runs < 2 or bikes < 2):
        actions.append(tr("For a triathlon, at least 2 run and 2 bike sessions make sense (plus 1 brick)."))
    # capacity: only endurance/quality sessions need their own day. Kraft/Core
    # (strength) can piggyback on an easy day or be dropped — don't count it,
    # otherwise it would claim "X sessions on Y training days" for no reason.
    endurance = sum(v for k, v in sessions.items() if k != "strength")
    rest_days = max(1, int(cfg.get("rest_days", 1)))
    train_days = 7 - rest_days
    if endurance > train_days:
        actions.append(tr("{endurance} endurance sessions on {train_days} training days. That only works with two "
                          "sessions on one day or fewer rest days.", endurance=endurance, train_days=train_days))

    if not reasons and not actions:
        reasons.append(tr("The plan fits your current level."))
    verdict = {"ok": tr("Realistic"), "tight": tr("Ambitious"), "risk": tr("Unrealistic")}[level]
    return {"level": level, "verdict": verdict, "reasons": reasons, "actions": actions}
