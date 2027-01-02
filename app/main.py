"""FastAPI application: local web UI + JSON API for the Garmin event trainer."""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
import re
import threading
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import analytics, coach, db, focus, garmin_sync, i18n, indoor, nights, outlook, readiness, suggestions, trend
from . import insights as training_insights
from .i18n import tr, why
from .resize import minutes

BASE = Path(__file__).resolve().parent.parent
app = FastAPI(title="Garmin Event Trainer")

db.init_db()

_answers: dict[Any, tuple[Any, bytes]] = {}
_locks: dict[Any, threading.Lock] = {}


_asked: ContextVar[str] = ContextVar("asked", default="en")     # Accept-Language of this request


def language() -> str:
    """The language picked in the app; before that, the one the browser asks for."""
    saved = db.get_setting("language")
    return saved if saved in i18n.NAMES else _asked.get()


def spoken(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Answer in the reader's language (for answers that are not kept)."""
    @functools.wraps(fn)
    def wrapper(*args: Any, **kw: Any) -> Any:
        return i18n.localize(fn(*args, **kw), language())
    return wrapper


def cached(fn: Callable[..., Any]) -> Callable[..., Response]:
    """Keep the finished answer until the database changes or a new day starts.
    Nothing has to be invalidated by hand: every write changes db.version()."""
    @functools.wraps(fn)
    def wrapper(*args: Any, **kw: Any) -> Response:
        lang = language()
        key = (lang, fn.__name__, args, tuple(sorted(kw.items())))
        with _locks.setdefault(key, threading.Lock()):  # same question twice → compute once
            stamp = (db.version(), dt.date.today())     # taken BEFORE computing
            hit = _answers.get(key)
            if hit is None or hit[0] != stamp:
                out = i18n.localize(fn(*args, **kw), lang)
                body = json.dumps(jsonable_encoder(out), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if len(_answers) > 200:
                    _answers.clear()
                hit = _answers[key] = (stamp, body)
        return Response(hit[1], media_type="application/json")
    return wrapper


app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


# Other websites must not reach the app through your browser: only its own address is answered (against DNS
# rebinding), and only its own page may change something. EVENT_TRAINER_HOSTS adds more names, separated by commas.
HOSTS = {"127.0.0.1", "localhost", "[::1]"} | {h.strip().lower() for h in os.environ.get("EVENT_TRAINER_HOSTS", "").split(",") if h.strip()}


@app.middleware("http")
async def only_own_page(request: Request, call_next: Callable[..., Any]) -> Response:
    host = request.headers.get("host", "").lower()
    origin = request.headers.get("origin")
    foreign = (origin is not None and origin.lower().partition("://")[2] != host) or request.headers.get("sec-fetch-site") == "cross-site"
    if re.sub(r":\d+$", "", host) not in HOSTS or (foreign and request.method not in ("GET", "HEAD")):
        return JSONResponse({"detail": "Not allowed from here."}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def remember_language(request: Request, call_next: Callable[..., Any]) -> Response:
    _asked.set(i18n.pick(request.headers.get("accept-language")))
    return await call_next(request)


@app.exception_handler(HTTPException)
async def explain(_: Request, e: HTTPException) -> JSONResponse:
    return JSONResponse({"detail": i18n.localize(e.detail, language())}, status_code=e.status_code)


def _page(lang: str) -> str:
    """index.html in the reader's language. The file is English; texts between tags and in
    title/placeholder/aria-label are looked up, and app.js gets the same list."""
    html = (BASE / "templates" / "index.html").read_text(encoding="utf-8")
    ui = i18n.catalog(lang)["ui"]
    head, body = html.split("<body>", 1)
    body = re.sub(r">([^<>]+)<", lambda m: m[0].replace(m[1].strip(), ui.get(m[1].strip(), m[1].strip())) if m[1].strip() else m[0], body)
    body = re.sub(r'\b(title|placeholder|aria-label)="([^"]+)"', lambda m: f'{m[1]}="{ui.get(m[2], m[2])}"', body)
    if (own := BASE / "static" / "local.css").exists():          # changes to the look on this computer only, not in git
        head = head.replace("</head>", f'  <link rel="stylesheet" href="/static/local.css?v={own.stat().st_mtime_ns}" />\n</head>')
    data = json.dumps({"lang": lang, "nights": nights.enabled(), "adapt": readiness.switched_on(), "names": i18n.NAMES, "comma": lang in i18n.COMMA, "texts": ui}, ensure_ascii=False).replace("</", "<\\/")
    return (head.replace('<html lang="en">', f'<html lang="{lang}">').replace("</head>", f"  <script>window.I18N = {data};</script>\n</head>")
            + "<body>" + body)


# every page has its own address, the content is chosen in app.js (PAGES)
@app.get("/")
@app.get("/plan")
@app.get("/map")
@app.get("/settings")
@app.get("/analysis")
@app.get("/analysis/running")
@app.get("/analysis/cycling")
@app.get("/analysis/load")
@app.get("/analysis/race-times")
@app.get("/analysis/recovery")
def index() -> HTMLResponse:
    # no-cache: otherwise the browser keeps an old page that points at old assets
    return HTMLResponse(_page(language()), headers={"Cache-Control": "no-cache"})


class LanguageIn(BaseModel):
    language: str


@app.post("/api/language")
def set_language(body: LanguageIn) -> dict[str, str]:
    if body.language not in i18n.NAMES:
        raise HTTPException(status_code=400, detail=tr("Unknown language"))
    db.set_setting("language", body.language)
    return {"language": body.language}


# ---------- models ----------

class LoginIn(BaseModel):
    email: str
    password: str


class MfaIn(BaseModel):
    code: str


class SyncIn(BaseModel):
    days: int = 365
    since_last: bool = False


class ImportIn(BaseModel):
    folder: str


class EventIn(BaseModel):
    name: str
    date: str                      # YYYY-MM-DD
    sport: str                     # run | bike | tri
    target_distance_km: float
    goal_time_s: float | None = None
    notes: str | None = None
    config: dict[str, Any] | None = None   # {sessions, rest_days, long_day, profile}, see outlook.setup()


# ---------- status / auth ----------

@app.get("/api/status")
def status() -> dict[str, Any]:
    return {
        "logged_in": garmin_sync.has_token(),
        "activity_count": db.activity_count(),
        # nothing recorded, no event, no week of your own: there is nothing a plan could be based on
        "fresh": not db.activity_count() and not db.get_events() and not db.get_setting("week_config"),
        "folder": str(db.DB_PATH.parent),
        "last_sync": db.get_setting("last_sync"),
        "last_sync_count": db.get_setting("last_sync_count"),
    }


@app.post("/api/login")
def login(body: LoginIn) -> dict[str, Any]:
    try:
        return garmin_sync.login(body.email, body.password)
    except garmin_sync.MFARequired:
        return {"status": "needs_mfa"}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=tr("Sign-in failed: {a}", a=why(e)))


@app.post("/api/mfa")
def mfa(body: MfaIn) -> dict[str, Any]:
    try:
        return garmin_sync.resume_mfa(body.code)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=tr("The code was not accepted: {a}", a=why(e)))


@app.post("/api/logout")
def logout() -> dict[str, Any]:
    garmin_sync.logout()
    return {"status": "ok"}


# ---------- sync ----------

@app.post("/api/sync")
def sync(body: SyncIn) -> dict[str, Any]:
    try:
        return garmin_sync.sync(days=body.days, since_last=body.since_last)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=why(e))


