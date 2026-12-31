"""Garmin Connect sync layer.

Logs in via the `garminconnect` library (which uses curl_cffi TLS-fingerprint
rotation to avoid Garmin's WAF blocking), caches the OAuth token locally so the
password is only needed once and is never stored, and normalises activities into
our DB schema.
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import Any

from garminconnect import Garmin

from . import analytics, db, focus, library, nights
from .i18n import tr

TOKEN_DIR = Path(__file__).resolve().parent.parent / "data" / ".garmin_token"

# Garmin typeKey -> our internal sport bucket
RUN_TYPES = {
    "running", "trail_running", "treadmill_running", "track_running",
    "indoor_running", "obstacle_run", "ultra_run",
}
BIKE_TYPES = {
    "cycling", "road_biking", "mountain_biking", "gravel_cycling",
    "virtual_ride", "indoor_cycling", "cyclocross", "bmx", "e_bike_fitness",
    "e_bike_mountain", "commuting",
}
SWIM_TYPES = {
    "lap_swimming", "open_water_swimming", "swimming", "pool_swim",
}
STRENGTH_TYPES = {
    "strength_training", "indoor_cardio", "hiit", "crossfit", "functional_training",
}
HIKE_TYPES = {"hiking", "walking", "casual_walking", "speed_walking", "mountaineering"}
MULTI_TYPES = {"multi_sport", "triathlon", "brick", "swimrun", "duathlon"}


def _sport_of(type_key: str) -> str:
    if type_key in RUN_TYPES:
        return "run"
    if type_key in BIKE_TYPES:
        return "bike"
    if type_key in SWIM_TYPES:
        return "swim"
    if type_key in HIKE_TYPES:
        return "hike"
    if type_key in MULTI_TYPES:
        return "multi"
    if type_key in STRENGTH_TYPES:
        return "strength"
    return "other"


class MFARequired(Exception):
    """Raised when Garmin asks for a 2FA code. Carries the login client state."""

    def __init__(self, client_state: dict[str, Any]):
        super().__init__("MFA required")
        self.client_state = client_state


# ---- session management ----

_pending_mfa: dict[str, Any] = {}  # client_state stashed between login() and resume()


def has_token() -> bool:
    return TOKEN_DIR.exists() and any(TOKEN_DIR.iterdir())


def _persist(api: Garmin) -> None:
    """Write the OAuth token to disk (inner client owns the token store)."""
    api.client.dump(str(TOKEN_DIR))


def _client_from_token() -> Garmin:
    api = Garmin()
    api.login(str(TOKEN_DIR))  # facade loads garmin_tokens.json from this dir
    return api


def login(email: str, password: str) -> dict[str, Any]:
    """Attempt a fresh login. Returns {'status': 'ok'} or raises MFARequired.

    NOTE: with return_on_mfa=True the library's login() returns early and does
    NOT persist tokens itself, so we always dump explicitly afterwards.
    """
    TOKEN_DIR.mkdir(parents=True, exist_ok=True)
    api = Garmin(email=email, password=password, return_on_mfa=True)
    result1, result2 = api.login()
    if result1 == "needs_mfa":
        _pending_mfa["state"] = result2
        _pending_mfa["api"] = api
        raise MFARequired(result2)
    _persist(api)
    return {"status": "ok"}


def resume_mfa(mfa_code: str) -> dict[str, Any]:
    api: Garmin = _pending_mfa.get("api")
    state = _pending_mfa.get("state")
    if not api or not state:
        raise RuntimeError(tr("No login is waiting for a code. Please sign in again."))
    api.resume_login(state, mfa_code)
    _persist(api)
    _pending_mfa.clear()
    return {"status": "ok"}


def logout() -> None:
    if TOKEN_DIR.exists():
        for p in TOKEN_DIR.iterdir():
            p.unlink()
        TOKEN_DIR.rmdir()


# ---- activity fetch + normalise ----

def _normalise(a: dict[str, Any]) -> dict[str, Any]:
    type_key = (a.get("activityType") or {}).get("typeKey", "") or ""
    return {
        "id": a.get("activityId"),
        "start_time": a.get("startTimeLocal") or a.get("startTimeGMT"),
        "sport": _sport_of(type_key),
        "sub_type": type_key,
        "name": a.get("activityName"),
        "distance_m": a.get("distance"),
        "duration_s": a.get("duration"),
        "moving_s": a.get("movingDuration"),
        "avg_hr": a.get("averageHR"),
        "max_hr": a.get("maxHR"),
        "avg_speed_ms": a.get("averageSpeed"),
        "elevation_m": a.get("elevationGain"),
        "calories": a.get("calories"),
        "training_load": a.get("activityTrainingLoad"),
        "raw": json.dumps(a),
    }


def sync(days: int = 365, since_last: bool = False) -> dict[str, Any]:
    """Pull activities into the DB. `days<=0` pulls the *entire* history.

    `since_last=True` = incremental: only fetch activities since the last sync
    (with a few days' overlap as safety — upsert is idempotent, so re-seen
    activities are harmless). Falls back to `days` if there is no prior sync."""
    if not has_token():
        raise RuntimeError(tr("Not signed in. Please connect to Garmin first."))
    api = _client_from_token()

    if since_last:
        last = db.get_setting("last_sync")
        if last:
            last_day = dt.date.fromisoformat(last[:10]) - dt.timedelta(days=3)
            days = max(1, (dt.date.today() - last_day).days)  # small recent window

    if days and days > 0:
        end = dt.date.today()
        start = end - dt.timedelta(days=days)
        raw = api.get_activities_by_date(start.isoformat(), end.isoformat())
        span = {"from": start.isoformat(), "to": end.isoformat()}
    else:
        raw = _fetch_all(api)
        span = {"from": "start", "to": dt.date.today().isoformat()}

    rows = [_normalise(a) for a in raw if a.get("activityId")]
    n = db.upsert_activities(rows)
    db.set_setting("last_sync", dt.datetime.now().isoformat(timespec="seconds"))
    db.set_setting("last_sync_count", n)
    try:
        ftp = api.get_cycling_ftp()
        val = (ftp or {}).get("functionalThresholdPower")
        if val:
            db.set_setting("garmin_ftp", int(val))
            sync_ftp(api, int(val))
    except Exception:  # noqa: BLE001
        pass
    try:
        sync_vo2max(api)
    except Exception:  # noqa: BLE001 (nice to have, the activities are in)
        pass
    try:
        sync_gear(api)
    except Exception:  # noqa: BLE001
        pass
    sync_curves(api)
    sync_weather("run", 365, 20)                                # heat raises the pulse, trend.py takes it out again
    if nights.enabled():
        try:        # "reload an older period" reaches back two years at most: 28 days per request
            nights.load(api, None if since_last else min(days, 730) if days > 0 else 730)
        except Exception:  # noqa: BLE001
            pass
    focus.note_ftp()
    runs = sum(1 for r in rows if r["sport"] == "run")
    bikes = sum(1 for r in rows if r["sport"] == "bike")
    return {"status": "ok", "fetched": n, "runs": runs, "bikes": bikes, **span}


def sync_ftp(api: Garmin, now: int) -> None:
    """Every FTP Garmin has set for cycling. The first call loads the whole history, later ones only the last weeks."""
    today, have = dt.date.today(), db.get_ftp()
    first = have[-1][0] if have else min((a["start_time"][:10] for a in db.get_activities("bike") if a.get("start_time")), default=today.isoformat())
    start, rows = dt.date.fromisoformat(first) - dt.timedelta(days=21 if have else 0), []
    while start <= today:
        end = min(today, start + dt.timedelta(days=360))
        for x in api.connectapi(f"{api.garmin_connect_biometric_stats_url}/functionalThresholdPower/range/{start}/{end}"
                                "?sport=CYCLING&aggregation=daily&aggregationStrategy=LATEST") or []:
            if x.get("from") and x.get("value"):
                rows.append((x["from"][:10], round(x["value"])))
        start = end + dt.timedelta(days=1)
    if (rows or have or [(None, None)])[-1][1] != now:
        rows.append((today.isoformat(), now))
    db.set_ftp(rows)


def sync_vo2max(api: Garmin | None = None) -> int:
    """Garmin's exact VO2max values. The first call loads the whole history, later ones only
    the last weeks (Garmin still corrects recent days)."""
    api = api or _client_from_token()
    have = db.get_vo2max()
    if have:
        start = dt.date.fromisoformat(have[-1][0]) - dt.timedelta(days=21)
    else:
        first = min((a["start_time"][:10] for a in db.get_activities("run") if a.get("start_time")), default=None)
        if not first:
            return 0
        start = dt.date.fromisoformat(first)
    rows, today = [], dt.date.today()
    while start <= today:
        end = min(today, start + dt.timedelta(days=360))
        for x in api.connectapi(f"{api.garmin_connect_metrics_url}/{start}/{end}") or []:
            for key, sport in (("generic", "run"), ("cycling", "bike")):
                v = x.get(key) or {}
                if value := v.get("vo2MaxPreciseValue") or v.get("vo2MaxValue"):
                    rows.append((v["calendarDate"], sport, float(value)))
        start = end + dt.timedelta(days=1)
    db.set_vo2max(rows)
    return len(rows)


def sync_gear(api: Garmin | None = None) -> int:
    """Shoes, bikes and other gear from Garmin Connect. Only reads. Gear without a new kilometre keeps its
    list of activities, so a normal sync needs one request per item."""
    api = api or _client_from_token()
    owner = next((o for a in reversed(db.get_activities()) if (o := json.loads(a["raw"] or "{}").get("ownerId"))), None)
    found = api.get_gear(owner or api.get_user_profile()["id"]) or []
    known = {g["uuid"]: g for g in db.get_gear()}
    items, uses = [], {}
    for g in found:
        uuid, old = g["uuid"], known.get(g["uuid"])
        stats = api.get_gear_stats(uuid) or {}
        limit = (g.get("maximumMeters") or 0) / 1000
        items.append({"uuid": uuid, "type": (g.get("gearTypeName") or "other").lower(),
                      "name": g.get("displayName") or g.get("customMakeModel") or g.get("gearModelName"),
                      "model": g.get("customMakeModel") if g.get("displayName") else None,
                      "active": int(g.get("gearStatusName") == "active"), "since": (g.get("dateBegin") or "")[:10] or None,
                      "km": round((stats.get("totalDistance") or 0) / 1000, 1), "count": stats.get("totalActivities") or 0,
                      "max_km": limit or None})
        if not old or old["count"] != items[-1]["count"] or len(old["activities"]) != old["count"]:
            uses[uuid] = [a["activityId"] for a in api.get_gear_activities(uuid) or [] if a.get("activityId")]
    db.set_gear(items, uses)
    return len(items)


def sync_curves(api: Garmin, days: int = 365, limit: int = 20) -> int:
    """Pulse and power curves of runs and rides, a few with every sync, newest first. trend.py reads them."""
    since, have, done = (dt.date.today() - dt.timedelta(days=days)).isoformat(), db.series_ids(), 0
    for a in [a for a in db.get_activities(None, since=since) if a["sport"] in ("run", "bike") and a["id"] not in have and a.get("avg_hr")][:limit]:
        try:
            db.set_series(a["id"], _series_from_details(api.get_activity_details(a["id"], maxchart=2000, maxpoly=1)))
            done += 1
        except Exception:  # noqa: BLE001 (the next sync tries again)
            continue
    return done


def sync_nights() -> int:
    """Called when the recovery data is switched on."""
    if not has_token():
        raise RuntimeError(tr("Not signed in. Please connect to Garmin first."))
    return nights.load(_client_from_token())


def _fetch_all(api: Garmin, batch: int = 100, hard_cap: int = 10000) -> list[dict[str, Any]]:
    """Paginate through the complete activity history."""
    out: list[dict[str, Any]] = []
    start = 0
    while start < hard_cap:
        chunk = api.get_activities(start, batch)
        if not chunk:
            break
        out.extend(chunk)
        if len(chunk) < batch:
            break
        start += batch
    return out


def _route_candidates(sport: str, days: int) -> list[dict[str, Any]]:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat() if days > 0 else None
    have = db.route_ids()
    out = []
    for a in db.get_activities(sport if sport not in ("all", "others") else None, since=since):
        if a["id"] in have or (sport == "others" and a["sport"] in ("run", "bike")):
            continue
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        if raw.get("hasPolyline"):  # any outdoor GPS activity (run/bike/hike/multi/…)
            out.append(a)
    return out


def sync_routes(sport: str = "all", days: int = 730, limit: int = 150) -> dict[str, Any]:
    """Lazily fetch GPS polylines for activities that don't have one cached yet."""
    if not has_token():
        raise RuntimeError(tr("Not signed in. Please connect to Garmin first."))
    api = _client_from_token()
    candidates = _route_candidates(sport, days)
    batch = candidates[:limit]
    fetched = 0
    for a in batch:
        try:
            # one call yields BOTH the GPS polyline and the metric time-series
            det = api.get_activity_details(a["id"], maxchart=2000, maxpoly=1200)
            geo = det.get("geoPolylineDTO") or {}
            pts = [[round(p["lat"], 5), round(p["lon"], 5)]
                   for p in geo.get("polyline", [])
                   if p.get("lat") and p.get("lon")]
            pts = pts[::2] if len(pts) > 400 else pts
            if pts:
                db.upsert_route(a["id"], a["sport"], a["start_time"], pts)
                fetched += 1
            # cache the series too (needed for real best-efforts + charts)
            if db.get_series(a["id"]) is None:
                db.set_series(a["id"], _series_from_details(det))
        except Exception:  # noqa: BLE001
            continue
    return {"status": "ok", "fetched": fetched,
            "remaining": max(0, len(candidates) - len(batch)),
            "total_routes": db.route_count()}


