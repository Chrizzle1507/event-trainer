"""Sessions for plans that are built around a person (coach.py). Each one is asked for by its length in minutes
(swims in metres) and comes back with a text for the page and with `blocks` for the watch, so both always agree.

A block is {"r": warm | work | rest | cool | easy | walk, "t": minutes or "m": metres, "p": (fast, slow) in s/km or
"w": (low, high) in watts} or {"n": repeats, "of": [blocks]}.
"""
from __future__ import annotations

from typing import Any

from . import analytics
from .i18n import num, tr

Session = dict[str, Any]


def pace(sec: float) -> str:
    return analytics._fmt_pace(sec)


def span(p: tuple[float, float]) -> str:
    a, b = pace(p[0]), pace(p[1])
    return a if a == b else f"{a}–{b}"


def near(sec: float) -> tuple[float, float]:
    return sec * .985, sec * 1.015


def measure(blocks: list[dict[str, Any]], easy: float, kmh: float = 0) -> tuple[float, float]:
    """(minutes, km). `easy` = usual pace in s/km, `kmh` = riding speed (then nothing is run)."""
    mins = km = 0.0
    for b in blocks:
        if "of" in b:
            m, k = measure(b["of"], easy, kmh)
            mins, km = mins + b["n"] * m, km + b["n"] * k
            continue
        sec = 3600 / kmh if kmh else sum(b["p"]) / 2 if b.get("p") else 660 if b["r"] == "walk" else easy
        if "t" in b:
            mins, km = mins + b["t"], km + b["t"] * 60 / sec
        else:
            mins, km = mins + b["m"] / 1000 * sec / 60, km + b["m"] / 1000
    return mins, km


def length(minutes: float) -> str:
    return f"~{max(5, 5 * round(minutes / 5))} min" if minutes < 178 else "~" + num(round(minutes / 15) / 4, 2) + " h"


def _done(kind: str, sport: str, title: str, intensity: str, text: str, blocks: list, easy: float, kmh: float = 0) -> Session:
    mins, km = measure(blocks, easy, kmh)
    dist = f"~{round(km)} km" if km >= 3.5 or sport == "bike" else "~" + num(round(km * 2) / 2) + " km"
    return {"kind": kind, "sport": sport, "title": title, "intensity": intensity, "text": text, "blocks": blocks, "min": mins, "km": km,
            "dur": length(mins), "dist": dist}


def reps(total: float, sizes: tuple[float, ...], least: int = 2, most: int = 12) -> tuple[int, float]:
    """The split of `total` that fits best: (repeats, size)."""
    return min(((n, s) for s in sizes for n in range(least, most + 1)), key=lambda x: (abs(x[0] * x[1] - total), x[0]))


def reps_near(total: float, sizes: tuple[float, ...], others: tuple[float, ...], least: int = 2, most: int = 12) -> tuple[int, float]:
    """Like reps(), but with other sizes if the wanted ones miss the amount by a lot."""
    n, s = reps(total, sizes, least, most)
    return (n, s) if abs(n * s - total) <= .15 * total else reps(total, others, 1, most)


# ---------- running ----------

WALK_RUN = [(1, 2), (2, 2), (3, 2), (4, 1), (5, 1), (8, 1), (10, 1), (15, 1)]         # minutes running / walking
STEPS = (3, 6, 10, 15, 20, 30, 45)                                                    # non-stop minutes that lead to the next step


