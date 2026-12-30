"""Does the plan make sense: taper, breaks, long runs, race week, sessions for the distance."""
import datetime as dt
import itertools
import unittest

from tests.base import Case, config, real_date

from app import db, garmin_sync, i18n, recovery, suggestions

HARD = ("quality", "long", "opener", "brick")


def km(x: dict) -> float:
    return suggestions._dist_mid_km(x["dist"])


class Taper(Case):
    def test_less_volume_but_still_race_pace(self) -> None:
        self.train(16)
        weeks = suggestions.plan_overview(self.event(42.195, 18, goal=3 * 3600, weekday=5)["id"])["weeks"]
        top = max(w["long"]["km"] for w in weeks if w["long"])
        two, one, race = weeks[-3:]
        self.assertLessEqual(two["long"]["km"], top * .7)
        self.assertLessEqual(one["long"]["km"], top * .5)
        self.assertIsNone(race["long"])
        for w in (two, one):
            texts = [x["text"] for x in w["sessions_list"] if x["kind"] == "quality" and x["sport"] == "run"]
            self.assertTrue(texts and all("4:15" in t or "4:16" in t for t in texts), texts)
        self.assertLess(one["hours"], two["hours"])

    def test_race_week(self) -> None:
        self.train(10)
        for weekday in range(7):
            with self.subTest(weekday=weekday):
                ev = self.event(21.0975, 12, weekday=weekday)
                days = {x["day"]: x for x in suggestions.plan_overview(ev["id"])["weeks"][-1]["sessions_list"] if not x.get("second")}
                for i, x in enumerate(days.values()):
                    if x["sport"] == "strength":
                        self.assertGreaterEqual(weekday - i, 4)
                    if i == weekday - 1:
                        self.assertTrue(x["rest"])
                    if x["kind"] in HARD:
                        self.assertEqual(x["kind"], "opener")
                db.delete_event(ev["id"])


class Break(Case):
    def hard(self, days: list[dict]) -> list[str]:
        return [str(d["title"]) for d in days if d["kind"] == "quality"]

    def test_after_eight_weeks_off(self) -> None:
        now = real_date(2027, 3, 1)
        self.train(12, until=now - dt.timedelta(weeks=8), long_km=20)
        self.event(42.195, 16)
        b = suggestions.build()
        self.assertEqual(self.hard(b["week"]) + self.hard(b["next_week"]), [])
        long = next(d for d in b["week"] if d["kind"] == "long")
        self.assertLessEqual(suggestions._dist_mid_km(long["detail"]["dist"]), 12)
        self.assertTrue(b["phase"]["why"])

    def test_no_break_no_change(self) -> None:
        self.train(12)
        self.event(42.195, 18)
        b = suggestions.build()
        self.assertTrue(self.hard(b["week"]))
        self.assertEqual(b["phase"]["easy"], [])

    def test_cycling_does_not_replace_running(self) -> None:
        now = real_date(2027, 3, 1)
        self.train(8, until=now - dt.timedelta(weeks=3))
        self.activity(*[(now - dt.timedelta(days=n), "bike", 30, 60) for n in range(1, 22, 2)])
        self.event(42.195, 16)
        hard = {d["sport"] for d in suggestions.build()["week"] if d["kind"] == "quality"}
        self.assertEqual(hard, {"bike"})

    def test_focus_waits_too(self) -> None:
        self.train(8, until=real_date(2027, 3, 1) - dt.timedelta(weeks=5))
        db.set_setting("week_config", {**config(run=3, bike=2), "focus": "fit"})
        self.assertEqual(self.hard(suggestions.build()["week"]), [])


class LongRun(Case):
    def test_grows_slowly(self) -> None:
        for long_km, weeks in itertools.product((6, 12, 20), (8, 14, 24)):
            with self.subTest(long_km=long_km, weeks=weeks):
                self.setUp()
                self.train(8, long_km=long_km)
                done = [max(long_km, 8)]
                for w in suggestions.plan_overview(self.event(42.195, weeks)["id"])["weeks"]:
                    if w["long"]:
                        limit = max(max(done[-5:]) * 1.1, max(done[-5:]) + 1)     # 30 days hold up to five Sundays
                        self.assertLessEqual(w["long"]["km"], round(limit) + .01, w["date"])
                        done.append(w["long"]["km"])

    def test_bike_race_stays_sane(self) -> None:
        self.train(8)
        for race in (40, 80, 120, 200):
            ev = self.event(race, 16, sport="bike", cfg=config(bike=4))
            longest = max(w["long"]["km"] for w in suggestions.plan_overview(ev["id"])["weeks"] if w["long"])
            self.assertLessEqual(longest, 180)
            self.assertLessEqual(longest, max(race * 1.6, 60))
            db.delete_event(ev["id"])


