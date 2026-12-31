"""Many different people get a plan, with goals from sensible to absurd. A coach's basic rules have to hold for all of them."""
import datetime as dt
import json
import math
import re
import statistics
import unittest
from random import Random
from unittest import mock

from tests.base import Case, Day, real_date

from app import analytics, athlete, coach, db, i18n, outlook, suggestions, trend

# easy pace in min/km, race over 10 km in min, minutes of the runs in a normal week
LEVELS = {"new": (8.5, None, []), "jogger": (7.4, 64, [30, 30, 45]), "hobby": (6.4, 52, [40, 40, 75]), "solid": (5.7, 45, [45, 45, 40, 90]),
          "strong": (4.9, 38, [50, 60, 45, 60, 105]), "talent": (5.6, 43, [40, 55])}
RUN_DAYS = (1, 3, 6, 5, 2)
RANK = {"done": 0, "easy": 0, "ok": 1, "tight": 2, "risk": 3, "early": 4}


def person(k: int) -> dict:
    r = Random(k)
    level, sport = r.choice(list(LEVELS)), r.choices(["run", "tri", "bike"], [58, 36, 6])[0]
    km = r.choice([5, 10, 21.0975, 42.195]) if sport == "run" else r.choice([5.0, 10.0, 21.0975, 42.195]) if sport == "tri" else r.choice([60, 100, 180])
    p: dict = {"slow": r.random() < .2, "hurt": r.random() < .15}
    if r.random() < .5:
        p["days"] = {str(i): r.choice([0, 45, 60, 60, 75, 90] if i < 5 else [0, 90, 120, 180, 240]) for i in range(7)}
        p["days"]["6"] = max(90, p["days"]["6"])
    if sport == "tri":
        p["swim_nonstop"] = r.choice([0, 100, 400, 1500])
    best = LEVELS[level][1] or 72
    base = {"run": best * 60 * (km / 10) ** 1.08, "bike": km / 28 * 3600, "tri": coach.tri_legs(km)[0] * 1.3 + coach.tri_legs(km)[1] * 130 + best * 66 * (km / 10) ** 1.1}[sport]
    goal = round(base * r.choice([.6, .85, .95, 1, 1.1, 1.6])) if r.random() < .7 else None
    return {"level": level, "sport": sport, "km": km, "weeks": r.choice([2, 5, 9, 12, 16, 20, 30]), "goal": goal, "profile": p, "gap": r.choice([0, 0, 0, 0, 3, 10])}


