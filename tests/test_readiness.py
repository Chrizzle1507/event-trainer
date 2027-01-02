"""Advice from the nights: what stands out, what is offered, and that nothing changes without a click."""
import datetime as dt
import unittest

from tests.base import Case, Day, config
from app import db, main, nights, readiness, suggestions

HARD = ("quality", "opener", "brick")


class Readiness(Case):
    def setUp(self) -> None:
        super().setUp()
        db.delete_nights()
        self.train(12)
        self.event(21.0975, 14, cfg=config(run=4, bike=1, strength=1))
        db.set_setting("nights_on", True)
        db.set_setting("nights_adapt", True)

    def nights(self, n: int = 20, *last: tuple[int, int, int], every: int = 2) -> None:
        """n usual nights, one every few days, then these (sleep, pulse, hrv), the last one is today's."""
        db.delete_nights()
        first = Day.now - dt.timedelta(days=len(last))
        rows = [((first - dt.timedelta(days=i * every)).isoformat(), 450, 45 + i % 2, 65 + i * 5 % 13) for i in range(n)]
        rows += [((first + dt.timedelta(days=i + 1)).isoformat(), *x) for i, x in enumerate(last)]
        db.set_nights(rows)

    def go_to(self, *kinds: str, sport: str | None = None) -> dict:
        """Today becomes the first day of the coming weeks with such a session."""
        for i in range(21):
            self.day(dt.date(2027, 3, 1) + dt.timedelta(days=i))
            day = next(d for d in suggestions.build()["week"] if d["is_today"])
            if day["kind"] in kinds and sport in (None, day["sport"]):
                return day
        self.fail(f"no {kinds}")

    def view(self) -> dict | None:
        return suggestions.build()["recovery"]

    def rows(self) -> list[tuple]:
        return [(d["date"], d["sport"], d["kind"], str(d["title"]), d["detail"]["dur"]) for d in suggestions.build()["week"]]

    def answer(self, what: str) -> None:
        main.answer_recovery(main.RecoveryIn(answer=what))

    def test_what_stands_out(self) -> None:
        see = lambda *last, **kw: (self.nights(kw.pop("n", 20), *last, **kw), readiness.signals(db.get_nights(), Day.now))[1]
        self.assertEqual(see((450, 46, 71)), {})
        self.assertEqual(see((450, 49, 71)), {})                                    # 3 or 4 beats are nothing
        self.assertEqual(see((450, 52, 71)), {"pulse": 6})
        self.assertEqual(see((240, 46, 71)), {"sleep": 240})
        self.assertEqual(see((240, 52, 71)), {"pulse": 6, "sleep": 240})
        self.assertEqual(see((450, 46, 30)), {})                                    # one night says nothing about the HRV
        self.assertEqual(see(*[(450, 46, 50)] * 4), {"hrv": True})
        self.assertEqual(see(*[(450, 52, 71)] * 3), {"pulse": 6, "streak": True})
        self.assertEqual(see((450, 60, 71), n=5), {})                               # too few nights to know the normal pulse
        self.nights(20, (200, 60, 30))
        self.day(Day.now + dt.timedelta(days=1))
        self.assertEqual(readiness.signals(db.get_nights(), Day.now), {})           # no night with the watch, no advice

    def test_both_switches_have_to_be_on(self) -> None:
        self.go_to("quality")
        self.nights(20, (200, 60, 70))
        self.assertEqual(self.view()["state"], "offer")
        for key in ("nights_on", "nights_adapt"):
            db.set_setting(key, False)
            self.assertIsNone(self.view())
            db.set_setting(key, True)
        self.assertEqual(main.switch_adapt(main.NightsIn(on=False))["on"], False)
        self.assertIsNone(self.view())

    def test_nothing_changes_without_a_click(self) -> None:
        for last in ((450, 52, 70), (200, 60, 70)):
            self.setUp()
            self.go_to("quality")
            before = self.rows()
            self.nights(20, last)
            self.assertEqual(self.rows(), before)
            self.answer("bad")
            self.assertEqual(self.rows(), before)
            self.answer("keep")
            self.assertEqual(self.rows(), before)
            self.assertIsNone(self.view())

    def test_one_signal_asks_first(self) -> None:
        self.go_to("quality")
        self.nights(20, (450, 52, 70))
        self.assertEqual(self.view()["state"], "ask")
        self.answer("accept")                                                       # nothing is offered yet
        self.assertEqual(db.get_overrides("2027-01-01", "2027-12-31"), {})
        self.answer("fine")
        self.assertIsNone(self.view())
        self.day(Day.now)
        self.answer("bad")
        self.assertEqual(self.view()["state"], "offer")

    def test_hard_session_moves_once_and_comes_back(self) -> None:
        moved = alone = 0
        for cfg in (config(run=4, bike=1, strength=1), config(run=3, bike=2, strength=1, rest_days=2), config(run=5, strength=0),
                    config(run=2, bike=1, strength=2, rest_days=2), config(run=3, strength=1, rest_days=3)):
            def fresh() -> None:
                self.setUp()
                db.delete_event(db.get_events()[0]["id"])
                self.event(42.195, 12, cfg=cfg)
                suggestions.build()                                                 # the plan begins on Monday
            fresh()
            for wd in [d["weekday"] for d in suggestions.build()["week"] if d["kind"] in HARD]:
                fresh()
                self.day(dt.date(2027, 3, 1) + dt.timedelta(days=wd))
                today = next(d for d in suggestions.build()["week"] if d["is_today"])
                before = self.rows()
                self.nights(20, (200, 60, 70))
                self.answer("accept")
                plan = suggestions.build()
                week, now = plan["week"], next(d for d in plan["week"] if d["is_today"])
                self.assertEqual(plan["recovery"]["state"], "done")
                self.assertIn(now["kind"], ("easy", "endurance", "rest"))
                to = next((d for d in week if d["date"] > now["date"] and d["title"] == today["title"] and d["kind"] == today["kind"]), None)
                changed = [a[0] for a, b in zip(before, self.rows()) if a != b]
                if to:
                    moved += 1
                    self.assertEqual(sum(d["kind"] == "rest" for d in week), sum(r[2] == "rest" for r in before))
                    self.assertEqual(changed, [now["date"], to["date"]])
                    self.assertEqual(to["detail"]["dur"], today["detail"]["dur"])
                    row = week + plan["next_week"][:1]
                    near = [row[to["weekday"] - 1], *row[to["weekday"] + 1:to["weekday"] + 2]]
                    self.assertFalse([d for d in near if d["kind"] in (*HARD, "long")], [(d["day"], d["kind"]) for d in row])
                else:
                    alone += 1
                    self.assertEqual(changed, [now["date"]])
                    self.assertFalse([w for w in plan["warnings"] if "hard or long sessions are left" in w])
                self.answer("undo")
                self.assertEqual(self.rows(), before)
                self.assertIsNone(self.view())
        self.assertGreater(min(moved, alone), 1, (moved, alone))

    def test_undo_brings_an_own_edit_back(self) -> None:
        day = self.go_to("quality", sport="run")
        db.set_override(day["date"], "bike", "quality", "Bike – sweet spot/threshold", "hard", .8)
        before, self_made = self.rows(), db.get_overrides(day["date"], day["date"])
        self.nights(20, (200, 60, 70))
        self.answer("accept")
        self.assertNotEqual(self.rows(), before)
        self.answer("undo")
        self.assertEqual(self.rows(), before)
        self.assertEqual(db.get_overrides(day["date"], day["date"]), self_made)

    def test_long_run_gets_a_quarter_shorter(self) -> None:
        day = self.go_to("long")
        self.nights(20, (200, 60, 70))
        self.answer("accept")
        now = next(d for d in suggestions.build()["week"] if d["is_today"])
        self.assertEqual(now["kind"], "long")
        self.assertAlmostEqual(main.minutes(now["detail"]["dur"]) / main.minutes(day["detail"]["dur"]), .75, delta=.08)

    def test_one_change_a_week_but_rest_when_the_pulse_stays_high(self) -> None:
        self.go_to("quality")
        self.nights(20, (200, 60, 70))
        self.answer("accept")
        sunday = Day.now + dt.timedelta(days=6 - Day.now.weekday())
        self.day(sunday)
        self.assertEqual(next(d for d in suggestions.build()["week"] if d["is_today"])["kind"], "long")
        self.nights(20, (200, 60, 70))
        self.assertEqual(self.view()["state"], "info")
        self.nights(20, *[(450, 60, 70)] * 3)
        self.answer("accept")
        self.assertEqual(next(d for d in suggestions.build()["week"] if d["is_today"])["kind"], "rest")

    def test_easy_days_strength_and_race_week(self) -> None:
        self.go_to("easy")
        self.nights(20, (200, 60, 70))
        self.assertEqual(self.view()["state"], "info")
        self.go_to("strength")
        self.nights(20, (200, 60, 70))
        self.assertIn("less weight", self.view()["text"])
        self.go_to("rest")
        self.nights(20, (200, 60, 70))
        self.assertIsNone(self.view())
        race = dt.date.fromisoformat(db.get_events()[0]["date"])
        for i in range(-race.weekday(), 1):
            self.day(race + dt.timedelta(days=i))
            self.nights(20, (200, 60, 70))
            self.assertIsNone(self.view())

    def test_works_without_an_event(self) -> None:
        db.delete_event(db.get_events()[0]["id"])
        self.go_to("quality")
        before = self.rows()
        self.nights(20, (200, 60, 70))
        self.answer("accept")
        self.assertIn(next(d for d in suggestions.build()["week"] if d["is_today"])["kind"], ("easy", "endurance", "rest"))
        self.answer("undo")
        self.assertEqual(self.rows(), before)

    def test_the_page_explains_the_numbers_without_the_second_switch(self) -> None:
        db.set_setting("nights_adapt", False)
        say = lambda *last, **kw: (self.nights(kw.pop("n", 20), *last, **kw), nights.report()["says"])[1]
        x = say((450, 46, 71))
        self.assertIn("Nothing stands out", x["sum"])
        self.assertIn("enough for most", x["sleep"][0])
        self.assertIn("normal for you", x["pulse"][0])
        self.assertIn("higher than usual", say((450, 53, 71))["pulse"][0])
        self.assertIn("lower than usual", say((450, 38, 71))["pulse"][0])
        self.assertIn("Only your sleep", say((240, 46, 71))["sum"])
        self.assertIn("Several values", say((240, 56, 71))["sum"])
        self.assertIn("below your usual", say(*[(450, 46, 45)] * 5)["hrv"][0])
        self.assertIn("above your usual", say(*[(450, 46, 99)] * 5)["hrv"][0])
        self.assertIn("in your usual", say((450, 46, 71))["hrv"][0])
        self.assertIn("clearly too little", say(*[(330, 46, 71)] * 20)["sleep"][0])
        few = say((450, 46, 50), n=3, every=10)
        self.assertIn("After 10 nights", few["pulse"][0])
        self.assertIn("at least 4 nights", few["hrv"][0])
        self.day(Day.now + dt.timedelta(days=9))
        self.assertIn("9 days ago", nights.report()["says"]["sum"])
        db.delete_nights()
        self.assertEqual(nights.report()["says"], {"sum": None, "sleep": [], "pulse": [], "hrv": []})
        db.set_nights([(Day.now.isoformat(), 400, None, None)])
        self.assertEqual((nights.report()["says"]["pulse"], nights.report()["says"]["hrv"]), ([], []))


if __name__ == "__main__":
    unittest.main()