def _series_from_details(det: dict[str, Any]) -> dict[str, Any]:
    """Extract downsampled time-series (incl. cumulative time) from a details call."""
    descs = det.get("metricDescriptors") or det.get("metricsDescriptors") or []
    idx = {d.get("key"): d.get("metricsIndex") for d in descs}
    pts = det.get("activityDetailMetrics") or []

    def col(key):
        i = idx.get(key)
        return [p["metrics"][i] if i is not None and i < len(p["metrics"]) else None for p in pts]

    dist = col("sumDistance")
    tim = col("sumDuration")
    speed = col("directSpeed")
    hr = col("directHeartRate")
    power = col("directPower")
    elev = col("directElevation")

    dist_km, time_s, pace, hr_o, pw_o, el_o = [], [], [], [], [], []
    for i in range(len(pts)):
        if dist[i] is None:
            continue
        dist_km.append(round(dist[i] / 1000.0, 3))
        time_s.append(round(tim[i]) if tim[i] is not None else None)
        sp = speed[i]
        pace.append(round(1000.0 / sp) if sp and sp > 0.3 else None)
        hr_o.append(round(hr[i]) if hr[i] else None)
        pw_o.append(round(power[i]) if power[i] else None)
        el_o.append(round(elev[i]) if elev[i] is not None else None)

    step = max(1, len(dist_km) // 220)
    sl = slice(None, None, step)
    return {
        "available": True,
        "distance_km": dist_km[sl],
        "time_s": time_s[sl] if any(x is not None for x in time_s) else None,
        "pace": pace[sl],
        "hr": hr_o[sl],
        "power": pw_o[sl] if any(pw_o) else None,
        "elevation": el_o[sl] if any(x is not None for x in el_o) else None,
    }


def get_series(activity_id: int) -> dict[str, Any]:
    """Per-activity time-series (pace/HR/power/elevation over distance), cached."""
    cached = db.get_series(activity_id)
    if cached is not None:
        return cached
    if not has_token():
        return {"available": False, "reason": "not_logged_in"}
    api = _client_from_token()
    det = api.get_activity_details(activity_id, maxchart=2000, maxpoly=1)
    data = _series_from_details(det)
    db.set_series(activity_id, data)
    return data


def _weather_candidates(sport: str, days: int) -> list[dict[str, Any]]:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat() if days > 0 else None
    have = db.weather_ids()
    out = []
    for a in db.get_activities(sport if sport != "all" else None, since=since):
        if a["id"] in have:
            continue
        raw = json.loads(a["raw"]) if a.get("raw") else {}
        if raw.get("startLatitude"):  # outdoor activity → has weather
            out.append(a)
    return out


def sync_weather(sport: str = "all", days: int = 730, limit: int = 150) -> dict[str, Any]:
    """Fetch per-activity weather (temperature, humidity) from Garmin. Garmin's
    activity-weather endpoint returns °F, converted to °C here."""
    if not has_token():
        raise RuntimeError(tr("Not signed in. Please connect to Garmin first."))
    api = _client_from_token()
    cands = _weather_candidates(sport, days)
    batch = cands[:limit]
    fetched = 0
    for a in batch:
        try:
            w = api.get_activity_weather(a["id"])
            t = w.get("temp") if isinstance(w, dict) else None
            hum = w.get("relativeHumidity") if isinstance(w, dict) else None
            db.set_weather(a["id"], round((t - 32) * 5 / 9, 1) if t is not None else None, hum)
            if t is not None:
                fetched += 1
        except Exception:  # noqa: BLE001
            continue
    return {"status": "ok", "fetched": fetched,
            "remaining": max(0, len(cands) - len(batch)), "total": db.weather_count()}


def import_fit_dir(folder: str) -> dict[str, Any]:
    """Fallback: parse exported .fit files from a folder (no login needed)."""
    from .fit_import import parse_fit_folder
    rows = parse_fit_folder(folder)
    n = db.upsert_activities(rows)
    db.set_setting("last_sync", dt.datetime.now().isoformat(timespec="seconds"))
    return {"status": "ok", "fetched": n}


# ---------------------------------------------------------------------------
# Structured workout push (run + bike) → Garmin Connect → watch
# ---------------------------------------------------------------------------
import re as _re


def _pace_mps(pace: str) -> float | None:
    """'3:46' (min/km) → speed in m/s."""
    try:
        m, s = pace.split(":")
        sec = int(m) * 60 + int(s)
        return 1000.0 / sec if sec else None
    except Exception:  # noqa: BLE001
        return None


def _pace_target(pace: str, tol: float = 0.03):
    """Garmin pace.zone target (dict, low_mps, high_mps). Range is ±tol."""
    mps = _pace_mps(pace)
    if not mps:
        return None, None, None
    tt = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 1}
    return tt, round(mps * (1 - tol), 3), round(mps * (1 + tol), 3)


