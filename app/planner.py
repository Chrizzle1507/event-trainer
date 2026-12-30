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
from .i18n import tr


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
        return {"error": tr("The event is today or in the past.")}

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
        recovery = phase != "Taper" and (i + 1) % 4 == 0 and i < ramp_weeks - 1

        if phase != "Taper":
            frac = i / max(1, ramp_weeks - 1) if ramp_weeks > 1 else 1.0
            target_vol = current + (peak - current) * frac
            # recovery week every 4th (except the last ramp week)
            if recovery:
                target_vol *= 0.75
                phase_note = tr("Recovery week")
            else:
                phase_note = ""
        else:
            # taper: step down from peak
            tindex = i - (total_weeks - taper_n)
            factors = [0.75, 0.55, 0.4]
            target_vol = peak * factors[min(tindex, len(factors) - 1)]
            phase_note = tr("Taper, building form")

        target_vol = round(target_vol, 0)
        long_km = _long_session_km(sport, target_vol, target_km, phase)
        sessions = 4 if sport == "run" else 3
        weeks.append({
            "week": i + 1,
            "start": wk_start.isoformat(),
            "phase": phase,
            "note": phase_note,
            "recovery": bool(recovery),
            "target_km": target_vol,
            "long_km": long_km,
            "sessions": sessions,
            "is_race_week": i == total_weeks - 1,
        })

    return {
        "sport": sport,
        "event_date": event_date,
        "target_km": target_km,
        "weeks_total": total_weeks,
        "current_weekly_km": current,
        "peak_weekly_km": peak,
        "phases": {"base": base_n, "build": build_n, "peak": peak_phase_n, "taper": taper_n},
        "weeks": weeks,
    }