class People(Case):
    def live(self, c: dict) -> None:
        pace, best, runs = LEVELS[c["level"]]
        start, rows = real_date(2027, 3, 1), []
        for w in range(1 + c["gap"], 24 + c["gap"]):
            monday = start - dt.timedelta(weeks=w)
            rows += [self._row(monday + dt.timedelta(days=d), "run", m / pace, m) for d, m in zip(RUN_DAYS, runs)]
            if c["sport"] != "run" and runs:
                rows += [self._row(monday, "bike", 30, 75), self._row(monday + dt.timedelta(days=4), "swim", 1.2, 32)]
        if best:
            race = self._row(start - dt.timedelta(days=20 + 7 * c["gap"]), "run", 10, best)
            race["raw"] = json.dumps({"trainingEffectLabel": "VO2MAX"})
            rows.append(race)
        if rows:
            db.upsert_activities(rows)
        if best:
            db.set_series(race["id"], {"distance_km": [i / 6 for i in range(61)], "time_s": [best * i for i in range(61)]})

    def goal(self, c: dict, seconds: float | None) -> dict:
        day = Day.now + dt.timedelta(weeks=c["weeks"] - 1, days=6)
        return {"id": None, "name": "Race", "date": day.isoformat(), "sport": c["sport"], "target_distance_km": c["km"], "goal_time_s": seconds,
                "config": outlook.setup(c["sport"], c["km"], seconds, {"profile": c["profile"]})}

    def test_everybody(self) -> None:
        for k in range(60):
            c = person(k)
            with self.subTest(k=k, **{x: c[x] for x in ("level", "sport", "km", "weeks", "goal", "gap")}):
                self.setUp()
                self.live(c)
                ev = self.goal(c, c["goal"])
                if outlook.refuse(c["sport"], c["km"], ev["date"], c["goal"]):
                    continue
                self.check_weeks(c, coach.season(suggestions.draft_goal(ev)))
                self.check_texts(suggestions.plan_overview(draft=ev))
                self.check_goals(c)

    def check_weeks(self, c: dict, plan: dict) -> None:
        s, last_run = plan["season"], None
        for w in plan["weeks"]:
            days, all_ = w["days"], [*w["days"].values(), *w["seconds"].values()]
            run = sum(x["run_min"] if x["kind"] == "brick" else x["min"] for x in all_ if x["sport"] == "run" or x["kind"] == "brick")
            if not w["is_race_week"]:
                self.assertTrue(all_)
                if w["week"] > 1:
                    self.assertLessEqual(len(days), 7 - s.rest_days)
                for wd, x in days.items():
                    self.assertLessEqual(x["min"], s.caps[wd] * 1.17 + 3, (w["week"], wd, x["title"]))
            else:
                self.assertFalse([x for x in all_ if x["kind"] in ("long", "quality", "brick")])
                self.assertTrue(all(wd < w["race_wd"] for wd in days))
            for wd, x in days.items():
                y = days.get(wd + 1)
                if y and x["sport"] == y["sport"] and {x["kind"], y["kind"]} <= {"long", "quality", "brick"}:
                    self.assertGreater(s.rest_days, 2, (w["week"], wd))          # only when there are hardly any days to choose from
            if last_run and w["week"] > 2 and not c["gap"]:
                self.assertLessEqual(run, max(last_run[-4:]) * 1.3 + 30, w["week"])
            last_run = (last_run or []) + [run]
            if c["level"] == "new" and w["week"] < 5:
                self.assertFalse([x for x in all_ if x["sport"] == "run" and x["kind"] == "quality" and x["intensity"] == "hard"])

    def check_texts(self, view: dict) -> None:
        text = json.dumps(i18n.localize(view, "de"), ensure_ascii=False, default=str)
        self.assertIsNone(re.search(r"\{\w+\}|\bnan\b|:60\b| None", text))
        for english in ("race pace", " you ", "The "):
            self.assertNotIn(english, text)

    def check_goals(self, c: dict) -> None:
        """A slower goal is never judged as harder, and a wish does not change what is possible."""
        f = outlook.forecast(coach.season(suggestions.draft_goal(self.goal(c, None))))
        ranks = []
        for factor in (.8, 1, 1.3):
            seconds = f["slow"] * factor
            if outlook.refuse(c["sport"], c["km"], self.goal(c, None)["date"], seconds):
                continue
            ranks.append(RANK[outlook.verdict(coach.season(suggestions.draft_goal(self.goal(c, seconds))))["level"]])
        self.assertEqual(ranks, sorted(ranks, reverse=True))