def _power_target(ftp: int, lo: float, hi: float):
    tt = {"workoutTargetTypeId": 2, "workoutTargetTypeKey": "power.zone", "displayOrder": 1}
    return tt, round(ftp * lo), round(ftp * hi)


def _mid_num(s: str) -> float:
    """Midpoint of the numbers in a string ('6–8 km' → 7, '~12 km' → 12)."""
    nums = [float(x) for x in _re.findall(r"[\d.]+", s or "")]
    return sum(nums) / len(nums) if nums else 0.0


def _minutes(s: str) -> int:
    m = _re.findall(r"\d+", s or "")
    return int(m[0]) if m else 0


def _aim(step, pace: str | None, slower: tuple[int, int] | None = None):
    """Give a run step its pace range: ±3 % around `pace`, or from pace+a to pace+b seconds per km."""
    mps = _pace_mps(pace) if pace else None
    if mps:
        step.targetType, step.targetValueOne, step.targetValueTwo = _pace_target(pace)
        if slower:
            sec = 1000 / mps
            step.targetValueOne, step.targetValueTwo = round(1000 / (sec + slower[1]), 3), round(1000 / (sec + slower[0]), 3)
    return step


WARM, JOG, SLOW = (-10, 45), (0, 120), (10, 60)      # seconds per km around the easy pace