class Runner:
    """Builds runs. p = paces from coach.paces(), plain = somebody who does not think in training zones,
    nonstop = minutes this person can run without a walking break."""

    def __init__(self, p: dict[str, Any], plain: bool, nonstop: float) -> None:
        self.p, self.plain, self.nonstop = p, plain, nonstop
        self.e = sum(p["easy"]) / 2

    def _easy_text(self) -> str:
        return (tr("so easy that you can talk in whole sentences, somewhere around {a}/km. Slower is fine.", a=span(self.p["easy"])) if self.plain
                else tr("easy at {a}/km, you can still chat.", a=span(self.p["easy"])))

    def walks(self, minutes: float) -> bool:
        return self.nonstop < 50 and minutes > self.nonstop * 1.12

    def walk_run(self, minutes: float, kind: str = "easy") -> Session:
        run, walk = WALK_RUN[sum(1 for s in STEPS if self.nonstop >= s)]
        n = max(2, int((minutes - 5) / (run + walk) + .35))
        blocks = [{"r": "walk", "t": 5}, {"n": n, "of": [{"r": "work", "t": run, "p": self.p["easy"]}, {"r": "walk", "t": walk}]}]
        text = tr("5 min brisk walking · {n}×({run} min running / {walk} min walking). The walking breaks are part of the plan, take them from the "
                  "start. Run slowly enough to talk.", n=n, run=run, walk=walk)
        long = kind == "long"
        return _done(kind, "run", tr("Long run with walking breaks") if long else tr("Run and walk"), "moderate" if long else "easy", text, blocks, self.e)

    def easy(self, minutes: float, strides: int = 0) -> Session:
        if self.walks(minutes):
            return self.walk_run(minutes)
        blocks: list[dict[str, Any]] = [{"r": "easy", "t": minutes - strides * 1.5, "p": self.p["easy"]}]
        if not strides:
            return _done("easy", "run", tr("Easy run"), "easy", self._easy_text(), blocks, self.e)
        blocks.append({"n": strides, "of": [{"r": "work", "t": 1 / 3}, {"r": "rest", "t": 7 / 6}]})
        return _done("easy", "run", tr("Easy run + strides"), "easy", self._easy_text() + tr(
            " At the end {n}×20 s fast and relaxed, not a sprint, with a good minute of easy jogging in between.", n=strides), blocks, self.e)

    def long(self, minutes: float, style: str = "easy", share: float = .25) -> Session:
        """style: easy | finish (last part at race pace) | blocks (race pace in pieces) | rehearsal (first timers)."""
        if self.walks(minutes):
            return self.walk_run(minutes, "long")
        e, rp, km = self.p["easy"], self.p["RP"], minutes * 60 / self.e
        fuel = tr(" Practise eating and drinking as on race day: from 40 min on, something every 30 min.") if minutes >= 100 else ""
        fast = round(km * share)
        if style == "easy" or fast < 2:
            text = self._easy_text() if self.plain else tr("even and easy at {a}/km, you can talk all the way.", a=span(e))
            return _done("long", "run", tr("Long run"), "moderate", text + fuel, [{"r": "easy", "t": minutes, "p": e}], self.e)
        if style == "blocks" and fast >= 4:
            size = 3 if fast >= 9 else 2
            n = max(2, round(fast / size))
            lead = max(2.0, km - n * (size + 1))
            blocks = [{"r": "easy", "m": lead * 1000, "p": e},
                      {"n": n, "of": [{"r": "work", "m": size * 1000, "p": near(rp)}, {"r": "easy", "m": 1000, "p": e}]}]
            return _done("long", "run", tr("Long run with race pace blocks"), "hard", tr("start easy, then {n}×{size} km at race pace ({p}/km) with 1 km easy in between.",
                         n=n, size=size, p=pace(rp)) + fuel, blocks, self.e)
        blocks = [{"r": "easy", "m": (km - fast) * 1000, "p": e}, {"r": "work", "m": fast * 1000, "p": near(rp)}]
        if style == "rehearsal":
            return _done("long", "run", tr("Long run, dress rehearsal"), "moderate", tr("in race shoes and race clothes: easy, the last {n} km the way you want to run the race "
                         "(around {p}/km).", n=fast, p=pace(rp)) + fuel, blocks, self.e)
        return _done("long", "run", tr("Long run, last part at race pace"), "hard", tr("easy, the last {n} km at race pace ({p}/km).", n=fast, p=pace(rp)) + fuel, blocks, self.e)

    def _around(self, title: str, core: str, work: list[dict[str, Any]], kind: str = "quality", intensity: str = "hard", warm: int = 15, cool: int = 10) -> Session:
        e = self.p["easy"]
        blocks = [{"r": "warm", "t": warm, "p": (e[0], e[1] + 30)}, *work, {"r": "cool", "t": cool, "p": (e[0], e[1] + 40)}]
        return _done(kind, "run", title, intensity, tr("{warm} min easy · {core} · {cool} min easy.", warm=warm, core=core, cool=cool), blocks, self.e)

    def trial(self) -> Session:
        p = self.p["P5"]
        return self._around(tr("5 km test run"), tr("5 km as fast as you can keep up evenly, on a flat route. Begin with about {p}/km and use the last kilometre to give everything. "
                                                   "It shows how fit you are today, and your paces follow", p=pace(p)), [{"r": "work", "m": 5000, "p": near(p)}])

    def trial10(self, easy: float) -> Session:
        """On the day of the long run, so it takes its place. easy = minutes before and after it together."""
        p, warm = self.p["P10"], 5 * round(easy * .55 / 5)
        return self._around(tr("10 km test run"), tr("10 km as fast as you can keep up evenly, on a flat route, better still in a real 10 km race. Eat, warm up and dress as on race day. "
                                                    "Begin with about {p}/km and get faster only after 7 km. It shows if your goal still fits, and your paces follow", p=pace(p)),
                            [{"r": "work", "m": 10000, "p": near(p)}], "long", warm=max(10, warm), cool=max(10, 5 * round((easy - warm) / 5)))

    def brisk(self, work: float) -> Session:
        """First faster minutes for beginners, by feel."""
        n = max(4, min(10, round(work)))
        return self._around(tr("Run with brisk minutes"), tr("{n}×1 min brisk, 2 min very easy or walking in between. Brisk means: only short sentences, no sprint", n=n),
                            [{"n": n, "of": [{"r": "work", "t": 1}, {"r": "rest", "t": 2}]}], intensity="moderate", warm=10, cool=5)

    def hills(self, work: float) -> Session:
        n = max(5, min(12, round(work)))
        return self._around(tr("Hill repeats"), tr("{n}×60 s strong uphill, walk or jog back down. No hill nearby? A bridge or a treadmill at 5 % works, too", n=n),
                            [{"n": n, "of": [{"r": "work", "t": 1}, {"r": "rest", "t": 2}]}])

    def threshold(self, work: float, style: int) -> Session:
        t, how = self.p["T"], tr("comfortably hard, short sentences are possible")
        if style % 3 == 2 and work >= 15:
            m = 5 * round(work * .85 / 5)
            return self._around(tr("Tempo run"), tr("{m} min without a break at {p}/km ({how})", m=m, p=pace(t), how=how), [{"r": "work", "t": m, "p": near(t)}])
        n, m = reps(work, (4, 5, 6, 8) if style % 3 == 0 else (8, 10, 12, 15), most=8)
        rest = 1 if m <= 5 else 2 if m <= 10 else 3
        return self._around(tr("Threshold intervals"), tr("{n}×{m} min at {p}/km ({how}), {rest} min jog", n=n, m=m, p=pace(t), how=how, rest=rest),
                            [{"n": n, "of": [{"r": "work", "t": m, "p": near(t)}, {"r": "rest", "t": rest}]}])

    def vo2(self, work: float, style: int) -> Session:
        i, title = self.p["I"], tr("VO₂max intervals")
        if style % 3 == 1:
            n, m = reps(work * 60 / i * 1000, (600, 800, 1000, 1200), 4, 10)
            rest = 2 if m <= 800 else 3
            return self._around(title, tr("{n}×{m} m at {p}/km (hard, single words only), {rest} min jog", n=n, m=m, p=pace(i), rest=rest),
                                [{"n": n, "of": [{"r": "work", "m": m, "p": near(i)}, {"r": "rest", "t": rest}]}])
        n, m = reps(work, (2, 3) if style % 3 == 0 else (3, 4, 5), 4, 10)
        rest = 2 if m <= 3 else 3
        return self._around(title, tr("{n}×{m} min at {p}/km (hard, single words only), {rest} min jog", n=n, m=m, p=pace(i), rest=rest),
                            [{"n": n, "of": [{"r": "work", "t": m, "p": near(i)}, {"r": "rest", "t": rest}]}])

    def race_pace(self, work_km: float, race: float, style: int, title: str | None = None) -> Session:
        rp = self.p["RP"]
        if race < 8:
            n, m = reps(work_km * 1000, ((400, 500), (800, 1000), (600,))[style % 3], 4, 12)
            rest = 1 if m <= 600 else 2
        elif race < 15:
            n, m = reps_near(work_km * 1000, ((1000,), (2000,), (1500,))[style % 3], (1000, 1500, 2000), 2, 8)
            rest = 2
        else:
            sizes = ((2000,), (3000,), (4000, 5000))[style % 3] if race < 30 else ((3000,), (5000,), (4000, 6000))[style % 3]
            n, m = reps_near(work_km * 1000, sizes, (1000, 2000, 3000, 4000, 5000, 6000), 1 if style % 3 == 2 else 2, 6)
            rest = 2 if race < 30 else 3
        what = f"{m // 1000} km" if m % 1000 == 0 else f"{m} m"
        core = (tr("{n}×{what} at race pace ({p}/km), {rest} min jog", n=n, what=what, p=pace(rp), rest=rest) if n > 1
                else tr("{what} without a break at race pace ({p}/km)", what=what, p=pace(rp)))
        work = [{"n": n, "of": [{"r": "work", "m": m, "p": near(rp)}, {"r": "rest", "t": rest}]}] if n > 1 else [{"r": "work", "m": m, "p": near(rp)}]
        return self._around(title or tr("Race pace intervals"), core, work)

    def opener(self, race: float) -> Session:
        rp = self.p["RP"]
        if self.plain:
            return self._around(tr("Short run to stay loose"), tr("{n}×1 min brisk, 2 min very easy in between", n=3),
                                [{"n": 3, "of": [{"r": "work", "t": 1}, {"r": "rest", "t": 2}]}], "opener", "easy", 8, 5)
        if race < 15:
            return self._around(tr("Sharpener"), tr("{n}×{m} m at race pace ({p}/km), {rest} min jog", n=5, m=400, p=pace(rp), rest=2),
                                [{"n": 5, "of": [{"r": "work", "m": 400, "p": near(rp)}, {"r": "rest", "t": 2}]}], "opener", "moderate")
        return self._around(tr("Short opener"), tr("{n}×1 km at race pace ({p}/km), 2 min jog", n=3, p=pace(rp)),
                            [{"n": 3, "of": [{"r": "work", "m": 1000, "p": near(rp)}, {"r": "rest", "t": 2}]}], "opener", "moderate")

    def shakeout(self) -> Session:
        s = Runner(self.p, self.plain, 60).easy(20, 3)
        return {**s, "title": tr("Loosen up for the race"), "text": tr("15 min very easy with 3 short strides, that is all. Then put your feet up.")}


