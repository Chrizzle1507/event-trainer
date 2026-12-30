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

from . import analytics, db, focus, planner
from .i18n import apply, day as short_day, join, num, tr

DAY_NAMES = [tr("Mon"), tr("Tue"), tr("Wed"), tr("Thu"), tr("Fri"), tr("Sat"), tr("Sun")]
SPORT_NAME = {"run": tr("Running"), "bike": tr("Cycling"), "swim": tr("Swimming"), "strength": tr("Strength"), "other": tr("Other")}
TYPE_NAME = {"yoga": "Yoga", "hiit": "HIIT", "hiking": tr("Hiking"), "indoor_cardio": "Cardio", "elliptical": tr("Elliptical")}


def _fmt_dur(s: float | None) -> str:
    m = int((s or 0) / 60)
    return f"{m} min" if m < 60 else f"{m // 60}:{m % 60:02d} h"


def _scale_detail(det: dict[str, str], f: float) -> dict[str, str]:
    """Scale a session by factor f (shortening). dur/dist scale numerically; the
    workout TEXT scales its *volume* — rep count, or the main block's minutes —
    while intensity targets (watts, paces in parentheses / M:SS) stay untouched."""
    if not f or abs(f - 1.0) < 0.01 or det.get("fixed"):   # strength keeps its length
        return det

    def sc_num(s: str) -> str:
        return re.sub(r"\d+(?:[.,]\d+)?",
                      lambda m: f"{round(float(m.group().replace(',', '.')) * f):g}", s)

    def sc_text(s: str) -> str:
        if not s:
            return s
        holds: list[str] = []

        def stash(m):
            holds.append(m.group())
            return f"\x00{len(holds) - 1}\x00"

        s = re.sub(r"\([^)]*\)", stash, s)   # protect targets like (~204–216 W)
        s = re.sub(r"\d+:\d+", stash, s)      # protect pace/time tokens like 3:56

        reps = re.search(r"\d+(?:[–\-]\d+)?\s*[×x]", s)
        if reps:                              # interval session → scale rep count(s)
            def rep_sub(m):
                a = max(1, round(int(m.group(1)) * f))
                if m.group(2):
                    b = max(a, round(int(m.group(2)) * f))
                    return f"{a}–{b}{m.group(3)}" if b > a else f"{a}{m.group(3)}"
                return f"{a}{m.group(3)}"
            s = re.sub(r"(\d+)(?:[–\-](\d+))?(\s*[×x])", rep_sub, s)
        else:                                 # continuous block → scale its longest minutes
            ranges = list(re.finditer(r"(\d+)[–\-](\d+)(\s*min)", s))
            if ranges:                        # e.g. "20–30 min" → scale both bounds
                top = max(ranges, key=lambda m: int(m.group(2)))
                a = max(1, round(int(top.group(1)) * f))
                b = max(a, round(int(top.group(2)) * f))
                s = s[:top.start()] + f"{a}–{b}{top.group(3)}" + s[top.end():]
            else:
                mins = list(re.finditer(r"(\d+)(\s*min)", s))
                if mins:
                    top = max(mins, key=lambda m: int(m.group(1)))
                    s = s[:top.start()] + f"{max(1, round(int(top.group(1)) * f))}{top.group(2)}" + s[top.end():]

        return re.sub(r"\x00(\d+)\x00", lambda m: holds[int(m.group(1))], s)

    return {"dur": apply(sc_num, det["dur"]), "dist": apply(sc_num, det["dist"]), "text": apply(sc_text, det.get("text", ""))}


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
BIG_MIN, SMALL_MIN = 45, 15
STRENGTH = {"big": ("strength", "strength", tr("Strength (big)"), "moderate"),
            "small": ("strength", "strength", tr("Strength (small)"), "easy")}


def _size(title: str) -> str:
    """'big' / 'small' for a planned strength session (old titles count as big)."""
    t = title.lower()
    return "small" if "small" in t or "stabi" in t else "big"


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


def _plan_anchor(goal: dict[str, Any]) -> tuple[str, float]:
    """Fixed plan start (Monday) + the weekly run km at that start. Stored in the
    event config so phases & recovery weeks stay put in the calendar. Events
    created before anchoring existed get anchored on first use."""
    cfg = goal.get("config") or {}
    if cfg.get("plan_start"):
        return cfg["plan_start"], float(cfg.get("start_km") or analytics.current_weekly_km("run"))
    today = dt.date.today()
    start = (today - dt.timedelta(days=today.weekday())).isoformat()
    start_km = analytics.current_weekly_km("run")
    if goal.get("id"):
        newcfg = {**_config_for(goal), "plan_start": start, "start_km": start_km}
        db.set_event_config(goal["id"], newcfg)
        goal["config"] = newcfg
    return start, start_km


