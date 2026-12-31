"""Does the plan make sense: taper, breaks, long runs, race week, sessions for the distance."""
import datetime as dt
import itertools
import json
import unittest
from unittest import mock

from tests.base import Case, Day, config, real_date

from app import main, analytics, athlete, coach, db, garmin_sync, i18n, insights, outlook, recovery, suggestions, trend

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
            self.assertTrue(texts and all("race pace" in t for t in texts), texts)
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
                        self.assertTrue(x["rest"] or suggestions._dur_minutes(x["dur"]) <= 20)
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

    def test_two_weeks_from_midweek_to_midweek(self) -> None:
        self.day(real_date(2027, 3, 3))                             # a Wednesday
        self.train(16)
        self.event(21.0975, 14)
        suggestions.build()
        for n in range(0, 14):                                      # trained up to the Tuesday two weeks later, then ill
            d = real_date(2027, 3, 3) + dt.timedelta(days=n)
            if d.weekday() in (0, 1, 3, 6):
                self.activity((d, "run", 10, 60))
        self.day(real_date(2027, 3, 31))
        week = next(w for w in coach.season(suggestions._goal())["weeks"] if w["start"] == "2027-03-29")
        self.assertGreater(week["week"], 1)
        self.assertFalse([x for x in week["days"].values() if x["sport"] == "run" and x["kind"] == "quality"])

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
        self.assertNotIn("run", hard)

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
                        limit = max(max(done[-5:]) * 1.12, max(done[-5:]) + 2)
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


class EasyRuns(Case):
    """Somebody who runs 45 minutes on a normal day is not sent out for 20."""

    def test_worth_the_shoes(self) -> None:
        for weeks_off in (0, 2):                                    # also if a break pressed the numbers down
            self.setUp()
            for w in range(1, 25):
                if 4 < w <= 4 + weeks_off:
                    continue
                monday = Day.now - dt.timedelta(weeks=w)
                self.activity(*((monday + dt.timedelta(days=d), "run", m / 5.2, m) for d, m in ((1, 45), (3, 42), (6, 95))))
            ev = self.event(42.195, 17, goal=3 * 3600, weekday=6, cfg={**config(run=3, bike=1, strength=2, rest_days=2), "profile": {"created": Day.now.isoformat(), "goal": "time"}})
            plan = coach.season(suggestions.draft_goal(ev))
            for w in plan["weeks"]:
                runs = [x for x in w["days"].values() if x["sport"] == "run"]
                if w["phase"] == "Taper":
                    continue
                self.assertGreaterEqual(min(x["min"] for x in runs), 24 if w["recovery"] else 30, w["week"])
                if not w["recovery"]:
                    self.assertGreater(sum(x["min"] for x in runs), 165, w["week"])         # and the week is no smaller than usual
            days = suggestions.build()["next_week"]
            day = next(d for d in days if d["kind"] == "easy" and d["sport"] == "run")
            db.set_override(day["date"], "run", "easy", "Easy run", "easy")                  # picked by hand: the same length
            got = next(d for d in suggestions.build()["next_week"] if d["date"] == day["date"])
            self.assertEqual((got["title"], got["detail"]["dur"]), ("Easy run", day["detail"]["dur"]))


class HardYesterday(Case):
    """The hint after a hard day, also on a day the athlete changed."""

    def note(self, kind: str, title: str, zone4: float) -> str:
        self.setUp()
        self.train(8)
        self.event(21.1, 12, cfg={**config(run=4, bike=1, strength=1), "profile": {"created": Day.now.isoformat(), "goal": "time"}})
        self.day(Day.now + dt.timedelta(days=3))
        run = self._row(Day.now - dt.timedelta(days=1), "run", 9, 45)
        db.upsert_activities([{**run, "raw": json.dumps({"hrTimeInZone_4": zone4 * 45 * 60})}])
        db.set_override(Day.now.isoformat(), "bike", kind, title, "hard" if kind == "quality" else "easy")
        today = suggestions.build()["today"]
        self.assertTrue(today["edited"])
        return i18n.localize(today, "de")["note"]

    def test_hint(self) -> None:
        both = self.note("quality", "Sweet spot / threshold", .5)
        self.assertIn("Heute von dir angepasst. Gestern war hart", both)
        for quiet in (self.note("easy", "Easy ride", .5), self.note("quality", "Sweet spot / threshold", 0)):
            self.assertEqual(quiet, "Heute von dir angepasst.")


