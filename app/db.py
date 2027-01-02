"""SQLite storage for activities, events and app settings."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .i18n import INTENSITY, canon

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "trainer.db"


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


_watch: sqlite3.Connection | None = None
_watch_lock = threading.Lock()


def version() -> int:
    """Changes as soon as anything in the database was written (by this app or from
    outside). SQLite reports commits of OTHER connections, so this one never writes."""
    global _watch
    with _watch_lock:
        if _watch is None:
            _watch = sqlite3.connect(DB_PATH, check_same_thread=False)
        return _watch.execute("PRAGMA data_version").fetchone()[0]


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS activities (
                id             INTEGER PRIMARY KEY,   -- Garmin activityId
                start_time     TEXT    NOT NULL,      -- ISO local time
                sport          TEXT    NOT NULL,      -- run | bike | other
                sub_type       TEXT,
                name           TEXT,
                distance_m     REAL,
                duration_s     REAL,
                moving_s       REAL,
                avg_hr         REAL,
                max_hr         REAL,
                avg_speed_ms   REAL,
                elevation_m    REAL,
                calories       REAL,
                training_load  REAL,
                raw            TEXT
            );

            CREATE TABLE IF NOT EXISTS events (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                name              TEXT    NOT NULL,
                date              TEXT    NOT NULL,    -- YYYY-MM-DD
                sport             TEXT    NOT NULL,    -- run | bike
                target_distance_km REAL   NOT NULL,
                goal_time_s       REAL,
                notes             TEXT,
                created_at        TEXT    DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );

            CREATE TABLE IF NOT EXISTS routes (
                activity_id INTEGER PRIMARY KEY,
                sport       TEXT,
                start_time  TEXT,
                points      TEXT   -- JSON [[lat,lon],...]
            );

            CREATE TABLE IF NOT EXISTS series (
                activity_id INTEGER PRIMARY KEY,
                data        TEXT   -- JSON {distance_km, hr, pace, power, elevation}
            );

            CREATE TABLE IF NOT EXISTS weather (
                activity_id INTEGER PRIMARY KEY,
                temp_c      REAL,
                humidity    REAL
            );

            CREATE TABLE IF NOT EXISTS plan_overrides (
                date  TEXT PRIMARY KEY,   -- YYYY-MM-DD
                sport TEXT,
                kind  TEXT,
                title TEXT,
                intensity TEXT
            );
            """
        )
        # second session of a day (double day). kind 'none' = deliberately no second one
        conn.execute("""CREATE TABLE IF NOT EXISTS plan_second (
            date TEXT PRIMARY KEY, sport TEXT, kind TEXT, title TEXT, intensity TEXT,
            auto INTEGER DEFAULT 0)""")
        # Garmin's VO2max with one decimal; the activities only carry the rounded number
        conn.execute("""CREATE TABLE IF NOT EXISTS vo2max (
            date TEXT, sport TEXT, value REAL, PRIMARY KEY (date, sport))""")
        # every FTP that Garmin has set for cycling
        conn.execute("CREATE TABLE IF NOT EXISTS ftp (date TEXT PRIMARY KEY, watts INTEGER)")
        # one row per night with the watch on, only filled when that is switched on (nights.py)
        conn.execute("""CREATE TABLE IF NOT EXISTS nights (
            date TEXT PRIMARY KEY, sleep INTEGER, pulse REAL, hrv REAL)""")
        # shoes, bikes and so on as entered in Garmin Connect, and which activity used what
        conn.execute("""CREATE TABLE IF NOT EXISTS gear (
            uuid TEXT PRIMARY KEY, type TEXT, name TEXT, model TEXT, active INTEGER,
            since TEXT, km REAL, count INTEGER, max_km REAL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS gear_use (
            uuid TEXT, activity_id INTEGER, PRIMARY KEY (uuid, activity_id))""")
        # a brand new database remembers its first day: earlier days of that week are not "missed"
        if not any(conn.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in ("settings", "activities", "events")):
            conn.execute("INSERT INTO settings (key, value) VALUES ('started_on', json_quote(date('now', 'localtime')))")
        # migrations: add columns if missing
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
        if "config" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN config TEXT")
        ocols = {r["name"] for r in conn.execute("PRAGMA table_info(plan_overrides)")}
        if "scale" not in ocols:
            conn.execute("ALTER TABLE plan_overrides ADD COLUMN scale REAL DEFAULT 1.0")
        if "auto" not in ocols:   # 1 = written by "Rest anpassen", 0 = chosen by the user
            conn.execute("ALTER TABLE plan_overrides ADD COLUMN auto INTEGER DEFAULT 0")
            # one-time: flag legacy overrides the old rebalance wrote. Titles only the
            # algorithm uses are auto; titles shared with the day editor count as auto
            # only in weeks that were rebalanced (those always contain an algo title).
            import datetime as _dt
            algo = {"Brick (Rad→Lauf)", "Kraft / Core", "Lange Radausfahrt",
                    "Rad – Grundlage (GA1)", "Rad – Sweetspot/Schwelle", "Ruhetag / Mobility"}
            shared = {"Intervalle (VO₂max)", "Lockerer Dauerlauf", "Lockeres Schwimmen", "Longrun"}

            def _wk(iso: str) -> str:
                d = _dt.date.fromisoformat(iso)
                return (d - _dt.timedelta(days=d.weekday())).isoformat()

            rows = conn.execute("SELECT date, title FROM plan_overrides").fetchall()
            rebalanced = {_wk(r["date"]) for r in rows if r["title"] in algo}
            for r in rows:
                if r["title"] in algo or (r["title"] in shared and _wk(r["date"]) in rebalanced):
                    conn.execute("UPDATE plan_overrides SET auto = 1 WHERE date = ?", (r["date"],))