@app.post("/api/import")
def import_files(body: ImportIn) -> dict[str, Any]:
    try:
        return garmin_sync.import_fit_dir(body.folder)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=why(e))


# ---------- analytics ----------

@app.get("/api/summary")
@cached
def summary(sport: str = "all", weeks: int = 12) -> dict[str, Any]:
    return analytics.summary(sport, weeks)


@app.get("/api/weekly")
@cached
def weekly(sport: str = "all", weeks: int = 12, metric: str = "km") -> dict[str, Any]:
    return analytics.weekly_volume(sport, weeks, metric)


@app.get("/api/week-detail")
@cached
def week_detail(start: str) -> dict[str, Any]:
    return analytics.week_detail(start)


@app.get("/api/activities")
@cached
def activities(sport: str = "all", limit: int = 50) -> list[dict[str, Any]]:
    out = []
    for a in db.get_activities(sport if sport != "all" else None)[:limit]:
        raw = json.loads(a.pop("raw") or "{}") if a.get("raw") else {}
        a["type_key"] = (raw.get("activityType") or {}).get("typeKey")   # e.g. yoga, hiit
        a["power_w"] = round(raw.get("normPower") or raw.get("avgPower") or 0) or None   # NP like in the bike analysis
        out.append(a)
    return out


@app.get("/api/activity/{activity_id}")
@spoken
def activity(activity_id: int) -> dict[str, Any]:
    return analytics.activity_detail(activity_id)


