"""The four buttons under "Adjust the duration", for every session the app knows: the time fits, and text, steps and length agree."""
import re
import unittest

from tests.base import Case, Day, config

from app import coach, focus, garmin_sync, i18n, library, main, suggestions
from app.resize import minutes, resize
from app.workouts import _prescription

PACES = {"easy": (330, 380), "RP": 300, "T": 280, "I": 262}
OLD = {"E": "5:55", "T": "4:40", "I": "4:22", "easy_min_per_km": 5.9, "easy_lo": "5:30", "easy_hi": "6:20", "interval": "4:22", "tempo_lo": "4:35", "tempo_hi": "4:45"}
FTP = 230
MENU = [("run", "easy", "Easy run"), ("run", "long", "Long run"), ("run", "quality", "Intervals (VO₂max)"), ("run", "quality", "Tempo / threshold run"),
        ("run", "recovery", "Recovery run"), ("bike", "endurance", "Endurance (zone 2)"), ("bike", "long", "Long ride"), ("bike", "quality", "Sweet spot / threshold"),
        ("bike", "quality", "VO₂max intervals"), ("bike", "opener", "Opener"), ("swim", "easy", "Easy swim"), ("swim", "quality", "Swim intervals")]


def everything() -> list[tuple[str, str, str, dict]]:
    """(sport, kind, title, detail) of about every session there is."""
    out = []
    for paces, ftp in ((OLD, FTP), (None, None)):
        for sport, kind, title in MENU:
            det = _prescription(sport, kind, title, {"paces": paces, "ftp": ftp, "long_km": 24})
            out.append((sport, kind, title, suggestions._true_length(det, sport, kind, title, {"paces": paces, "ftp": ftp})))
        for family, ladder in focus.LADDER.items():
            for level in range(len(ladder)):
                wo = focus.workout(family, level, False, 0, paces, ftp)
                sport = "bike" if family in focus.BIKE else "run"
                out.append((sport, "quality", wo["_title"], suggestions._true_length(wo, sport, "quality", wo["_title"], {"paces": paces, "ftp": ftp})))
    made = []
    for plain in (False, True):
        r = library.Runner(PACES, plain, 200)
        made += [r.easy(50), r.easy(70, 5), r.shakeout(), r.brisk(8), r.hills(8), r.hills(12), r.opener(10), r.opener(42)]
        made += [r.long(m, style, share) for m in (80, 120, 170) for style in ("easy", "finish", "blocks", "rehearsal") for share in (.25, .5)]
        made += [f(w, s) for w in (12, 20, 30, 40) for s in range(3) for f in (r.threshold, r.vo2)]
        made += [r.race_pace(w, race, s) for race, w in ((5, 4), (10, 6), (21, 9), (42, 14)) for s in range(3)]
    new = library.Runner(PACES, True, 4)
    made += [new.easy(m) for m in (30, 60)] + [new.long(80)]
    for ftp in (FTP, None):
        b = library.Rider(ftp, True, 27)
        made += [b.easy(75), b.long(100), b.long(240, 500, True), b.long(120, race=True), b.long(200, race=True), b.climbs(30), b.surges(8), b.opener()]
        made += [f(w, s) for w in (16, 30, 45, 60) for s in range(2) for f in (b.sweetspot, b.threshold, b.vo2)]
        made += [b.brick(m, x, r, hard) for m, x in ((60, 15), (120, 30)) for hard in (True, False)]
    made += [library.swim(m, 125, f, longest, 1500) for m in (900, 1500, 2600, 3800) for f in ("technique", "endurance", "speed", "race") for longest in (25, 100, 600, 2000)]
    return out + [(x["sport"], x["kind"], x["title"], coach.detail(x)) for x in made]