class Distance(Case):
    def test_short_races_get_no_marathon_training(self) -> None:
        self.train(12)
        for race in (5, 10, 21.0975):
            ev = self.event(race, 16)
            for w in suggestions.plan_overview(ev["id"])["weeks"]:
                for x in w["sessions_list"]:
                    if x["sport"] == "run" and x["kind"] in HARD:
                        self.assertNotRegex(f"{x['title']} {x['text']}".lower().replace("half marathon", ""), r"marathon|\bmp\b")
            db.delete_event(ev["id"])


class Honest(Case):
    def test_card_and_watch_agree(self) -> None:
        self.train(12)
        paces, ftp = suggestions._run_paces(), None
        for race, runs in itertools.product((5, 10, 21.0975, 42.195), (3, 5)):
            ev = self.event(race, 20, cfg=config(run=runs, bike=1, strength=1))
            for w in suggestions.plan_overview(ev["id"])["weeks"]:
                for x in w["sessions_list"]:
                    if x["kind"] in ("quality", "opener"):
                        minutes, _ = garmin_sync.measure({**x, "detail": x}, paces, ftp)
                        self.assertAlmostEqual(minutes, suggestions._dur_minutes(x["dur"]), delta=4, msg=x["title"])
            db.delete_event(ev["id"])

    def test_hours_are_the_sum_of_the_sessions(self) -> None:
        self.train(12)
        for w in suggestions.plan_overview(self.event(42.195, 18)["id"])["weeks"]:
            total = sum(suggestions._dur_minutes(x["dur"]) for x in w["sessions_list"]
                        if not x["rest"] and x["kind"] != "race" and "small" not in x["title"]) / 60
            self.assertAlmostEqual(w["hours"], total, delta=.06)

    def test_notes(self) -> None:
        self.train(8)
        ids = lambda ev: {c["id"] for c in suggestions.plan_overview(ev["id"])["checks"]}
        self.assertLessEqual({"runs", "time", "strength"}, ids(self.event(42.195, 7, cfg=config(run=2))))
        self.assertIn("missing", ids(self.event(10, 12, sport="tri", cfg=config(run=2, bike=2))))
        self.assertIn("days", ids(self.event(10, 12, cfg=config(rest_days=3, run=4, bike=3, strength=1))))

    def test_beginner_without_any_data(self) -> None:
        plan = suggestions.plan_overview(self.event(10, 12)["id"])
        self.assertNotIn("error", plan)
        self.assertIn("paces", {c["id"] for c in plan["checks"]})


class EverySetup(Case):
    """Many events around race day: nothing crashes, nothing hard while a race is still in the legs."""

    def test_around_race_day(self) -> None:
        weeks = (dict(run=3, bike=1, strength=2), dict(run=5), dict(run=2, bike=2, swim=2, strength=1), dict(bike=4, strength=1))
        events = (("run", 42.195, 10740), ("run", 5, None), ("tri", 21.0975, None), ("bike", 120, None))
        for sessions, (sport, race_km, goal) in itertools.product(weeks, events):
            self.setUp()
            self.train(12)
            ev = self.event(race_km, 6, sport=sport, goal=goal, cfg=config(**sessions))
            db.set_setting("week_config", {**config(**sessions), "focus": "fit"})
            race, limits = real_date.fromisoformat(ev["date"]), recovery.limits(ev)
            for offset in (-20, -6, -1, 0, 1, 8, 15):
                self.day(race + dt.timedelta(days=offset))
                with self.subTest(sessions=sessions, sport=sport, km=race_km, offset=offset):
                    for b in (suggestions.build(), suggestions.rebalance_week()):
                        for x in b["week"] + b["next_week"]:
                            after = (real_date.fromisoformat(x["date"]) - race).days
                            if after == 0:
                                self.assertEqual(x["kind"], "race")
                            if 0 < after <= limits[2] and not x["past"]:
                                self.assertNotIn(x["kind"], HARD)
                            if garmin_sync.pushable(x):
                                self.assertGreater(garmin_sync.measure(x, suggestions._run_paces(), 220)[0], 5)
                        i18n.localize(b, "de")


if __name__ == "__main__":
    unittest.main()
