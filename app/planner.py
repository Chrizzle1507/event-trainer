"""Event training-plan generator.

Builds a periodised, week-by-week plan (Base -> Build -> Peak -> Taper) toward a
target event for running or cycling, scaled from the athlete's current weekly
volume with progressive overload and recovery weeks.
"""
from __future__ import annotations

import datetime as dt
import math
from typing import Any

from . import analytics


def _fmt_pace(sec_per_km: float) -> str:
    m = int(sec_per_km // 60)
    s = int(round(sec_per_km % 60))
    if s == 60:
        m, s = m + 1, 0
    return f"{m}:{s:02d}/km"


def _goal_pace(target_km: float, goal_time_s: float | None) -> float | None:
    if goal_time_s and target_km > 0:
        return goal_time_s / target_km
    return None


def _taper_weeks(sport: str, target_km: float) -> int:
    if sport == "run":
        if target_km >= 30:
            return 3
        if target_km >= 18:
            return 2
        return 1
    # bike
    return 2 if target_km >= 100 else 1


def _peak_weekly_km(sport: str, target_km: float, current: float) -> float:
    """A sensible peak weekly volume floor derived from the race distance."""
    if sport == "run":
        floor = target_km * 2.2 if target_km >= 18 else target_km * 3.5
    else:
        floor = target_km * 2.0
    # never prescribe a wild jump: cap at ~1.7x current (unless current tiny)
    ceiling = max(current * 1.7, floor if current < 5 else current * 1.7)
    return round(min(max(floor, current * 1.15), max(ceiling, floor)), 0) or floor


def _long_session_km(sport: str, weekly_km: float, target_km: float, phase: str) -> float:
    if sport == "run":
        frac = {"Base": 0.30, "Build": 0.35, "Peak": 0.40, "Taper": 0.30}[phase]
        cap = target_km * (1.0 if target_km < 30 else 0.85)  # don't over-run marathon in training
    else:
        frac = {"Base": 0.45, "Build": 0.50, "Peak": 0.55, "Taper": 0.40}[phase]
        cap = target_km * 1.1
    return round(min(weekly_km * frac, cap), 1)


def _key_workouts(sport: str, phase: str, gp: float | None) -> list[str]:
    gp_txt = f" (~{_fmt_pace(gp)})" if gp else ""
    if sport == "run":
        lib = {
            "Base": ["Lockerer Dauerlauf", "Lauf-ABC + Steigerungen"],
            "Build": [f"Tempolauf 3–5 km{gp_txt}", "Intervalle 5–6×3 min hart"],
            "Peak": [f"Renntempo-Blöcke{gp_txt}", "Intervalle 4×5 min am VO2max"],
            "Taper": [f"Kurze Schärfe: 5×1 min zügig{gp_txt}", "Lockeres Ausschütteln"],
        }
    else:
        lib = {
            "Base": ["Grundlagen GA1 (Zone 2)", "Trittfrequenz-Drills"],
            "Build": ["Sweetspot 3×12 min", "Schwellen 2×20 min"],
            "Peak": ["VO2max 5×4 min", "Renn-Simulation am Zielwatt"],
            "Taper": ["Öffner: 3×2 min zügig", "Lockere Ausfahrt"],
        }
    return lib[phase]


def session_menu(sport: str, phase: str, gp: float | None = None) -> list[dict[str, Any]]:
    """A flexible menu of interchangeable sessions for a phase.

    The plan prescribes a weekly *volume* + a few key stimuli, not fixed days.
    On any given day you pick from this menu based on how you feel — the weekly
    target is what matters, so swapping or skipping a day just changes what's
    left for the rest of the week.
    """
    gp_txt = f" ~{_fmt_pace(gp)}" if gp else ""
    if sport == "run":
        menu = [
            {"key": "easy", "name": "Lockerer Dauerlauf", "intensity": "leicht",
             "desc": "Zone 2, locker plaudern können", "counts": True},
            {"key": "long", "name": "Longrun", "intensity": "leicht-mittel",
             "desc": "Langsam & lang, Grundlage", "counts": True},
            {"key": "tempo", "name": "Tempo-/Schwellenlauf", "intensity": "hart",
             "desc": f"Zügig, komfortabel-hart{gp_txt}", "counts": True},
            {"key": "intervals", "name": "VO2max-Intervalle", "intensity": "sehr hart",
             "desc": "z.B. 5×3 min hart / 2 min Trab", "counts": True},
            {"key": "fartlek", "name": "Fahrtspiel", "intensity": "variabel",
             "desc": "Tempowechsel nach Lust & Gefühl", "counts": True},
            {"key": "recovery", "name": "Regenerationslauf", "intensity": "sehr leicht",
             "desc": "Kurz & langsam, aktive Erholung", "counts": True},
            {"key": "cross", "name": "Alternativ: Rad / Schwimmen", "intensity": "leicht",
             "desc": "Gelenkschonend, wenn Beine müde", "counts": False},
            {"key": "rest", "name": "Ruhetag / Mobility", "intensity": "-",
             "desc": "Dehnen, Kraft, Regeneration", "counts": False},
        ]
    else:
        menu = [
            {"key": "endurance", "name": "Grundlagenausfahrt (GA1)", "intensity": "leicht",
             "desc": "Zone 2, ruhige Kurbelfrequenz", "counts": True},
            {"key": "long", "name": "Lange Ausfahrt", "intensity": "leicht-mittel",
             "desc": "Ausdauer & Streckenhärte", "counts": True},
            {"key": "sweetspot", "name": "Sweetspot", "intensity": "mittel-hart",
             "desc": "3×12 min bei ~88–93 % FTP", "counts": True},
            {"key": "threshold", "name": "Schwelle (FTP)", "intensity": "hart",
             "desc": "2×20 min an der Schwelle", "counts": True},
            {"key": "vo2", "name": "VO2max-Intervalle", "intensity": "sehr hart",
             "desc": "5×4 min hart / 4 min locker", "counts": True},
            {"key": "recovery", "name": "Rekom-Ausfahrt", "intensity": "sehr leicht",
             "desc": "Locker kurbeln, Erholung", "counts": True},
            {"key": "rest", "name": "Ruhetag / Kraft", "intensity": "-",
             "desc": "Regeneration, Rumpf & Beine", "counts": False},
        ]
    return menu


def _week_index_for(weeks: list[dict[str, Any]], today: dt.date) -> int:
    for i, w in enumerate(weeks):
        start = dt.date.fromisoformat(w["start"])
        if start <= today < start + dt.timedelta(days=7):
            return i
    return -1


def this_week(plan: dict[str, Any], done_km: float, sessions_done: int) -> dict[str, Any]:
    """Adaptive current-week status: how much of the weekly target is left."""
    weeks = plan["weeks"]
    today = dt.date.today()
    idx = _week_index_for(weeks, today)
    if idx < 0:
        return {"active": False}
    w = weeks[idx]
    target = w["target_km"]
    remaining = round(max(0.0, target - done_km), 1)
    days_left = 7 - today.weekday()  # incl. today
    pct = round(min(done_km / target, 1) * 100) if target else 0
    gp = None  # goal pace already embedded in workouts
    if remaining <= 0:
        advice = "Wochenziel erreicht! Alles Weitere ist Bonus — hör auf deinen Körper."
    elif days_left <= 1:
        advice = f"Noch {remaining:g} km und {days_left} Tag übrig — kürzen oder in die nächste Woche schieben ist ok."
    else:
        per_day = round(remaining / days_left, 1)
        advice = (f"Noch {remaining:g} km auf {days_left} Tage — grob {per_day} km/Tag. "
                  "Verteil sie, wie es dir passt: heute mehr, morgen frei — Hauptsache das Wochenvolumen stimmt.")
    return {
        "active": True,
        "week_no": w["week"],
        "phase": w["phase"],
        "target_km": target,
        "done_km": round(done_km, 1),
        "remaining_km": remaining,
        "pct": pct,
        "days_left": days_left,
        "sessions_planned": w["sessions"],
        "sessions_done": sessions_done,
        "long_km": w["long_km"],
        "key_workouts": w["workouts"],
        "advice": advice,
        "menu": session_menu(plan["sport"], w["phase"]),
    }


def generate_plan(sport: str, event_date: str, target_km: float,
                  goal_time_s: float | None = None,
                  current_weekly_km: float | None = None,
                  start_date: str | None = None) -> dict[str, Any]:
    """`start_date` anchors the plan: week 1 starts at that week's Monday and phases
    / recovery weeks are fixed in the calendar. Without it the plan starts today —
    which made the current week ALWAYS week 1 (= Base) and recovery never arrive."""
    today = dt.date.today()
    ev = dt.date.fromisoformat(event_date)
    if (ev - today).days <= 0:
        return {"error": "Das Event liegt in der Vergangenheit oder ist heute."}

    start = dt.date.fromisoformat(start_date) if start_date else today
    first_monday = start - dt.timedelta(days=start.weekday())
    total_weeks = max(1, (ev - first_monday).days // 7 + 1)   # race week = last week
    current = current_weekly_km if current_weekly_km is not None \
        else analytics.current_weekly_km(sport)
    if current <= 0:
        current = max(target_km * (0.6 if sport == "run" else 1.0), 10.0)

    peak = _peak_weekly_km(sport, target_km, current)
    taper_n = min(_taper_weeks(sport, target_km), max(1, total_weeks - 1))
    build_peak_weeks = total_weeks - taper_n
    peak_phase_n = min(2, max(1, build_peak_weeks // 4)) if build_peak_weeks >= 3 else 0
    base_n = max(0, math.ceil((build_peak_weeks - peak_phase_n) * 0.45))
    build_n = build_peak_weeks - peak_phase_n - base_n

    gp = _goal_pace(target_km, goal_time_s)

    # progressive weekly volume from current -> peak across base+build+peak weeks
    ramp_weeks = max(1, base_n + build_n + peak_phase_n)
    weeks: list[dict[str, Any]] = []
    monday = first_monday

    def phase_for(idx: int) -> str:
        if idx < base_n:
            return "Base"
        if idx < base_n + build_n:
            return "Build"
        if idx < base_n + build_n + peak_phase_n:
            return "Peak"
        return "Taper"

    for i in range(total_weeks):
        wk_start = monday + dt.timedelta(weeks=i)
        phase = phase_for(i)

        if phase != "Taper":
            frac = i / max(1, ramp_weeks - 1) if ramp_weeks > 1 else 1.0
            target_vol = current + (peak - current) * frac
            # recovery week every 4th (except the last ramp week)
            if (i + 1) % 4 == 0 and i < ramp_weeks - 1:
                target_vol *= 0.75
                phase_note = "Entlastungswoche"
            else:
                phase_note = ""
        else:
            # taper: step down from peak
            tindex = i - (total_weeks - taper_n)
            factors = [0.75, 0.55, 0.4]
            target_vol = peak * factors[min(tindex, len(factors) - 1)]
            phase_note = "Tapering – Formaufbau"

        target_vol = round(target_vol, 0)
        long_km = _long_session_km(sport, target_vol, target_km, phase)
        sessions = 4 if sport == "run" else 3
        weeks.append({
            "week": i + 1,
            "start": wk_start.isoformat(),
            "phase": phase,
            "note": phase_note,
            "target_km": target_vol,
            "long_km": long_km,
            "sessions": sessions,
            "workouts": _key_workouts(sport, phase, gp),
            "is_race_week": i == total_weeks - 1,
        })

    # race week: final week ends with the event
    weeks[-1]["workouts"] = [f"WETTKAMPF: {target_km:g} km" +
                             (f" Ziel {_fmt_pace(gp)}" if gp else "")] + \
                            ["Vorher: 2 Ruhetage + 1 Öffner"]

    readiness = _readiness(sport, current, peak, target_km, total_weeks, weeks)

    return {
        "sport": sport,
        "event_date": event_date,
        "target_km": target_km,
        "goal_pace": _fmt_pace(gp) if gp else None,
        "weeks_total": total_weeks,
        "current_weekly_km": current,
        "peak_weekly_km": peak,
        "phases": {"base": base_n, "build": build_n, "peak": peak_phase_n, "taper": taper_n},
        "weeks": weeks,
        "readiness": readiness,
    }


def _readiness(sport, current, peak, target_km, total_weeks, weeks) -> dict[str, Any]:
    longest_planned = max(w["long_km"] for w in weeks)
    notes = []
    level = "ok"
    jump = (peak / current) if current > 0 else 99
    if total_weeks < 4:
        level = "tight"
        notes.append(f"Nur {total_weeks} Wochen bis zum Event – knappe Vorbereitung, "
                     "Fokus auf Formerhalt statt Aufbau.")
    if jump > 1.6:
        level = "tight" if level == "ok" else level
        notes.append(f"Dein aktuelles Volumen ({current:g} km/Wo) ist deutlich unter dem "
                     f"nötigen Peak (~{peak:g} km/Wo). Steigere behutsam (max. 10 %/Woche).")
    if sport == "run" and longest_planned < target_km * 0.75 and target_km >= 18:
        notes.append(f"Längster geplanter Lauf {longest_planned:g} km bei {target_km:g} km "
                     "Renndistanz – für längere Events ggf. mehr Zeit einplanen.")
    if not notes:
        notes.append("Solide Ausgangslage – der Plan baut progressiv und sicher auf.")
    return {"level": level, "notes": notes}