def _over(step, meters: float):
    """The same step, but it ends after a distance instead of a time."""
    step.endCondition = {"conditionTypeId": 3, "conditionTypeKey": "distance", "displayOrder": 3, "displayable": True}
    step.endConditionValue = meters
    return step


def _steps_for_long_run(km: float, text: str, paces: dict) -> list:
    """Long run with its faster part, read from the text. The kilometres add up to the planned distance."""
    from garminconnect.workout import create_distance_interval_step, create_recovery_step, create_repeat_group
    E, I = paces.get("E"), paces.get("I")
    fast = [m.group(1) for m in _re.finditer(r"(\d:\d\d)/km", text)]
    run = lambda dist, pace, pos: _aim(create_distance_interval_step(round(dist * 1000), pos), pace)
    jog = lambda dist, pos: _aim(_over(create_recovery_step(1, pos), round(dist * 1000)), E)
    if m := _re.search(r"(\d+)×(\d+) km (?:at|@)", text):                 # blocks with easy kilometres in between
        n, block = int(m[1]), int(m[2])
        rest = next((r for r in (2, 1) if km - n * (block + r) >= 1), None)
        if rest:
            return [run(km - n * (block + rest), E, 1), create_repeat_group(n, [run(block, fast[0], 1), jog(rest, 2)], 2)]
    elif m := _re.search(r"(\d+) km @ .*? then (\d+) km @", text):          # two paces one after the other
        first, second = int(m[1]), int(m[2])
        if km - first - second >= 2:
            return [run(km - first - second, E, 1), run(first, fast[0], 2), run(second, fast[1], 3)]
    elif m := _re.search(r"last (\d+) km", text) or _re.search(r"km (\d+)–\d+ ", text):
        last = int(m[1]) if m[0].startswith("last") else km - int(m[1])
        if 0 < last <= km - 2 and fast:
            return [run(km - last, E, 1), run(last, fast[-1], 2)]
    elif m := _re.search(r"(\d+)×(\d+) m strides", text):
        return [run(km, E, 1), create_repeat_group(int(m[1]), [run(int(m[2]) / 1000, I, 1), _aim(create_recovery_step(60, 2), E, JOG)], 2)]
    return [run(km, E, 1)]