# ---------- activities ----------

def upsert_activities(rows: Iterable[dict[str, Any]]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    with get_conn() as conn:
        conn.executemany(
            """
            INSERT INTO activities
                (id, start_time, sport, sub_type, name, distance_m, duration_s,
                 moving_s, avg_hr, max_hr, avg_speed_ms, elevation_m, calories,
                 training_load, raw)
            VALUES
                (:id, :start_time, :sport, :sub_type, :name, :distance_m, :duration_s,
                 :moving_s, :avg_hr, :max_hr, :avg_speed_ms, :elevation_m, :calories,
                 :training_load, :raw)
            ON CONFLICT(id) DO UPDATE SET
                start_time=excluded.start_time, sport=excluded.sport,
                sub_type=excluded.sub_type, name=excluded.name,
                distance_m=excluded.distance_m, duration_s=excluded.duration_s,
                moving_s=excluded.moving_s, avg_hr=excluded.avg_hr,
                max_hr=excluded.max_hr, avg_speed_ms=excluded.avg_speed_ms,
                elevation_m=excluded.elevation_m, calories=excluded.calories,
                training_load=excluded.training_load, raw=excluded.raw
            """,
            rows,
        )
        return len(rows)


_rows: tuple[int, list[dict[str, Any]]] | None = None   # (db version, all activities)


def get_activities(sport: str | None = None, since: str | None = None) -> list[dict[str, Any]]:
    # one plan calls this 15 times and the raw JSON makes every read expensive, so the
    # table stays in memory until the database changes. Callers get their own dicts.
    global _rows
    v = version()
    cached = _rows
    if cached is None or cached[0] != v:
        with get_conn() as conn:
            cached = (v, [dict(r) for r in conn.execute("SELECT * FROM activities ORDER BY start_time DESC")])
        _rows = cached
    return [dict(a) for a in cached[1]
            if (not sport or sport == "all" or a["sport"] == sport) and (not since or a["start_time"] >= since)]


def activity_count() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) AS c FROM activities").fetchone()["c"]


def get_activity_by_id(activity_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM activities WHERE id = ?", (activity_id,)).fetchone()
        return dict(row) if row else None


# ---------- routes (GPS polylines) ----------

def upsert_route(activity_id: int, sport: str, start_time: str, points: list) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO routes (activity_id, sport, start_time, points) VALUES (?,?,?,?) "
            "ON CONFLICT(activity_id) DO UPDATE SET points=excluded.points",
            (activity_id, sport, start_time, json.dumps(points)),
        )


def route_ids() -> set[int]:
    with get_conn() as conn:
        return {r["activity_id"] for r in conn.execute("SELECT activity_id FROM routes")}


def get_routes(sport: str | None = None, since: str | None = None,
               until: str | None = None) -> list[dict[str, Any]]:
    q = "SELECT * FROM routes WHERE 1=1"
    params: list[Any] = []
    if sport == "others":                                  # everything besides running and cycling
        q += " AND sport NOT IN ('run', 'bike')"
    elif sport and sport != "all":
        q += " AND sport = ?"; params.append(sport)
    if since:
        q += " AND start_time >= ?"; params.append(since)
    if until:
        q += " AND start_time <= ?"; params.append(until)
    with get_conn() as conn:
        out = []
        for r in conn.execute(q, params).fetchall():
            d = dict(r)
            d["points"] = json.loads(d["points"]) if d["points"] else []
            out.append(d)
        return out