class FormOfMany(Case):
    """Many different runners, and everything that moves the pulse without a change of the form."""
    WEEKS = 44
    KINDS = {"beginner": (7.6, 158, 65, 2.5, 5), "hobby": (9.6, 148, 58, 3.2, 4.5), "ambitious": (11.8, 140, 48, 5, 4),       # km/h, pulse, resting pulse, runs a week, noise
             "fast": (13.6, 134, 42, 7, 4), "older": (8.8, 122, 60, 3, 4.5), "seldom": (9.4, 150, 62, 1.6, 5.5)}

    def forms(self, kind: str, story: str, n: int = 12) -> list[tuple[float, float]]:
        """(change of the form since the race, biggest change within one week) for n runners of this kind."""
        rnd, race, out = Random(kind + story), Day.now - dt.timedelta(weeks=self.WEEKS), []
        for _ in range(n):
            v, hr, rest, often, noise = self.KINDS[kind]
            v, hr, warm, rows, weather = v * rnd.uniform(.92, 1.08), hr + rnd.gauss(0, 5), rnd.random(), [], {}
            for d in range(-70, self.WEEKS * 7):
                if rnd.random() > often / 7 or (story == "break" and 120 <= d < 162):
                    continue
                form = 1 + {"fitter": .1, "weaker": -.1}.get(story, 0) * min(1, max(0, d / 215))
                speed, late = v * rnd.gauss(1, .035), d > 100
                temp = 11 + 10 * math.sin(2 * math.pi * (d / 365 + warm)) if story == "summer" else 10
                pulse = rest + (hr - rest) * speed / v / form + .35 * max(0, temp - 12) + rnd.gauss(0, noise) + (5 if late and story == "new watch" else 0)
                if story == "bad sensor" and rnd.random() < .12:
                    pulse += 25
                i, minutes = len(rows), rnd.uniform(35, 65)
                rows.append({"id": i, "day": race + dt.timedelta(days=d), "sport": "run", "hard": False, "min": minutes, "km": speed * minutes / 60, "hr": pulse,
                             "climb": 0, "watch": 2 if late and story == "new watch" else 1})
                weather[i] = {"temp_c": temp}
            trend._cache.clear()
            with mock.patch.object(trend, "sessions", lambda: rows), mock.patch.object(db, "get_weather_map", lambda: weather), mock.patch.object(db, "get_series", lambda _: None), mock.patch.object(db, "get_vo2max", lambda _="run": []):
                line = trend.curve()
                form = trend.since(race)
            weeks = [line[d][0] for d in line if d > race and d.weekday() == 6]
            out.append((form - 1, max(abs(b - a) for a, b in zip(weeks, weeks[1:]))))
        trend._cache.clear()
        return out

    def test_finds_the_form_and_nothing_else(self) -> None:
        for kind in self.KINDS:
            for story in ("same", "summer", "new watch", "bad sensor", "fitter", "weaker"):
                with self.subTest(kind=kind, story=story):
                    got = self.forms(kind, story)
                    mean = statistics.mean(x for x, _ in got)
                    if story in ("fitter", "weaker"):
                        self.assertGreater(mean if story == "fitter" else -mean, .05)
                        self.assertGreaterEqual(sum((x > .02) == (story == "fitter") and abs(x) > .02 for x, _ in got), len(got) * .85)
                    else:
                        self.assertLess(abs(mean), .025)
                    self.assertLess(statistics.median(w for _, w in got), .035)         # nothing jumps from week to week

    def follow(self, kind: str, gain: float, no: int, weeks: int = 52) -> float:
        """Somebody without a race who keeps to the easy pace of the app. How much faster is it in the end?"""
        rnd, rows, first = Random(f"{kind}{gain}{no}"), [], None
        v, hr, rest, often, noise = self.KINDS[kind]
        want, goal, start = v, {"sport": "run", "target_km": 10.0, "config": {}}, Day.now
        with (mock.patch.object(athlete, "sessions", lambda: rows), mock.patch.object(trend, "sessions", lambda: rows), mock.patch.object(db, "get_weather_map", dict),
              mock.patch.object(db, "get_series", lambda _: None), mock.patch.object(analytics, "best_efforts", lambda _=None: []), mock.patch.object(analytics, "_latest_vo2", lambda: None),
              mock.patch.object(db, "get_vo2max", lambda _="run": [])):
            for w in range(-20, weeks + 1):
                self.day(start + dt.timedelta(weeks=w))
                trend._cache.clear()
                if w >= 0 and w % 4 == 0:
                    easy = sum(coach.paces(athlete.Athlete({}, Day.today()), goal)["easy"]) / 2
                    first, want = first or easy, 3600 / easy
                for d in range(7):
                    if rnd.random() < often / 7:
                        speed, minutes = want * rnd.gauss(1, .03), rnd.uniform(35, 60)
                        pulse = rest + (hr - rest) * speed / v / (1 + gain * min(1, max(0, w / 36))) + rnd.gauss(0, noise)
                        rows.append({"id": len(rows), "day": Day.now + dt.timedelta(days=d), "sport": "run", "hard": False, "min": minutes, "km": speed * minutes / 60, "hr": pulse,
                                     "top": 0, "climb": 0, "watch": 1, "watts": 0, "best20": 0})
        trend._cache.clear()
        self.day(start)
        return first / easy - 1

    def test_faster_without_a_race(self) -> None:
        for kind in ("beginner", "hobby", "ambitious", "seldom"):
            with self.subTest(kind=kind):
                up, same, down = (statistics.mean(self.follow(kind, gain, no) for no in range(4)) for gain in (.1, 0, -.1))
                self.assertGreater(up, .05)
                self.assertLess(abs(same), .03)
                self.assertLess(down, -.04)


if __name__ == "__main__":
    unittest.main()