def _steps_for_run(session: dict, paces: dict) -> list:
    """Every step gets a length and a pace. Without known paces, and uphill, only the length."""
    from garminconnect.workout import (
        create_warmup_step, create_cooldown_step, create_distance_interval_step,
        create_interval_step, create_recovery_step, create_repeat_group)
    if (session.get("detail") or {}).get("blocks"):
        return library.watch_steps(session["detail"]["blocks"])
    kind = session.get("kind")
    det = session.get("detail", {}) or {}
    text = det.get("text", "") or ""
    title = session.get("title", "") or ""
    paces = paces or {}
    E, T, I = (paces.get(k) for k in ("E", "T", "I"))

    if kind == "long":
        return _steps_for_long_run(_mid_num(det.get("dist", "")) or 15, text, paces)
    if kind in ("easy", "recovery"):
        km = _mid_num(det.get("dist", "")) or 8
        return [_aim(create_distance_interval_step(km * 1000, 1), E, SLOW if kind == "recovery" else None)]

    # quality → warm-up + main set + cool-down
    wu, cd = _re.search(r"(\d+) min warm-up", text), _re.search(r"(\d+) min cool-down", text)
    steps = [_aim(create_warmup_step((int(wu[1]) if wu else 15) * 60, 1), E, WARM)]
    interval_type = any(w in title for w in ("nterval", "VO₂", "Yasso", "Mile", "800", "400", "1000")) \
        or "000 m" in text
    ppace = I if interval_type else T
    pm = _re.search(r"\((\d+:\d\d)\s*/km\)", text) or _re.search(r"@\s*(\d+:\d\d)", text) 
    if pm:
        ppace = pm.group(1)
    elif pm := _re.search(r"pace (\d+):(\d\d)–(\d+):(\d\d)", text):       # a range → its middle
        a, b, c, d = map(int, pm.groups())
        ppace = analytics._fmt_pace((a * 60 + b + c * 60 + d) / 2)

    def work(val: str, unit: str, pace, pos: int = 1):
        step = (create_interval_step(int(val) * 60, pos) if unit == "min" else create_interval_step(int(val), pos) if unit == "s"
                else create_distance_interval_step(int(val) * (1000 if unit == "km" else 1), pos))
        return _aim(step, pace)

    def jog(val: str, unit: str, pos: int = 2):
        step = create_recovery_step(int(val) * (60 if unit == "min" else 1), pos)
        return _aim(_over(step, int(val)) if unit == "m" else step, E, JOG)

    unit = r"(\d+)(?:[–\-]\d+)?\s*(min|km|m|s)\b"
    rec = _re.search(r"(\d+)(?:[–\-]\d+)?\s*(min|m|s) (?:jog|easy)", text)
    rec = rec.groups() if rec else ("2", "min")
    sets = _re.search(r"(\d+)×\((\d+)×" + unit + r"\)", text)                       # 3×(4×400 m)
    pair = _re.search(r"(\d+)×\(" + unit + r"([^/]*)/\s*" + unit + r"([^)]*)\)", text)   # 5×(1 km fast / 1 km steady)
    reps = _re.findall(r"(\d+)\s*[×x]\s*" + unit, text)
    if "strides · then" in text:                    # the strides wake up the legs, the efforts come after
        n, val, u = reps.pop(0)
        steps.append(create_repeat_group(int(n), [work(val, u, I), jog("60", "s")], 2))
    order = len(steps) + 1
    cooldown = True
    if sets:
        n, k, val, u = sets.groups()
        between = _re.search(r"(\d+) min between", text)
        inner = create_repeat_group(int(k), [work(val, u, ppace), jog(*rec)], 1)
        steps.append(create_repeat_group(int(n), [inner, jog(between[1] if between else "3", "min")], order))
    elif pair:
        n, v1, u1, t1, v2, u2, t2 = pair.groups()
        p1, p2 = (_re.search(r"\d:\d\d", t) for t in (t1, t2))
        steps.append(create_repeat_group(int(n), [work(v1, u1, p1.group() if p1 else ppace),
                                                  jog(v2, u2) if "easy" in t2 else work(v2, u2, p2 and p2.group(), 2)], order))
    elif reps:
        n, val, u = reps[0]
        uphill = "uphill" in text                   # pace says nothing on a climb
        steps.append(create_repeat_group(int(n), [work(val, u, None if uphill else ppace), jog(*rec)], order))
    elif m := _re.search(r"over the last (\d+) min", text):         # easy first, the fast part is the end
        easy_min = max(10, _minutes(det.get("dur", "")) - int(m[1]))
        steps = [_aim(create_warmup_step(easy_min * 60, 1), E, WARM), work(m[1], "min", ppace, 2)]
        cooldown = False
    else:   # one block without a break, as long as the text says
        blk = _re.search(r"·\s*" + unit, text)
        steps.append(work(*(blk.groups() if blk else ("20", "min")), ppace, order))
    if cooldown:
        steps.append(_aim(create_cooldown_step((int(cd[1]) if cd else 10) * 60, order + 1), E, WARM))
    return steps