def route_count() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) AS c FROM routes").fetchone()["c"]


# ---------- series (per-activity time-series) ----------

# best splits per activity (filled by analytics.best_efforts), dropped when a series changes
split_cache: dict[int, dict[str, float]] = {}
steady_cache: dict[int, tuple[float, float] | None] = {}     # activity → (speed, pulse), see trend.runs
watts_cache: dict[tuple[int, int], float] = {}        # (activity, FTP) → minutes, see athlete.block_minutes
stretch_cache: dict[tuple[int, int], float] = {}      # (activity, pace) → km, see insights.at_pace


def get_series(activity_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT data FROM series WHERE activity_id = ?", (activity_id,)).fetchone()
        return json.loads(row["data"]) if row else None


def series_ids() -> set[int]:
    with get_conn() as conn:
        return {r[0] for r in conn.execute("SELECT activity_id FROM series")}


def set_series(activity_id: int, data: dict) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO series (activity_id, data) VALUES (?,?) "
            "ON CONFLICT(activity_id) DO UPDATE SET data=excluded.data",
            (activity_id, json.dumps(data)),
        )
    split_cache.pop(activity_id, None)
    steady_cache.pop(activity_id, None)
    for cache in (stretch_cache, watts_cache):
        for k in [k for k in cache if k[0] == activity_id]:
            del cache[k]


# ---------- weather (per-activity temperature) ----------

def set_weather(activity_id: int, temp_c: float | None, humidity: float | None) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO weather (activity_id, temp_c, humidity) VALUES (?,?,?) "
            "ON CONFLICT(activity_id) DO UPDATE SET temp_c=excluded.temp_c, humidity=excluded.humidity",
            (activity_id, temp_c, humidity),
        )


def get_weather_map() -> dict[int, dict[str, Any]]:
    with get_conn() as conn:
        return {r["activity_id"]: {"temp_c": r["temp_c"], "humidity": r["humidity"]}
                for r in conn.execute("SELECT * FROM weather")}


def weather_ids() -> set[int]:
    with get_conn() as conn:
        return {r["activity_id"] for r in conn.execute("SELECT activity_id FROM weather")}


def weather_count() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) AS c FROM weather").fetchone()["c"]


# ---------- VO2max (Garmin) ----------

def set_vo2max(rows: list[tuple[str, str, float]]) -> None:
    with get_conn() as conn:
        conn.executemany("INSERT INTO vo2max (date, sport, value) VALUES (?,?,?) "
                         "ON CONFLICT(date, sport) DO UPDATE SET value=excluded.value", rows)


def get_vo2max(sport: str = "run") -> list[tuple[str, float]]:
    with get_conn() as conn:
        return [(r["date"], r["value"]) for r in
                conn.execute("SELECT date, value FROM vo2max WHERE sport=? ORDER BY date", (sport,))]


def set_ftp(rows: list[tuple[str, int]]) -> None:
    with get_conn() as conn:
        conn.executemany("INSERT INTO ftp (date, watts) VALUES (?,?) ON CONFLICT(date) DO UPDATE SET watts=excluded.watts", rows)


def get_ftp() -> list[tuple[str, int]]:
    with get_conn() as conn:
        return [(r["date"], r["watts"]) for r in conn.execute("SELECT date, watts FROM ftp ORDER BY date")]


# ---------- nights: minutes of sleep, resting heart rate, HRV in ms ----------

def set_nights(rows: list[tuple[str, int, float | None, float | None]]) -> None:
    with get_conn() as conn:
        conn.executemany("INSERT OR REPLACE INTO nights (date, sleep, pulse, hrv) VALUES (?,?,?,?)", rows)


def get_nights() -> list[dict[str, Any]]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM nights ORDER BY date")]


def delete_nights() -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM nights")


# ---------- gear ----------

def set_gear(items: list[dict[str, Any]], uses: dict[str, list[int]]) -> None:
    """Replace the list by what Garmin has now. `uses` only holds the gear that was read again."""
    with get_conn() as conn:
        conn.execute("DELETE FROM gear")
        conn.executemany("INSERT INTO gear (uuid, type, name, model, active, since, km, count, max_km) "
                         "VALUES (:uuid, :type, :name, :model, :active, :since, :km, :count, :max_km)", items)
        for uuid, ids in uses.items():
            conn.execute("DELETE FROM gear_use WHERE uuid=?", (uuid,))
            conn.executemany("INSERT OR IGNORE INTO gear_use (uuid, activity_id) VALUES (?,?)", [(uuid, i) for i in ids])
        conn.execute("DELETE FROM gear_use WHERE uuid NOT IN (SELECT uuid FROM gear)")