class Honest(Case):
    def test_card_and_watch_agree(self) -> None:
        self.train(12)
        for race, runs in itertools.product((5, 10, 21.0975, 42.195), (3, 5)):
            ev = self.event(race, 20, cfg=config(run=runs, bike=1, strength=1))
            for w in coach.season(suggestions.draft_goal(ev))["weeks"]:
                for x in w["days"].values():
                    if x["blocks"]:
                        minutes, _ = garmin_sync.measure({**x, "detail": x}, None, None)
                        self.assertAlmostEqual(minutes, suggestions._dur_minutes(x["dur"]), delta=4, msg=x["title"])
            db.delete_event(ev["id"])

    def test_easy_ride_stays_easy_on_the_watch(self) -> None:
        for kind in ("easy", "endurance"):
            session = {"sport": "bike", "kind": kind, "detail": {"dur": "36–54 min", "text": "endurance zone 2"}}
            self.assertEqual(len(garmin_sync._steps_for_bike(session, 200)), 1)
            self.assertAlmostEqual(garmin_sync.measure(session, None, 200)[0], 45, delta=1)

    def test_reshuffle_keeps_both_long_days(self) -> None:
        self.train(12)
        self.event(21.0975, 20, sport="tri", cfg=config(run=2, bike=2, swim=2))
        long_days = lambda: {x["date"]: x["sport"] for x in suggestions.build()["week"] if x["kind"] == "long"}
        before = long_days()
        self.assertEqual(len(before), 2)
        suggestions.rebalance_week()
        self.assertEqual(long_days(), before)

    def test_reshuffle_respects_days_without_time(self) -> None:
        self.train(12)
        days = {"0": 60, "1": 60, "2": 0, "3": 60, "4": 0, "5": 150, "6": 0}
        self.event(21.0975, 16, cfg={**config(run=3, strength=1, rest_days=3), "long_day": 5, "profile": {"days": days}})
        suggestions.rebalance_week()
        for x in suggestions.build()["week"]:
            if days[str(real_date.fromisoformat(x["date"]).weekday())] == 0:
                self.assertEqual(x["kind"], "rest", x["date"])

    def test_no_hard_monday_after_a_long_sunday(self) -> None:
        self.day(real_date(2027, 3, 3))                             # the first week is a short one
        self.train(14)
        for sport, km in (("tri", 10), ("run", 42.195)):
            ev = self.event(km, 16, sport=sport, cfg=config(run=3, bike=2, swim=2))
            weeks = coach.season(suggestions.draft_goal(ev))["weeks"]
            for a, b in itertools.pairwise(w["days"] for w in weeks):
                if 6 in a and 0 in b and a[6]["kind"] == "long" and b[0]["sport"] == a[6]["sport"]:
                    self.assertNotIn(b[0]["kind"], HARD)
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
        self.assertLessEqual({"runs", "strength"}, ids(self.event(42.195, 7, cfg=config(run=2))))
        self.assertIn("missing", ids(self.event(10, 12, sport="tri", cfg=config(run=2, bike=2))))

    def test_beginner_without_any_data(self) -> None:
        plan = suggestions.plan_overview(self.event(10, 12)["id"])
        self.assertNotIn("error", plan)
        self.assertIn("health", {c["id"] for c in plan["checks"]})


