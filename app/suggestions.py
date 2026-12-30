"""Daily training suggestion + 7-day outlook.

Reads recent activities to adapt today's recommendation (skip / go easy after a
hard or long day; add a key session after rest). Uses the nearest upcoming event
as the goal. Without one the plan follows a focus, see focus.py.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from . import analytics, checks, comeback, db, focus, garmin_sync, planner, recovery
from .i18n import DAY_NAMES, apply, join, num, tr
from .race import race_prep, recommendation
from .workouts import BIG_MIN, _bike_workout, _prescription, _run_workout, _scale_detail, _size

SPORT_NAME = {"run": tr("Running"), "bike": tr("Cycling"), "swim": tr("Swimming"), "strength": tr("Strength"), "other": tr("Other")}
TYPE_NAME = {"yoga": "Yoga", "hiit": "HIIT", "hiking": tr("Hiking"), "indoor_cardio": "Cardio", "elliptical": tr("Elliptical")}


def _fmt_dur(s: float | None) -> str:
    m = int((s or 0) / 60)
    return f"{m} min" if m < 60 else f"{m // 60}:{m % 60:02d} h"


def _dur_minutes(s: str) -> float:
    """Estimate minutes from a dur string: '~75 min'→75, '~1.5 h'→90,
    '60–90 min'→75 (midpoint), '2–3 h'→150."""
    nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", s or "")]
    if not nums:
        return 0.0
    val = sum(nums) / len(nums)
    return val * 60 if "h" in (s or "") else val


def scale_for_target(sport: str, kind: str, title: str, target_min: float) -> float:
    """Factor that brings a session to ~target_min (never lengthens; floored at 0.3)."""
    ctx = {"paces": _run_paces(), "long_km": None, "ftp": analytics.estimate_ftp()}
    base = _dur_minutes(_prescription(sport, kind, title, ctx).get("dur", ""))
    if base <= 0:
        return 1.0
    return round(max(0.3, min(1.0, target_min / base)), 3)

# Strength, the athlete's rule: one BIG session a week on a day of its own, always at
# least 45 min, and one SMALL one that is optional and rides along as a second session.
SMALL_MIN = 15
STRENGTH = {"big": ("strength", "strength", tr("Strength (big)"), "moderate"),
            "small": ("strength", "strength", tr("Strength (small)"), "easy")}


def _size_done(seconds: float) -> str | None:
    """What a recorded strength session counts as. None = too short to count."""
    return "big" if seconds >= BIG_MIN * 60 else "small" if seconds >= SMALL_MIN * 60 else None


def _is_hard_row(row: tuple) -> bool:
    return row[0] in ("quality", "opener", "brick", "long")


def _place_second(rows: dict[int, tuple], sizes: list[str], allowed: Any = range(7),
                  busy: Any = ()) -> dict[int, tuple]:
    """Weekday → strength as second session. `busy` = weekdays that already have strength.
    Small goes with a hard session (easy days stay easy) or an easy one, big only with an
    easy one or the bike: big strength on a hard running day is the athlete's call."""
    out: dict[int, tuple] = {}
    busy = set(busy) | {wd for wd, r in rows.items() if r[1] == "strength" and r[0] != "rest"}
    for size in sizes:
        best = None
        for wd in allowed:
            row = rows.get(wd)
            if not row or wd in out or wd in busy or row[0] in ("rest", "long", "brick"):
                continue
            hard = _is_hard_row(row)
            before_hard = wd + 1 in rows and _is_hard_row(rows[wd + 1])
            dist = min((abs(wd - b) for b in busy), default=7)
            if size == "big":
                if (hard and row[1] == "run") or (before_hard and rows[wd + 1][0] == "long"):
                    continue
                score = (0 if hard else 2) - (3 if before_hard else 0) - (2 if dist == 1 else 0)
            else:
                score = (2 if hard else 1) - (3 if dist == 1 else 0)
                if score < 0:      # optional: rather none than on the day next to the big one
                    continue
            if best is None or (score, dist, -wd) > best[0]:
                best = ((score, dist, -wd), wd)
        if best:
            out[best[1]] = STRENGTH[size]; busy.add(best[1])
    return out


def _planned_seconds(rows: dict[int, tuple], n_strength: int, race_week: bool = False) -> dict[int, tuple]:
    """Second sessions of an untouched plan week."""
    own = any(r[1] == "strength" and r[0] != "rest" for r in rows.values())
    sizes = ([] if own or n_strength < 1 else ["big"]) + ([] if race_week else ["small"] * (n_strength - 1))
    return _place_second(rows, sizes)


def _is_important(kind: str) -> bool:
    return kind in ("quality", "long", "brick")


# Default "ideal week" (working hypothesis) used when nothing is configured.
DEFAULT_CONFIG = {"sessions": {"run": 2, "bike": 2, "swim": 1, "strength": 1},
                  "quality": 1, "long": 1, "weekly_hours": 8}


def _config_for(goal: dict[str, Any]) -> dict[str, Any]:
    if goal.get("config"):
        return goal["config"]
    saved = db.get_setting("week_config")
    return saved or DEFAULT_CONFIG


def _plan_sport(goal: dict[str, Any]) -> str:
    """The sport whose rules shape the plan. A triathlon follows its run."""
    return "bike" if goal.get("sport") == "bike" else "run"


def _run_race(goal: dict[str, Any]) -> float:
    """The running distance the hard runs prepare for."""
    return (goal.get("target_km") or 10.0) if goal.get("sport") in ("run", "tri") else 10.0


def _plan_anchor(goal: dict[str, Any]) -> tuple[str, float]:
    """Fixed plan start (Monday) + the weekly run km at that start. Stored in the
    event config so phases & recovery weeks stay put in the calendar. Events
    created before anchoring existed get anchored on first use."""
    cfg = goal.get("config") or {}
    if cfg.get("plan_start"):
        return cfg["plan_start"], float(cfg.get("start_km") or analytics.current_weekly_km(_plan_sport(goal)))
    today = dt.date.today()
    start = (today - dt.timedelta(days=today.weekday())).isoformat()
    start_km = analytics.current_weekly_km(_plan_sport(goal))
    if goal.get("id"):
        newcfg = {**_config_for(goal), "plan_start": start, "start_km": start_km}
        db.set_event_config(goal["id"], newcfg)
        goal["config"] = newcfg
    return start, start_km


def _plan_for(goal: dict[str, Any]) -> dict[str, Any]:
    start, start_km = _plan_anchor(goal)
    return planner.generate_plan(_plan_sport(goal), goal["date"], goal.get("target_km") or 10.0,
                                 goal.get("goal_time_s"), current_weekly_km=start_km,
                                 start_date=start)


def _ramp_week(cfg: dict[str, Any], plan_weeks: list[dict[str, Any]]) -> int | None:
    """Plan week from which the extra run(s) kick in ('build'/'peak' or a week no.)."""
    frm = cfg.get("run_ramp_from")
    if not cfg.get("run_ramp_to") or frm in (None, "", 0, "0"):
        return None
    if isinstance(frm, str) and not frm.isdigit():
        phase = {"build": "Build", "peak": "Peak"}.get(frm.lower())
        return next((w["week"] for w in plan_weeks if w["phase"] == phase), None)
    return int(frm)


def _week_cfg(cfg: dict[str, Any], ph: dict[str, Any] | None) -> dict[str, Any]:
    """The configuration of the week described by `ph` (event phase or focus week)."""
    if not ph:
        return _cfg_for_week(cfg)
    if ph.get("focus"):
        return focus.week_config(cfg, ph)
    return _cfg_for_week(cfg, ph["week_no"], ph["phase"], bool(ph.get("deload")), ph.get("ramp_week"), ph.get("easy") or ())


def _cfg_for_week(cfg: dict[str, Any], week_no: int | None = None, phase: str | None = None,
                  deload: bool = False, ramp_week: int | None = None, easy: Any = ()) -> dict[str, Any]:
    """The configuration that actually applies in a given plan week.

    - Run ramp: from `ramp_week` on, run count goes up to `run_ramp_to`.
    - Hard sessions are NOT a setting any more, they follow the phase: one hard
      run (type by phase) + one hard bike session on the trainer whenever bike
      sessions are configured. Pure runners with 4+ runs get a 2nd hard run in
      Build/Peak. Recovery week: the hard run goes, the (joint-friendly) bike
      session stays, everything ~25 % shorter.
    - `easy`: sports without a hard session, because you are just coming back from a break."""
    c = dict(cfg)
    s = dict(c.get("sessions") or {})
    to = c.get("run_ramp_to")
    ramp_on = bool(to and ramp_week and week_no and week_no >= ramp_week and int(to) > s.get("run", 0))
    if ramp_on:
        s["run"] = int(to)
    c["sessions"] = s
    runs, bike = s.get("run", 0), s.get("bike", 0)
    q_bike = 1 if bike >= 1 else 0
    q_run = 0 if runs == 0 else (2 if bike == 0 and runs >= 4 and phase in ("Build", "Peak") else 1)
    if deload:
        q_run = 0 if q_bike else min(q_run, 1)
    q_run, q_bike = 0 if "run" in easy else q_run, 0 if "bike" in easy else q_bike
    c["quality_sports"] = ["run"] * q_run + ["bike"] * q_bike
    c["quality"] = q_run + q_bike
    c["_ramp_on"] = ramp_on
    return c


def _sessions_from_config(cfg: dict[str, Any], goal_sport: str, is_event: bool = False) -> list[tuple[str, str]]:
    sess: list[tuple[str, str]] = []
    counts = dict(cfg.get("sessions", {}))
    long_sport = cfg.get("long_sport") or ("run" if goal_sport == "run" else ("bike" if counts.get("bike") else "run"))
    for _ in range(cfg.get("long", 1)):
        if counts.get(long_sport, 0) > 0:
            sess.append(("long", long_sport)); counts[long_sport] -= 1
    q_list = cfg.get("quality_sports")
    if q_list is None:   # legacy config without the per-week derivation
        q_sports = [s for s in ("run", "bike") if counts.get(s, 0) > 0] or ["run"]
        q_list = [q_sports[i % len(q_sports)] for i in range(cfg.get("quality", 1))]
    for s in q_list:
        if counts.get(s, 0) > 0:
            sess.append(("quality", s)); counts[s] -= 1
    for s, cnt in counts.items():
        for _ in range(max(0, cnt)):
            sess.append(({"run": "easy", "bike": "endurance", "swim": "easy",
                          "strength": "strength"}[s], s))
    # brick ONLY for a real triathlon event (not the default goal), one per week
    if goal_sport == "tri" and is_event:
        for i, (k, s) in enumerate(sess):
            if k == "endurance" and s == "bike":
                sess[i] = ("brick", "bike"); break
    return sess