def _steps_for_bike(session: dict, ftp: int | None) -> list:
    """Every step gets a length and watts. Without a known FTP only the length."""
    from garminconnect.workout import (
        create_warmup_step, create_cooldown_step, create_interval_step,
        create_recovery_step, create_repeat_group)
    if (session.get("detail") or {}).get("blocks"):
        return library.watch_steps(session["detail"]["blocks"])
    kind = session.get("kind")
    det = session.get("detail", {}) or {}
    mins = round(_est_secs(det) / 60) if det.get("dur") else 90 if kind in ("long", "endurance") else 60

    def powered(step, lo, hi):
        if ftp:
            step.targetType, step.targetValueOne, step.targetValueTwo = _power_target(ftp, lo, hi)
        return step

    if kind in ("endurance", "long", "easy"):
        return [powered(create_interval_step(mins * 60, 1), 0.56, 0.75)]
    if kind == "recovery":
        return [powered(create_interval_step(mins * 60, 1), 0.3, 0.55)]

    # quality → read the structure from the session text (reps, sets, watts)
    text = det.get("text", "") or ""
    watts = [(int(a), int(b)) for a, b in _re.findall(r"~(\d+)–(\d+) W", text)]

    def w_target(step, i=0):
        if i < len(watts):
            step.targetType = {"workoutTargetTypeId": 2, "workoutTargetTypeKey": "power.zone",
                               "displayOrder": 1}
            step.targetValueOne, step.targetValueTwo = watts[i]
        return step

    easy = lambda seconds, pos=2: powered(create_recovery_step(seconds, pos), .4, .55)
    cooldown = lambda pos: powered(create_cooldown_step(10 * 60, pos), .4, .6)
    wu = _re.match(r"(\d+) min", text)
    steps = [powered(create_warmup_step((int(wu.group(1)) if wu else 15) * 60, 1), .45, .65)]
    m30 = _re.search(r"(\d+)×(\d+)×\((\d+) s[^/]*/\s*(\d+) s", text)            # sets×reps×(work/rest s)
    mou = _re.search(r"(\d+)×(\d+) min \((\d+) min over.*?/\s*(\d+) min under", text)   # over-unders
    mrep = _re.search(r"(\d+)×(\d+) min", text)                                 # N×M min
    # cadence + sprints + sweetspot: three blocks in one session, each with its own rest
    mcad = _re.search(r"(\d+)×(\d+) min cadence .*?\((\d+) min easy\).*?(\d+)×(\d+) s sprints.*?\((\d+) s easy\)"
                      r".*?(\d+)×(\d+) min sweet spot.*?\((\d+) min easy\)", text)
    if mcad:
        n1, m1, r1, n2, s2, r2, n3, m3, r3 = (int(x) for x in mcad.groups())
        steps += [
            create_repeat_group(n1, [powered(create_interval_step(m1 * 60, 1), .56, .75), easy(r1 * 60)], 2),
            create_repeat_group(n2, [w_target(create_interval_step(s2, 1), 0), easy(r2)], 3),
            create_repeat_group(n3, [w_target(create_interval_step(m3 * 60, 1), 1), easy(r3 * 60)], 4),
            cooldown(5)]
        return steps
    if m30:
        sets, reps, ws, rs = (int(x) for x in m30.groups())
        sr = _re.search(r"(\d+) min between", text)
        inner = create_repeat_group(reps, [w_target(create_interval_step(ws, 1)),
                                           easy(rs)], 1)
        steps.append(create_repeat_group(sets, [inner, easy((int(sr.group(1)) if sr else 5) * 60)], 2))
    elif mou:
        n, block, a, b = (int(x) for x in mou.groups())
        inner = create_repeat_group(max(1, block // (a + b)),
                                    [w_target(create_interval_step(a * 60, 1), 0) if len(watts) > 1 else powered(create_interval_step(a * 60, 1), 1.0, 1.08),
                                     w_target(create_interval_step(b * 60, 2), 1) if len(watts) > 1 else powered(create_interval_step(b * 60, 2), .88, .95)], 1)
        steps.append(create_repeat_group(n, [inner, easy(3 * 60)], 2))
    elif mrep:
        n, mm = int(mrep.group(1)), int(mrep.group(2))
        rec = _re.search(r"(?:\(|/ )(\d+) min easy", text)
        steps.append(create_repeat_group(n, [w_target(create_interval_step(mm * 60, 1)),
                                             easy((int(rec.group(1)) if rec else 5) * 60)], 2))
    else:   # unknown structure → classic sweetspot block
        work = powered(create_interval_step(10 * 60, 1), 0.88, 0.94)
        steps.append(create_repeat_group(3, [work, easy(5 * 60)], 2))
    steps.append(cooldown(3))
    return steps


def measure(session: dict, paces: dict | None, ftp: int | None) -> tuple[float, float]:
    """(minutes, km) of the steps the watch would get, so that the card says the same."""
    run = session.get("sport") == "run"

    def walk(step) -> tuple[float, float]:
        if hasattr(step, "numberOfIterations"):
            parts = [walk(s) for s in step.workoutSteps]
            return step.numberOfIterations * sum(p[0] for p in parts), step.numberOfIterations * sum(p[1] for p in parts)
        lo, hi, value = getattr(step, "targetValueOne", None), getattr(step, "targetValueTwo", None), step.endConditionValue or 0
        speed = (lo + hi) / 2 if run and lo and hi else 2.9 if run else 28 / 3.6        # m/s
        return (value, value * speed) if step.endCondition["conditionTypeKey"] == "time" else (value / speed, value)

    steps = [walk(s) for s in (_steps_for_run(session, paces or {}) if run else _steps_for_bike(session, ftp))]
    return sum(s[0] for s in steps) / 60, sum(s[1] for s in steps) / 1000


def _est_secs(det: dict) -> int:
    """Rough workout duration in seconds from the session's dur string."""
    s = (det or {}).get("dur", "") or ""
    nums = [float(x) for x in _re.findall(r"[\d.]+", s)]
    if not nums:
        return 3600
    val = sum(nums) / len(nums)
    return int(val * 3600) if "h" in s else int(val * 60)


PUSHABLE_KINDS = ("easy", "recovery", "endurance", "long", "quality", "opener")


def pushable(day: dict) -> bool:
    return day.get("sport") in ("run", "bike") and day.get("kind") in PUSHABLE_KINDS


def _pushed() -> dict[str, Any]:
    """date → {id, title} of workouts this app put into the Garmin calendar."""
    return db.get_setting("pushed_workouts") or {}


def _remove_pushed(api: Garmin, date_str: str, pushed: dict[str, Any]) -> bool:
    old = pushed.pop(date_str, None)
    if old and old.get("id"):
        try:
            api.delete_workout(old["id"])
        except Exception:  # noqa: BLE001 — already deleted by hand in Garmin Connect
            pass
        return True
    return False


def push_workout(session: dict, date_str: str, paces: dict | None, ftp: int | None,
                 api: Garmin | None = None, pushed: dict[str, Any] | None = None) -> dict[str, Any]:
    """Translate a planned session to a structured Garmin workout, upload it and
    schedule it on `date_str` (YYYY-MM-DD). Run & bike only. Re-sending a day
    REPLACES the workout sent before (no duplicates in the Garmin calendar)."""
    if not has_token():
        raise RuntimeError(tr("Not signed in."))
    from garminconnect.workout import RunningWorkout, CyclingWorkout, WorkoutSegment
    sport = session.get("sport")
    name = f"{session.get('title', 'Workout')}"[:60]
    est = _est_secs(session.get("detail", {}))
    own = pushed is None
    pushed = _pushed() if own else pushed
    api = api or _client_from_token()
    _remove_pushed(api, date_str, pushed)
    if sport == "run":
        seg = WorkoutSegment(segmentOrder=1, sportType={"sportTypeId": 1, "sportTypeKey": "running"},
                             workoutSteps=_steps_for_run(session, paces or {}))
        wo = RunningWorkout(workoutName=name, estimatedDurationInSecs=est,
                            sportType={"sportTypeId": 1, "sportTypeKey": "running"},
                            workoutSegments=[seg])
        res = api.upload_running_workout(wo)
    elif sport == "bike":
        seg = WorkoutSegment(segmentOrder=1, sportType={"sportTypeId": 2, "sportTypeKey": "cycling"},
                             workoutSteps=_steps_for_bike(session, ftp))
        wo = CyclingWorkout(workoutName=name, estimatedDurationInSecs=est,
                            sportType={"sportTypeId": 2, "sportTypeKey": "cycling"},
                            workoutSegments=[seg])
        res = api.upload_cycling_workout(wo)
    else:
        raise ValueError(tr("Only running and cycling sessions can be sent to the watch."))
    wid = res.get("workoutId") or res.get("workoutIdStr")
    scheduled = False
    if wid and date_str:
        try:
            api.schedule_workout(wid, date_str)
            scheduled = True
        except Exception:  # noqa: BLE001
            pass
    if wid:
        pushed[date_str] = {"id": wid, "title": name}
    if own:
        db.set_setting("pushed_workouts", pushed)
    return {"status": "ok", "workoutId": wid, "name": name, "date": date_str, "scheduled": scheduled}


def push_week(days: list[dict], paces: dict | None, ftp: int | None) -> dict[str, Any]:
    """Mirror a week's remaining run/bike sessions into the Garmin calendar (one
    login). Days that are no longer a run/bike session lose their old workout."""
    if not has_token():
        raise RuntimeError(tr("Not signed in."))
    api = _client_from_token()
    pushed = _pushed()
    sent, skipped, removed, errors = [], [], [], []
    for d in days:
        if pushable(d):
            try:
                r = push_workout(d, d["date"], paces, ftp, api=api, pushed=pushed)
                sent.append({"day": d["day"], "date": d["date"], "title": r["name"]})
            except Exception as e:  # noqa: BLE001
                errors.append({"day": d["day"], "error": str(e)})
        else:
            if _remove_pushed(api, d["date"], pushed):
                removed.append(d["day"])
            skipped.append({"day": d["day"], "title": d.get("title")})
    db.set_setting("pushed_workouts", pushed)
    return {"sent": sent, "skipped": skipped, "removed": removed, "errors": errors}


def multisport_legs(parent_id: int) -> list[dict[str, Any]]:
    """Fetch the individual legs (swim/bike/run + transitions) of a multisport
    parent activity, with distance/duration/HR per leg."""
    if not has_token():
        raise RuntimeError(tr("Not signed in."))
    api = _client_from_token()
    d = api.get_activity(parent_id)
    meta = d.get("metadataDTO", {}) or {}
    ids = meta.get("childIds") or []
    types = meta.get("childActivityTypes") or []
    legs = []
    for i, cid in enumerate(ids):
        ct = types[i] if i < len(types) else ""
        s = {}
        try:
            s = (api.get_activity(cid) or {}).get("summaryDTO", {}) or {}
        except Exception:  # noqa: BLE001
            pass
        legs.append({
            "activity_id": cid, "type": ct, "sport": _sport_of(ct),
            "distance_m": s.get("distance") or 0,
            "duration_s": s.get("duration") or s.get("elapsedDuration") or 0,
            "avg_hr": s.get("averageHR"),
        })
    return legs