def _plan_for(goal: dict[str, Any]) -> dict[str, Any]:
    start, start_km = _plan_anchor(goal)
    return planner.generate_plan("run", goal["date"], goal.get("target_km") or 10.0,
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
    return _cfg_for_week(cfg, ph["week_no"], ph["phase"], bool(ph.get("deload")), ph.get("ramp_week"))


def _cfg_for_week(cfg: dict[str, Any], week_no: int | None = None, phase: str | None = None,
                  deload: bool = False, ramp_week: int | None = None) -> dict[str, Any]:
    """The configuration that actually applies in a given plan week.

    - Run ramp: from `ramp_week` on, run count goes up to `run_ramp_to`.
    - Hard sessions are NOT a setting any more, they follow the phase: one hard
      run (type by phase) + one hard bike session on the trainer whenever bike
      sessions are configured. Pure runners with 4+ runs get a 2nd hard run in
      Build/Peak. Recovery week: the hard run goes, the (joint-friendly) bike
      session stays, everything ~25 % shorter."""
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


def _phase_context(goal: dict[str, Any], monday: dt.date) -> dict[str, Any] | None:
    """Long-term periodisation: derive the current & next week's training phase
    (Base/Build/Peak/Taper), a volume scale and the long-session distance from a
    real event plan. Volume ramps toward the event and drops in the taper."""
    if goal.get("is_default"):
        return focus.context(_config_for(goal), monday, (_run_paces() or {}).get("e_min"))
    if goal.get("sport") not in ("run", "tri"):
        return None
    try:
        plan = _plan_for(goal)
    except Exception:  # noqa: BLE001
        return None
    if plan.get("error"):
        return None
    # Phases & recovery weeks come from the ANCHORED plan (fixed in the calendar).
    # Volume scale + long distance are derived from the phase and the RACE distance.
    race = goal.get("target_km") or 10.0
    long_sport = "run" if goal.get("sport") == "run" else "bike"
    peak = plan.get("peak_weekly_km") or 1
    by_start = {w["start"]: w for w in plan["weeks"]}
    cfg = _config_for(goal)
    ramp_week = _ramp_week(cfg, plan["weeks"])
    # this/next week follow what you ACTUALLY run: the plan never asks for a
    # sudden jump above ~130 % of your recent volume (no catch-up overload)
    recent = analytics.current_weekly_km("run")
    cap = max(recent, plan.get("current_weekly_km") or 0) * 1.3 + 5

    def info(mon: dt.date):
        w = by_start.get(mon.isoformat())
        if not w:
            return None
        deload = bool(w.get("recovery"))
        rel = min(1.0, min(w.get("target_km") or 0, cap) / peak) if peak else 0.8
        cw = _cfg_for_week(cfg, w["week"], w["phase"], deload, ramp_week)
        return {"phase": w["phase"], "scale": _rel_scale(rel, w.get("is_race_week")),
                "long_km": _long_km_rel(long_sport, race, rel), "rel": rel,
                "recovery": deload, "deload": deload, "note": w.get("note"),
                "week_no": w["week"], "total": plan["weeks_total"],
                "is_race_week": w.get("is_race_week"),
                "runs": cw["sessions"].get("run", 0),
                "ramp_start": bool(ramp_week) and w["week"] == ramp_week,
                "ramp_week": ramp_week}

    return {"this": info(monday), "next": info(monday + dt.timedelta(days=7))}


# Triathlon bike leg inferred from the run-leg distance (for long-ride sizing).
TRI_BIKE_LEG = {5.0: 20.0, 10.0: 40.0, 21.1: 90.0, 42.2: 180.0}


# Progression driven by the planner's week-to-week ramp (0..1 with recovery dips).
def _rel_scale(rel: float, is_race_week: bool = False) -> float:
    if is_race_week:
        return 0.5
    return round(0.72 + 0.53 * max(0.0, min(1.0, rel)), 2)


def _long_km_rel(long_sport: str, race: float, rel: float) -> int:
    rel = max(0.0, min(1.0, rel))
    if long_sport == "bike":
        leg = TRI_BIKE_LEG.get(round(race, 1), race * 4)
        mult = 1.9 if leg <= 25 else 1.6 if leg <= 50 else 1.2 if leg <= 100 else 0.95
        peak = leg * mult
        return round(peak * (0.55 + 0.45 * rel))
    cap = min(race * 0.85, 32) if race >= 30 else race
    floor = 10.0 if race >= 8 else race * 0.8
    return round(floor + (cap - floor) * rel)


# Phase-specific key workout titles (so weeks differ in intensity type, not just volume).
RACE_NAME = {21.0975: tr("a half marathon"), 42.195: tr("a marathon")}

KEY_TITLE = {
    ("run", "Base"): tr("Tempo run / fartlek"), ("run", "Build"): tr("Threshold intervals"),
    ("run", "Peak"): tr("VO₂max intervals"), ("run", "Taper"): tr("Short sharpener"),
    ("bike", "Base"): tr("Bike – sweet spot 3×12"), ("bike", "Build"): tr("Bike – threshold 2×20"),
    ("bike", "Peak"): tr("Bike – VO₂max 5×4"), ("bike", "Taper"): tr("Bike – short openers"),
}


def _key_title(sport: str, phase: str, default: str) -> str:
    return KEY_TITLE.get((sport, phase), default)


def _week_rel(plan_week: dict[str, Any], peak_km: float) -> float:
    return min(1.0, (plan_week.get("target_km") or 0) / peak_km) if peak_km else 0.8


def _phase_week(template: dict[int, tuple], phase: str, is_race_week: bool = False,
                n_strength: int = 0) -> list[tuple]:
    """Adjust the weekly layout for a phase (INCLUDING rest days).

    Taper/race week: drop hard intervals (keep one short opener), add rest days,
    keep the long reduced. Base/Build/Peak keep the full configured week."""
    days = [(wd,) + template[wd] for wd in range(7)]
    if phase != "Taper" and not is_race_week:
        return days
    out, seen_q, easy_dropped = [], False, False
    for wd, kind, sp, title, inten in days:
        if is_race_week and kind in ("quality", "long", "easy", "endurance"):
            # race week: everything very light, mostly rest + one opener
            if not seen_q:
                out.append((wd, "opener", sp, tr("Short opener"), "moderate")); seen_q = True
            else:
                out.append((wd, "rest", "run", tr("Rest day"), "easy"))
        elif kind == "quality":
            if not seen_q:
                out.append((wd, "opener", sp, tr("Short opener"), "moderate")); seen_q = True
            else:
                out.append((wd, "rest", "run", tr("Rest day"), "easy"))
        elif kind in ("easy", "endurance") and not easy_dropped:
            out.append((wd, "rest", "run", tr("Rest day"), "easy")); easy_dropped = True
        else:
            out.append((wd, kind, sp, title, inten))
    if is_race_week:        # strength as far away from the race as possible
        wd = next((r[0] for r in out if r[2] == "strength"), None)
        if wd and out[0][1] == "rest":
            out[0], out[wd] = (0,) + out[wd][1:], (wd,) + out[0][1:]
        elif wd is None and n_strength:
            first = next((i for i, r in enumerate(out) if r[1] == "rest"), None)
            if first is not None:
                out[first] = (first,) + STRENGTH["big"]
    return out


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
    weekly_hours = cfg.get("weekly_hours", 8)
    long_sport = next((sp for kind, sp in _sessions_from_config(cfg, ev["sport"], True) if kind == "long"),
                      "run" if ev["sport"] == "run" else "bike")
    ramp_week = _ramp_week(cfg, plan["weeks"])
    ctx = {"paces": _run_paces(goal), "ftp": analytics.estimate_ftp()}
    peak = plan.get("peak_weekly_km") or 1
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
        phase, race_wk = w["phase"], w.get("is_race_week")
        rel = _week_rel(w, peak)
        recovery = bool(w.get("recovery"))
        scale = _rel_scale(rel, race_wk)
        long_km = _long_km_rel(long_sport, race, rel)
        wctx = {**ctx, "long_km": long_km}
        cw = _cfg_for_week(cfg, w["week"], phase, recovery, ramp_week)   # ramp / recovery / hard sessions
        template = _layout_from_config(cw, ev["sport"], True)
        layout = _phase_week(template, phase, race_wk, cw["sessions"].get("strength", 0))   # 7 days incl. rest, phase-adjusted
        sess_list, key, q_idx = [], [], 0
        for wd, kind, sp, title, inten in layout:
            if kind == "rest":
                det = {"dur": tr("Rest day"), "dist": "", "text": tr("Recovery / mobility")}
            elif sp in ("run", "bike") and kind in ("quality", "long", "opener", "brick"):
                role = "brick" if kind == "brick" else ("long" if kind == "long" else ("q1" if q_idx == 0 else "q2"))
                if kind in ("quality", "opener"):
                    q_idx += 1
                r2 = "q2" if kind == "opener" else role
                wo = (_run_workout(r2, phase, rel, ctx.get("paces"), long_km, w["week"]) if sp == "run"
                      else _bike_workout(r2, phase, rel, ctx.get("ftp"), long_km, w["week"]))
                title = wo["_title"]
                det = {"dur": wo["dur"], "dist": wo["dist"], "text": wo["text"]}
            else:
                if kind == "quality":
                    title = _key_title(sp, phase, title)
                s = 1.0 if kind == "long" else scale
                det = _scale_detail(_prescription(sp, kind, title, wctx), s)
            if kind == "quality":
                key.append({"sport": sp, "title": title})
            sess_list.append({"day": DAY_NAMES[wd], "sport": sp, "kind": kind, "title": title,
                              "dur": det["dur"], "dist": det["dist"], "text": det.get("text", ""),
                              "important": _is_important(kind), "rest": kind == "rest"})
        for wd, (kind, sp, title, inten) in sorted(_planned_seconds(
                {r[0]: r[1:] for r in layout}, cw["sessions"].get("strength", 0), race_wk).items(), reverse=True):
            det = _prescription(sp, kind, title, wctx)
            sess_list.insert(wd + 1, {"day": DAY_NAMES[wd], "sport": sp, "kind": kind, "title": title,
                                      "dur": det["dur"], "dist": "", "text": det["text"], "second": True,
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
            "week": w["week"], "date": w["start"], "phase": phase, "recovery": recovery,
            "hours": round(weekly_hours * scale, 1), "sessions": len(counted),
            "rest_days": sum(1 for d in layout if d[1] == "rest"),
            "long": {"sport": long_sport, "km": long_km, "title": SESSION_DEF[("long", long_sport)][2]} if has_long else None,
            "key": key, "sessions_list": sess_list, "started": started, "done_count": done_count,
            "is_race_week": race_wk, "note": w.get("note"),
            "deload": recovery, "runs": cw["sessions"].get("run", 0),
            "ramp_start": bool(ramp_week) and w["week"] == ramp_week,
            "current": w["start"] == this_monday,
        })
    return {"event": {**ev, "config": cfg}, "weeks_total": plan["weeks_total"], "weeks": weeks,
            "peak_hours": round(weekly_hours * 1.1, 1), "ramp_week": ramp_week,
            "recommendation": recommendation(goal, cfg), "race_prep": race_prep(goal)}


def _run_paces(goal: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Concrete pace anchors from the athlete's best efforts (mm:ss/km).
    Marathon pace (MT) = the GOAL pace when training for a marathon with a goal
    time — race-specific work is done at the pace you want to run, not at a
    prediction."""
    pot = analytics._project(analytics.best_efforts())
    if not pot:
        return None
    t = {x["label"]: x["time_s"] for x in pot["predictions"]}
    p5, p10 = t["5 km"] / 5, t["10 km"] / 10
    mp = (t["Marathon"] / 42.195) if t.get("Marathon") else p10 + 45   # marathon pace s/km
    if goal and goal.get("goal_time_s") and (goal.get("target_km") or 0) >= 30 \
            and goal.get("sport") == "run":
        mp = goal["goal_time_s"] / goal["target_km"]
    hm = (t["Half marathon"] / 21.0975) if t.get(tr("Half marathon")) else p10 + 12
    f = analytics._fmt_pace
    return {"interval": f(p5), "tempo_lo": f(p10), "tempo_hi": f(p10 + 15),
            "easy_lo": f(p10 + 75), "easy_hi": f(p10 + 100), "easy_min_per_km": (p10 + 88) / 60,
            "I": f(p5), "T": f(hm), "MP": f(mp), "E": f(p10 + 85),
            "e_min": (p10 + 85) / 60}


def _lerp(rel: float, lo: int, hi: int) -> int:
    return round(lo + (hi - lo) * max(0.0, min(1.0, rel)))


def _run_workout(role: str, phase: str, rel: float, p: dict[str, Any], long_km: int,
                 week: int = 0) -> dict[str, str]:
    """A specific, phase- and progression-aware running workout (Pfitzinger/Daniels-style).

    role: 'long' | 'q1' (threshold/LT) | 'q2' (intervals/VO2max). rel = 0..1 overall
    progression so reps/volume grow week to week; paces come from the athlete's data.
    `week` rotates between real workout variants so consecutive weeks aren't
    carbon copies — the same physiological target, different session.
    """
    e_min = p.get("e_min", 5.6) if p else 5.6
    P = (lambda k, d: (p or {}).get(k, d))
    T, I, MP, HM, E = P('T', '4:05'), P('I', '3:49'), P('MP', '4:20'), P('T', '4:12'), P('E', '5:30')

    def pick(variants):  # rotate within each list by week
        t = variants[week % len(variants)]
        return {"dur": t[1], "dist": t[2], "_title": t[0], "text": t[3]}

    if role == "long":
        km = long_km
        mins = round(km * e_min)
        if phase == "Base":
            variants = [
                (tr("Long run (easy)"), f"~{mins} min", f"{km} km", tr("steady all the way at {E}/km (zone 2), aerobic base.", E=E)),
                (tr("Long run (progressive)"), f"~{mins} min", f"{km} km", tr("first half easy, second half building steadily to {E}/km.", E=E)),
                (tr("Long run + strides"), f"~{mins} min", f"{km} km", tr("easy at {E}/km, then 6×100 m strides to finish fresh.", E=E)),
            ]
        elif phase == "Build":
            mp = _lerp(rel, 4, 12)
            variants = [
                (tr("Long run + {mp} km at MP", mp=mp), f"~{mins} min", f"{km} km", tr("easy, the last {mp} km at marathon pace ({MP}/km).", mp=mp, MP=MP)),
                (tr("Long run (negative split)"), f"~{mins} min", f"{km} km", tr("km {a}–{km} brisk, towards marathon pace ({MP}/km).", a=max(2, km - mp), km=km, MP=MP)),
                (tr("Long run (MP blocks)"), f"~{mins} min", f"{km} km", tr("{a}×2 km at marathon pace ({MP}/km) spread out, the rest easy.", a=max(2, mp // 2), MP=MP)),
                (tr("Long run (fast finish)"), f"~{mins} min", f"{km} km", tr("steady, the last 3 km quick towards half marathon pace ({HM}/km).", HM=HM)),
            ]
        elif phase == "Peak":
            block = _lerp(rel, 12, 18); a = max(2, km - block)
            variants = [
                (tr("Long run (race simulation)"), f"~{mins} min", f"{km} km", tr("km {a}–{km} at marathon pace ({MP}/km), the rest easy.", a=a, km=km, MP=MP)),
                (tr("Long run (HM+MP combo)"), f"~{mins} min", f"{km} km", tr("5 km @ half marathon pace ({HM}/km) in the middle, then {a} km @ MP ({MP}/km).", HM=HM, a=max(3, block // 2), MP=MP)),
                (tr("Long run (long MP blocks)"), f"~{mins} min", f"{km} km", tr("3×{a} km @ marathon pace ({MP}/km), 2 km easy in between.", a=max(3, block // 3), MP=MP)),
            ]
        else:  # Taper
            variants = [(tr("Long run (taper)"), f"~{mins} min", f"{km} km", tr("short and easy, pick it up to {MP}/km for the last 3 km.", MP=MP))]
        out = pick(variants)
        if phase in ("Build", "Peak") and km >= 20:  # the gut needs training too
            out["text"] += tr(" Practise fuelling: from ~40 min on, every 30 min one gel and a sip of water, as on race "
                              "day.")
        return out

    if role == "q1":  # threshold / marathon-specific family
        if phase == "Base":
            m = _lerp(rel, 12, 22)
            return pick([
                (tr("Tempo run"), "~50 min", "~10 km", tr("15 min warm-up · {m} min at threshold pace ({T}/km) · 10 min cool-down.", m=m, T=T)),
                (tr("Cruise intervals"), "~50 min", "~10 km", tr("15 min warm-up · 3×{a} min @ {T}/km, 90 s jog · cool-down.", a=max(4, m // 3), T=T)),
                (tr("Progression run"), "~55 min", "~11 km", tr("build steadily to threshold pace over the last {a} min ({T}/km).", a=max(6, m // 2), T=T)),
                (tr("Steady-state run"), "~55 min", "~11 km", tr("20 min warm-up · {a} min brisk and even, just below threshold ({MP}/km) · cool-down.", a=max(6, m - 4), MP=MP)),
            ])
        if phase == "Build":
            b = _lerp(rel, 12, 20)
            return pick([
                (tr("LT intervals (threshold)"), "~60 min", "~12 km", tr("15 min warm-up · 2×{b} min at threshold ({T}/km), 3 min jog · cool-down.", b=b, T=T)),
                (tr("Threshold cruise"), "~60 min", "~12 km", tr("15 min warm-up · {a}×5 min @ {T}/km, 60–90 s jog · cool-down.", a=max(3, b // 4), T=T)),
                (tr("Continuous tempo run"), "~60 min", "~12 km", tr("15 min warm-up · {a} min non-stop at threshold pace ({T}/km) · cool-down.", a=b + 4, T=T)),
                (tr("Alternating pace (MP/HM)"), "~65 min", "~13 km", tr("15 min warm-up · {a}×(1 km @ HM {HM} / 1 km @ MP {MP}) · cool-down.", a=max(3, b // 3), HM=HM, MP=MP)),
                (tr("Marathon strength"), "~70 min", "~14 km", tr("15 min warm-up · {a}×1 km @ marathon pace ({MP}/km), only 400 m jog · cool-down (Hansons).", a=max(4, b // 3), MP=MP)),
            ])
        if phase == "Peak":
            km = _lerp(rel, 6, 10)
            return pick([
                (tr("Race pace run"), "~65 min", "~13 km", tr("15 min warm-up · {km} km at marathon pace ({MP}/km) · cool-down.", km=km, MP=MP)),
                (tr("Marathon pace blocks"), "~65 min", "~13 km", tr("15 min warm-up · 2×{a} km @ {MP}/km, 3 min jog · cool-down.", a=max(2, km // 2), MP=MP)),
                (tr("Half marathon pace test"), "~60 min", "~12 km", tr("15 min warm-up · {a} km at half marathon pace ({HM}/km) · cool-down.", a=max(4, km - 2), HM=HM)),
                (tr("Long MP/HM alternation"), "~70 min", "~14 km", tr("15 min warm-up · {a}×(2 km @ MP {MP} / 1 km @ HM {HM}) · cool-down.", a=max(2, km // 3), MP=MP, HM=HM)),
            ])
        return pick([(tr("Short opener"), "~35 min", "~7 km", tr("10 min warm-up · 4×1 min brisk ({T}/km) · easy cool-down.", T=T))])

    # role == "q2": VO2max / interval family
    if phase == "Base":
        r = _lerp(rel, 6, 10)
        return pick([
            (tr("Fartlek"), "~45 min", "~9 km", tr("{r}×(1 min brisk / 1 min easy) on rolling terrain, by feel.", r=r)),
            (tr("Strides + short efforts"), "~45 min", "~9 km", tr("6×100 m strides · then {a}×1 min brisk ({I}/km) / 2 min jog.", a=max(4, r - 2), I=I)),
            (tr("Hill sprints"), "~40 min", "~8 km", tr("{a}×20 s hard uphill / easy jog back down · focus on form.", a=r + 2)),
            (tr("Strides + 200s"), "~45 min", "~9 km", tr("easy · {a}×200 m quick ({I}/km) / 200 m jog, for leg speed.", a=max(4, r - 1), I=I)),
        ])
    if phase == "Build":
        r = _lerp(rel, 5, 8)
        return pick([
            (tr("Strength endurance intervals"), "~55 min", "~11 km", tr("15 min warm-up · {r}×1000 m @ {T}/km (400 m jog) · cool-down.", r=r, T=T)),
            (tr("VO₂max 800s"), "~55 min", "~11 km", tr("15 min warm-up · {a}×800 m @ {I}/km (2 min jog) · cool-down.", a=r + 2, I=I)),
            (tr("3-min intervals"), "~55 min", "~11 km", tr("15 min warm-up · {a}×3 min @ {I}/km / 2 min jog · cool-down.", a=max(4, r), I=I)),
            (tr("Yasso 800s"), "~60 min", "~12 km", tr("15 min warm-up · {a}×800 m evenly hard ({I}/km) / 400 m jog · cool-down (Yasso).", a=r + 2, I=I)),
            (tr("Mile repeats"), "~60 min", "~12 km", tr("15 min warm-up · {a}×1600 m @ 10k pace ({T}/km) (600 m jog) · cool-down.", a=max(3, r - 1), T=T)),
        ])
    if phase == "Peak":
        r = _lerp(rel, 5, 6); rep = 1000 if rel < 0.6 else 1200
        return pick([
            (tr("VO₂max intervals"), "~55 min", "~11 km", tr("15 min warm-up · {r}×{rep} m @ {I}/km (2–3 min jog) · cool-down.", r=r, rep=rep, I=I)),
            (tr("1200s @ VO₂max"), "~55 min", "~11 km", tr("15 min warm-up · 5×1200 m @ {I}/km (3 min jog) · cool-down.", I=I)),
            (tr("400 m sets"), "~50 min", "~10 km", tr("15 min warm-up · 3×(4×400 m) @ {I}/km fast, 200 m jog / 3 min between sets · cool-down.", I=I)),
            (tr("2000s @ 5-10k"), "~60 min", "~12 km", tr("15 min warm-up · 3×2000 m @ 5–10k pace ({I}/km) (3 min jog) · cool-down.", I=I)),
        ])
    return pick([(tr("Sharpener"), "~30 min", "~6 km", tr("5×1 min brisk ({I}/km) / 2 min easy, to wake up the legs.", I=I))])


def _bike_workout(role: str, phase: str, rel: float, ftp: int | None, long_km: int,
                  week: int = 0) -> dict[str, str]:
    """Progressive cycling workout (Sweetspot → Threshold → VO2max) with watts.
    `week` rotates between variants so consecutive weeks differ."""
    w = (lambda lo, hi: f" (~{round(ftp * lo)}–{round(ftp * hi)} W)" if ftp else "")
    v = week % 3
    if role == "long":
        mins = round(long_km / 28 * 60)
        dur = f"~{mins} min" if mins < 90 else f"~{round(mins / 60, 1):g} h"
        if phase == "Base":
            text = tr("steady in zone 2{a}, even effort, cadence 85–95.", a=w(.56, .75))
        elif phase == "Build":
            m = _lerp(rel, 20, 45)
            text = tr("long ride with {m} min at sweet spot{a} mixed in.", m=m, a=w(.88, .93))
        elif phase == "Peak":
            text = tr("race simulation: 3×15 min at race watts{a}, practise fuelling.", a=w(.9, .98))
        else:
            text = tr("shorter and easy, 3×2 min openers{a}.", a=w(.95, 1.05))
        return {"dur": dur, "dist": f"~{long_km} km", "text": text, "_title": tr("Long bike ride")}
    if role == "q1":  # sweetspot / threshold
        if phase == "Base":
            r = _lerp(rel, 3, 4)
            return {"dur": "~75 min", "dist": "~35 km", "_title": tr("Bike – sweet spot"),
                    "text": tr("20 min warm-up · {r}×12 min sweet spot{a} (5 min easy) · cool-down.", r=r, a=w(.88, .93))}
        if phase == "Build":
            r = _lerp(rel, 2, 3)
            bvar = [
                (tr("Bike – threshold"), tr("20 min warm-up · {r}×20 min at threshold{a} (5 min easy) · cool-down.", r=r, a=w(.95, 1.05))),
                (tr("Bike – over-unders"), tr("20 min warm-up · {a}×10 min (2 min over/1 min under threshold{b}) · cool-down.", a=max(2, r), b=w(.95, 1.08))),
                (tr("Bike – long sweet spot"), tr("20 min warm-up · {a}×15 min sweet spot{b} (4 min easy) · cool-down.", a=r + 1, b=w(.88, .94))),
            ][v]
            return {"dur": "~80 min", "dist": "~38 km", "_title": bvar[0], "text": bvar[1]}
        if phase == "Peak":
            return {"dur": "~80 min", "dist": "~38 km", "_title": tr("Bike – race watts"),
                    "text": tr("20 min warm-up · 3×12 min at race watts{a} · cool-down.", a=w(.9, .98))}
        return {"dur": "~45 min", "dist": "~18 km", "_title": tr("Bike – openers"),
                "text": tr("3×2 min brisk{a} / 3 min easy, to wake up the legs.", a=w(.95, 1.05))}
    if role == "q2":  # the hard trainer session (joint-friendly intensity), rotating
        def pick(vs):
            t = vs[week % len(vs)]
            return {"dur": t[1], "dist": t[2], "_title": t[0], "text": t[3]}
        if phase == "Base":
            r = _lerp(rel, 3, 4)
            return pick([
                (tr("Bike – sweet spot"), "~70 min", "~32 km", tr("15 min warm-up · {r}×12 min sweet spot{a} (4 min easy) · cool-down.", r=r, a=w(.88, .93))),
                (tr("Bike – tempo blocks"), "~70 min", "~32 km", tr("15 min warm-up · 2×{a} min tempo{b} (5 min easy) · cool-down.", a=15 + 5 * (r - 3), b=w(.76, .87))),
                (tr("Bike – over-unders"), "~65 min", "~30 km", tr("15 min warm-up · {r}×6 min (2 min over{a} / 1 min under{b}) · cool-down.", r=r, a=w(1.0, 1.05), b=w(.88, .92))),
                (tr("Bike – cadence + sprints"), "~65 min", "~28 km", tr("10 min warm-up · 5×1 min cadence 110+ (1 min easy) · 6×15 s sprints{a} (75 s easy) · 2×10 "
                                                                           "min sweet spot{b} (4 min easy) · cool-down.", a=w(1.2, 1.6), b=w(.88, .93))),
            ])
        if phase == "Build":
            r = _lerp(rel, 4, 6)
            return pick([
                (tr("Bike – VO₂max 3 min"), "~65 min", "~30 km", tr("15 min warm-up · {r}×3 min VO₂max{a} (3 min easy) · cool-down.", r=r, a=w(1.06, 1.15))),
                (tr("Bike – 30/30"), "~60 min", "~28 km", tr("15 min warm-up · 3×{a}×(30 s hard{b} / 30 s easy), 5 min between sets · cool-down.", a=r + 4, b=w(1.15, 1.3))),
                (tr("Bike – VO₂max 5 min"), "~70 min", "~32 km", tr("15 min warm-up · {a}×5 min VO₂max{b} (4 min easy) · cool-down.", a=max(3, r - 1), b=w(1.05, 1.12))),
                (tr("Bike – threshold"), "~70 min", "~32 km", tr("15 min warm-up · 2×{a} min at threshold{b} (5 min easy) · cool-down.", a=12 + 2 * (r - 4), b=w(.95, 1.03))),
            ])
        if phase == "Peak":
            r = _lerp(rel, 5, 6)
            return pick([
                (tr("Bike – VO₂max 4 min"), "~65 min", "~30 km", tr("15 min warm-up · {r}×4 min hard{a} (4 min easy) · cool-down.", r=r, a=w(1.06, 1.2))),
                (tr("Bike – 40/20"), "~60 min", "~28 km", tr("15 min warm-up · 3×8×(40 s hard{a} / 20 s easy), 5 min between sets · cool-down.", a=w(1.1, 1.25))),
                (tr("Bike – short threshold"), "~60 min", "~28 km", tr("15 min warm-up · 3×8 min at threshold{a} (4 min easy) · cool-down.", a=w(.97, 1.03))),
            ])
        return {"dur": "~40 min", "dist": "~16 km", "_title": tr("Bike – sharpener"),
                "text": tr("4×1 min brisk{a} / 2 min easy.", a=w(1.05, 1.15))}
    # brick
    return {"dur": "~90 min", "dist": "~40 km + 3 km", "_title": tr("Brick (bike→run)"),
            "text": tr("60–75 min on the bike at race effort{a}, then straight into a 3–5 km run, building to race "
                       "pace.", a=w(.85, .95))}


def _prescription(sport: str, kind: str, title: str, ctx: dict[str, Any]) -> dict[str, str]:
    """Return {dur, dist, text} — concrete, with explicit duration & distance."""
    p = ctx.get("paces")
    long_km = ctx.get("long_km")
    tl = title.lower()
    if kind == "rest":
        return {"dur": tr("Rest day"), "dist": "", "text": tr("Mobility, stretching, maybe strength or core. Recovery is part of training.")}
    if sport == "strength":
        if _size(title) == "small":
            return {"dur": "20–30 min", "dist": "", "fixed": True, "text": tr("Core, hips and stability. Fine to skip if it does not fit.")}
        return {"dur": f"{BIG_MIN}–60 min", "dist": "", "fixed": True,
                "text": tr("Basic lifts for legs, back and core. At least {BIG_MIN} min.", BIG_MIN=BIG_MIN)}
    if sport == "run":
        emin = p["easy_min_per_km"] if p else 5.6
        km = lambda mn: round(mn / emin)
        if kind == "long":
            k = max(long_km or 0, 12)  # sensible floor – a longrun is never 3 km
            return {"dur": f"~{round(k * emin)} min", "dist": f"{k:g} km",
                    "text": tr("steady at {a}–{b}/km, zone 2, even effort, able to talk.", a=p['easy_lo'], b=p['easy_hi']) if p else tr("steady long run, zone 2.")}
        if kind == "quality" and ("interval" in tl or "vo" in tl):
            return {"dur": "~60 min", "dist": "~12 km",
                    "text": tr("15 min warm-up · 5–6×1000 m @ {a}/km (10k pace), 2–3 min jog · 10 min cool-down.", a=p['interval']) if p else tr("15 min warm-up · 5–6×1000 m hard · 10 min cool-down.")}
        if kind == "quality":
            return {"dur": "~55 min", "dist": "~11 km",
                    "text": tr("15 min warm-up · 20–30 min at threshold pace {a}–{b}/km · 10 min cool-down.", a=p['tempo_lo'], b=p['tempo_hi']) if p else tr("15 min warm-up · 25 min tempo · 10 min cool-down.")}
        if kind == "recovery":
            return {"dur": "30–40 min", "dist": f"{km(30)}–{km(40)} km",
                    "text": tr("very easy, slower than {a}/km, recovery only.", a=p['easy_hi']) if p else tr("very easy, recovery only.")}
        return {"dur": "45–60 min", "dist": f"{km(45)}–{km(60)} km",
                "text": tr("easy at {a}–{b}/km, zone 2 (you can still chat).", a=p['easy_lo'], b=p['easy_hi']) if p else tr("easy run, zone 2.")}
    if sport == "bike":
        ftp = ctx.get("ftp")
        w = lambda lo, hi: f" (~{round(ftp * lo)}–{round(ftp * hi)} W)" if ftp else ""
        if kind == "long":
            lk = ctx.get("long_km")
            if lk:
                mins = round(lk / 28 * 60)  # ~28 km/h GA1
                dur = f"~{mins} min" if mins < 90 else f"~{round(mins / 60, 1):g} h"
                dist = f"~{lk:g} km"
            else:
                dur, dist = "2–3 h", "~60–90 km"
            return {"dur": dur, "dist": dist, "text": tr("steady in zone 2{a}, cadence 85–95, eat and drink every 20–30 min.", a=w(0.56, 0.75))}
        if kind == "opener":
            return {"dur": "~40 min", "dist": "~18 km", "text": tr("20 min easy · 3×2 min brisk / 3 min easy · spin down (wake up the legs).")}
        if kind == "quality" and "sweet" in tl:
            return {"dur": "~75 min", "dist": "~35 km", "text": tr("20 min warm-up · 3×12 min sweet spot{a} / 5 min easy · spin down.", a=w(0.88, 0.93))}
        if kind == "quality":
            return {"dur": "~75 min", "dist": "~38 km", "text": tr("20 min warm-up · 2×20 min threshold{a} (or 5×4 min VO₂max{b}) · spin down.", a=w(0.95, 1.05), b=w(1.06, 1.2))}
        if kind == "recovery":
            return {"dur": "45 min", "dist": "~18 km", "text": tr("very easy spin, zone 1{a}, to loosen the legs.", a=w(0.3, 0.55))}
        return {"dur": "60–90 min", "dist": "~28–42 km", "text": tr("endurance zone 2{a}, even effort, smooth high cadence.", a=w(0.56, 0.75))}
    if sport == "swim":
        if kind == "quality":
            return {"dur": "~45 min", "dist": "~1800 m", "text": tr("200 m warm-up · 8–10×100 m brisk / 20 s rest · 100 m cool-down (keep your form).")}
        return {"dur": "~40 min", "dist": "1500–2500 m", "text": tr("easy with a focus on technique (push-offs, calm body position).")}
    return {"dur": "45 min", "dist": "", "text": tr("Mobility / strength.")}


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
    sec_plan = _planned_seconds(template, n_strength, race_week)
    day_sum = _day_summary(16)
    rest_budget = max(1, int(cfg.get("rest_days", 1)))

    def status(d: dt.date) -> str:
        """'long' / 'quality' / 'rest' / 'other' for any day — done > override > template."""
        iso = d.isoformat()
        if iso in fixed:
            return "rest" if fixed[iso][0] == "rest" else _cls(fixed[iso][0])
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
        user_edit = iso in overrides and not overrides[iso].get("auto")
        is_free = d > today and iso != anchor_date and iso not in day_sum and not user_edit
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
    need_big = n_strength >= 1 and not any(z == "big" for _, z in have)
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
    return max(first, db.get_setting("focus_from") or "") if goal.get("is_default") else first


def _goal() -> dict[str, Any]:
    today = dt.date.today()
    for ev in db.get_events():
        d = dt.date.fromisoformat(ev["date"])
        if d >= today:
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

    def tmpl_for(ph: dict[str, Any] | None) -> dict[int, tuple]:
        """The week layout that applies in that plan week (ramp, recovery, hard sessions)."""
        return _layout_from_config(_week_cfg(cfg, ph), goal["sport"], is_event)

    template = tmpl_for(this_phase)

    recent = _recent_days(3)
    y_hard = any(r["hard"] or r["long"] for r in recent if r["date"] == (today - dt.timedelta(days=1)).isoformat())

    ctx = {"paces": _run_paces(goal), "long_km": None, "ftp": analytics.estimate_ftp()}

    overrides = db.get_overrides(monday.isoformat(), (monday + dt.timedelta(days=13)).isoformat())
    seconds = db.get_seconds(monday.isoformat(), (monday + dt.timedelta(days=13)).isoformat())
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
    rest_budget = max(1, int(cfg.get("rest_days", 1)))
    goal_sport = "run" if goal.get("sport") == "run" else "bike"
    if not is_event and not (cfg.get("sessions") or {}).get(goal_sport):
        goal_sport = "bike" if goal_sport == "run" else "run"

    def _week_days(week_monday: dt.date, ph: dict[str, Any] | None) -> list[dict[str, Any]]:
        scale = ph["scale"] if ph else 1.0
        wctx = {**ctx, "long_km": ph["long_km"]} if ph and ph.get("long_km") else ctx
        phase = ph["phase"] if ph else None
        tmpl = tmpl_for(ph)          # this week's layout (next week may differ: ramp/recovery)
        if phase:
            adj = {r[0]: r[1:] for r in _phase_week(tmpl, phase, ph.get("is_race_week"), n_strength)}
        else:
            adj = {wd: tmpl[wd] for wd in range(7)}
        p_rel = ph.get("rel", 0.8) if ph else 0.8
        p_long = ph.get("long_km") if ph else None
        sec_plan = _planned_seconds(adj, n_strength, bool(ph and ph.get("is_race_week")))
        # planned rest days of this week count as budget (taper has more than the usual ones)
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
                return focus.session(ph, sp, role or _role(wd, sp), ctx.get("paces"), ctx.get("ftp")) if k == "quality" else None
            if not phase or sp not in ("run", "bike") or k not in ("quality", "long", "opener", "brick"):
                return None
            role = role if role else k if k in ("brick", "long") else "q2" if k == "opener" else _role(wd, sp)
            p_week = ph.get("week_no", 0) if ph else 0
            return (_run_workout(role, phase, p_rel, ctx.get("paces"), p_long or 0, p_week) if sp == "run"
                    else _bike_workout(role, phase, p_rel, ctx.get("ftp"), p_long or 0, p_week))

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
                detail = _scale_detail(base, o.get("scale") or 1.0)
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
                elif wo := _workout(d.weekday(), k, sp):
                    tt = wo["_title"]
                    detail = {"dur": wo["dur"], "dist": wo["dist"], "text": wo["text"]}
                elif k == "rest":
                    detail = {"dur": tr("Rest day"), "dist": "", "text": tr("Recovery / mobility")}
                else:
                    if k == "quality" and phase:
                        tt = _key_title(sp, phase, tt)
                    detail = _scale_detail(_prescription(sp, k, tt, wctx), 1.0 if k == "long" else scale)

            # No 2nd rest day: if the weekly rest budget is already used up by an
            # earlier (unplanned) rest, don't propose a further rest — offer a light
            # session instead. Applies whatever the source (template or override).
            if k == "rest" and not past and not done and rest_used >= budget:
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
    next_week = _week_days(monday + dt.timedelta(days=7), phase_ctx["next"] if phase_ctx else None)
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
    warnings = _week_warnings(week, template, goal) + _feasibility(goal, cfg)
    # fill bars from the ACTUAL week sessions (guaranteed consistent with the cards)
    fill = _fill_from_week(week, _fill_goal_sports(goal) if is_event else
                           [s for s in ("run", "bike") if (cfg.get("sessions") or {}).get(s)])
    return {"goal": goal, "today": today_s, "week": week, "next_week": next_week,
            "fill": fill, "warnings": warnings, "missed": join(" ", filter(None, (
                _missed_hint(week, template, overrides), _big_strength_hint(week, _started(goal)) if n_strength else None))) or None,
            "has_event": not goal.get("is_default"),
            "phase": this_phase, "next_phase": phase_ctx["next"] if phase_ctx else None,
            "race_prep": race_prep(goal) if 0 <= (goal.get("days_left") or 99) <= 14 else None}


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
    if not goal.get("is_default") and rest_days >= 4:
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


def _feasibility(goal: dict[str, Any], cfg: dict[str, Any]) -> list[str]:
    # Dashboard: only the actionable training-adequacy items — the fitness-vs-
    # potential reasoning lives in the plan view, not here.
    r = recommendation(goal, cfg)
    return r["actions"] if r else []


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
