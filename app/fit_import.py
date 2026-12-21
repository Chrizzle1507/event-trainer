"""File-based import fallback (no Garmin login required).

Supports:
  * Garmin Connect activity-list CSV export ("Activities.csv")
  * .fit files, IF the optional `fitparse` package is installed
"""
from __future__ import annotations

import csv
import glob
import json
import os
import re
from typing import Any

RUN_HINT = re.compile(r"run|lauf", re.I)
BIKE_HINT = re.compile(r"cycl|bik|rad|ride", re.I)


def _sport_from_text(s: str) -> str:
    if RUN_HINT.search(s):
        return "run"
    if BIKE_HINT.search(s):
        return "bike"
    return "other"


def _to_float(v: str) -> float | None:
    if v is None:
        return None
    v = str(v).replace(",", ".").strip()
    if v in ("", "--", "0:00"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _hms_to_s(v: str) -> float | None:
    if not v or v in ("--",):
        return None
    parts = str(v).split(":")
    try:
        parts = [float(p.replace(",", ".")) for p in parts]
    except ValueError:
        return None
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3], parts[-2], parts[-1]
    return h * 3600 + m * 60 + s


def parse_csv(path: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for i, r in enumerate(reader):
            atype = r.get("Activity Type") or r.get("Aktivitätstyp") or ""
            date = r.get("Date") or r.get("Datum") or ""
            dist_km = _to_float(r.get("Distance") or r.get("Distanz"))
            dur = _hms_to_s(r.get("Time") or r.get("Zeit"))
            hr = _to_float(r.get("Avg HR") or r.get("Ø HF"))
            maxhr = _to_float(r.get("Max HR") or r.get("Max. HF"))
            elev = _to_float(r.get("Total Ascent") or r.get("Anstieg gesamt"))
            cal = _to_float(r.get("Calories") or r.get("Kalorien"))
            # synthetic stable id from date+type+distance
            synthetic = abs(hash((date, atype, dist_km, dur))) % (10 ** 12)
            rows.append({
                "id": synthetic,
                "start_time": date,
                "sport": _sport_from_text(atype),
                "sub_type": atype,
                "name": r.get("Title") or r.get("Titel") or atype,
                "distance_m": dist_km * 1000 if dist_km else None,
                "duration_s": dur,
                "moving_s": dur,
                "avg_hr": hr,
                "max_hr": maxhr,
                "avg_speed_ms": (dist_km * 1000 / dur) if (dist_km and dur) else None,
                "elevation_m": elev,
                "calories": cal,
                "training_load": None,
                "raw": json.dumps(r),
            })
    return rows


def parse_fit_folder(folder: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for csv_path in glob.glob(os.path.join(folder, "*.csv")):
        rows.extend(parse_csv(csv_path))

    fit_files = glob.glob(os.path.join(folder, "*.fit"))
    if fit_files:
        try:
            from fitparse import FitFile  # type: ignore
        except ImportError:
            raise RuntimeError(
                "Zum Einlesen von .fit-Dateien bitte 'pip install fitparse' ausführen. "
                "Alternativ die Aktivitätsliste als CSV aus Garmin Connect exportieren."
            )
        for fp in fit_files:
            rows.append(_parse_fit(fp, FitFile))
    return rows


def _parse_fit(path: str, FitFile) -> dict[str, Any]:
    ff = FitFile(path)
    session = None
    for msg in ff.get_messages("session"):
        session = {d.name: d.value for d in msg}
        break
    session = session or {}
    sport = str(session.get("sport", "")).lower()
    dist = session.get("total_distance")
    dur = session.get("total_timer_time")
    synthetic = abs(hash((str(session.get("start_time")), path))) % (10 ** 12)
    return {
        "id": synthetic,
        "start_time": str(session.get("start_time")),
        "sport": _sport_from_text(sport),
        "sub_type": sport,
        "name": os.path.basename(path),
        "distance_m": dist,
        "duration_s": dur,
        "moving_s": session.get("total_moving_time") or dur,
        "avg_hr": session.get("avg_heart_rate"),
        "max_hr": session.get("max_heart_rate"),
        "avg_speed_ms": session.get("avg_speed"),
        "elevation_m": session.get("total_ascent"),
        "calories": session.get("total_calories"),
        "training_load": None,
        "raw": "{}",
    }