@app.get("/api/activity/{activity_id}/series")
@spoken
def activity_series(activity_id: int) -> dict[str, Any]:
    try:
        return garmin_sync.get_series(activity_id)
    except Exception as e:  # noqa: BLE001
        return {"available": False, "reason": str(e)}


LEG_NAME = {"swim": tr("Swimming"), "bike": tr("Cycling"), "run": tr("Running"), "other": tr("Transition")}


@app.get("/api/activity/{activity_id}/legs")
@spoken
def activity_legs(activity_id: int) -> dict[str, Any]:
    """Per-discipline breakdown of a multisport (triathlon) activity (cached)."""
    cached = db.get_setting(f"legs_{activity_id}")
    if cached:
        return {"legs": [{**x, "label": LEG_NAME.get(x["sport"], x["sport"])} for x in cached]}
    try:
        raw = garmin_sync.multisport_legs(activity_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=why(e))
    out = []
    for leg in raw:
        km = (leg.get("distance_m") or 0) / 1000.0
        dur = leg.get("duration_s") or 0
        sp = leg.get("sport")
        pace = None
        if sp not in ("swim", "bike", "run") or leg.get("type") == "transition_v2":
            out.append({"label": LEG_NAME["other"], "sport": "other", "distance_km": None,
                        "duration_s": round(dur), "pace": None, "avg_hr": None})
            continue
        if sp == "run" and km:
            pace = analytics._fmt_pace(dur / km) + " /km"
        elif sp == "bike" and dur:
            pace = f"{km / (dur / 3600):.1f} km/h"
        elif sp == "swim" and leg.get("distance_m"):
            per100 = dur / (leg["distance_m"] / 100)
            m, s = divmod(round(per100), 60)
            pace = f"{m}:{s:02d} /100m"
        out.append({"label": LEG_NAME.get(sp, sp), "sport": sp, "distance_km": round(km, 2),
                    "duration_s": round(dur), "pace": pace,
                    "avg_hr": round(leg["avg_hr"]) if leg.get("avg_hr") else None})
    if out:
        db.set_setting(f"legs_{activity_id}", out)
    return {"legs": out}


@app.get("/api/predictions")
@cached
def predictions(sport: str = "run") -> dict[str, Any]:
    out = analytics.predictions(sport)
    if sport == "run":
        out["triathlon"] = analytics.tri_finisher()
    return out


@app.get("/api/bests")
@cached
def bests(sport: str = "run") -> list[dict[str, Any]]:
    return analytics.personal_bests(sport)


@app.get("/api/bike")
@cached
def bike() -> dict[str, Any]:
    return {**analytics.bike_analysis(), "ftp_trend": training_insights.ftp_trend(), "blocks": trend.bike_blocks(analytics.estimate_ftp(rested=True))}


class FtpIn(BaseModel):
    value: int | None = None   # null clears the override (back to Garmin/estimate)


@app.post("/api/ftp")
def set_ftp(body: FtpIn) -> dict[str, Any]:
    db.set_setting("ftp_override", body.value)
    focus.note_ftp()
    return {"ftp": analytics.estimate_ftp(rested=True)}


@app.get("/api/form")
@cached
def form() -> dict[str, Any]:
    return analytics.form_curve()


@app.get("/api/zone/{zone}/activities")
@cached
def zone_activities(zone: int) -> list[dict[str, Any]]:
    return analytics.activities_in_zone(zone)


@app.get("/api/insights")
@cached
def insights() -> dict[str, Any]:
    return {"zones": analytics.zone_distribution(),
            "heat": analytics.heat_impact()}


def _race_plan() -> dict[str, Any] | None:
    """Plan of the next running race."""
    ev = training_insights._next_run_event()
    return suggestions.plan_overview(ev["id"]) if ev else None


@app.get("/api/overview")
@cached
def analysis_overview() -> dict[str, Any]:
    return training_insights.overview(_race_plan())


@app.get("/api/run-analysis")
@cached
def run_analysis() -> dict[str, Any]:
    pace = training_insights.pace_at_pulse()
    return {"vo2": training_insights.vo2_trend(), "road": training_insights.road(_race_plan()),
            "pace": pace, "form": suggestions.form(full=True), "compare": training_insights.run_compare(pulse=pace.get("pulse")),
            "long": training_insights.long_runs(), "heat": analytics.heat_impact()}


