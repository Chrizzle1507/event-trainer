"""A made-up runner in a database of its own. Your data/ folder is never touched."""
from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

real_date = dt.date


class Day(real_date):
    """A calendar in which the tests decide what day it is."""
    now = real_date(2027, 3, 1)             # a Monday

    @classmethod
    def today(cls):
        return cls(cls.now.year, cls.now.month, cls.now.day)


dt.date = Day
from app import db  # noqa: E402  (the app has to see the calendar above)

_folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
db.DB_PATH = Path(_folder.name) / "test.db"
db.init_db()

WEEK = {"run": 4, "bike": 1, "swim": 0, "strength": 1}


def config(rest_days: int = 1, hours: float = 6, **sessions: int) -> dict:
    return {"sessions": {"run": 0, "bike": 0, "swim": 0, "strength": 0, **(sessions or WEEK)}, "rest_days": rest_days, "weekly_hours": hours}


class Case(unittest.TestCase):
    def setUp(self) -> None:
        db.split_cache.clear()                  # every runner uses the same numbers for the activities
        db.stretch_cache.clear()
        db.steady_cache.clear()
        db.watts_cache.clear()
        with db.get_conn() as con:
            for table in ("activities", "events", "plan_overrides", "plan_second", "settings", "series"):
                con.execute(f"DELETE FROM {table}")
        self.day(real_date(2027, 3, 1))
        self._id = 0

    def day(self, d: real_date) -> None:
        Day.now = real_date(d.year, d.month, d.day)

    def activity(self, *trainings: tuple[real_date, str, float, float]) -> None:
        """(day, sport, km, minutes), as many as you like."""
        db.upsert_activities([self._row(*t) for t in trainings])

    def _row(self, d: real_date, sport: str, km: float, minutes: float) -> dict:
        self._id += 1
        return {
            "id": self._id, "start_time": f"{d.isoformat()} 08:00:00", "sport": sport, "sub_type": "", "name": "Test", "distance_m": km * 1000,
            "duration_s": minutes * 60, "moving_s": minutes * 60, "avg_hr": 140, "max_hr": 180, "avg_speed_ms": km * 1000 / minutes / 60,
            "elevation_m": 0, "calories": 0, "training_load": 50, "raw": json.dumps({})}

    def train(self, weeks: int, until: real_date | None = None, long_km: float = 16) -> None:
        """Three runs and a ride per week, up to the day before `until`."""
        until = until or Day.now
        done = []
        for n in range(1, weeks + 1):
            monday = until - dt.timedelta(weeks=n)
            done += [(monday + dt.timedelta(days=offset), "run", km, km * 5.5) for offset, km in ((1, 8), (3, 8), (6, long_km))]
            done.append((monday + dt.timedelta(days=2), "bike", 30, 65))
        self.activity(*done)

    def event(self, km: float, weeks: int, sport: str = "run", goal: float | None = None, weekday: int = 6, cfg: dict | None = None) -> dict:
        monday = Day.now - dt.timedelta(days=Day.now.weekday())
        race = monday + dt.timedelta(weeks=weeks - 1, days=weekday)
        return db.get_event(db.add_event("Race", race.isoformat(), sport, km, goal, None, cfg or config(run=4, bike=1, strength=1)))