class Person(Case):
    """Plans that are built around somebody: runs(), goals, triathlon, days."""

    def fast(self, *runs: tuple[int, float, float]) -> None:
        """(days ago, km, minutes) of races, with everything the app needs to believe them."""
        for ago, km_, minutes in runs:
            row = self._row(real_date(2027, 3, 1) - dt.timedelta(days=ago), "run", km_, minutes)
            row["raw"] = json.dumps({"trainingEffectLabel": "VO2MAX"})
            db.upsert_activities([row])
            db.set_series(row["id"], {"distance_km": [km_ * i / 60 for i in range(61)], "time_s": [minutes * i for i in range(61)]})

    def plan(self, km_: float, weeks: int, sport: str = "run", goal: float | None = None, sessions: dict | None = None, **profile) -> dict:
        day = Day.now + dt.timedelta(weeks=weeks - 1, days=6)
        cfg = outlook.setup(sport, km_, goal, {"profile": profile, **({"sessions": sessions} if sessions else {})})
        return suggestions.plan_overview(draft={"id": None, "name": "Race", "date": day.isoformat(), "sport": sport, "target_distance_km": km_, "goal_time_s": goal, "config": cfg})

    def test_first_steps(self) -> None:
        none = {s: {"n": 0, "load": 0, "long": 0} for s in ("run", "bike", "swim")}
        p = self.plan(5, 12, known=none, nonstop=2)
        for w in p["weeks"][:6]:
            for x in w["sessions_list"]:
                self.assertNotEqual(x["kind"], "quality")
                if x["sport"] == "run" and x["kind"] in ("easy", "long"):
                    self.assertIn("walking", x["text"])
                    self.assertLessEqual(suggestions._dur_minutes(x["dur"]), 45)
        self.assertNotEqual(p["recommendation"]["level"], "early")

    def test_goals(self) -> None:
        self.train(16)
        self.fast((30, 10, 42), (60, 5, 20))
        level = lambda *a, **kw: self.plan(*a, **kw)["recommendation"]["level"]
        self.assertEqual(level(42.195, 12, goal=2.5 * 3600), "risk")
        self.assertEqual(level(42.195, 18, goal=4.5 * 3600), "easy")
        self.assertIn(level(42.195, 18, goal=3.4 * 3600), ("ok", "tight"))
        self.assertEqual(level(42.195, 3), "early")

    def test_out_of_reach_is_refused(self) -> None:
        """Too fast or too early gets no plan, but an offer that is accepted."""
        self.train(16)
        self.fast((30, 10, 42), (60, 5, 20))
        for km_, weeks, goal, why in ((42.195, 12, 2.5 * 3600, "time"), (10, 12, 33 * 60, "time"), (42.195, 18, 3.4 * 3600, None), (42.195, 18, 4.5 * 3600, None), (10, 12, None, None)):
            p = self.plan(km_, weeks, goal=goal)
            self.assertEqual(p["recommendation"]["refused"], why, (km_, goal))
            self.assertEqual(bool(p["offers"]), bool(why))
            for o in p["offers"]:
                again = self.plan(km_, weeks, goal=o["value"])
                self.assertIsNone(again["recommendation"]["refused"], o)

    def test_from_zero_to_marathon_is_refused(self) -> None:
        none = {s: {"n": 0, "load": 0, "long": 0} for s in ("run", "bike", "swim")}
        p = self.plan(42.195, 5, known=none, nonstop=1)
        self.assertEqual(p["recommendation"]["refused"], "distance")
        self.assertEqual([o["kind"] for o in p["offers"]], ["km", "date"])
        self.assertNotEqual(self.plan(p["offers"][0]["value"], 5, known=none, nonstop=1)["recommendation"]["level"], "early")
        self.assertIsNone(self.plan(5, 12, known=none, nonstop=1)["recommendation"]["refused"])
        body = lambda km_, weeks: main.EventIn(name="Race", date=(Day.now + dt.timedelta(weeks=weeks, days=-1)).isoformat(), sport="run", target_distance_km=km_,
                                               config={"profile": {"known": none, "nonstop": 1}})
        with self.assertRaises(main.HTTPException) as no:
            main.create_event(body(42.195, 5))
        self.assertEqual(no.exception.status_code, 400)
        self.assertEqual(db.get_events(), [])
        self.assertTrue(main.create_event(body(5, 12))["id"])

    def test_no_training_at_wish_pace(self) -> None:
        self.train(16)
        self.fast((30, 10, 42))
        for w in self.plan(42.195, 14, goal=2.5 * 3600)["weeks"]:
            for x in w["sessions_list"]:
                self.assertNotIn("3:33", x["text"])

    def test_typing_errors(self) -> None:
        day = (Day.now + dt.timedelta(days=100)).isoformat()
        for sport, km_, date, goal, legs in (("run", 42.195, day, 45 * 60, None), ("run", 10, "2020-01-01", None, None), ("run", 10, day, 5 * 3600, None), ("tri", 10, day, None, {"swim": 600}),
                                             ("tri", 10, day, 9000, {"swim": 1500, "bike": 4500, "run": 3600}), ("run", 0, day, None, None)):
            self.assertIsNotNone(outlook.refuse(sport, km_, date, goal, legs), (sport, km_, goal))
        for sport, km_, goal, legs in (("run", 42.195, 9000, None), ("run", 5, 3000, None), ("tri", 10, None, {"swim": 1500, "run": 3600}), ("bike", 100, None, None)):
            self.assertIsNone(outlook.refuse(sport, km_, day, goal, legs), (sport, km_, goal))

    def jog(self, weeks: int = 20, km_: float = 5, pace: float = 6.4, best: tuple[float, float] = (8, 46), pulse: int = 160) -> None:
        """Somebody who runs three times a week and never went further or faster than `best`."""
        rows = [self._row(Day.now - dt.timedelta(days=7 * w + d), "run", km_, km_ * pace) for w in range(weeks) for d in (1, 3, 5)]
        rows.append(self._row(Day.now - dt.timedelta(days=9), "run", *best))
        for row in rows:
            row["avg_hr"], row["max_hr"] = pulse, 190
        db.upsert_activities(rows)

    def test_recordings_beat_the_answers(self) -> None:
        """Never more than 8 km and never faster than 5:45/km: 10 km under 50 minutes cannot be entered."""
        self.jog()
        best = athlete.facts()["race"]["s"]
        self.assertGreater(best, 51 * 60)
        self.assertLess(best, 60 * 60)
        for minutes, fine in ((38, False), (49, False), (25, False), (60, True)):
            self.assertEqual(outlook.doubt({"race": {"km": 10, "s": minutes * 60}}) is None, fine, minutes)
        plain, boast = {"slow": False}, {"known": {"run": {"n": 6, "load": 500, "long": 150}}, "race": {"km": 10, "s": 38 * 60}, "nonstop": 300}
        kept = outlook.setup("run", 10, None, {"profile": boast})["profile"]
        self.assertNotIn("known", kept)
        self.assertNotIn("race", kept)
        self.assertLessEqual(kept["nonstop"], 46)
        hours = lambda **profile: [w["hours"] for w in self.plan(10, 12, **profile)["weeks"]]
        self.assertEqual(hours(**plain), hours(known=boast["known"], race=boast["race"]))

    def test_answers_count_without_recordings(self) -> None:
        known = {"run": {"n": 4, "load": 200, "long": 80}}
        ask = lambda: outlook.setup("run", 10, None, {"profile": {"known": known, "race": {"km": 10, "s": 2700}}})["profile"]
        self.assertEqual(ask()["known"], known)
        self.assertIn("race", ask())
        self.jog(weeks=2)                                           # a new watch
        self.assertEqual(ask()["known"], known)
        self.assertIsNotNone(outlook.doubt({"race": {"km": 10, "s": 20 * 60}}))

    def test_recordings_correct_an_old_answer(self) -> None:
        profile = {"race": {"km": 10, "s": 38 * 60}}
        level = lambda: athlete.Athlete(profile).fitness()["vdot"]
        before = level()
        self.jog(weeks=10)
        self.assertLess(level(), before * .85)

    def test_a_relaxed_runner_is_not_held_back(self) -> None:
        """Easy runs at a low pulse show more than their pace."""
        self.jog(km_=10, pace=5.25, best=(12, 63), pulse=135)
        self.assertLess(athlete.facts()["race"]["s"], 46 * 60)

    def test_triathlon(self) -> None:
        self.train(12)
        self.activity(*[(real_date(2027, 3, 1) - dt.timedelta(days=n), "swim", 1.2, 35) for n in range(3, 80, 7)])
        for km_ in (5.0, 10.0, 21.0975):
            p = self.plan(km_, 18, "tri", swim_nonstop=400)
            kinds = [x["kind"] for w in p["weeks"] for x in w["sessions_list"]]
            self.assertGreaterEqual(kinds.count("brick"), 4)
            for w in p["weeks"][1:-3]:
                self.assertLessEqual({"run", "bike", "swim"}, {x["sport"] for x in w["sessions_list"] if not x["rest"]})
            self.assertGreater(len({x["title"] for w in p["weeks"] for x in w["sessions_list"] if x["sport"] == "swim"}), 2)
            self.assertTrue(p["race_prep"]["sections"])

    def test_days_and_minutes(self) -> None:
        self.train(12)
        days = {"1": 45, "3": 45, "5": 0, "6": 120}
        for w in self.plan(21.0975, 14, days=days)["weeks"][:-1]:
            for i, name in enumerate(suggestions.DAY_NAMES):
                spent = sum(suggestions._dur_minutes(x["dur"]) for x in w["sessions_list"] if x["day"] == name and not x["rest"])
                self.assertLessEqual(spent, days.get(str(i), 0) * 1.2 + 5, (w["week"], name))

    def test_steady_rhythm(self) -> None:
        self.train(12)
        weeks = [w for w in self.plan(21.0975, 14, goal=6300)["weeks"][1:-2] if not w["deload"]]
        free = [tuple(x["day"] for x in w["sessions_list"] if x["rest"]) for w in weeks]
        self.assertGreaterEqual(max(free.count(f) for f in free), len(free) * .7, free)

    def test_draft_is_not_saved(self) -> None:
        self.plan(10, 10)
        self.assertEqual(db.get_events(), [])

    def test_a_missed_week_is_not_caught_up(self) -> None:
        self.train(12)
        cfg = outlook.setup("run", 21.0975, None, {})
        ev = self.event(21.0975, 12, cfg=cfg)
        before = suggestions.plan_overview(ev["id"])["weeks"][3]["long"]["km"]
        self.day(real_date(2027, 3, 22))                        # three weeks later, nothing was done
        after = suggestions.plan_overview(ev["id"])["weeks"][3]
        self.assertLess(after["long"]["km"], before)
        self.assertFalse([x for x in after["sessions_list"] if x["kind"] == "quality"])