class HoldIn(BaseModel):
    on: bool


@app.post("/api/pace-hold")
def pace_hold(body: HoldIn) -> dict[str, Any]:
    suggestions.hold_paces(body.on)
    return {"ok": True}


@app.get("/api/gear")
@cached
def gear() -> list[dict[str, Any]]:
    return training_insights.gear()


# ---------- recovery data (optional) ----------

class NightsIn(BaseModel):
    on: bool


@app.get("/api/nights")
@cached
def get_nights() -> dict[str, Any]:
    return {**nights.report(), "adapt": readiness.status()}


@app.post("/api/nights/adapt")
def switch_adapt(body: NightsIn) -> dict[str, Any]:
    db.set_setting("nights_adapt", body.on)
    return readiness.status()


class RecoveryIn(BaseModel):
    answer: Literal["fine", "bad", "keep", "accept", "undo"]


@app.post("/api/recovery")
@spoken
def answer_recovery(body: RecoveryIn) -> dict[str, Any]:
    """The answer to the line about your recovery on the start page."""
    if body.answer == "undo":
        readiness.undo()
    elif body.answer == "accept":
        plan = suggestions.build()
        if (plan["recovery"] or {}).get("state") == "offer":
            readiness.accept(plan["recovery"], plan["week"][0]["date"])
    else:
        readiness.said(body.answer)
    return suggestions.build()


@app.post("/api/nights")
def switch_nights(body: NightsIn) -> dict[str, Any]:
    if body.on:
        try:                        # only on once Garmin has answered
            garmin_sync.sync_nights()
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=why(e))
    db.set_setting("nights_on", body.on)
    return {"on": body.on, "stored": len(db.get_nights())}


@app.delete("/api/nights")
def delete_nights() -> dict[str, Any]:
    nights.forget()
    return {"stored": 0}


@app.get("/api/power-curve")
@cached
def power_curve() -> dict[str, Any]:
    return training_insights.power_curve()


@app.get("/api/suggestion")
@cached
def suggestion() -> dict[str, Any]:
    return suggestions.build()


@app.get("/api/home")
@cached
def home() -> dict[str, Any]:
    return training_insights.home(json.loads(suggestion().body))


class OverrideIn(BaseModel):
    date: str
    sport: str = "run"
    kind: str = "easy"
    title: str
    intensity: str = "easy"
    scale: float = 1.0
    target_min: float | None = None   # if set, scale is derived to hit ~target_min


@app.post("/api/plan/override")
@spoken
def set_override(body: OverrideIn) -> dict[str, Any]:
    save = lambda scale: db.set_override(body.date, body.sport, body.kind, i18n.canon(body.title), body.intensity, scale)
    save(1.0 if body.target_min else body.scale)
    plan = suggestions.build()
    if body.target_min:                                     # now the usual length is known. Never makes a session longer
        day = next((d for d in plan["week"] + plan["next_week"] if d["date"] == body.date), None)
        usual = minutes(day["detail"].get("dur", "")) if day else 0
        if usual > body.target_min:
            save(max(.2, body.target_min / usual))
            plan = suggestions.build()
    return plan


@app.delete("/api/plan/override/{date}")
@spoken
def clear_override(date: str) -> dict[str, Any]:
    db.del_override(date)
    return suggestions.build()


class SecondIn(BaseModel):
    date: str
    sport: str = "strength"
    kind: str = "strength"      # "none" = no second session on that day
    title: str = ""
    intensity: str = "easy"


@app.post("/api/plan/second")
@spoken
def set_second(body: SecondIn) -> dict[str, Any]:
    db.set_second(body.date, body.sport, body.kind, i18n.canon(body.title), body.intensity)
    return suggestions.build()


class RebalanceIn(BaseModel):
    week_monday: str | None = None
    anchor_date: str | None = None


@app.post("/api/plan/rebalance")
@spoken
def rebalance(body: RebalanceIn) -> dict[str, Any]:
    return suggestions.rebalance_week(body.week_monday, body.anchor_date)


class WorkoutPushIn(BaseModel):
    date: str