def _quota_from_config(cfg: dict[str, Any]) -> dict[str, Any]:
    return {"sports": dict(cfg.get("sessions", {})),
            "quality": cfg.get("quality", 1), "long": cfg.get("long", 1),
            "quality_sports": cfg.get("quality_sports"), "long_sport": cfg.get("long_sport")}


def _layout_from_config(cfg: dict[str, Any], goal_sport: str, is_event: bool = False) -> dict[int, tuple]:
    """Weekday->session layout. Long & brick go on the WEEKEND (Sa/So); quality
    sits midweek (Di/Do); easy fills the rest; the configured rest days stay free."""
    sessions = _sessions_from_config(cfg, goal_sport, is_event)
    sessions.sort(key=lambda ks: {"long": 0, "brick": 1, "quality": 2}.get(ks[0], 3))
    rest_days = max(1, min(5, int(cfg.get("rest_days", 1))))
    # big strength gets a day of its own when there is room; everything else rides along
    cap = max(1, 7 - rest_days)
    base = [s for s in sessions if s[1] != "strength"][:cap]
    sessions = base + ([("strength", "strength")] if len(base) < len(sessions) and len(base) < cap
                       and any(s[1] == "strength" for s in sessions) else [])
    ld = int(cfg.get("long_day", 6))   # long-run day: 6 = So (default), 5 = Sa
    weekend = [ld, 11 - ld]
    midweek = [1, 3]    # Di, Do
    easy_days = [2, 4, 0]  # Mi, Fr, Mo
    layout: dict[int, tuple] = {}

    def take(*slot_lists):
        for slots in slot_lists:
            for s in slots:
                if s not in layout:
                    return s
        return None

    for kind, sport in sessions:
        if kind in ("long", "brick"):
            wd = take(weekend, midweek, easy_days)
        elif kind == "quality":
            wd = take(midweek, weekend, easy_days)
        else:
            wd = take(easy_days, midweek, weekend)
        if wd is not None:
            layout[wd] = SESSION_DEF.get((kind, sport), SESSION_DEF[("rest", "run")])
    for wd in range(7):
        layout.setdefault(wd, SESSION_DEF[("rest", "run")])
    # no big strength right before a hard day if a rest day can swap places with it
    big = next((wd for wd in range(7) if layout[wd][1] == "strength"), None)
    if big is not None and big < 6 and _is_hard_row(layout[big + 1]):
        free = [wd for wd in range(6) if layout[wd][0] == "rest" and not _is_hard_row(layout[wd + 1])]
        if free:
            layout[big], layout[free[-1]] = layout[free[-1]], layout[big]
    return layout


def _long_sport(cfg: dict[str, Any], goal_sport: str) -> str:
    return next((sp for kind, sp in _sessions_from_config(cfg, goal_sport, True) if kind == "long"),
                "run" if goal_sport == "run" else "bike")


# Taper: weeks until the race week → (long session compared with the longest of the last weeks, length of the easy ones)
TAPER = {2: (.63, .8), 1: (.45, .65), 0: (.4, .5)}