# ---------- cycling ----------

class Rider:
    """Builds rides. sure = the FTP is measured and not only guessed."""

    def __init__(self, ftp: int | None, sure: bool, kmh: float) -> None:
        self.ftp, self.sure, self.kmh = ftp, sure, kmh

    def _w(self, lo: float, hi: float) -> dict[str, Any]:
        return {"w": (round(self.ftp * lo), round(self.ftp * hi))} if self.ftp else {}

    def _how(self, lo: float, hi: float, feel: str) -> str:
        """How hard: by feel, and in watts if they are known."""
        if not self.ftp:
            return feel
        a, b = round(self.ftp * lo), round(self.ftp * hi)
        return tr("{feel}, {a}–{b} W", feel=feel, a=a, b=b) if self.sure else tr("{feel}, roughly {a}–{b} W", feel=feel, a=a, b=b)

    def _out(self, kind: str, title: str, intensity: str, text: str, blocks: list) -> Session:
        return _done(kind, "bike", title, intensity, text, blocks, 0, self.kmh)

    def easy(self, minutes: float, skill: int = 0) -> Session:
        text = tr("easy and even ({how}), light gears, 85–95 turns per minute.", how=self._how(.56, .75, tr("you can talk all the time")))
        extra = ["", tr(" Practise on the way: ride one-handed, look back without swerving, brake hard once from speed."),
                 tr(" Practise on the way: eat and drink while riding, with either hand."),
                 tr(" Practise on the way: brake before the corner, then look through it.")][skill % 4]
        return self._out("endurance", tr("Easy ride"), "easy", text + extra, [{"r": "easy", "t": minutes, **self._w(.56, .75)}])

    def long(self, minutes: float, climb: float = 0, group: bool = False, race: bool = False) -> Session:
        text = tr("even and easy ({how}).", how=self._how(.56, .75, tr("you can talk all the time")))
        if minutes >= 75:
            text += tr(" Eat and drink something every 20–30 min.")
        blocks: list[dict[str, Any]] = [{"r": "easy", "t": minutes, **self._w(.56, .75)}]
        title, intensity = tr("Long bike ride"), "moderate"
        if race and minutes >= 90:
            n = 3 if minutes >= 150 else 2
            text += tr(" In the middle {n}×20 min at the effort you plan for the race ({how}).", n=n, how=self._how(.72, .82, tr("firm, but you could keep it up for hours")))
            blocks = [{"r": "easy", "t": minutes - n * 30, **self._w(.56, .75)},
                      {"n": n, "of": [{"r": "work", "t": 20, **self._w(.72, .82)}, {"r": "easy", "t": 10, **self._w(.56, .7)}]}]
            title, intensity = tr("Long ride, dress rehearsal"), "hard"
        if climb >= 200:
            text += tr(" Look for hills, about {m} m of climbing in total. Uphill stay seated and in a light gear.", m=50 * round(climb / 50))
        if group:
            text += tr(" Ride with a group if you can: hold a wheel, take turns at the front, point out obstacles.")
        return self._out("long", title, intensity, text, blocks)

    def _around(self, title: str, core: str, work: list, warm: int = 15, cool: int = 10, kind: str = "quality", intensity: str = "hard") -> Session:
        blocks = [{"r": "warm", "t": warm, **self._w(.45, .65)}, *work, {"r": "cool", "t": cool, **self._w(.4, .6)}]
        return self._out(kind, title, intensity, tr("{warm} min easy · {core} · {cool} min easy.", warm=warm, core=core, cool=cool), blocks)

    def _reps(self, title: str, n: int, m: float, rest: float, lo: float, hi: float, feel: str, more: str = "", **kw: Any) -> Session:
        core = tr("{n}×{m} min {how}, {rest} min easy in between", n=n, m=m, how=self._how(lo, hi, feel), rest=rest) + more
        return self._around(title, core, [{"n": n, "of": [{"r": "work", "t": m, **self._w(lo, hi)}, {"r": "rest", "t": rest, **self._w(.4, .55)}]}], **kw)

    def test(self) -> Session:
        return self._around(tr("20-minute test"), tr("5 min brisk, 5 min easy, then 20 min as hard as you can keep up evenly. Your average watts tell the app your real level, "
                                                       "and all watts in this plan adjust to it"),
                            [{"r": "work", "t": 5, **self._w(.9, 1.0)}, {"r": "rest", "t": 5}, {"r": "work", "t": 20}])

    def sweetspot(self, work: float, style: int) -> Session:
        n, m = reps(work, (8, 10, 12) if style % 2 else (12, 15, 20), most=5)
        return self._reps(tr("Sweet spot"), n, m, 4 if m < 15 else 5, .86, .93, tr("firm, you can only say short sentences"))

    def threshold(self, work: float, style: int) -> Session:
        n, m = reps(work, (6, 8) if style % 2 else (8, 10, 12, 15), most=6)
        return self._reps(tr("Threshold"), n, m, 4, .94, 1.02, tr("hard, only a few words"))

    def climbs(self, work: float) -> Session:
        n, m = reps(work, (5, 6, 8, 10), 3, 6)
        return self._reps(tr("Climbs"), n, m, 4, .88, 1.0, tr("uphill, firm and even"),
                          tr(". No hills? Then on the trainer or into the wind in a big gear, 60–70 turns per minute"))

    def vo2(self, work: float, style: int) -> Session:
        n, m = reps(work, (2, 3) if style % 2 else (3, 4, 5), 4, 8)
        return self._reps(tr("VO₂max intervals (bike)"), n, m, m, 1.06, 1.18, tr("very hard, no talking"))

    def surges(self, work: float) -> Session:
        n = max(6, min(15, round(work * 1.5)))
        return self._around(tr("Surges as in a group"), tr("{n}×40 s hard ({how}), 80 s easy in between, as if you had to close a gap", n=n,
                                                             how=self._how(1.1, 1.3, tr("very hard, no talking"))),
                            [{"n": n, "of": [{"r": "work", "t": 2 / 3, **self._w(1.1, 1.3)}, {"r": "rest", "t": 4 / 3, **self._w(.45, .6)}]}])

    def opener(self, minutes: float = 45) -> Session:
        return self._reps(tr("Short opener (bike)"), 4, 1, 3, .95, 1.1, tr("brisk"), warm=max(10, round(minutes - 26)), cool=10, kind="opener", intensity="moderate")

    def brick(self, minutes: float, run: float, runner: Runner, hard: bool) -> Session:
        km, ride = run * 60 / runner.e, round(minutes)
        text = (tr("{a} min easy on the bike, the last 20 min at race effort ({how}).", a=ride, how=self._how(.75, .85, tr("firm, but in control"))) if hard
                else tr("{a} min easy on the bike.", a=ride))
        text += tr(" Then change your shoes and run {b} min right away, easy at first. Heavy legs are normal, that is what you practise. Lay everything out beforehand.", b=round(run))
        mins = minutes + run + 3
        return {"kind": "brick", "sport": "bike", "title": tr("Brick: bike, then run"), "intensity": "hard" if hard else "moderate", "text": text, "blocks": None,
                "min": mins, "km": minutes / 60 * self.kmh, "run_min": run, "dur": length(mins),
                "dist": f"~{round(minutes / 60 * self.kmh)} km + " + num(max(.5, round(km * 2) / 2)) + " km"}