@app.post("/api/workout/push")
@spoken
def workout_push(body: WorkoutPushIn) -> dict[str, Any]:
    data = suggestions.build()
    day = next((d for d in (data.get("week", []) + data.get("next_week", []))
                if d.get("date") == body.date), None)
    if not day:
        raise HTTPException(status_code=404, detail=tr("This day is not in the current plan."))
    if not garmin_sync.pushable(day):
        raise HTTPException(status_code=400, detail=tr("Only plain running and cycling sessions can be sent (no brick or rest day)."))
    try:
        return garmin_sync.push_workout(day, body.date, suggestions._run_paces(suggestions._goal()), analytics.estimate_ftp())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=why(e))


@app.post("/api/workout/indoor")
@spoken
def workout_indoor(body: WorkoutPushIn) -> dict[str, Any]:
    data = suggestions.build()
    day = next((d for d in (data.get("week", []) + data.get("next_week", [])) if d.get("date") == body.date), None)
    ride = day and indoor.ride(day)
    if not ride:
        raise HTTPException(status_code=404, detail=tr("There is no open bike session on this day."))
    try:
        return indoor.send(i18n.localize(ride, language()), body.date)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=why(e))


class WeekPushIn(BaseModel):
    week_monday: str


@app.post("/api/workout/push-week")
@spoken
def workout_push_week(body: WeekPushIn) -> dict[str, Any]:
    """Send all remaining run/bike sessions of a week to the Garmin calendar."""
    import datetime as dt
    data = suggestions.build()
    week = next((w for w in (data.get("week"), data.get("next_week"))
                 if w and w[0].get("date") == body.week_monday), None)
    if not week:
        raise HTTPException(status_code=404, detail=tr("This week is not in the current plan."))
    today = dt.date.today().isoformat()
    days = [d for d in week if d["date"] >= today and not d.get("done")]
    try:
        return garmin_sync.push_week(days, suggestions._run_paces(suggestions._goal()), analytics.estimate_ftp())
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=why(e))


class ResetWeekIn(BaseModel):
    week_monday: str


@app.post("/api/plan/reset-week")
@spoken
def reset_week(body: ResetWeekIn) -> dict[str, Any]:
    """Drop all manual overrides for a week → back to the auto-plan."""
    import datetime as dt
    monday = dt.date.fromisoformat(body.week_monday)
    for i in range(7):
        db.del_override((monday + dt.timedelta(days=i)).isoformat())
    return suggestions.build()


# ---------- routes / heatmap ----------

class RouteSyncIn(BaseModel):
    sport: str = "all"
    days: int = 730
    limit: int = 150


@app.get("/api/routes")
@cached
def routes(sport: str = "all", weeks: int = 0) -> dict[str, Any]:
    import datetime as _dt
    since = None
    if weeks and weeks > 0:
        since = (_dt.date.today() - _dt.timedelta(weeks=weeks)).isoformat()
    rts = db.get_routes(sport if sport != "all" else None, since=since)
    meta = {a["id"]: a for a in db.get_activities(None)}
    out = []
    for r in rts:
        a = meta.get(r["activity_id"], {})
        out.append({"sport": r["sport"], "date": (r["start_time"] or "")[:10],
                    "points": r["points"], "id": r["activity_id"],
                    "name": a.get("name"),
                    "km": round((a.get("distance_m") or 0) / 1000.0, 1),
                    "duration_s": a.get("duration_s")})
    return {"count": len(out), "total": db.route_count(), "routes": out}


@app.post("/api/routes/sync")
def routes_sync(body: RouteSyncIn) -> dict[str, Any]:
    try:
        return garmin_sync.sync_routes(body.sport, body.days, body.limit)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=why(e))


@app.post("/api/weather/sync")
def weather_sync(body: RouteSyncIn) -> dict[str, Any]:
    try:
        return garmin_sync.sync_weather(body.sport, body.days, body.limit)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=why(e))


# ---------- events + plan ----------

@app.get("/api/events")
def events() -> list[dict[str, Any]]:
    return db.get_events()


def _check(body: EventIn) -> dict[str, Any]:
    """Refuses typing errors and completes the setup of a new plan."""
    profile = (body.config or {}).get("profile") or {}
    if wrong := outlook.refuse(body.sport, body.target_distance_km, body.date, body.goal_time_s, profile.get("legs")) or outlook.doubt(profile):
        raise HTTPException(status_code=400, detail=i18n.localize(wrong, language()))
    return outlook.setup(body.sport, body.target_distance_km, body.goal_time_s, body.config)