class Buttons(unittest.TestCase):
    def test_every_session(self) -> None:
        for sport, kind, title, det in everything():
            usual, before = minutes(det["dur"]), repr(det)
            for button, factor in (("under 45", 40 / usual), ("under 1 h", 55 / usual), ("longer", 1.3)):
                if button != "longer" and factor >= 1:
                    continue
                new = resize(det, sport, kind, title, factor, OLD, FTP)
                got, text = minutes(new["dur"]), str(new["text"])
                with self.subTest(button=button, was=f"{det['dur']} {det['text']}", now=f"{new['dur']} {text}"):
                    if button == "longer":
                        self.assertTrue(usual * 1.08 < got < usual * 1.5, f"{usual} → {got}")
                        fast = lambda d: sum(b["n"] for b in d.get("blocks") or [] if "of" in b)
                        self.assertGreaterEqual(fast(new), fast(det))
                    else:
                        self.assertLess(got, 45 if button == "under 45" else 60)
                        self.assertGreater(got, usual * factor * .75)
                    self.assertEqual(repr(det), before)
                    self.agree(new, sport, kind, title)

    def agree(self, new: dict, sport: str, kind: str, title: str) -> None:
        texts = [i18n.localize(new["text"], lang) for lang in ("en", "de")]
        self.assertEqual(*[re.findall(r"\d+×", t) for t in texts])
        blocks = new.get("blocks")
        if sport == "swim" or not blocks:
            return
        mins = garmin_sync.measure({"sport": sport, "kind": kind, "title": title, "detail": new}, OLD, FTP)[0]
        self.assertAlmostEqual(mins, minutes(new["dur"]), delta=8 if mins > 178 else 4)
        for text in texts:
            parts = text.split(" · ")
            if blocks[0]["r"] in ("warm", "walk"):
                self.assertTrue(parts[0].startswith(f"{blocks[0]['t']:g} min"), text)
                if blocks[-1].get("r") == "cool" and re.match(r"\d+ min", parts[-1]):
                    self.assertTrue(parts[-1].startswith(f"{blocks[-1]['t']:g} min"), text)
            for b in blocks:
                if "of" in b and (m := re.search(r"(?<!–)\b(\d+)×(\d+) (min|km|m|s)\b", text)) and "×(" not in text:
                    self.assertEqual(int(m[1]), b["n"], text)
                    first, size = b["of"][0], int(m[2])
                    self.assertAlmostEqual({"min": size, "s": size / 60}.get(m[3], 0) or size * (1000 if m[3] == "km" else 1), first.get("t") or first["m"], 1, text)


class Plan(Case):
    """The same through the app: click, save, plan again."""

    def click(self, day: dict, **how) -> dict:
        r = main.set_override(main.OverrideIn(date=day["date"], sport=day["sport"], kind=day["kind"], title=day["title"], intensity=day["intensity"], **how))
        return next(d for d in r["week"] + r["next_week"] if d["date"] == day["date"])

    def test_buttons(self) -> None:
        self.train(12)
        self.event(21.0975, 9, cfg=config(run=4, bike=2, strength=1))
        plan = suggestions.build()
        days = [d for d in plan["week"] + plan["next_week"] if d["sport"] in ("run", "bike") and d["kind"] not in ("rest", "race")]
        self.assertGreater(len(days), 7)
        for d in days:
            usual = minutes(d["detail"]["dur"])
            for target, limit in ((40, 45), (55, 60)):
                got = self.click(d, target_min=target)
                self.assertLess(minutes(got["detail"]["dur"]), max(limit, usual + 1) if usual <= target else limit, d["title"])
                self.assertEqual(got["title"], d["title"])
                self.assertTrue(garmin_sync.pushable(got))
            again = self.click(d, target_min=55)                    # a second click starts from the usual length, not from the short one
            self.assertEqual(again["detail"]["dur"], got["detail"]["dur"])
            self.assertGreater(minutes(self.click(d, scale=1.3)["detail"]["dur"]), usual)
            self.assertEqual(self.click(d, scale=1)["detail"]["dur"], d["detail"]["dur"])

    def test_today(self) -> None:
        """The card on the start page shows the same as the window."""
        self.train(12)
        today = Day.now.isoformat()
        short = self.click({"date": today, "sport": "bike", "kind": "quality", "title": "Sweet spot / threshold", "intensity": "hard"}, target_min=55)
        self.assertEqual(minutes(short["detail"]["dur"]), 55)
        self.assertEqual(suggestions.build()["today"]["detail"], short["detail"])


if __name__ == "__main__":
    unittest.main()