# ---------- swimming ----------

def swim(metres: float, per100: float, focus: str, longest: float, race_m: float = 0) -> Session:
    """focus: technique | endurance | speed | race. `longest` = metres somebody can swim without a break."""
    total = max(400, 100 * round(metres / 100))
    if longest < 200:                                               # still learning to swim longer
        size = 25 if longest < 50 else 50
        n = max(6, round((total - 300) / size))
        text = tr("100 m easy, any stroke · 4×25 m kicking with a board · {n}×{size} m crawl, 30 s rest, breathe out under water · 100 m easy. Three or four lessons "
                  "with a coach help more than any plan now.", n=n, size=size)
        title = tr("Swimming: learn the crawl")
    elif focus == "technique" and total >= 700:
        text = tr("200 m easy · 6×50 m technique, 20 s rest (in turn: one arm only, touch the front hand before the next pull, fists closed) · {n}×100 m easy and long, 15 s rest.",
                  n=round((total - 500) / 100))
        title = tr("Swimming: technique")
    elif focus == "speed" and total >= 900:
        n, size = reps(total - 500, (50, 100), 4, 25)
        text = tr("200 m easy · 4×50 m getting faster · {n}×{size} m brisk (around {p} per 100 m), {rest} s rest, the last one as fast as the first · 100 m easy.",
                  n=n, size=size, p=pace(per100 * .93), rest=15 if size == 50 else 20)
        title = tr("Swimming: brisk intervals")
    elif focus == "race" and total >= 700:
        size = max(200, 50 * round(min(race_m or total, total - 300, max(longest * 1.15, 200)) / 50))
        text = tr("200 m easy · {size} m without a break at an even pace, look forward every 10 strokes as in open water · 100 m easy.", size=size)
        title = tr("Swimming: far in one go")
    else:
        size = min((x for x in (100, 200, 300, 400, 500) if x >= min(longest * .4, 500)), default=500)
        size = size if total - 300 >= 2 * size else 100
        n = max(1, round((total - 300) / size))
        text = tr("200 m easy · {n}×{size} m steady (around {p} per 100 m), {rest} s rest · 100 m easy.", n=n, size=size, p=pace(per100), rest=20 if size <= 200 else 30)
        title = tr("Swimming: endurance")
    mins = total / 100 * per100 / 60 * 1.08
    return {"kind": "easy", "sport": "swim", "title": title, "intensity": "moderate" if focus in ("speed", "race") else "easy", "text": text, "blocks": None,
            "min": mins, "km": total / 1000, "dur": length(mins), "dist": f"{total} m"}