@app.get("/api/plan-facts")
@cached
def plan_facts() -> dict[str, Any]:
    """What your recorded sessions say about you, to be confirmed when a plan is made."""
    return outlook.facts()


@app.post("/api/plan-setup")
def plan_setup(body: EventIn) -> dict[str, Any]:
    """The recommended week for this event and these answers."""
    return _check(body)


def _draft(body: EventIn, config: dict[str, Any]) -> dict[str, Any]:
    return {"id": None, "name": body.name or tr("Race day"), "date": body.date, "sport": body.sport, "target_distance_km": body.target_distance_km,
            "goal_time_s": body.goal_time_s, "config": config}


@app.post("/api/plan-draft")
@spoken
def plan_draft(body: EventIn) -> dict[str, Any]:
    """The plan as it would be. Nothing is saved."""
    return suggestions.plan_overview(draft=_draft(body, _check(body)))


@app.post("/api/events")
def create_event(body: EventIn) -> dict[str, Any]:
    config = _check(body)
    verdict = outlook.verdict(coach.season(suggestions.draft_goal(_draft(body, config))))
    if verdict["refused"]:
        raise HTTPException(status_code=400, detail=i18n.localize(verdict["reasons"][0], language()))
    eid = db.add_event(body.name, body.date, body.sport, body.target_distance_km, body.goal_time_s, body.notes, config)
    db.clear_overrides_since(dt.date.today().isoformat())   # fresh plan, no stale edits
    return {"id": eid}


@app.get("/api/week-config")
def get_week_config() -> dict[str, Any]:
    return db.get_setting("week_config") or focus.usual_week()


@app.post("/api/week-config")
def set_week_config(body: dict[str, Any]) -> dict[str, Any]:
    old = db.get_setting("week_config")
    db.set_setting("week_config", body)
    if suggestions._goal().get("is_default"):       # this week is planned with it: old reshuffles no longer fit
        db.clear_auto_overrides_since(dt.date.today().isoformat())
    if focus.key(old) != focus.key(body):
        focus.restart()
    return {"status": "ok"}


@app.get("/api/focus")
@cached
def focus_overview() -> dict[str, Any]:
    """The current block of the plan without an event."""
    return focus.overview(get_week_config(), suggestions._run_paces(), analytics.estimate_ftp())


@app.put("/api/events/{event_id}/config")
def update_event_config(event_id: int, body: dict[str, Any]) -> dict[str, Any]:
    """Edit an existing event's weekly setup. Your answers from the start are kept, so phases and recovery weeks do not
    move. Stale automatic reshuffles are dropped (your own day edits stay)."""
    ev = db.get_event(event_id)
    if not ev:
        raise HTTPException(status_code=404, detail=tr("Event not found"))
    old = ev.get("config") or {}
    profile = {**(old.get("profile") or {}), **(body.get("profile") or {})}
    new = {**{k: old[k] for k in ("build",) if k in old}, **body, **({"profile": profile} if profile else {}), **{k: old[k] for k in ("plan_start",) if k in old and not profile}}
    db.set_event_config(event_id, new)
    db.clear_auto_overrides_since(dt.date.today().isoformat())
    return {"status": "ok", "config": new}


@app.delete("/api/events/{event_id}")
def remove_event(event_id: int) -> dict[str, Any]:
    import datetime as dt
    ev = db.get_event(event_id)
    db.delete_event(event_id)
    if ev and ev["date"] >= dt.date.today().isoformat() and suggestions._goal().get("is_default"):
        focus.restart()
    db.clear_overrides_since(dt.date.today().isoformat())   # goal gone → drop its edits
    return {"status": "ok"}


@app.get("/api/plan-overview/{event_id}")
@cached
def plan_overview(event_id: int) -> dict[str, Any]:
    return suggestions.plan_overview(event_id)


def _warm_up() -> None:
    """Compute what the first page needs while the browser is still opening."""
    try:
        suggestion()
        home()
        form()
        summary(sport="all", weeks=13)
        activities(sport="all", limit=500)
        for ev in db.get_events():
            if ev["date"] >= dt.date.today().isoformat():
                plan_overview(event_id=ev["id"])
        analysis_overview()
        insights()
        run_analysis()
        predictions(sport="run")
        bests(sport="run")
        routes(sport="all", weeks=0)
    except Exception:  # noqa: BLE001 (only a head start, the page asks again anyway)
        pass


threading.Thread(target=_warm_up, daemon=True).start()
