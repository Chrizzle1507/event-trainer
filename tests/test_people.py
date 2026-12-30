"""Many different people get a plan, with goals from sensible to absurd. A coach's basic rules have to hold for all of them."""
import datetime as dt
import json
import re
import unittest
from random import Random

from tests.base import Case, Day, real_date

from app import coach, db, i18n, outlook, suggestions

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


if __name__ == "__main__":
    unittest.main()