# ---------- watch ----------

def watch_steps(blocks: list[dict[str, Any]]) -> list:
    """The same session as steps for a Garmin watch."""
    from garminconnect.workout import create_cooldown_step, create_interval_step, create_recovery_step, create_repeat_group, create_warmup_step
    make = {"warm": create_warmup_step, "cool": create_cooldown_step, "rest": create_recovery_step, "walk": create_recovery_step}

    def build(items: list[dict[str, Any]]) -> list:
        out = []
        for i, b in enumerate(items, 1):
            if "of" in b:
                out.append(create_repeat_group(b["n"], build(b["of"]), i))
                continue
            step = make.get(b["r"], create_interval_step)(round(b.get("t", 1) * 60), i)
            if "m" in b:
                step.endCondition = {"conditionTypeId": 3, "conditionTypeKey": "distance", "displayOrder": 3, "displayable": True}
                step.endConditionValue = round(b["m"])
            if b.get("p"):
                step.targetType = {"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 1}
                step.targetValueOne, step.targetValueTwo = round(1000 / b["p"][1], 3), round(1000 / b["p"][0], 3)
            if b.get("w"):
                step.targetType = {"workoutTargetTypeId": 2, "workoutTargetTypeKey": "power.zone", "displayOrder": 1}
                step.targetValueOne, step.targetValueTwo = b["w"]
            out.append(step)
        return out

    return build(blocks)