def get_gear() -> list[dict[str, Any]]:
    with get_conn() as conn:
        items = [dict(r) for r in conn.execute("SELECT * FROM gear")]
        for g in items:
            g["activities"] = {r[0] for r in conn.execute("SELECT activity_id FROM gear_use WHERE uuid=?", (g["uuid"],))}
        return items


# ---------- plan overrides (edited day plans) ----------

def _session(row: sqlite3.Row) -> dict[str, Any]:
    """A stored session. Its title may have been saved in any language."""
    r = dict(row)
    return {**r, "title": canon(r["title"]), "intensity": INTENSITY.get(r["intensity"], r["intensity"])}


def set_override(date: str, sport: str, kind: str, title: str, intensity: str,
                 scale: float = 1.0, auto: bool = False) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO plan_overrides (date, sport, kind, title, intensity, scale, auto) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(date) DO UPDATE SET sport=excluded.sport, kind=excluded.kind, "
            "title=excluded.title, intensity=excluded.intensity, scale=excluded.scale, auto=excluded.auto",
            (date, sport, kind, title, intensity, scale, 1 if auto else 0),
        )


def del_override(date: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM plan_overrides WHERE date = ?", (date,))
        conn.execute("DELETE FROM plan_second WHERE date = ?", (date,))


def restore_overrides(rows: dict[str, dict[str, Any] | None]) -> None:
    """Put these days back to what they were. None = the day had no change."""
    with get_conn() as conn:
        for date, r in rows.items():
            conn.execute("DELETE FROM plan_overrides WHERE date = ?", (date,))
            if r:
                conn.execute("INSERT INTO plan_overrides (date, sport, kind, title, intensity, scale, auto) VALUES (?,?,?,?,?,?,?)",
                             tuple(r[k] for k in ("date", "sport", "kind", "title", "intensity", "scale", "auto")))


def set_second(date: str, sport: str, kind: str, title: str, intensity: str, auto: bool = False) -> None:
    with get_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO plan_second (date, sport, kind, title, intensity, auto) "
                     "VALUES (?,?,?,?,?,?)", (date, sport, kind, title, intensity, 1 if auto else 0))


def get_seconds(since: str, until: str) -> dict[str, dict[str, Any]]:
    with get_conn() as conn:
        return {r["date"]: _session(r) for r in conn.execute(
            "SELECT * FROM plan_second WHERE date >= ? AND date <= ?", (since, until))}


def clear_auto_overrides_since(date: str) -> None:
    """Drop only the plan's own reshuffles (auto) — your edits stay."""
    with get_conn() as conn:
        conn.execute("DELETE FROM plan_overrides WHERE date >= ? AND auto = 1", (date,))
        conn.execute("DELETE FROM plan_second WHERE date >= ? AND auto = 1", (date,))


def clear_overrides_since(date: str) -> None:
    """Drop all overrides from `date` onward — used when the goal changes so a
    new plan doesn't inherit stale edits from the previous one."""
    with get_conn() as conn:
        conn.execute("DELETE FROM plan_overrides WHERE date >= ?", (date,))
        conn.execute("DELETE FROM plan_second WHERE date >= ?", (date,))


def get_overrides(since: str, until: str) -> dict[str, dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM plan_overrides WHERE date >= ? AND date <= ?", (since, until)
        ).fetchall()
        return {r["date"]: _session(r) for r in rows}


# ---------- events ----------

def add_event(name: str, date: str, sport: str, target_distance_km: float,
              goal_time_s: float | None, notes: str | None,
              config: dict[str, Any] | None = None) -> int:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO events (name, date, sport, target_distance_km, goal_time_s, notes, config)
               VALUES (?,?,?,?,?,?,?)""",
            (name, date, sport, target_distance_km, goal_time_s, notes,
             json.dumps(config) if config else None),
        )
        return int(cur.lastrowid)


def _parse_event(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["config"] = json.loads(d["config"]) if d.get("config") else None
    return d


def get_events() -> list[dict[str, Any]]:
    with get_conn() as conn:
        return [_parse_event(r) for r in conn.execute("SELECT * FROM events ORDER BY date ASC").fetchall()]


def get_event(event_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
        return _parse_event(row) if row else None


def set_event_config(event_id: int, config: dict[str, Any]) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE events SET config = ? WHERE id = ?", (json.dumps(config), event_id))


def delete_event(event_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM events WHERE id = ?", (event_id,))


# ---------- settings ----------

def set_setting(key: str, value: Any) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )


def get_setting(key: str, default: Any = None) -> Any:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default