def _timeline(goal: dict[str, Any], plan: dict[str, Any], cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Monday → what this week looks like. Phases and recovery weeks are fixed in the calendar. How long the long
    session is and whether there are hard ones also depends on what you really trained."""
    race, sport = goal.get("target_km") or 10.0, goal.get("sport")
    long_sport, peak = _long_sport(cfg, sport), plan.get("peak_weekly_km") or 1
    this_monday = dt.date.today() - dt.timedelta(days=dt.date.today().weekday())
    ramp_week, hist = _ramp_week(cfg, plan["weeks"]), comeback.history()
    known, ahead = hist[long_sport], []                 # long sessions done, and those still planned
    lo, hi = (_long_km_rel(long_sport, race, r, sport) for r in (0, 1))
    out = {}
    for w in plan["weeks"]:
        monday, race_week = dt.date.fromisoformat(w["start"]), w.get("is_race_week")
        rel, left = _week_rel(w, peak), plan["weeks_total"] - w["week"]
        easy = {} if race_week else comeback.easy_sports(hist, monday)
        long_km, scale, short = _long_km_rel(long_sport, race, rel, sport), _rel_scale(rel), False
        limit = comeback.long_limit(long_sport, known, ahead, monday, long_sport in easy)
        if w["phase"] == "Taper":
            share, scale = TAPER[min(2, left)]
            if left == 1 and plan["phases"]["taper"] == 2:      # a shorter race needs less of a cut
                share, scale = .6, .75
            long_km = round(share * (comeback.longest(known + ahead, monday, 35) or hi))
        elif limit is not None and limit < long_km:
            short = long_km - limit >= 3
            long_km = max(3, round(limit))
            rel = min(rel, max(0.0, (long_km - lo) / ((hi - lo) or 1)))      # the hard sessions grow along with it
        if easy:
            scale = min(scale, .75)
        if monday >= this_monday and not race_week:
            ahead.append((monday + dt.timedelta(days=int(cfg.get("long_day", 6))), float(long_km)))
        deload = bool(w.get("recovery"))
        cw = _cfg_for_week(cfg, w["week"], w["phase"], deload, ramp_week, easy)
        why = [x for x in (comeback.text(easy), tr("The long session grows from what you really did lately, so it is {km} km for now.", km=long_km)
                           if short and not easy else None) if x]
        out[w["start"]] = {
            "phase": w["phase"], "scale": scale, "long_km": long_km, "long_sport": long_sport, "rel": rel, "recovery": deload, "deload": deload,
            "note": w.get("note"), "week_no": w["week"], "total": plan["weeks_total"], "is_race_week": race_week,
            "race_wd": dt.date.fromisoformat(goal["date"]).weekday() if race_week else None,
            "runs": cw["sessions"].get("run", 0), "ramp_start": bool(ramp_week) and w["week"] == ramp_week, "ramp_week": ramp_week,
            "easy": list(easy), "why": why}
    return out


def _phase_context(goal: dict[str, Any], monday: dt.date) -> dict[str, Any] | None:
    """This week and the next one: phase, length of the sessions, reasons. From the event plan or the focus."""
    if goal.get("is_default"):
        return focus.context(_config_for(goal), monday, (_run_paces() or {}).get("e_min"))
    if goal.get("sport") not in ("run", "tri", "bike"):
        return None
    try:
        plan = _plan_for(goal)
    except Exception:  # noqa: BLE001
        return None
    if plan.get("error"):
        return None
    weeks = _timeline(goal, plan, _config_for(goal))
    info = lambda mon: weeks.get(mon.isoformat())
    nxt, after = info(monday + dt.timedelta(days=7)), None
    if not nxt:                                         # the event is this week: what comes after it takes over
        after = _goal(monday + dt.timedelta(days=7))
        ctx = _phase_context(after, monday + dt.timedelta(days=7))
        nxt = ctx["this"] if ctx else None
    return {"this": info(monday), "next": nxt, "next_goal": after}


# Triathlon bike leg inferred from the run-leg distance (for long-ride sizing).
TRI_BIKE_LEG = {5.0: 20.0, 10.0: 40.0, 21.1: 90.0, 42.2: 180.0}


def _rel_scale(rel: float) -> float:
    """Length of the easy sessions, from the planner's week-to-week ramp (0..1 with recovery dips)."""
    return round(0.72 + 0.53 * max(0.0, min(1.0, rel)), 2)


def _long_km_rel(long_sport: str, race: float, rel: float, sport: str = "run") -> int:
    rel = max(0.0, min(1.0, rel))
    if long_sport == "bike":
        leg = race if sport == "bike" else TRI_BIKE_LEG.get(round(race, 1), race * 4)
        mult = 1.9 if leg <= 25 else 1.6 if leg <= 50 else 1.2 if leg <= 100 else 0.95
        peak = min(leg * mult, 180)
        return round(peak * (0.55 + 0.45 * rel))
    race = race if sport in ("run", "tri") else 10.0
    floor, cap = (10, min(race * .85, 32)) if race >= 30 else (10, 21) if race >= 15 else (9, 16) if race >= 8 else (7, 12)
    return round(floor + (cap - floor) * rel)


# Phase-specific key workout titles (so weeks differ in intensity type, not just volume).
KEY_TITLE = {
    ("run", "Base"): tr("Tempo run / fartlek"), ("run", "Build"): tr("Threshold intervals"),
    ("run", "Peak"): tr("VO₂max intervals"), ("run", "Taper"): tr("Race pace, short"),
    ("bike", "Base"): tr("Bike – sweet spot 3×12"), ("bike", "Build"): tr("Bike – threshold 2×20"),
    ("bike", "Peak"): tr("Bike – VO₂max 5×4"), ("bike", "Taper"): tr("Bike – short openers"),
}


def _key_title(sport: str, phase: str, default: str) -> str:
    return KEY_TITLE.get((sport, phase), default)


def _week_rel(plan_week: dict[str, Any], peak_km: float) -> float:
    return min(1.0, (plan_week.get("target_km") or 0) / peak_km) if peak_km else 0.8


def _phase_week(template: dict[int, tuple], race_wd: int | None = None, n_strength: int = 0) -> list[tuple]:
    """The seven days of a week, incl. rest days. Only the race week (`race_wd` = weekday of the race) is different:
    one short opener, one short easy session, rest around the race and strength at least four days before."""
    days = [(wd,) + template[wd] for wd in range(7)]
    if race_wd is None:
        return days
    out, opener, easy = [], False, False
    for wd, kind, sp, title, inten in days:
        left = race_wd - wd
        if kind == "quality" and not opener and left >= 2:
            out.append((wd, "opener", sp, tr("Short opener"), "moderate")); opener = True
        elif kind in ("easy", "endurance") and not easy and left >= 2:
            out.append((wd, kind, sp, title, inten)); easy = True
        else:
            out.append((wd, "rest", "run", tr("Rest day"), "easy"))
    if n_strength:          # as far away from the race as possible
        free = next((wd for wd, kind, *_ in out if kind == "rest" and race_wd - wd >= 4), None)
        if free is not None:
            out[free] = (free,) + STRENGTH["big"]
    return out


def _true_length(det: dict[str, Any], sport: str, kind: str, title: str, ctx: dict[str, Any]) -> dict[str, Any]:
    """Minutes and km of a hard or long session as the watch will count them, so that both say the same."""
    if det.get("fixed") or not (kind in ("quality", "opener") and sport in ("run", "bike") or kind == "long" and sport == "run"):
        return det
    mins, km = garmin_sync.measure({"sport": sport, "kind": kind, "title": title, "detail": det}, ctx.get("paces"), ctx.get("ftp"))
    return {**det, "dur": f"~{5 * round(mins / 5)} min", "dist": det["dist"] if kind == "long" else f"~{round(km)} km"}


def _event_workout(role: str, sport: str, week: dict[str, Any], ctx: dict[str, Any], race: float) -> dict[str, Any]:
    """The concrete session of an event plan. `week` = the entry of _timeline()."""
    phase, no = week["phase"], week["week_no"]
    if role == "long" and sport in week["easy"]:        # just back from a break: no fast part
        phase, no = "Base", 0
    if sport == "run":
        wo = _run_workout(role, phase, week["rel"], ctx.get("paces"), week["long_km"], no, race)
    else:
        wo = _bike_workout(role, phase, week["rel"], ctx.get("ftp"), week["long_km"], no)
    return _true_length(wo, sport, {"q1": "quality", "q2": "quality"}.get(role, role), wo["_title"], ctx)


def plan_overview(event_id: int) -> dict[str, Any]:
    """Full week-by-week plan for the Events tab — time-based volume, session
    count, long session (sport + km) and key sessions (with sport tags).
    Multi-sport aware: reflects the athlete's ideal week, not run-only km."""
    ev = db.get_event(event_id)
    if not ev:
        return {"error": tr("Event not found")}
    days_left = (dt.date.fromisoformat(ev["date"]) - dt.date.today()).days
    goal = {"id": ev["id"], "name": ev["name"], "date": ev["date"], "sport": ev["sport"],
            "target_km": ev["target_distance_km"], "goal_time_s": ev.get("goal_time_s"),
            "config": ev.get("config"), "days_left": days_left, "is_default": False}
    race = ev["target_distance_km"]

    try:
        plan = _plan_for(goal)            # anchored: fixed start, phases fixed in calendar
    except Exception:  # noqa: BLE001
        return {"error": tr("The plan could not be created")}
    if plan.get("error"):
        return {"error": plan["error"]}

    cfg = _config_for(goal)
    long_sport, timeline = _long_sport(cfg, ev["sport"]), _timeline(goal, plan, cfg)
    ramp_week = _ramp_week(cfg, plan["weeks"])
    ctx = {"paces": _run_paces(goal), "ftp": analytics.estimate_ftp()}
    this_monday = (dt.date.today() - dt.timedelta(days=dt.date.today().weekday())).isoformat()

    # bucket completed activities by ISO-week Monday (for ticking sessions off)
    today = dt.date.today()
    acts_by_week: dict[str, list[dict[str, Any]]] = {}
    if plan["weeks"]:
        for a in db.get_activities(None, since=plan["weeks"][0]["start"]):
            ad = (a.get("start_time") or "")[:10]
            if not ad or ad > today.isoformat():
                continue
            adate = dt.date.fromisoformat(ad)
            wk = (adate - dt.timedelta(days=adate.weekday())).isoformat()
            acts_by_week.setdefault(wk, []).append(a)

    weeks = []
    for w in plan["weeks"]:
        info = timeline[w["start"]]
        phase, race_wk, recovery_wk, scale, long_km = (info[k] for k in ("phase", "is_race_week", "recovery", "scale", "long_km"))
        monday = dt.date.fromisoformat(w["start"])
        wctx = {**ctx, "long_km": long_km, "monday": monday, "light": recovery_wk or phase == "Taper" or bool(info["easy"]) or bool(recovery.after(monday))}
        cw = _week_cfg(cfg, info)                                       # ramp / recovery / hard sessions
        template = _layout_from_config(cw, ev["sport"], True)
        layout = _phase_week(template, info["race_wd"], cw["sessions"].get("strength", 0))
        special = recovery.rows(monday, {r[0]: r[1:] for r in layout}, cw["sessions"])      # race day and the days after one
        layout = [(r[0],) + special[r[0]] if r[0] in special else r for r in layout]
        sess_list, key, q_idx = [], [], 0
        for wd, kind, sp, title, inten in layout:
            if kind == "rest":
                det = {"dur": tr("Rest day"), "dist": "", "text": tr("Recovery / mobility")}
            elif kind == "race":
                det = _race_detail(goal)
            elif sp in ("run", "bike") and kind in ("quality", "long", "opener", "brick"):
                role = "brick" if kind == "brick" else ("long" if kind == "long" else ("q1" if q_idx == 0 else "q2"))
                if kind in ("quality", "opener"):
                    q_idx += 1
                wo = _event_workout("opener" if kind == "opener" else role, sp, info, ctx, _run_race(goal))
                title = wo["_title"]
                det = {"dur": wo["dur"], "dist": wo["dist"], "text": wo["text"]}
            else:
                if kind == "quality":
                    title = _key_title(sp, phase, title)
                s = 1.0 if kind == "long" or wd in special else scale
                det = _true_length(_scale_detail(_prescription(sp, kind, title, wctx), s), sp, kind, title, ctx)
            if kind == "quality":
                key.append({"sport": sp, "title": title})
            sess_list.append({"day": DAY_NAMES[wd], "sport": sp, "kind": kind, "title": title,
                              "dur": det["dur"], "dist": det["dist"], "text": det.get("text", ""), "exercises": det.get("exercises"),
                              "important": _is_important(kind), "rest": kind == "rest"})
        for wd, (kind, sp, title, inten) in sorted(_planned_seconds(
                {r[0]: r[1:] for r in layout}, cw["sessions"].get("strength", 0), race_wk).items(), reverse=True):
            if wd in special:
                continue
            det = _prescription(sp, kind, title, wctx)
            sess_list.insert(wd + 1, {"day": DAY_NAMES[wd], "sport": sp, "kind": kind, "title": title,
                                      "dur": det["dur"], "dist": "", "text": det["text"], "exercises": det.get("exercises"), "second": True,
                                      "important": False, "rest": False})
        has_long = any(k == "long" for _, k, *_ in layout)
        started = w["start"] <= today.isoformat()
        if started:
            _mark_week_done(sess_list, acts_by_week.get(w["start"], []))
        # small strength is optional: it only counts once it is done
        counted = [s for s in sess_list if not s["rest"] and (
            s.get("done") or not (s["sport"] == "strength" and _size(s["title"]) == "small"))]
        done_count = sum(1 for s in counted if s.get("done"))
        weeks.append({
            "week": w["week"], "date": w["start"], "phase": phase, "recovery": recovery_wk, "after": recovery.week_info(monday),
            "hours": round(sum(_dur_minutes(s["dur"]) for s in counted if s["kind"] != "race") / 60, 1), "sessions": len(counted),
            "rest_days": sum(1 for d in layout if d[1] == "rest"),
            "long": {"sport": long_sport, "km": long_km, "title": SESSION_DEF[("long", long_sport)][2]} if has_long else None,
            "key": key, "sessions_list": sess_list, "started": started, "done_count": done_count,
            "is_race_week": race_wk, "note": w.get("note"),
            "deload": recovery_wk, "back": bool(info["easy"]), "why": info["why"], "runs": info["runs"],
            "ramp_start": info["ramp_start"],
            "current": w["start"] == this_monday,
        })
    verdict = recommendation(goal, cfg, checks.average_hours(weeks))
    return {"event": {**ev, "config": cfg}, "weeks_total": plan["weeks_total"], "weeks": weeks, "ramp_week": ramp_week,
            "recommendation": verdict, "race_prep": race_prep(goal), "stages": recovery.stages(ev),
            "checks": checks.plan_checks(ev, cfg, weeks, _dist_mid_km, bool((ctx["paces"] or {}).get("guess")), bool(verdict and verdict["ambitious"]))}


def _race_detail(goal: dict[str, Any]) -> dict[str, Any]:
    km, gt = goal.get("target_km") or 0, goal.get("goal_time_s")
    if not gt or not km or goal.get("sport") != "run":
        return {"dur": "", "dist": f"{km:g} km" if goal.get("sport") != "tri" else "", "fixed": True, "text": tr("Race day. Have fun!")}
    return {"dur": analytics._hms(gt), "dist": tr("{km} km", km=num(km)), "fixed": True,
            "text": tr("Race day. Even {a}/km, the start may feel too easy.", a=analytics._fmt_pace(gt / km))}


def _run_paces(goal: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Concrete pace anchors from the athlete's best efforts (mm:ss/km).
    The race pace (RP) is the GOAL pace when there is a goal time — race-specific work is done at the
    pace you want to run, not at a prediction. Below the marathon it stays within reach (5 %)."""
    race, gt = (goal or {}).get("target_km") or 0, (goal or {}).get("goal_time_s")
    own_race = goal and goal.get("sport") == "run"
    pot, guess = analytics._project(analytics.best_efforts()), False
    if pot:
        t = {x["label"]: x["time_s"] for x in pot["predictions"]}
        p5, p10 = t["5 km"] / 5, t["10 km"] / 10
        mp = (t["Marathon"] / 42.195) if t.get("Marathon") else p10 + 45   # marathon pace s/km
        hm = (t["Half marathon"] / 21.0975) if t.get("Half marathon") else p10 + 12
    else:                                               # no fast run known yet: from the usual pace, else a careful guess
        usual = sorted((a["duration_s"] / (a["distance_m"] / 1000) for a in db.get_activities("run")[:20]
                        if (a.get("distance_m") or 0) >= 2000 and a.get("duration_s")))
        if not usual and not own_race:
            return None
        p10, guess = max(200.0, usual[len(usual) // 2] - 75 if usual else 330.0), True
        p5, hm, mp = p10 - 12, p10 + 15, p10 + 35
    rp = mp if race >= 30 else hm if race >= 15 else p10 if race >= 8 else p5
    if own_race and gt and race:
        rp = gt / race if race >= 30 else max(gt / race, rp * .95)
        mp = rp if race >= 30 else mp
    f = analytics._fmt_pace
    return {"interval": f(p5), "tempo_lo": f(p10), "tempo_hi": f(p10 + 15),
            "easy_lo": f(p10 + 75), "easy_hi": f(p10 + 100), "easy_min_per_km": (p10 + 88) / 60,
            "I": f(p5), "T": f(hm), "MP": f(mp), "E": f(p10 + 85), "P10": f(p10), "P7": f((p5 + p10) / 2),
            "F": f(p5 * .96), "RP": f(rp), "e_min": (p10 + 85) / 60, "guess": guess}


SESSION_DEF = {
    ("long", "run"): ("long", "run", tr("Long run"), "moderate"),
    ("long", "bike"): ("long", "bike", tr("Long bike ride"), "moderate"),
    ("quality", "run"): ("quality", "run", tr("Intervals (VO₂max)"), "hard"),
    ("quality", "bike"): ("quality", "bike", tr("Bike – sweet spot/threshold"), "hard"),
    ("easy", "run"): ("easy", "run", tr("Easy run"), "easy"),
    ("endurance", "bike"): ("endurance", "bike", tr("Bike – endurance (zone 2)"), "easy"),
    ("easy", "swim"): ("easy", "swim", tr("Easy swim"), "easy"),
    ("strength", "strength"): STRENGTH["big"],
    ("brick", "bike"): ("brick", "bike", tr("Brick (bike→run)"), "hard"),
    ("rest", "run"): ("rest", "run", tr("Rest day / mobility"), "easy"),
}


def _cls(kind: str) -> str:
    return kind if kind in ("long", "quality") else "other"


def _session_class(kind: str) -> str:
    """Coarse session type for done-matching: hard vs long vs the rest."""
    if kind == "long":
        return "long"
    if kind in ("quality", "opener", "brick"):
        return "quality"
    return "other"


def _classify_done(a: dict[str, Any], longest: dict[str, float]) -> tuple[str, str]:
    """(sport, class) of a completed activity. class ∈ long/quality/other.
    Matching is by TYPE, not exact numbers — a 13 km run still counts as the
    long run, 6×1000 still counts as the interval session."""
    dur = a.get("duration_s") or 0
    km = (a.get("distance_m") or 0) / 1000.0
    sport = a["sport"]
    raw = json.loads(a["raw"]) if a.get("raw") else {}
    z45 = (raw.get("hrTimeInZone_4") or 0) + (raw.get("hrTimeInZone_5") or 0)
    hard = dur > 0 and z45 / dur > 0.2
    is_long = dur >= longest.get(sport, 0) - 1 and (
        (sport == "run" and (km >= 12 or dur >= 70 * 60)) or
        (sport == "bike" and (km >= 40 or dur >= 90 * 60)))
    return sport, ("long" if is_long else "quality" if hard else "other")


def _mark_week_done(sessions_list: list[dict[str, Any]], week_acts: list[dict[str, Any]]) -> None:
    """Flag each planned session done if a completed activity of the same sport
    exists this week. Two passes: first match the SAME type exactly (long↔long,
    interval↔interval), then flexibly by sport for whatever's left — so a loose
    10 km run ticks the easy run, and a 13 km run still ticks the long run."""
    # strength is judged by its length per day: big needs 45 min, small takes what is left
    per_day: dict[str, float] = {}
    for a in week_acts:
        if a["sport"] == "strength":
            day = (a.get("start_time") or "")[:10]
            per_day[day] = per_day.get(day, 0) + (a.get("duration_s") or 0)
    sizes = [z for z in map(_size_done, per_day.values()) if z]
    week_acts = [a for a in week_acts if a["sport"] != "strength"]
    longest: dict[str, float] = {}
    for a in week_acts:
        longest[a["sport"]] = max(longest.get(a["sport"], 0), a.get("duration_s") or 0)
    pool = [list(_classify_done(a, longest)) for a in week_acts]  # [sport, cls]
    used = [False] * len(pool)
    for s in sessions_list:
        s["done"] = False
    strength = sorted((s for s in sessions_list if s["sport"] == "strength" and s["kind"] != "rest"),
                      key=lambda s: _size(s["title"]))     # big before small
    for s in strength:
        hit = "big" if "big" in sizes else "small" if _size(s["title"]) == "small" and "small" in sizes else None
        if hit:
            sizes.remove(hit); s["done"] = True
    # key sessions (long/quality) claim first in the flexible pass
    order = sorted(sessions_list,
                   key=lambda s: {"long": 0, "quality": 1}.get(_session_class(s["kind"]), 2))

    def run_pass(strict: bool) -> None:
        for s in order:
            if s["kind"] == "rest" or s.get("done"):
                continue
            cls = _session_class(s["kind"])
            for i, (sp, c) in enumerate(pool):
                if used[i] or sp != s["sport"]:
                    continue
                if strict and c != cls:
                    continue
                used[i] = True
                s["done"] = True
                break

    run_pass(True)   # exact type
    run_pass(False)  # flexible by sport


def _is_real_edit(ov: dict[str, Any] | None, template_day: tuple) -> bool:
    """True only if an override genuinely changes the day vs the planned session
    (different sport/kind, or a scaled duration). A whole-week rebalance writes
    overrides that keep the same sport/kind, so those don't count as 'you changed
    this' — avoids a misleading 'changed' mark on days you never touched."""
    if not ov:
        return False
    if (ov.get("scale") or 1.0) != 1.0:
        return True
    return ov.get("kind") != template_day[0] or ov.get("sport") != template_day[1]


def _ideal_sessions(quota: dict, goal_sport: str) -> list[tuple[str, str]]:
    """The canonical multiset of (kind, sport) sessions for one week."""
    from collections import Counter
    sess: list[tuple[str, str]] = []
    long_sport = quota.get("long_sport") or ("run" if goal_sport == "run" else "bike")
    for _ in range(quota["long"]):
        sess.append(("long", long_sport))
    q_list = quota.get("quality_sports")
    if q_list is None:
        qs = ["run", "bike"]
        q_list = [qs[i % 2] if quota["sports"].get(qs[i % 2], 0) else "run"
                  for i in range(quota["quality"])]
    for s in q_list:
        sess.append(("quality", s))
    used = Counter(s for _, s in sess)
    for s, cnt in quota["sports"].items():
        for _ in range(max(0, cnt - used[s])):
            sess.append(({"run": "easy", "bike": "endurance", "swim": "easy",
                          "strength": "strength"}[s], s))
    return sess


def rebalance_week(week_monday: str | None = None, anchor_date: str | None = None) -> dict[str, Any]:
    """Reflow the days AFTER the anchor within one week, keeping everything up to
    and including the anchor (and all past/done days) fixed. Works for the current
    OR a future week. Never touches days on or before the edited day."""
    today = dt.date.today()
    monday = dt.date.fromisoformat(week_monday) if week_monday else today - dt.timedelta(days=today.weekday())
    sunday = monday + dt.timedelta(days=6)
    ad = None
    if anchor_date:
        a = dt.date.fromisoformat(anchor_date)
        if monday <= a <= sunday:
            ad = a
    goal = _goal()
    pc = _phase_context(goal, monday)
    ph = pc["this"] if pc else None
    cfg = _config_for(goal)
    cfg_w = _week_cfg(cfg, ph)                # this week's ramp / recovery / hard sessions
    quota = _quota_from_config(cfg_w)
    template = _layout_from_config(cfg_w, goal["sport"], not goal.get("is_default"))
    long_day = int(cfg.get("long_day", 6))
    # include the 2 days BEFORE this week: recovery doesn't stop at Monday
    overrides = db.get_overrides((monday - dt.timedelta(days=2)).isoformat(), sunday.isoformat())
    seconds = db.get_seconds(monday.isoformat(), sunday.isoformat())
    n_strength = quota["sports"].get("strength", 0)
    race_week = bool(ph and ph.get("is_race_week"))
    # the race week, race days and the days after a race are not up for a reshuffle
    if race_week:
        template = {r[0]: r[1:] for r in _phase_week(template, ph["race_wd"], n_strength)}
    special = recovery.rows(monday, template, quota["sports"])
    template = {**template, **special}
    locked = set(range(7)) if race_week else set(special)
    sec_plan = _planned_seconds(template, n_strength, race_week)
    day_sum = _day_summary(16)
    rest_budget = max(1, int(cfg.get("rest_days", 1)))

    def status(d: dt.date) -> str:
        """'long' / 'quality' / 'rest' / 'other' for any day — done > override > template."""
        iso = d.isoformat()
        if iso in fixed:
            return "rest" if fixed[iso][0] == "rest" else "long" if fixed[iso][0] == "race" else _cls(fixed[iso][0])
        if iso in day_sum:
            r = day_sum[iso]
            return "rest" if r.get("recovery_only") else _cls(r["kind"])
        if d < today:
            return "rest"                       # past day, nothing logged
        k = overrides[iso]["kind"] if iso in overrides else template[d.weekday()][0]
        return "rest" if k == "rest" else _cls(k)

    fixed: dict[str, tuple[str, str]] = {}
    free: list[dt.date] = []
    covered: list[tuple[str, str]] = []        # run / bike / swim sessions that are settled
    have: list[tuple[int, str]] = []           # (weekday, size) of settled strength
    for i in range(7):
        d = monday + dt.timedelta(days=i)
        iso = d.isoformat()
        # FREE = future (strictly after today), not the anchor, not done, and not
        # one of YOUR own edits — your decisions stick, the plan adapts around them.
        if i in locked and overrides.get(iso, {}).get("auto"):
            del overrides[iso]
        user_edit = iso in overrides
        is_free = d > today and iso != anchor_date and iso not in day_sum and i not in locked and not (user_edit and not overrides[iso].get("auto"))
        if is_free:
            free.append(d)
        plan = ((overrides[iso]["kind"], overrides[iso]["sport"], overrides[iso]["title"]) if iso in overrides
                else template[i][:3])
        so = seconds.get(iso)
        sec = ((so["kind"], so["sport"], so["title"]) if so else
               None if is_free or plan[0] == "rest" or plan[1] == "strength" else sec_plan.get(i))
        if is_free and so and so.get("auto"):
            sec = None                          # the plan's own second session moves along
        if sec and sec[0] == "none":
            sec = None
        still_open: list[tuple] = [sec] if sec else []
        if iso in day_sum:
            r = day_sum[iso]
            r_main, sec_done = _split_done(r, plan, sec, d == today)
            fixed[iso] = (plan[:2] if r_main is None else
                          ("rest" if r_main.get("recovery_only") else r_main["kind"], r_main["primary_sport"]))
            covered += [x for x in r["sessions"] if x[1] != "strength"]
            size = _size_done(r["by_sport"].get("strength", {}).get("dur", 0))
            if size:
                have.append((i, size))
            if d < today or sec_done or (sec and sec[1] in r["by_sport"]):
                still_open = []
            if r_main is None:                  # gym first, today's main session is still to come
                still_open.append(plan)
        elif not is_free:
            fixed[iso] = ("rest", "run") if d < today else plan[:2]
            still_open = [] if d < today else still_open + [plan]
        for x in still_open:
            if x[0] == "rest":
                continue
            if x[1] == "strength":
                have.append((i, _size(x[2])))
            else:
                covered.append(x[:2])

    # consume ideal sessions already covered. A rest day covers nothing. Strength has its
    # own count: one big session, the rest small (a second big one covers a small one).
    remaining = [x for x in _ideal_sessions(quota, goal["sport"]) if x[1] != "strength"]
    need_big = n_strength >= 1 and len(special) < 4 and not any(z == "big" for _, z in have)
    need_small = 0 if race_week else max(0, n_strength - 1 - (len(have) - (0 if need_big else 1)))
    for kind, sport in covered:
        cls = _cls(kind)
        idx = next((i for i, (k, s) in enumerate(remaining) if _cls(k) == cls and s == sport), None)
        if idx is None:
            idx = next((i for i, (k, s) in enumerate(remaining) if s == sport), None)
        if idx is None and cls != "other":
            idx = next((i for i, (k, s) in enumerate(remaining) if _cls(k) == cls), None)
        if idx is not None:
            remaining.pop(idx)

    free.sort()
    assign: dict[dt.date, tuple[str, str]] = {}
    span = [monday + dt.timedelta(days=i) for i in range(-2, 7)]   # Sat/Sun before + week
    hard = {d for d in span if d not in free and status(d) in ("long", "quality")}
    longs = {d for d in span if d not in free and status(d) == "long"}

    # long → your long-run day if free, else the other weekend day, else latest free
    for sess in [s for s in remaining if _cls(s[0]) == "long"]:
        pref = sorted((d for d in free if d.weekday() >= 5 and d not in assign),
                      key=lambda d: d.weekday() != long_day)
        target = pref[0] if pref else next((d for d in reversed(free) if d not in assign), None)
        if target:
            assign[target] = sess; hard.add(target); longs.add(target); remaining.remove(sess)

    # quality → the combination of days that spreads the hard days out the most
    # (never the day after a long run, never back-to-back), run quality early-week
    quals = sorted([s for s in remaining if _cls(s[0]) == "quality"],
                   key=lambda s: 0 if s[1] == "run" else 1)       # run quality = most important
    if quals:
        from itertools import combinations, permutations
        open_days = [d for d in free if d not in assign]
        one = dt.timedelta(days=1)

        def best_for(subset):
            best, best_score = None, None
            for combo in permutations(open_days, len(subset)):
                allh = hard | set(combo)
                # only judge the NEW days: not after a long run, not back-to-back
                if any((d - one) in longs or (d - one) in allh or (d + one) in allh for d in combo):
                    continue
                dists = [min((abs((d - o).days) for o in (allh - {d})), default=7) for d in combo]
                run_pos = sum(d.weekday() for d, q in zip(combo, subset) if q[1] == "run")
                score = (min(dists), sum(dists), -run_pos)
                if best_score is None or score > best_score:
                    best, best_score = combo, score
            return best

        placed: tuple = ()
        # as many hard sessions as can be spaced cleanly (run quality kept first)
        for n in range(min(len(quals), len(open_days)), 0, -1):
            for subset in combinations(quals, n):
                combo = best_for(subset)
                if combo:
                    placed = tuple(zip(combo, subset))
                    break
            if placed:
                break
        for d, sess in placed:
            assign[d] = sess; hard.add(d); remaining.remove(sess)
        # hard sessions that can't be spaced become easy ones (no hard-on-hard)
        for sess in [q for q in remaining if _cls(q[0]) == "quality"]:
            remaining.remove(sess)
            remaining.append(("easy" if sess[1] == "run" else "endurance", sess[1]))

    unassigned = [d for d in free if d not in assign]
    rests_fixed = sum(1 for k, _ in fixed.values() if k == "rest")
    # easy sessions: runs first for a run goal, surplus is dropped
    remaining.sort(key=lambda s: 0 if s[1] == goal.get("sport") or s[1] == "run" else 1)
    may_second = [d.weekday() for d in free
                  if d.isoformat() not in seconds or seconds[d.isoformat()].get("auto")]

    def need(d: dt.date) -> int:
        prev = d - dt.timedelta(1)
        return 3 if prev in longs else 2 if prev in hard else 0

    def fill(big_own: bool) -> tuple[dict[dt.date, tuple[str, str]], dict[int, tuple], bool]:
        """The rest of the week, big strength on its own day or as a second session.
        → (days, second sessions, big strength placed)"""
        days, open_, placed_big = dict(assign), list(unassigned), not need_big
        if need_big and big_own:             # never the day before a hard or long session
            ok = [d for d in open_ if (d + dt.timedelta(1)) not in hard]
            ok.sort(key=lambda d: (any(abs(d.weekday() - wd) == 1 for wd, _ in have), d))
            if ok and len(open_) > max(0, rest_budget - rests_fixed):
                days[ok[0]] = ("strength", "strength"); open_.remove(ok[0]); placed_big = True
        # rest days: honour the weekly rest budget, and put them where recovery
        # matters most — the day after the long run, then after a hard day
        n_rest = max(rest_budget - rests_fixed, len(open_) - len(remaining))
        for d in sorted(open_, key=lambda d: (-need(d), d))[:max(0, min(n_rest, len(open_)))]:
            days[d] = ("rest", "run"); open_.remove(d)
        for d, sess in zip(open_, remaining):
            days[d] = sess
        rows = {dt.date.fromisoformat(iso).weekday(): f for iso, f in fixed.items()}
        rows.update({d.weekday(): s for d, s in days.items()})
        sec = _place_second(rows, ([] if placed_big else ["big"]) + ["small"] * need_small,
                            may_second, {wd for wd, _ in have})
        return days, sec, placed_big or any(x[2] == tr("Strength (big)") for x in sec.values())

    # own day if that costs no run, else as a second session, else own day after all
    easy_runs = sum(1 for s in remaining if s[1] == "run")
    own_first = len(unassigned) - max(0, rest_budget - rests_fixed) > easy_runs
    options = [fill(own_first), fill(not own_first)]
    assign, new_seconds, _ = next((o for o in options if o[2]), options[0])

    for d, (kind, sport) in assign.items():
        kd = SESSION_DEF.get((kind, sport)) or SESSION_DEF[("rest", "run")]
        db.set_override(d.isoformat(), kd[1], kd[0], kd[2], kd[3], auto=True)
        if d.weekday() in may_second:
            x = new_seconds.get(d.weekday(), ("none", "strength", "", "easy"))
            db.set_second(d.isoformat(), x[1], x[0], x[2], x[3], auto=True)

    result = build()
    result["rebalanced"] = True
    return result


def _started(goal: dict[str, Any]) -> str:
    """First day that counts: earlier ones are neither missed nor rest days."""
    first = db.get_setting("started_on") or ""
    today = dt.date.today()
    first = max([first] + [e["date"] for e in db.get_events() if 0 < (today - dt.date.fromisoformat(e["date"])).days <= today.weekday()])   # new plan from the race on
    return max(first, db.get_setting("focus_from") or "") if goal.get("is_default") else first


def _goal(day: dt.date | None = None) -> dict[str, Any]:
    """The nearest event, today or on/after `day`, else the focus."""
    today = dt.date.today()
    for ev in db.get_events():
        d = dt.date.fromisoformat(ev["date"])
        if d >= (day or today):
            return {"id": ev["id"], "name": ev["name"], "date": ev["date"], "sport": ev["sport"],
                    "target_km": ev["target_distance_km"], "config": ev.get("config"),
                    "goal_time_s": ev.get("goal_time_s"),
                    "days_left": (d - today).days, "is_default": False}
    return focus.goal(db.get_setting("week_config"))


def _recent_days(n: int = 3) -> list[dict[str, Any]]:
    since = (dt.date.today() - dt.timedelta(days=n)).isoformat()
    out = []
    for a in db.get_activities(None, since=since):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        dur = a.get("duration_s") or 0
        z45 = (raw.get("hrTimeInZone_4") or 0) + (raw.get("hrTimeInZone_5") or 0)
        hard = dur > 0 and (z45 / dur) > 0.2
        out.append({"date": (a.get("start_time") or "")[:10], "sport": a["sport"],
                    "hard": hard, "long": dur > 5400, "dur": dur,
                    "km": round((a.get("distance_m") or 0) / 1000.0, 1),
                    "name": a.get("name")})
    return out


# Activities that count as recovery/rest, not real training (yoga day = rest day)
RECOVERY_SUBTYPES = {"yoga", "meditation", "breathwork", "pilates", "mobility",
                     "stretching", "hot_yoga", "mind_body"}


def _is_recovery(sub_type: str, dur: float) -> bool:
    st = (sub_type or "").lower()
    return st in RECOVERY_SUBTYPES or (st in ("other",) and dur <= 30 * 60)


def _day_summary(n_days: int = 9) -> dict[str, dict[str, Any]]:
    """Aggregate ALL activities per day (handles multiple recordings per day)."""
    since = (dt.date.today() - dt.timedelta(days=n_days)).isoformat()
    by: dict[str, list[dict[str, Any]]] = {}
    for a in db.get_activities(None, since=since):
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        dur = a.get("duration_s") or 0
        st = a.get("sub_type") or (raw.get("activityType") or {}).get("typeKey", "")
        z45 = (raw.get("hrTimeInZone_4") or 0) + (raw.get("hrTimeInZone_5") or 0)
        by.setdefault((a.get("start_time") or "")[:10], []).append({
            "sport": a["sport"], "dur": dur, "km": (a.get("distance_m") or 0) / 1000.0,
            "name": a.get("name"), "hard": dur > 0 and z45 / dur > 0.2, "long": dur > 5400,
            "recovery": _is_recovery(st, dur), "z45": z45,
            "label": TYPE_NAME.get(st) or SPORT_NAME.get(a["sport"], a["sport"])})
    return {d: _sum_acts(acts) for d, acts in by.items()}


def _sum_acts(acts: list[dict[str, Any]]) -> dict[str, Any]:
    primary = max(acts, key=lambda x: x["dur"])
    hard = any(x["hard"] for x in acts)
    long = any(x["long"] for x in acts)
    return {
            "acts": acts,
            "primary_sport": primary["sport"],
            "kind": "quality" if hard else "long" if long else "other",
            "count": len(acts),
            "total_dur": sum(x["dur"] for x in acts),
            "total_km": round(sum(x["km"] for x in acts), 1),
            "primary_name": primary["name"],
            "sports": sorted({x["sport"] for x in acts}),
            "others": [x["label"] for x in acts if x is not primary],
            "by_sport": {sp: {"km": round(sum(x["km"] for x in acts if x["sport"] == sp), 1),
                              "dur": sum(x["dur"] for x in acts if x["sport"] == sp),
                              "z45": sum(x["z45"] for x in acts if x["sport"] == sp)}
                         for sp in {x["sport"] for x in acts}},
            "recovery_only": all(x["recovery"] for x in acts),
            # what each sport of the day was, e.g. run + gym on the same day
            "sessions": [("quality" if any(x["hard"] for x in xs) else "long" if any(x["long"] for x in xs) else "other", sp)
                         for sp in sorted({x["sport"] for x in acts}, key=lambda sp: sp != primary["sport"])
                         if (xs := [x for x in acts if x["sport"] == sp and not x["recovery"]])],
        }


def _split_done(r: dict[str, Any], main: tuple, sec: tuple | None,
                is_today: bool) -> tuple[dict[str, Any] | None, str | None]:
    """Which recordings of a day belong to the main session and which sport is the second one.
    (None, sport) = only the second session is done so far, the main one is still open."""
    sports = [sp for _, sp in r["sessions"]]
    if sec and sec[1] in sports and sec[1] != main[1]:
        sp2 = sec[1]
    elif "strength" in sports and len(sports) > 1 and main[1] != "strength":
        sp2 = "strength"
    else:
        return r, None
    rest = [x for x in r["acts"] if x["sport"] != sp2]
    if any(not x["recovery"] for x in rest):
        return _sum_acts(rest), sp2
    return (None, sp2) if is_today and main[0] != "rest" else (r, None)


def _soll_ist(kind: str, sport: str, title: str, day: dict[str, Any],
              long_km: float | None) -> dict[str, Any] | None:
    """Compare a done day with what was planned (HR zones / distance).
    ok=True ✓, ok=False ⚠, ok=None neutral. None = nothing to judge."""
    if kind in ("rest", "moved") or not day:
        return None
    act = day["by_sport"].get(sport)
    if not act:
        others = join(", ", [SPORT_NAME.get(s, s) for s in sorted(day["by_sport"])])
        return {"ok": None, "short": tr("other sport"), "text": tr("Planned: {title}, done: {others}.", title=title, others=others)}
    hard_min = round(act["z45"] / 60)
    if sport == "strength":
        mins = round(act["dur"] / 60)
        if _size(title) == "big" and act["dur"] < BIG_MIN * 60:
            return {"ok": False, "short": tr("only {mins} min", mins=mins),
                    "text": tr("Big strength needs at least {BIG_MIN} min, it was {mins}.", BIG_MIN=BIG_MIN, mins=mins)}
        return {"ok": True, "short": tr("done"), "text": tr("Strength done, {mins} min.", mins=mins)}
    if kind in ("quality", "opener"):
        if hard_min >= 8:
            return {"ok": True, "short": tr("on target"),
                    "text": tr("Hard session planned, {hard_min} min in zone 4–5 done.", hard_min=hard_min)}
        return {"ok": False, "short": tr("low intensity"),
                "text": tr("{title} was planned, but only {hard_min} min in zone 4–5.", title=title, hard_min=hard_min)}
    if kind == "long":
        if long_km and act["km"] < 0.85 * long_km:
            return {"ok": False, "short": f"{act['km']:g}/{long_km:g} km",
                    "text": tr("Long run shorter than planned ({a:g} of {long_km:g} km).", a=act['km'], long_km=long_km)}
        return {"ok": True, "short": f"{act['km']:g} km",
                "text": tr("Long run done ({a:g} km{b}).", a=act['km'], b=tr(" of {long_km:g}", long_km=long_km) if long_km else '')}
    if kind in ("easy", "recovery", "endurance"):
        share = act["z45"] / act["dur"] if act["dur"] else 0
        if share > 0.10:
            return {"ok": False, "short": tr("too hard"),
                    "text": tr("Planned as an easy session, but {hard_min} min in zone 4–5.", hard_min=hard_min)}
        return {"ok": True, "short": tr("nice and easy"), "text": tr("Stayed easy, as planned.")}
    return None


def _dist_mid_km(s: str) -> float:
    """Parse a prescription distance string to km. Handles '~12 km', '6–8 km'
    (→ midpoint), '10.6 km', '~22–32 km', '~1800 m' (→ 1.8). Empty → 0."""
    if not s:
        return 0.0
    is_m = ("m" in s) and ("km" not in s)
    nums, cur = [], ""
    for ch in s:
        if ch.isdigit() or ch == ".":
            cur += ch
        elif cur:
            nums.append(cur); cur = ""
    if cur:
        nums.append(cur)
    vals = []
    for n in nums:
        try:
            vals.append(float(n))
        except ValueError:
            pass
    if not vals:
        return 0.0
    mid = sum(vals) / len(vals)
    return mid / 1000.0 if is_m else mid


def _fill_goal_sports(goal: dict[str, Any]) -> list[str]:
    """Which fill bars to show: a run goal → run only; tri/default → run + bike."""
    return ["run"] if goal.get("sport") == "run" else ["run", "bike"]


def _fill_bars(sports: list[str], planned: dict[str, float]) -> dict[str, Any] | None:
    """Build fill bars from a per-sport planned-km map. done = actual logged this
    week (sport-accurate); target = the week's planned volume."""
    bars = []
    for sp in sports:
        done = round(analytics.week_progress(sp)["done_km"], 1)
        target = round(max(planned.get(sp, 0.0), done))
        if target <= 0:
            continue
        bars.append({"sport": sp, "done": done, "target": target,
                     "pct": round(min(done / target, 1) * 100) if target else 0})
    return {"active": True, "bars": bars} if bars else None


def _fill_from_week(days: list[dict[str, Any]], sports: list[str]) -> dict[str, Any] | None:
    """Fill from the built week — planned volume = sum of every non-rest day's
    prescribed (or, for done days, actual) distance. Guarantees the bar matches
    exactly what the 7 day-cards show."""
    planned: dict[str, float] = {}
    for d in days:
        if d["kind"] == "rest":
            continue
        planned[d["sport"]] = planned.get(d["sport"], 0.0) + _dist_mid_km(d.get("detail", {}).get("dist", ""))
    for x in (d["second"] for d in days if d.get("second")):
        planned[x["sport"]] = planned.get(x["sport"], 0.0) + _dist_mid_km(x["detail"].get("dist", ""))
    return _fill_bars(sports, planned)


def build() -> dict[str, Any]:
    goal = _goal()
    today = dt.date.today()
    wd = today.weekday()
    monday = today - dt.timedelta(days=today.weekday())
    phase_ctx = _phase_context(goal, monday)        # also anchors the plan on first use
    this_phase = phase_ctx["this"] if phase_ctx else None
    cfg = _config_for(goal)
    is_event = not goal.get("is_default")

    next_goal = (phase_ctx or {}).get("next_goal")  # the event is this week: next week belongs to what follows

    def tmpl_for(ph: dict[str, Any] | None, g: dict[str, Any] = goal) -> dict[int, tuple]:
        """The week layout that applies in that plan week (ramp, recovery, hard sessions)."""
        return _layout_from_config(_week_cfg(_config_for(g), ph), g["sport"], not g.get("is_default"))

    def rows_for(ph: dict[str, Any] | None, week_monday: dt.date, g: dict[str, Any] = goal) -> tuple[dict[int, tuple], dict[int, tuple]]:
        """(the planned week with race day and recovery, only the race and recovery days of it)"""
        tmpl, sessions = tmpl_for(ph, g), _config_for(g).get("sessions") or {}
        rows = {r[0]: r[1:] for r in _phase_week(tmpl, (ph or {}).get("race_wd"), sessions.get("strength", 0))}
        special = recovery.rows(week_monday, rows, sessions)
        return {**rows, **special}, special

    template = tmpl_for(this_phase)

    recent = _recent_days(3)
    y_hard = any(r["hard"] or r["long"] for r in recent if r["date"] == (today - dt.timedelta(days=1)).isoformat())

    ctx = {"paces": _run_paces(goal), "long_km": None, "ftp": analytics.estimate_ftp()}

    overrides = db.get_overrides(monday.isoformat(), (monday + dt.timedelta(days=13)).isoformat())
    all_overrides, all_seconds = overrides, db.get_seconds(monday.isoformat(), (monday + dt.timedelta(days=13)).isoformat())
    n_strength = (cfg.get("sessions") or {}).get("strength", 0)

    kind, sport, title, intensity = template[wd]
    note = None

    # A day only counts as "manually adjusted" if its override actually DIFFERS
    # from the planned session — a whole-week rebalance writes overrides that mostly
    # match the plan, and those shouldn't read as "you changed this".
    o = overrides.get(today.isoformat())
    today_edited = bool(o) and not o.get("auto") and _is_real_edit(o, template[wd])
    if o:
        kind, sport, title, intensity = o["kind"], o["sport"], o["title"], o["intensity"]
    if today_edited:
        note = tr("You changed today.")
    if o:
        today_detail = _scale_detail(_prescription(sport, kind, title, ctx),
                                     overrides[today.isoformat()].get("scale") or 1.0)
    elif this_phase:
        wctx = {**ctx, "long_km": this_phase.get("long_km") or ctx.get("long_km")}
        today_detail = _scale_detail(_prescription(sport, kind, title, wctx), this_phase["scale"])
    else:
        today_detail = _prescription(sport, kind, title, ctx)
    today_s = {"weekday": DAY_NAMES[wd], "date": today.isoformat(), "sport": sport,
               "kind": kind, "title": title, "intensity": intensity, "note": note, "edited": today_edited,
               "detail": today_detail}

    # week blocks (Mon..Sun): overrides > actual (past/today done) > template
    day_sum = _day_summary(9)

    def _week_days(week_monday: dt.date, ph: dict[str, Any] | None, goal: dict[str, Any] = goal) -> list[dict[str, Any]]:
        cfg = _config_for(goal)
        n_strength = (cfg.get("sessions") or {}).get("strength", 0)
        rest_budget = max(1, int(cfg.get("rest_days", 1)))
        goal_sport = "run" if goal.get("sport") == "run" else "bike"
        if goal.get("is_default") and not (cfg.get("sessions") or {}).get(goal_sport):
            goal_sport = "bike" if goal_sport == "run" else "run"
        scale = ph["scale"] if ph else 1.0
        phase = ph["phase"] if ph else None
        wctx = {**ctx, "monday": week_monday, "long_km": (ph or {}).get("long_km") or ctx.get("long_km"),
                "light": bool(ph and (ph.get("deload") or ph.get("easy") or phase == "Taper")) or bool(recovery.after(week_monday))}
        tmpl = tmpl_for(ph, goal)          # this week's layout (next week may differ: ramp/recovery)
        adj, special = rows_for(ph, week_monday, goal)
        # the race and the days after it stand above the plan's own reshuffle, only your own edits stay
        locked = {(week_monday + dt.timedelta(days=i)).isoformat() for i in (range(7) if ph and ph.get("is_race_week") else special)}
        race_days = {(week_monday + dt.timedelta(days=i)).isoformat() for i, r in special.items() if r[0] == "race"}
        overrides = {k: o for k, o in all_overrides.items() if k not in race_days and not (k in locked and o.get("auto"))}
        seconds = {k: o for k, o in all_seconds.items() if k not in race_days and not (k in locked and o.get("auto"))}
        p_rel = ph.get("rel", 0.8) if ph else 0.8
        p_long = ph.get("long_km") if ph else None
        sec_plan = {wd: x for wd, x in _planned_seconds(adj, n_strength, bool(ph and ph.get("is_race_week"))).items() if wd not in special}
        # planned rest days of this week count as budget (a race week has more than the usual ones)
        budget = max(rest_budget, sum(1 for r in adj.values() if r[0] == "rest"))
        # rest already taken this week: a PAST day with nothing logged, OR any day
        # (incl. today) whose only activity is recovery (yoga/mobility) — that counts
        # as the rest day. Once the weekly rest budget is used up, no further rest.
        rest_used = 0
        started = _started(goal)
        for i in range(7):
            d = week_monday + dt.timedelta(days=i)
            if d > today:
                break
            iso = d.isoformat()
            if iso not in day_sum:
                if d < today and iso >= started:
                    rest_used += 1
            elif day_sum[iso].get("recovery_only"):
                rest_used += 1
        # role of a hard session = its place in the PLANNED week. A skipped or finished day
        # must not turn the next one into another workout than the plan overview shows.
        plan_rows = {}
        for i in range(7):
            o = overrides.get((week_monday + dt.timedelta(days=i)).isoformat())
            plan_rows[i] = (o["kind"], o["sport"], o["title"]) if o and o.get("auto") else adj[i][:3]
        def _is_hard(row: tuple) -> bool:
            return row[0] in ("quality", "opener") and row[1] in ("run", "bike")

        roles: dict[str, list[str]] = {}     # per sport, in the order of the original week
        for i in [i for i in range(7) if _is_hard(adj[i])]:
            mine = roles.setdefault(adj[i][1], [])
            second_one = mine if ph and ph.get("focus") else any(roles.values())    # a focus counts per sport
            mine.append("q2" if second_one else "q1")

        def _role(wd: int, sp: str) -> str:
            """q1 or q2. A session moved by a reshuffle keeps the role of the one it
            replaces, so skipped days do not count as already used in that case."""
            auto = (overrides.get((week_monday + dt.timedelta(days=wd)).isoformat()) or {}).get("auto")
            n = 0
            for i in range(wd):
                day = week_monday + dt.timedelta(days=i)
                if _is_hard(plan_rows[i]) and plan_rows[i][1] == sp and not (
                        auto and day < today and day.isoformat() not in day_sum):
                    n += 1
            mine = roles.get(sp) or ["q1"]
            return mine[min(n, len(mine) - 1)]

        def _workout(wd: int, k: str, sp: str, role: str | None = None) -> dict[str, str] | None:
            """The concrete workout of a run/bike session on that weekday."""
            if ph and ph.get("focus"):
                wo = focus.session(ph, sp, role or _role(wd, sp), ctx.get("paces"), ctx.get("ftp")) if k == "quality" else None
                return wo and _true_length(wo, sp, k, wo["_title"], ctx)
            if not phase or sp not in ("run", "bike") or k not in ("quality", "long", "opener", "brick"):
                return None
            return _event_workout(role or (_role(wd, sp) if k == "quality" else k), sp, ph, ctx, _run_race(goal))

        def _planned_title(wd: int, k: str, sp: str, tt: str) -> str:
            wo = _workout(wd, k, sp)
            return wo["_title"] if wo else _key_title(sp, phase, tt) if (k == "quality" and phase) else tt
        days = []
        moved_to: dict[str, tuple[str, str]] = {}   # done-day iso → (planned weekday, title)
        moved_used: set = set()
        for i in range(7):
            d = week_monday + dt.timedelta(days=i)
            iso = d.isoformat()
            past = d < today
            done = iso in day_sum
            has_ov = iso in overrides
            auto_ov = has_ov and bool(overrides[iso].get("auto"))
            # auto overrides are the PLAN's own reshuffle, not "you changed this"
            edited = has_ov and not auto_ov and _is_real_edit(overrides[iso], tmpl[d.weekday()])
            skipped = False
            moved = False
            check = None
            pm = ((overrides[iso]["kind"], overrides[iso]["sport"]) if has_ov else adj[i][:2])
            so = seconds.get(iso)
            sec = ((so["kind"], so["sport"], so["title"], so["intensity"]) if so else
                   None if pm[0] == "rest" or pm[1] == "strength" else sec_plan.get(i))
            if sec and (sec[0] == "none" or iso < started):
                sec = None
            r_day, sec_done = _split_done(day_sum[iso], pm, sec, d == today) if done else (None, None)
            done = r_day is not None
            if has_ov and not done and not auto_ov:
                # the user's own choice → exactly what they picked, at their scale
                o = overrides[iso]
                k, sp, tt, inten = o["kind"], o["sport"], o["title"], o["intensity"]
                if sp == "strength" and k != "rest":
                    k, sp, tt, inten = STRENGTH[_size(tt)]
                # picked one of this week's own workouts by name → its real content
                own = next((w for r in ("q1", "q2") if k == "quality"
                            and (w := _workout(i, k, sp, r)) and w["_title"] == tt), None)
                base = {x: own[x] for x in ("dur", "dist", "text")} if own else _prescription(sp, k, tt, wctx)
                detail = _true_length(_scale_detail(base, o.get("scale") or 1.0), sp, k, tt, ctx)
            elif (past or d == today) and done:
                r = r_day
                sp, k = r["primary_sport"], r["kind"]
                extra = f" +{r['count'] - 1}" if r["count"] > 1 else ""
                size = _size_done(r["by_sport"][sp]["dur"]) if sp == "strength" else None
                tt = tr("Done: {a}", a=STRENGTH[size][2] if size else SPORT_NAME.get(sp, sp)) + extra
                inten = "hard" if r["kind"] == "quality" else "moderate" if r["kind"] == "long" else "easy"
                names = r["primary_name"] or tr("completed")
                if r["count"] > 1:
                    names += " (+ " + join(", ", r["others"]) + ")"
                detail = {"dur": _fmt_dur(r["total_dur"]),
                          "dist": f"{r['total_km']} km" if r["total_km"] else "", "text": names}
                # Soll-Ist: what was planned for this day vs. what the watch recorded
                po = overrides.get(iso) if has_ov else None
                pk, psp, ptt = (po["kind"], po["sport"], po["title"]) if po else adj[d.weekday()][:3]
                ptt = _planned_title(d.weekday(), pk, psp, ptt)
                check = _soll_ist(pk, psp, ptt, r, p_long if psp == ((ph or {}).get("long_sport") or goal_sport) else None)
            else:
                if auto_ov:   # rebalanced day → rendered exactly like a planned day
                    o = overrides[iso]
                    k, sp, tt, inten = o["kind"], o["sport"], o["title"], o["intensity"]
                else:
                    k, sp, tt, inten = adj[d.weekday()]
                skipped = False
                if past and iso < started:
                    k, inten, tt = "rest", "", tr("Rest day / mobility")
                    detail = {"dur": "", "dist": "", "text": tr("Your plan starts after this day.")}
                elif past and not done:
                    # nothing logged on a past day → treated as a rest day (planned
                    # rest OR a skipped training session). Keep the suggestion, but
                    # say clearly that a rest was taken instead — not misleading.
                    if k != "rest":
                        planned = _planned_title(d.weekday(), k, sp, tt)
                        # a key session done a day earlier/later = MOVED, not skipped
                        nb = None
                        if k in ("long", "quality"):
                            for off in (1, -1):
                                n = d + dt.timedelta(days=off)
                                ni = n.isoformat()
                                if (ni in day_sum and n <= today and n not in moved_used
                                        and _cls(day_sum[ni]["kind"]) == k
                                        and _cls(adj.get(n.weekday(), ("rest",))[0]) != k):
                                    nb = n
                                    break
                        if nb:
                            moved_used.add(nb)
                            moved_to[nb.isoformat()] = (DAY_NAMES[d.weekday()], planned)
                            k, moved, inten = "moved", True, ""
                            detail = {"dur": tr("moved"), "dist": "",
                                      "text": tr("Done on {a}. The plan here was: {planned}.", a=DAY_NAMES[nb.weekday()], planned=planned)}
                        else:
                            skipped = True
                            inten = "easy"
                            detail = {"dur": tr("skipped"), "dist": "",
                                      "text": tr("No training recorded, counts as a rest day. The plan was: {planned}.", planned=planned)}
                        tt = planned
                    else:
                        detail = {"dur": tr("Rest day"), "dist": "", "text": tr("Recovery / mobility")}
                elif k == "race":
                    detail = _race_detail(goal)
                elif wo := _workout(d.weekday(), k, sp):
                    tt = wo["_title"]
                    detail = {"dur": wo["dur"], "dist": wo["dist"], "text": wo["text"]}
                elif k == "rest":
                    detail = {"dur": tr("Rest day"), "dist": "", "text": tr("Recovery / mobility")}
                else:
                    if k == "quality" and phase:
                        tt = _key_title(sp, phase, tt)
                    detail = _true_length(_scale_detail(_prescription(sp, k, tt, wctx), 1.0 if k == "long" or i in special else scale), sp, k, tt, ctx)

            # No 2nd rest day: if the weekly rest budget is already used up by an
            # earlier (unplanned) rest, don't propose a further rest — offer a light
            # session instead. Applies whatever the source (template or override).
            if k == "rest" and not past and not done and rest_used >= budget and iso not in locked:
                k, sp = "easy", goal_sport
                tt = tr("Easy run") if sp == "run" else tr("Bike – endurance (zone 2)")
                inten = "easy"
                detail = _scale_detail(_prescription(sp, k, tt, wctx), scale)
                # keep the pace text in front: the watch export reads its targets from it
                detail["text"] += (tr(" This was a rest day. You already had one this week, so here is an easy session instead. If "
                                      "you need the break, take it."))
            second = None
            if sec_done:
                dur2 = day_sum[iso]["by_sport"][sec_done]
                if sec and sec[1] == sec_done:
                    k2, sp2, t2, i2 = sec
                else:
                    k2, sp2, t2, i2 = "strength", "strength", tr("Strength (small)"), "easy"
                if sp2 == "strength" and _size_done(dur2["dur"]) == "big":
                    t2 = tr("Strength (big)")
                second = {"sport": sp2, "kind": k2, "title": t2, "intensity": i2, "done": True, "skipped": False,
                          "check": _soll_ist(k2, sp2, t2, day_sum[iso], None),
                          "detail": {"dur": _fmt_dur(dur2["dur"]), "dist": f"{dur2['km']} km" if dur2["km"] else "", "text": ""}}
            elif sec and not (past and _size(sec[2]) == "small"):   # a missed small one is no topic
                k2, sp2, t2, i2 = sec
                second = {"sport": sp2, "kind": k2, "title": t2, "intensity": i2, "done": False, "skipped": past,
                          "check": None, "detail": _scale_detail(_prescription(sp2, k2, t2, wctx), scale)}
            if second:
                second["edited"] = bool(so) and not so.get("auto")
            days.append({"day": DAY_NAMES[d.weekday()], "date": iso, "weekday": d.weekday(), "second": second,
                         "sport": sp, "kind": k, "title": tt, "intensity": inten, "edited": edited,
                         "skipped": skipped, "moved": moved, "before": not done and not has_ov and iso < started,
                         "is_today": d == today, "past": past, "done": done,
                         "important": _is_important(k), "phase": ph["phase"] if ph else None,
                         "template_kind": tmpl[d.weekday()][0], "detail": detail, "check": check})
        for x in days:   # tell the done day which planned session it covered
            if x["date"] in moved_to:
                frm, title_ = moved_to[x["date"]]
                x["detail"] = {**x["detail"], "text": tr("{a}. Instead of {frm}: {title_}.", a=x['detail'].get('text', ''), frm=frm, title_=title_)}
                x["moved_from"] = frm
                x["check"] = None   # judged against another day's plan — don't mis-grade
        return days

    week = _week_days(monday, this_phase)
    next_week = _week_days(monday + dt.timedelta(days=7), phase_ctx["next"] if phase_ctx else None, next_goal or goal)
    # today's card = today's day in the week (one source of truth, phase-aware)
    tw = next((x for x in week if x["is_today"]), None)
    if tw:
        today_s.update({k2: tw[k2] for k2 in ("sport", "kind", "title", "intensity", "detail", "done", "check", "second")})
        if tw["done"]:
            today_s["edited"] = False
            today_s["note"] = None if tw["second"] and not tw["second"]["done"] else tr("Done for today.")
        elif y_hard and tw["kind"] in ("quality", "long") and not today_edited:
            # hint only: swapping the session is the athlete's call
            today_s["note"] = tr("Yesterday was hard or long. If your legs are heavy, take it easy today.")
    rows, special = rows_for(this_phase, monday)
    race_week = any(r[0] == "race" for r in rows.values())
    template = {**template, **{wd: r for wd, r in rows.items() if race_week or wd in special}}
    warnings = _week_warnings(week, template, goal)
    # fill bars from the ACTUAL week sessions (guaranteed consistent with the cards)
    fill = _fill_from_week(week, _fill_goal_sports(goal) if is_event else
                           [s for s in ("run", "bike") if (cfg.get("sessions") or {}).get(s)])
    return {"goal": goal, "today": today_s, "week": week, "next_week": next_week,
            "fill": fill, "warnings": warnings, "missed": join(" ", filter(None, (
                _missed_hint(week, template, overrides),
                _big_strength_hint(week, _started(goal)) if n_strength and not special else None))) or None,
            "has_event": not goal.get("is_default"),
            "phase": this_phase, "next_phase": phase_ctx["next"] if phase_ctx else None,
            "after": recovery.week_info(monday), "next_after": recovery.week_info(monday + dt.timedelta(days=7)),
            "race_prep": race_prep(goal) if is_event and goal["days_left"] <= 14 else None}


def _week_warnings(week: list[dict[str, Any]], template: dict, goal: dict[str, Any]) -> list[str]:
    """Always warn when a key session (quality/long) has been dropped this week —
    even for the default goal — because skipping a hard/long session is the thing
    the user most wants flagged. Counts total key sessions scheduled vs target;
    no per-day diff (after rebalancing every day is overridden → false flags).
    """
    warns = []
    planned_key = sum(1 for wd in range(7) if template[wd][0] in ("quality", "long"))
    now_key = sum(1 for d in week if d["kind"] in ("quality", "long"))
    if now_key < planned_key and week[0]["date"] >= _started(goal):     # not in a week that began before the first use
        warns.append(tr("Only {now_key} of {planned_key} hard or long sessions are left in this week. “Reshuffle "
                        "rest of week” brings them back.", now_key=now_key, planned_key=planned_key))
    rest_days = sum(1 for d in week if d["kind"] == "rest")
    if not goal.get("is_default") and rest_days >= 4 and rest_days > sum(1 for r in template.values() if r[0] == "rest"):
        warns.append(tr("{rest_days} rest days this week. That is probably too little training this close to an "
                        "event.", rest_days=rest_days))
    return warns


def _big_strength_hint(week: list[dict[str, Any]], started: str) -> str | None:
    """Rule: one big strength session every week. Says so when none is done or still planned."""
    if week[0]["date"] < started:
        return None                          # the first week is not a full one
    for d in week:
        for x in (d, d["second"]):
            if not x or x["sport"] != "strength" or x["kind"] == "rest" or x["skipped"]:
                continue
            if not x["done"] and not d["past"] and _size(x["title"]) == "big":
                return None
    if any(_size_done(_done_strength_s(d["date"])) == "big" for d in week):
        return None
    return (tr("Big strength (at least {BIG_MIN} min) is still missing this week. When you reshuffle, the "
               "app looks for a day, or you add it yourself as a second session.", BIG_MIN=BIG_MIN))


def _done_strength_s(date: str) -> float:
    return sum(a.get("duration_s") or 0 for a in db.get_activities("strength", since=date)
               if (a.get("start_time") or "")[:10] == date)


def _missed_hint(week: list[dict[str, Any]], template: dict, overrides: dict[str, Any]) -> str | None:
    """A hard or long session was skipped and nothing replaces it yet. Silent once the
    week was reshuffled after that day, or when no day is left to catch up on."""
    planned = lambda d: _cls((overrides.get(d["date"]) or {}).get("kind") or template[d["weekday"]][0])
    missed = []
    for cls in ("quality", "long"):
        have = sum(1 for d in week if not d["skipped"] and not d["moved"]
                   and (_cls(d["kind"]) == cls or (d["done"] and planned(d) == cls)))
        lost = [d for d in week if d["skipped"] and _cls(d["kind"]) == cls]
        gap = sum(1 for wd in range(7) if _cls(template[wd][0]) == cls) - have
        missed += lost[:max(0, gap)]
    if not missed or not any(not d["past"] and not d["is_today"] for d in week):
        return None
    if any(o.get("auto") and day > missed[-1]["date"] for day, o in overrides.items()
           if week[0]["date"] <= day <= week[-1]["date"]):
        return None
    bare = lambda title: apply(lambda s: re.sub(r"^\w+ – ", "", s), title)      # without "Bike – "
    names = join(tr(" and "), [tr("“{title}” ({day})", title=bare(d["title"]), day=d["day"]) for d in missed])
    return tr("Missed: {names}. When you reshuffle, the app looks for another day if one still fits.", names=names)