class Form(Case):
    """The paces follow the form in both directions: pulse, VO2max of the watch, training and breaks."""

    def runner(self, now: int, weeks: int = 30, race: bool = True) -> dict:
        """A race 30 weeks ago, then the same easy runs. The pulse is 140 at first and `now` in the last 16 weeks."""
        start = Day.now - dt.timedelta(weeks=weeks)
        first = self._row(start, "run", 10, 42)
        first.update(avg_hr=172, training_load=300, raw=json.dumps({"trainingEffectLabel": "LACTATE_THRESHOLD", "aerobicTrainingEffect": 4.6}))
        rows = [first] if race else []
        for w in range(-8, weeks):
            for d in (1, 3, 5):
                r = self._row(start + dt.timedelta(weeks=w, days=d), "run", 9, 9 * 5.6)
                r["avg_hr"] = (140 if w < weeks - 16 else now) + (d - 3)
                rows.append(r)
        db.upsert_activities(rows)
        if race:
            t = list(range(0, 2521, 30))
            db.set_series(first["id"], {"time_s": t, "distance_km": [x / 252 for x in t], "hr": [172] * len(t)})
        return self.event(21.0975, 14, goal=5700)

    def paces(self, ev: dict, **kw) -> dict:
        return coach.paces(coach._me(ev), ev, **kw)

    def test_pulse_in_both_directions(self) -> None:
        for race in (True, False):
            tempo = {}
            for pulse in (130, 140, 152):
                self.setUp()
                ev = self.runner(pulse, race=race)
                self.assertEqual(coach._me(ev).fitness()["source"], "race" if race else "runs")
                tempo[pulse] = self.paces(ev)["T"]
                f = suggestions.build()["form"]
                self.assertTrue(f["available"])
            with self.subTest(race=race):
                self.assertLess(tempo[130], tempo[140] * .97)
                self.assertGreater(tempo[152], tempo[140] * 1.03)

    def test_one_odd_run_changes_little(self) -> None:
        ev = self.runner(140)
        before = self.paces(ev)["T"]
        odd = self._row(Day.now - dt.timedelta(days=1), "run", 9, 9 * 5.6)
        db.upsert_activities([{**odd, "avg_hr": 160}])
        self.assertLess(abs(self.paces(ev)["T"] / before - 1), .015)

    def test_same_paces_from_monday_to_sunday(self) -> None:
        ev = self.runner(140)
        monday, seen = self.paces(ev)["T"], set()
        for d in range(6):
            self.day(real_date(2027, 3, 1) + dt.timedelta(days=d))
            db.upsert_activities([{**self._row(Day.now, "run", 9, 9 * 5.6), "avg_hr": 128}])
            seen.add(round(self.paces(ev)["T"], 6))
        self.assertEqual(seen, {round(monday, 6)})
        self.day(real_date(2027, 3, 8))
        self.assertLess(self.paces(ev)["T"], monday)

    def test_watch_alone(self) -> None:
        """Without a pulse the VO2max of the watch is enough."""
        tempo = []
        for change in (-.1, 0, .1):
            self.setUp()
            ev = self.runner(140)
            with db.get_conn() as con:
                con.execute("UPDATE activities SET avg_hr = NULL")
                con.execute("DELETE FROM vo2max")
            db.set_vo2max([((Day.now - dt.timedelta(weeks=w)).isoformat(), "run", 50 * (1 + change * (1 - w / 30))) for w in range(31)])
            tempo.append(self.paces(ev)["T"])
        with db.get_conn() as con:
            con.execute("DELETE FROM vo2max")
        self.assertGreater(tempo[0], tempo[1] * 1.04)
        self.assertLess(tempo[2], tempo[1] * .96)

    def test_days_off(self) -> None:
        """Nothing for five days, about 2 % after two weeks, 7 % after four, half with cycling. Then it comes back."""
        ev = self.runner(140)
        last = max(s["day"] for s in athlete.sessions())
        for days, low, high in ((3, 0, 0), (5, 0, 0), (7, .001, .004), (14, .018, .03), (28, .06, .08), (90, .2, .2)):
            self.day(last + dt.timedelta(days=days))
            with self.subTest(days=days):
                self.assertGreaterEqual(trend.lost("run"), low)
                self.assertLessEqual(trend.lost("run"), high)
        self.day(last)
        full = self.paces(ev)["T"]
        self.day(last + dt.timedelta(days=14))
        slow = self.paces(ev)["T"]
        self.assertGreater(slow, full * 1.015)
        self.assertTrue(suggestions.build()["form"]["off"])
        self.activity(*[(last + dt.timedelta(days=k), "bike", 30, 60) for k in range(2, 14, 3)])
        self.assertAlmostEqual(trend.lost("run"), .0105, delta=.002)
        self.activity(*[(last + dt.timedelta(days=k), "run", 9, 9 * 5.6) for k in range(15, 36, 2)])
        self.day(last + dt.timedelta(days=36))
        self.assertEqual(trend.lost("run"), 0)
        self.assertLess(self.paces(ev)["T"], slow)

    def test_watts_after_a_break(self) -> None:
        db.set_setting("garmin_ftp", 200)
        self.activity(*[(Day.now - dt.timedelta(days=k), "bike", 30, 60) for k in range(30, 90, 3)])
        self.assertLess(athlete.power()[0], 190)
        self.assertEqual(athlete.power(rested=True)[0], 200)

    def test_hold(self) -> None:
        ev = self.runner(130)
        suggestions.hold_paces(True)
        held = self.paces(ev)["T"]
        self.day(real_date(2027, 4, 5))
        self.assertAlmostEqual(self.paces(ev)["T"], held)
        self.assertGreater(self.paces(ev, live=True)["T"], held)     # five weeks without a run
        self.assertTrue(suggestions.build()["form"]["held"])
        suggestions.hold_paces(False)
        self.assertGreater(self.paces(ev)["T"], held)

    def test_plan_gets_faster_towards_the_race(self) -> None:
        ev = self.runner(140)
        s = coach.season(ev)["season"]
        gains = [s.gain(i) for i in range(s.total)]
        self.assertEqual(gains[0], 0)
        self.assertEqual(gains, sorted(gains))
        self.assertGreater(gains[-1], .005)
        self.assertLess(gains[-1], .06)
        weeks = coach.season(ev)["weeks"]
        self.assertLessEqual(self.paces(ev, gain=gains[-1])["T"], self.paces(ev)["T"])
        self.assertTrue(weeks)

    def test_short_gaps_do_not_shake_the_paces(self) -> None:
        """Eight days between two runs are nothing special. Paces that go up and down every week help nobody."""
        ev, seen = self.runner(140), []
        self.day(real_date(2027, 3, 1))
        for w in range(12):
            monday = real_date(2027, 3, 1) + dt.timedelta(weeks=w)
            days = (1, 3, 5) if w % 3 else (5,)
            db.upsert_activities([{**self._row(monday + dt.timedelta(days=d), "run", 9, 9 * 5.6), "avg_hr": 140 + (3 if w % 2 else -3)} for d in days])
            self.day(monday + dt.timedelta(days=7))
            seen.append(self.paces(ev)["T"])
        steps = [abs(b / a - 1) for a, b in zip(seen, seen[1:])]
        self.assertLess(max(steps), .015)
        self.assertLess(sum(steps), .05)

    def test_goal_gets_closer_or_moves_away(self) -> None:
        found = {}
        for pulse in (126, 140, 158):
            self.setUp()
            ev = self.runner(pulse)
            goal = suggestions.draft_goal(ev)
            t = outlook.track(coach.season(goal))
            found[pulse] = t
            self.assertEqual(len(t["line"]), 13)
            self.assertTrue(all(x["fast"] <= x["slow"] for x in t["line"]))
            self.assertEqual(suggestions.build()["track"]["level"], t["level"])
        order = ["risk", "tight", "ok", "easy"]
        self.assertGreater(order.index(found[126]["level"]), order.index(found[158]["level"]))
        self.assertGreater(found[126]["line"][0]["slow"] - found[126]["line"][-1]["slow"], found[158]["line"][0]["slow"] - found[158]["line"][-1]["slow"])

    def test_one_week_never_changes_the_judgement(self) -> None:
        ev = self.runner(140)
        goal = suggestions.draft_goal(ev)
        plan = coach.season(goal)
        real = outlook._level
        for flip, expect in (((12,), "ok"), ((11, 12), "risk"), ((5,), "ok")):
            calls = iter(range(100))
            with mock.patch.object(outlook, "_level", lambda *a: "risk" if next(calls) in flip else "ok"):
                self.assertEqual(outlook.track(plan)["level"], expect, flip)
        self.assertIs(outlook._level, real)
        with mock.patch.object(outlook, "_level", lambda *a, c=iter(range(100)): "risk" if next(c) > 9 else "tight"):
            t = outlook.track(plan)
        self.assertEqual((t["changed"], t["level"]), ("tight", "risk"))
        self.assertIn("no longer realistic", str(outlook.news(goal, t)))

    def test_race_pace_is_not_only_trained_in_easy_weeks(self) -> None:
        self.train(16)
        for km, goal in ((5, 1500), (10, 3100), (21.0975, 6900), (42.195, 14800)):
            ev = self.event(km, 16, goal=goal)
            weeks = suggestions.plan_overview(ev["id"])["weeks"]
            full = sum(1 for w in weeks if not w["recovery"] and not w["is_race_week"] and any("ace pace" in x["title"] for x in w["sessions_list"]))
            self.assertGreaterEqual(full, 2, km)
            db.delete_event(ev["id"])

    def test_ftp_history(self) -> None:
        class Api:
            garmin_connect_biometric_stats_url = "/x"
            asked: list = []

            def connectapi(self, url: str) -> list:
                self.asked.append(url)
                return [{"from": "2027-01-10", "value": 210.0}, {"from": "2027-02-20", "value": 221.0}]
        with db.get_conn() as con:
            con.execute("DELETE FROM ftp")
        self.assertFalse(insights.ftp_trend()["available"])
        self.activity(*[(Day.now - dt.timedelta(days=k), "bike", 30, 60) for k in (500, 14, 10, 6, 2)])
        garmin_sync.sync_ftp(Api(), 224)
        self.assertEqual(len(Api.asked), 2)                         # more than a year, one request for each
        self.assertEqual(db.get_ftp(), [("2027-01-10", 210), ("2027-02-20", 221), (Day.now.isoformat(), 224)])
        garmin_sync.sync_ftp(Api(), 224)
        self.assertEqual(len(Api.asked), 3)
        self.assertEqual(len(db.get_ftp()), 3)
        db.set_setting("garmin_ftp", 224)
        f = insights.ftp_trend()
        self.assertEqual((f["now"], f["best"]["value"], f["own"], f["plan"]), (224, 224, None, athlete.power()[0]))
        with db.get_conn() as con:
            con.execute("DELETE FROM ftp")

    def test_a_test_run_now_and_then(self) -> None:
        self.train(16)
        weeks = suggestions.plan_overview(self.event(42.195, 18, goal=3.5 * 3600)["id"])["weeks"]
        found = [k for k, w in enumerate(weeks) for x in w["sessions_list"] if "test run" in x["title"]]
        self.assertTrue(1 <= len(found) <= 3, found)
        self.assertLess(found[-1], len(weeks) - 3)
        self.assertTrue(all(b - a >= 6 for a, b in zip(found, found[1:])))

    def test_ten_km_before_a_marathon(self) -> None:
        """The last test before a marathon is 10 km on the day of the long run, about six weeks before, with fresh legs."""
        for w in range(1, 17):
            for d, km in ((1, 11), (3, 12), (4, 9), (6, 23)):
                self.activity((Day.now - dt.timedelta(weeks=w - 1, days=7 - d), "run", km, km * 5.1))
        for km, goal, left in ((42.195, 3.4 * 3600, (5, 7)), (21.0975, 5700, (4, 6)), (10, 2580, None)):
            ev = self.event(km, 18, cfg=config(run=3, bike=1, strength=1), goal=goal)
            weeks = coach.season(suggestions._goal())["weeks"]
            tests = [(len(weeks) - 1 - k, wd, x) for k, w in enumerate(weeks) for wd, x in w["days"].items() if "test run" in str(x["title"])]
            tens = [x for x in tests if x[2]["title"] == "10 km test run"]
            if not left:
                self.assertEqual((len(tens), bool(tests)), (0, True))
            else:
                (before, wd, x), = tens
                self.assertTrue(left[0] <= before <= left[1], (km, before))
                self.assertEqual((wd, x["kind"]), (6, "long"))
                week = weeks[len(weeks) - 1 - before]
                self.assertTrue(week["recovery"])
                self.assertFalse([d for d in week["days"].values() if d["sport"] == "bike" and d["kind"] == "quality"])
                self.assertFalse([d for wd, d in week["days"].items() if wd in (4, 5) and d["kind"] in ("quality", "long")])
                self.assertEqual(sum(b.get("m", 0) for b in x["blocks"]), 10000)
                self.assertGreater(before, 0)
                det = {**coach.detail(x)}
                small = suggestions.resize(det, "run", "long", x["title"], .85, None, None)
                self.assertIn("10 km as fast", str(small["text"]))
            db.delete_event(ev["id"])

    def test_never_three_very_long_runs_in_a_row(self) -> None:
        """Before a marathon, for slow and fast runners, with three to five runs. The last long run keeps its length."""
        shorter = 0
        for easy, runs, load in ((5.0, 3, 42), (5.0, 4, 55), (5.6, 4, 45), (6.3, 4, 40), (4.6, 5, 70), (7.0, 3, 32), (4.3, 6, 100)):
            for weeks in (14, 18, 24):
                self.setUp()
                for w in range(16):
                    for d in (1, 3, 6, 4, 0)[:runs]:
                        km = load * (.4 if d == 6 else .6 / (runs - 1))
                        self.activity((Day.now - dt.timedelta(weeks=w, days=7 - d), "run", km, km * easy))
                self.event(42.195, weeks, cfg=config(run=runs, strength=1), goal=round(42.195 * 60 * easy * .9))
                ws = coach.season(suggestions._goal())["weeks"]
                long = [next((x for x in w["days"].values() if x["kind"] == "long" and x["sport"] == "run"), None) for w in ws]
                big = [bool(x) and (x["km"] >= 29.6 or x["min"] >= 151) for x in long]
                self.assertFalse(any(all(big[i:i + 3]) for i in range(len(big))), (easy, runs, weeks, [round(x["km"]) if x else 0 for x in long]))
                told = [i for i, w in enumerate(ws) if any("shorter this week on purpose" in str(x) for x in w["why"])]
                for i in told:
                    self.assertTrue(not i or long[i]["km"] < long[i - 1]["km"])
                    self.assertGreater(long[i + 1]["km"], long[i]["km"])
                shorter += len(told)
        self.assertGreater(shorter, 5)

    def test_more_running_makes_the_forecast_faster(self) -> None:
        f = lambda km: analytics._durability(42.195, 32, weekly_km=km)
        steps = [f(k) - f(k + 10) for k in range(20, 120, 10)]
        self.assertTrue(all(x > 0 for x in steps))                  # every km counts
        self.assertTrue(all(a >= b - 1e-9 for a, b in zip(steps, steps[1:])))       # but less and less
        self.assertAlmostEqual(f(55) - f(71), .011, delta=.004)
        self.assertGreater(f(200), 1.0)
        self.assertEqual(analytics._durability(10, 15, weekly_km=90), 1.0)

    def test_one_more_run_from_the_build_phase_on(self) -> None:
        """An easy run more and a rest day less, only in the build and peak phase. The hard sessions stay the same."""
        for w in range(1, 17):
            for d, km in ((1, 9), (3, 9), (6, 18)):
                self.activity((Day.now - dt.timedelta(weeks=w - 1, days=7 - d), "run", km, km * 5.2))
        base = {**config(run=3, bike=1, strength=2), "rest_days": 2}
        base["profile"] = {**(base.get("profile") or {}), "created": Day.now.isoformat(), "goal": "time"}
        ev = self.event(42.195, 18, cfg=base, goal=3.2 * 3600)
        before = coach.season(suggestions._goal())["weeks"]
        main.update_event_config(ev["id"], {**base, "build": {"run": 1, "rest": -1}})
        after = coach.season(suggestions._goal())["weeks"]
        hard = lambda w: [(d, x["kind"], str(x["title"])) for d, x in sorted(w["days"].items()) if x["kind"] in ("quality", "long")]
        for old, new in zip(before, after):
            more = new["phase"] in ("Build", "Peak")
            self.assertEqual(new["runs"], old["runs"] + more, (new["week"], new["phase"]))
            self.assertEqual(new["counts"]["rest_days"], 1 if more else 2)
            self.assertEqual(hard(new), hard(old), new["week"])
            self.assertTrue(any(x["sport"] == "strength" and x["min"] >= 45 for x in new["days"].values()) or new["phase"] == "Taper")
            if more:
                self.assertEqual(len(new["days"]), 6)
                self.assertLessEqual(min(x["min"] for x in new["days"].values() if x["sport"] == "run" and x["kind"] == "easy"), 46)
        told = [w["week"] for w in after if any("4 times a week" in str(x) for x in w["why"])]
        self.assertEqual(told, [next(w["week"] for w in after if w["phase"] == "Build")])
        # the same set-up counts when a week is reshuffled, and a form without the new fields does not delete it
        build = next(w for w in after if w["phase"] == "Build")
        start = dt.date.fromisoformat(build["start"])
        for w in range(1, (start - Day.now).days // 7 + 1):
            for d, km in ((1, 9), (3, 9), (4, 8), (6, 21)):
                self.activity((start - dt.timedelta(weeks=w) + dt.timedelta(days=d), "run", km, km * 5.2))
        self.day(start)
        suggestions.rebalance_week(build["start"])
        week = suggestions.build()["week"]
        self.assertEqual(sum(1 for d in week if d["kind"] == "rest"), 1)
        self.assertEqual(sum(1 for d in week if d["sport"] == "run" and d["kind"] != "rest"), 4)
        self.assertEqual(main.update_event_config(ev["id"], base)["config"]["build"], {"run": 1, "rest": -1})
        for odd in ({"run": 9, "rest": -9}, {"run": -3, "rest": 4}, {}, None):
            main.update_event_config(ev["id"], {**base, "build": odd})
            self.assertFalse(suggestions.plan_overview(ev["id"]).get("error"))

    def test_slow_or_little_running_keeps_the_short_test(self) -> None:
        self.train(16)
        self.event(42.195, 18, goal=5.2 * 3600)
        for w in coach.season(suggestions._goal())["weeks"]:
            for x in w["days"].values():
                if x["title"] == "10 km test run":
                    self.assertLess(x["min"], 105)

    def test_hard_rides_by_watts(self) -> None:
        """The watch calls a sweet spot session easy if the pulse stays low. The watts say more. Missing readings are no zeros."""
        db.set_ftp([("2026-01-01", 230)])
        t = list(range(0, 3300, 14))
        on = lambda x: 900 <= x < 1620 or 1980 <= x < 2700
        cases = {"sweet spot": ([None if i % 9 == 0 else 205 if on(x) else 130 for i, x in enumerate(t)], 3), "easy": ([150 for _ in t], 1),
                 "tempo": ([180 if on(x) else 130 for x in t], 1), "one short climb": ([260 if 900 <= x < 1200 else 140 for x in t], 1)}
        for name, (watts, level) in cases.items():
            self.setUp()
            db.set_ftp([("2026-01-01", 230), (Day.now.isoformat(), 300)])        # the value of the same day came from this ride
            self.activity((Day.now, "bike", 28, 55))
            a, = db.get_activities("bike")
            a = {**a, "raw": json.dumps({"avgPower": 160, "trainingEffectLabel": "AEROBIC_BASE"})}
            db.set_series(a["id"], {"time_s": t, "power": watts, "hr": [130] * len(t)})
            self.assertEqual(insights.hardness(a, 190), level, name)
        self.assertFalse(athlete.hard_watts({**a, "duration_s": 9000}, {"avgPower": 200}))
        self.assertFalse(athlete.hard_watts({**a, "sport": "run"}, {"avgPower": 200}))
        with db.get_conn() as con:
            con.execute("DELETE FROM ftp")

    def test_bike_blocks(self) -> None:
        self.activity((Day.now - dt.timedelta(days=2), "bike", 30, 60))
        t = list(range(0, 3600, 20))
        watts = [200 if 600 <= x < 1500 or 1800 <= x < 2700 else 120 for x in t]
        db.set_series(1, {"time_s": t, "power": watts, "hr": [150 if w == 200 else 120 for w in watts]})
        block, = trend.bike_blocks(220)
        self.assertEqual((block["watts"], block["hr"]), (200, 150))
        self.assertAlmostEqual(block["min"], 30, delta=2)
        self.assertEqual(trend.bike_blocks(None), [])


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
