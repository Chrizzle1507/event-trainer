"""Plans built around a person: runners, cyclists and triathletes from the first kilometres to a fast marathon.

Used for every event that has a `profile` in its config (the answers given when the plan was made). Three ideas:

1. The race says where the training has to go, the last weeks say where it starts. In between the load grows by
   about 10 % a week at most, every third or fourth week is clearly shorter.
2. Every coming week is calculated from what was really done before it. After a break the plan goes back a bit and
   climbs again, instead of carrying on as if nothing had happened.
3. Hard sessions have to be earned. Their dose follows the size of the week, so nobody gets the program of
   somebody who trains twice as much.
"""
from __future__ import annotations

import collections
import datetime as dt
import functools
import json
import math
import statistics
from typing import Any, Callable

from . import analytics, db, library, recovery, trend
from .athlete import WEEK, Athlete, monday, pace_at, power, sessions
from .i18n import tr
from .library import Rider, Runner, Session

# swim (m), bike (km), run (km). The run names the distance, as everywhere in the app.
TRI = {5.0: (750, 20), 10.0: (1500, 40), 21.1: (1900, 90), 42.2: (3800, 180)}
REST = ("rest", "run", tr("Rest day / mobility"), "easy")
# (vdot below, gain per good week, most in one plan): beginners get faster much quicker than somebody close to their limit
GAIN = [(32, .009, .15), (40, .006, .10), (48, .0042, .075), (56, .003, .05), (99, .0018, .03)]
ORDER = {"long": 0, "brick": 1, "quality": 2}


def smart(goal: dict[str, Any] | None) -> bool:
    return bool(((goal or {}).get("config") or {}).get("profile"))


def tri_legs(run_km: float) -> tuple[float, float]:
    return TRI.get(round(run_km, 1), (min(3800, run_km * 120), run_km * 4))


# ---------- paces ----------

def predict(me: Athlete, km: float, vdot: float, longest: float, weekly: float) -> float:
    """Race time in seconds with this fitness, this longest run and these weekly kilometres."""
    time = analytics.vdot_race_time(vdot, km)
    if km >= 15:
        return time * analytics._durability(km, longest, weekly_km=weekly)
    return time * (1 + .15 * max(0.0, 1 - longest / (.8 * km)))


def paces(me: Athlete, goal: dict[str, Any], gain: float = 0.0, live: bool = False, fit: dict[str, Any] | None = None) -> dict[str, Any]:
    """Training paces in s/km. Race pace is the pace of your goal, but never much faster than what you can run
    today: training at a wish makes nobody fast, it only makes them tired. They follow the
    form of today, see trend.py. gain = how much fitter somebody should be in a later week. live = also if the paces are held."""
    fit = fit or me.fitness()
    v, seen = fit["vdot"], trend.easy_now(me.easy_pace())
    if (hold := db.get_setting("pace_hold")) and not live and fit["source"] != "guess":
        v, seen = hold["vdot"], hold["easy"] or seen
    v, seen = v * (1 + gain), seen and seen / (1 + gain)
    race = (goal.get("target_km") or 10.0) if goal.get("sport") in ("run", "tri") else 10.0
    if fit["source"] == "race":
        easy = (pace_at(v, .72), pace_at(v, .62))
        if seen and seen > easy[1]:
            easy = (easy[1] * .97, min(seen, easy[1] * 1.1))
    elif seen:
        easy = (seen * .96, seen * 1.04)                        # around the usual pace, otherwise the runs would get slower every week
    else:
        easy = (pace_at(v, .72), pace_at(v, .6))
    easy = (max(easy[0], pace_at(v, .87) * 1.05), max(easy[1], pace_at(v, .87) * 1.12))      # long breaks slow the fast end first
    want = goal["goal_time_s"] / race if goal.get("goal_time_s") and goal.get("sport") == "run" else None
    can = analytics.vdot_race_time(v, race) / race
    if race >= 15:
        can *= analytics._durability(race, race * .7, weekly_km=race * 1.25)
    if fit["source"] != "race":
        can *= 1.03
    rp = max(want, can * .945) if want else can * (1.05 if goal.get("sport") == "tri" else 1)
    rp = max(rp, pace_at(v, .965) * (1.02 if race >= 8 else .985))
    if goal.get("sport") == "run":                              # a goal far below what you can do does not slow the training down
        rp = min(rp, can * 1.05, max(easy[1], can))
    return {"easy": easy, "T": pace_at(v, .87), "I": pace_at(v, .965), "RP": rp, "want": want, "can": can, "capped": bool(want and want < can * .945 and rp - want >= 1.5),
            "vdot": v, "source": fit["source"], "loss": fit["loss"], "P10": analytics.vdot_race_time(v, 10) / 10, "P5": analytics.vdot_race_time(v, 5) / 5,
            "HM": analytics.vdot_race_time(v, 21.0975) / 21.0975, "MP": analytics.vdot_race_time(v, 42.195) / 42.195}


def old_paces(goal: dict[str, Any], live: bool = False) -> dict[str, Any]:
    """The same paces in the form the rest of the app uses."""
    p, f = paces(_me(goal), goal, live=live), analytics._fmt_pace
    e = sum(p["easy"]) / 2
    return {"interval": f(p["I"]), "tempo_lo": f(p["P10"]), "tempo_hi": f(p["T"]), "easy_lo": f(p["easy"][0]), "easy_hi": f(p["easy"][1]), "easy_min_per_km": e / 60,
            "I": f(p["I"]), "T": f(p["T"]), "MP": f(p["RP"] if (goal.get("target_km") or 0) >= 30 else p["MP"]), "E": f(e), "P10": f(p["P10"]), "P7": f((p["P5"] + p["P10"]) / 2),
            "F": f(p["I"] * .96), "RP": f(p["RP"]), "e_min": e / 60, "guess": p["source"] == "guess"}


def _me(goal: dict[str, Any]) -> Athlete:
    cfg = goal.get("config") or {}
    return Athlete(cfg.get("profile"), _start(cfg))


def _start(cfg: dict[str, Any]) -> dt.date:
    made = (cfg.get("profile") or {}).get("created") or cfg.get("plan_start") or dt.date.today().isoformat()
    return monday(dt.date.fromisoformat(made))


# ---------- how much ----------

STEP = {"run": 12.0, "bike": 30.0, "swim": 200.0}                 # a small week may grow by this much, even if that is more than 10 %
FLOOR = {"run": 60.0, "bike": 80.0, "swim": 900.0}                # the first week of somebody who starts from nothing
SHARE = {1: 1.0, 2: .62, 3: .5, 4: .42, 5: .36, 6: .32, 7: .3}    # of the week that the longest session may take


def allowed(me: Athlete, sport: str, mon: dt.date) -> float:
    """The most that makes sense in this week after what was done before it."""
    now, usual = me.level(sport, mon), max(me.usual(sport, mon), .9 * me.usual(sport, me.start))
    off, back = me.off(sport, mon)
    careful = me.profile.get("slow") or me.profile.get("hurt")
    if off >= 2 and back == 0:
        return max(now if off < 3 else 0, usual * (.65 if off < 4 else .5 if off < 8 else .35 if off < 16 else .25), FLOOR[sport])
    known = now < usual * .85                                   # the body has done that before, it comes back faster
    factor, step = 1.22 if known else 1.1, STEP[sport] * (1.5 if known or now < 2 * FLOOR[sport] else 1)
    if careful:
        factor, step = 1 + (factor - 1) * .75, step * .75
    return max(now * factor, now + step, FLOOR[sport])


def allowed_long(me: Athlete, sport: str, mon: dt.date) -> float:
    known, (off, back) = me.longest(sport, mon), me.off(sport, mon)
    before = max((me.week(sport, mon - i * WEEK)[1] for i in range(6, 22)), default=0)
    least = {"run": 25.0, "bike": 50.0, "swim": 500.0}[sport]
    if off >= 2 and back == 0:
        return max(before * (.6 if off < 4 else .5 if off < 10 else .4), least)
    step = {"run": 8.0 if known < 60 else 10.0, "bike": 20.0, "swim": 200.0}[sport]
    return max(known * (1.12 if sport == "run" else 1.15), known + step, least)


def rest_weeks(off: int) -> int:
    """Weeks without hard sessions after so many weeks off."""
    return 0 if off < 2 else 1 if off < 4 else 2 if off < 8 else 3


def _taper(sport: str, km: float) -> int:
    """Shorter weeks before the race week."""
    if sport == "tri":
        return 2 if km >= 30 else 1 if km >= 8 else 0
    if sport == "bike":
        return 1 if km >= 80 else 0
    return 2 if km >= 30 else 1 if km >= 15 else 0


def _peaks(goal: dict[str, Any], me: Athlete, p: dict[str, Any], prof: dict[str, Any]) -> dict[str, float]:
    """Longest session before the race, per sport: minutes, metres in the water."""
    sport, km, e = goal["sport"], goal.get("target_km") or 10.0, sum(p["easy"]) / 2 / 60
    if sport == "bike":
        hours = ride_hours(me, km, prof.get("climb") or 0)
        return {"bike": min(330.0, max(75.0, hours * 60 * (1.25 if hours < 1.5 else 1.05 if hours < 2.5 else .88)))}
    if sport == "tri":
        i = 0 if km < 8 else 1 if km < 15 else 2 if km < 30 else 3
        ride = ride_hours(me, tri_legs(km)[1], prof.get("climb") or 0) * 60
        return {"run": (50.0, 75.0, 120.0, 165.0)[i], "bike": min(330.0, max(75.0, ride * (1.4, 1.25, .95, .85)[i])), "swim": (1600.0, 2300.0, 3000.0, 3800.0)[i]}
    time = p["can"] * km / 60
    if km < 8:
        long = min(70.0, max(35.0, time * 1.5 if time > 30 else 60))
    elif km < 15:
        long = min(95.0, max(70.0, time * 1.1 if time > 60 else 80))
    elif km < 30:
        long = min(140.0, max(100.0, time * 1.2))
    elif km <= 45:
        long = min(185.0, max(150.0, time * .75, min(32 * e, 165)))
    else:
        long = min(270.0, max(180.0, time * .5))
    return {"run": long}


def ride_hours(me: Athlete, km: float, climb: float) -> float:
    """100 m of climbing cost about four minutes."""
    return km / me.ride_speed() + climb / 1500


# ---------- which day ----------

def day_caps(cfg: dict[str, Any]) -> tuple[int, ...]:
    """Minutes per weekday, 0 = no training."""
    days = (cfg.get("profile") or {}).get("days")
    if not days:
        return (75, 90, 75, 90, 75, 240, 240)
    return tuple(int(days.get(str(i)) or 0) for i in range(7))


@functools.lru_cache(maxsize=4096)
def _place(items: tuple, days: tuple, habit: tuple, sunday: tuple | None, long_day: int, gentle: bool) -> tuple:
    """Weekday for every item. items = ((sport, kind, fits per weekday), …), days = weekdays that are possible,
    habit = what the last week had on its days, because a steady rhythm is easier to live with."""
    usual, hard, n = dict(habit), ("long", "quality", "brick"), len(items)
    twin = [next((j for j in range(i) if items[j] == items[i]), None) for i in range(n)]       # equal items need no swapping

    def alone(wd: int, i: int) -> float:
        sport, kind, fits = items[i]
        score = -fits[wd]
        if habit:
            was = usual.get(wd)
            score += 1.6 if was == (sport, kind) else .8 if was and was[0] == sport else 0 if was else -1.2
        if kind == "long":
            score += 6 if wd == long_day else 4 if wd >= 5 else 0
        elif kind in ("quality", "brick"):
            score += 1.5 if wd in (1, 3) else .5 if wd == 2 else 0
        if wd == 0 and kind in hard and sunday and sunday[1] in hard:              # last Sunday was hard already
            score -= 14 if sunday[0] == sport else 5
        return score

    def after(x: tuple, y: tuple | None, same_week: bool) -> float:
        """x today and y tomorrow. A long session wants a free day behind it."""
        score = 0.0 if x[1] != "long" else 3 if not y else -1.5 if x[0] == y[0] == "run" else 0
        if not y:
            return score
        if not same_week:
            return score - (6 if x[1] in ("quality", "brick") and y[1] in hard else 0)
        if x[1] in hard and y[1] in hard:
            score -= 25 if x[0] == y[0] else 2 if x[1] == y[1] == "long" else 5
        if x[0] == y[0] and x[0] != "strength":
            score -= 7 if gentle and x[0] == "run" else 2.5
        if x[0] == "strength" and y[1] in hard:
            score -= 4
        if y[0] == "strength" and x[1] == "long":
            score -= 2
        return score

    @functools.lru_cache(maxsize=None)
    def go(wd: int, used: int, before: int, run: int, longest: int, first: int) -> tuple[float, tuple]:
        """Best (score, ((item, weekday), …)) for the days from wd on. before / first = item of yesterday / Monday, -1 = free."""
        if wd == 7:
            if used != (1 << n) - 1:
                return -1e9, ()
            return (after(items[before], items[first] if first >= 0 else None, False) if before >= 0 else 0.0) - max(0, longest - 3) * 1.2, ()
        best = (-1e9, ())
        if sum(1 for d in days if d > wd) >= n - used.bit_count():
            score, rest = go(wd + 1, used, -1, 0, longest, first)
            best = (score + (after(items[before], None, True) if before >= 0 else 0), rest)
        for i in range(n) if wd in days else ():
            if used >> i & 1 or (twin[i] is not None and not used >> twin[i] & 1):
                continue
            score, rest = go(wd + 1, used | 1 << i, i, run + 1, max(longest, run + 1), i if wd == 0 else first)
            score += alone(wd, i) + (after(items[before], items[i], True) if before >= 0 else 1 if items[i][1] == "long" else 0)
            if score > best[0]:
                best = (score, ((i, wd), *rest))
        return best

    found = dict(go(0, 0, -1, 0, 0, -1)[1])
    return tuple(found.get(i, d) for i, d in zip(range(n), days))


def _layout(items: list[dict[str, Any]], caps: tuple[int, ...], rest_days: int, long_day: int, gentle: bool,
            open_days: list[int], tight: bool = False, habit: dict[int, tuple] | None = None, sunday: tuple | None = None) -> tuple[dict[int, dict], dict[int, dict], list[dict]]:
    """(weekday → session, weekday → second session, what did not fit)"""
    days = [d for d in open_days if caps[d] > 0]
    room = min(len(days), 7 - rest_days)
    items = sorted(items, key=lambda x: (ORDER.get(x["kind"], 3), x["sport"] == "strength", x["sport"] == "swim", -x["min"]))
    second = [x for x in items if x.get("small")]
    items = [x for x in items if not x.get("small")]
    while len(items) > room:                                        # the least important ones share a day
        x = next((x for x in reversed(items) if x["sport"] in ("strength", "swim")), items[-1])
        items.remove(x)
        second.insert(0, x)
    fits = lambda x: tuple(round(max(0, x["min"] - c) / 10 + (30 if not c else 0)) for c in caps)
    where = _place(tuple((x["sport"], x["kind"], fits(x)) for x in items), tuple(days), tuple(sorted((habit or {}).items())), sunday, long_day, gentle) if items else ()
    main = dict(zip(where, items))
    extra: dict[int, dict] = {}
    left = []
    for x in second:
        def score(wd: int) -> float:
            m = main[wd]
            if m["sport"] == x["sport"] or wd in extra or (x["kind"] == "strength" and m["kind"] == "long"):
                return -99
            least = min(x["min"], 22) if x["sport"] == "swim" else x["min"]          # a swim can be cut short
            over = max(0, m["min"] + least - caps[wd] * 1.15) / 10
            if tight and over > 1:
                return -99
            near_same = sum(1 for d in (wd - 1, wd + 1) if d in main and main[d]["sport"] == x["sport"])
            big = x["sport"] == "strength" and not x.get("small")
            return -over - 2 * near_same - (3 if m["kind"] in ORDER and big else 0) - (1.5 if big and wd + 1 in main and main[wd + 1]["kind"] in ORDER else 0)
        pick = max(main, key=score, default=None)
        if pick is None or score(pick) < -4:
            left.append(x)
        else:
            extra[pick] = x
    return main, extra, left


# ---------- the season ----------

_cache: dict[str, Any] = {}


def season(goal: dict[str, Any]) -> dict[str, Any]:
    """{"weeks": [...], "phases", "notes"}: every week with its sessions, see _Season."""
    key = (str(db.DB_PATH), db.version(), dt.date.today().isoformat(), json.dumps(goal, sort_keys=True, default=str))
    if key not in _cache:
        if len(_cache) > 12:
            _cache.clear()
        _cache[key] = _Season(goal).build()
    return _cache[key]


class _Season:
    def __init__(self, goal: dict[str, Any]) -> None:
        self.goal, self.cfg = goal, goal.get("config") or {}
        self.prof = self.cfg.get("profile") or {}
        self.sport, self.km = goal["sport"], float(goal.get("target_km") or 10)
        self.race = dt.date.fromisoformat(goal["date"])
        self.start = _start(self.cfg)
        self.first = dt.date.fromisoformat(self.prof.get("created") or self.start.isoformat())
        self.me = Athlete(self.prof, self.start)
        self.fit = self.me.fitness()
        self.p = paces(self.me, goal, fit=self.fit)
        self.ftp, self.sure = power()
        self.caps = day_caps(self.cfg)
        want = {k: int(v or 0) for k, v in (self.cfg.get("sessions") or {}).items()}
        self.n = {s: want.get(s, 0) for s in ("run", "bike", "swim", "strength")}
        self.rest_days = max(1, min(5, int(self.cfg.get("rest_days") or 1)))
        # what changes from the build phase on: {"run": one or two easy runs more, "rest": -1 = a rest day less}
        change = self.cfg.get("build") or {}
        self.more = max(0, min(2, int(change.get("run") or 0), 7 - self.n["run"])) if self.sport == "run" else 0
        self.usual_week = (self.n, self.rest_days)
        self.build_week = ({**self.n, "run": self.n["run"] + self.more}, max(1, self.rest_days + max(-1, min(0, int(change.get("rest") or 0)))) if self.sport == "run" else self.rest_days)
        self.long_day = int(self.cfg.get("long_day", 6))
        self.timed = bool(goal.get("goal_time_s")) and self.prof.get("goal") != "finish"
        self.total = max(1, (self.race - self.start).days // 7 + 1)
        self.taper = min(_taper(self.sport, self.km), max(0, self.total - 3))
        self.build_n = self.total - 1 - self.taper                  # weeks before the taper
        self.peak = _peaks(goal, self.me, self.p, self.prof)
        self.base, self.long0, self.top = {}, {}, {}
        # a usual week before a break or a lazy month. Beginners get to a small regular week first, too
        self.normal = {s: max(self.me.usual(s, self.start), 1.8 * FLOOR[s]) for s in ("run", "bike", "swim")}
        self.habit: dict[int, tuple] = {}
        self.long_easy: dict[dt.date, float] = {}                   # Monday → minutes the long run of that week would take at an easy pace
        self.sunday: tuple | None = None
        roof = max(self.caps)
        for s in ("run", "bike", "swim"):
            if not self.n[s]:
                continue
            self.base[s], self.long0[s] = allowed(self.me, s, self.start) / (1.1 if self.me.level(s, self.start) else 1), self.me.longest(s, self.start)
            if s in self.peak:
                if s != "swim":
                    self.peak[s] = min(self.peak[s], roof)
                need = self.peak[s] / SHARE[min(7, self.n[s])] if s != "swim" else self.peak[s] * self.n[s] * .9
                far = 1 + .04 * max(0, min(self.build_n, 40) - 16)        # more weeks, more growth
                self.top[s] = max(self.base[s] * 1.15, min(need, max(self.base[s] * 2.6, self.normal[s] * 1.5, FLOOR[s] * 3.4) * far))
            else:                                                   # company for the main sport
                self.top[s] = max(self.base[s], 45.0 * self.n[s] if s == "bike" else 1000.0 * self.n[s])
        if self.sport == "tri":                                     # enough for the distance, not three plans on top of each other
            in_min = lambda s, x: x if s != "swim" else x * self.me.swim_pace() / 6000
            hours = sum(in_min(s, x) for s, x in self.top.items()) / 60
            roof_h = max((5.0 if self.km < 8 else 6.5 if self.km < 15 else 10.0 if self.km < 30 else 13.0) + (1 if self.timed else 0), sum(in_min(s, x) for s, x in self.base.items()) / 60 * 1.1)
            need = dict(zip(("run", "bike", "swim"), ((35, 50, 900), (60, 90, 1600), (90, 170, 2000), (130, 260, 3000))[0 if self.km < 8 else 1 if self.km < 15 else 2 if self.km < 30 else 3]))
            for s in self.top:
                if hours > roof_h:
                    self.top[s] = max(self.base[s], self.top[s] * roof_h / hours, min(self.top[s], need[s] * 1.05 / SHARE[min(7, self.n[s])]))
        self.tops = (self.top, {**self.top, "run": self.top["run"] + 45 * self.more} if self.more and "run" in self.top else self.top)     # a short run more
        # how long somebody can run without a walking break
        told = self.prof.get("nonstop")
        self.nonstop0 = float(told if told is not None else self.me.longest("run", self.start) or 0)
        self.short = self.short_run()
        self.others = [e for e in db.get_events() if e["id"] != goal.get("id") and self.start <= dt.date.fromisoformat(e["date"]) < self.race]

    # ----- the frame -----

    def phase(self, i: int) -> str:
        if i >= self.build_n:
            return "Taper"
        peak = 2 if self.build_n >= 8 else 1 if self.build_n >= 4 else 0
        if i >= self.build_n - peak:
            return "Peak"
        return "Base" if i < round((self.build_n - peak) * .45) else "Build"

    def more_now(self, i: int) -> bool:
        """The weeks with the bigger set-up. The taper goes back to the usual one, it is there to get fresh."""
        return self.build_week != self.usual_week and self.phase(i) in ("Build", "Peak")

    def easier(self, i: int) -> bool:
        every = 3 if self.prof.get("slow") else 4
        left = self.build_n - i                                     # 1 = last week before the taper
        return 2 <= i < self.build_n and left % every == 0

    def frac(self, i: int) -> float:
        """How far the way from today to the hardest week is. The real build-up takes at most 20 weeks, a longer time before
        it goes into the base, slowly up to a good third of the way."""
        ramp, before = min(self.build_n, 20), max(0, self.build_n - 20)
        first = .35 * min(1.0, before / 12)
        if i < before:
            return first * i / before
        return max(0.0, min(1.0, first + (1 - first) * (i - before) / max(1, ramp - 1)))

    def gain(self, i: int) -> float:
        """How much fitter than today somebody should be in week i, so the paces of the plan lead towards the race. It is as
        much as the goal needs, but never more than what is usual. When the week comes, the real form takes over. Easy runs
        stay at the pace of today, there is no reason to hurry them."""
        now = (self.me.now - self.start).days // 7
        good = lambda first, last: sum(1 for k in range(max(0, first), last) if k < self.build_n and not self.easier(k))
        rate, most = next(g[1:] for g in GAIN if self.p["vdot"] < g[0])
        need = self.p["can"] / self.p["want"] - 1 if self.p["want"] else 0
        step = max(.5 * rate, min(rate, need / max(1, good(now, self.build_n))))
        return min(most, step * good(now, i)) if i > now else 0.0

    def trial(self, i: int, load: float) -> bool:
        """A hard 5 km run on your own in every second recovery week. Nothing shows the form better, and it is good practice."""
        mon = self.start + i * WEEK
        near = any(abs((dt.date.fromisoformat(e["date"]) - mon).days) <= 24 for e in self.others)
        return self.easier(i) and (self.build_n - i) % 8 == 4 and load >= 90 and self.sport == "run" and not near and not self.prof.get("slow") and not self.prof.get("hurt")

    def breather(self, i: int, long: float, run: Runner) -> float | None:
        """Before a marathon nobody runs 30 km or two and a half hours on three weekends in a row. The middle one of the three
        weeks between two easier ones gets shorter, so the last one keeps its length. And whenever two were that long, planned
        or really run, the next one is shorter, too."""
        big = min(150.0, 30 * run.e / 60) - 1
        if self.sport != "run" or self.km < 30 or long < big:
            return None

        def was_big(k: int) -> bool:
            mon = self.start + k * WEEK
            ran = self.me.week("run", mon)[1]                       # race pace takes fewer minutes for the same km
            return max(ran / .95 if mon < self.me.now else ran, self.long_easy.get(mon, 0)) >= big
        middle = (self.build_n - i) % 4 == 2 and not self.prof.get("slow")
        return min(.78 * long, big - 10) if was_big(i - 1) and (middle or was_big(i - 2)) else None

    def trial10(self, i: int, long: float, run: Runner) -> float:
        """Easy minutes around a 10 km test, 0 = no such test. Before a half marathon or marathon the last test is longer and
        takes the place of the long run: about six weeks before a marathon, five before a half. Only for people whose long run is
        that long anyway, for all others it stays at 5 km."""
        hard = run.p["P10"] / 6
        if self.build_n - i != 4 or self.km < 15 or hard > 62 or hard + 25 > min(max(long * 1.1, 75), self.caps[self.long_day] or 0):
            return 0.0
        return max(25.0, min(40.0, long * .9 - hard))

    def plain(self, mon: dt.date) -> bool:
        """New to running: texts without jargon, no hard sessions."""
        return self.me.usual("run", mon) < 90 and self.p["source"] != "race"

    def nonstop(self, i: int, mon: dt.date) -> float:
        off, back = self.me.off("run", mon)
        value = self.nonstop0 + 3 * sum(1 for k in range(i) if self.me.week("run", self.start + k * WEEK)[0] >= 40)
        if off >= 6:
            value = min(value, 20 + 12 * back)
        if self.prof.get("hurt") and i < 3:
            value = min(value, 20 + 10 * i)
        return value

    # ----- one week -----

    def build(self) -> dict[str, Any]:
        if self.race < dt.date.today():
            return {"error": tr("The event is over.")}
        weeks = [self.week(i) for i in range(self.total)]
        (self.n, self.rest_days), self.top = self.usual_week, self.tops[0]
        phases = {x.lower(): sum(1 for w in weeks if w["phase"] == x) for x in ("Base", "Build", "Peak", "Taper")}
        return {"weeks": weeks, "weeks_total": self.total, "phases": phases, "season": self}

    def week(self, i: int) -> dict[str, Any]:
        mon, phase, race_week = self.start + i * WEEK, self.phase(i), i == self.total - 1
        self.n, self.rest_days = self.build_week if self.more_now(i) else self.usual_week
        self.top = self.tops[self.more_now(i)]
        easy, soft, why = {}, False, []
        for s in self.base:
            off, back = self.me.off(s, mon)
            wait = rest_weeks(off) - back
            if wait > 0:
                easy[s] = (off, wait)
            elif i and mon == self.me.now and 12 <= (gap := self.me.pause(s)) < 60 and self.me.trained_weeks(s, mon, .5 * self.me.usual(s, mon)) >= 4:
                easy[s] = (round(gap / 7), 1)
            elif off == 1 and back == 0 and i:
                soft = True
        if self.prof.get("hurt") and i < 3 and "run" in self.base and "run" not in easy:
            easy["run"] = (0, 3 - i)
        rec = self.easier(i) and not easy
        load, long = {}, {}
        for s in self.base:
            f = self.frac(i)
            target = max(self.base[s] + (self.top[s] - self.base[s]) * f, min(self.normal[s] * .95, self.top[s]) if s in self.peak else 0)
            if s in self.peak and s not in easy:                    # never less than what the last weeks were like
                target = max(target, min(self.me.level(s, mon), self.top[s]))
            can = allowed(self.me, s, mon)
            goal_long = self.long0[s] + (self.peak[s] - self.long0[s]) * min(1.0, f * 1.12) if s in self.peak else 0
            if s in self.peak:                                      # at least the long session of a normal week
                goal_long = max(goal_long, min(self.peak[s], self.normal[s] * .95 * SHARE[min(7, self.n[s])]))
            load[s], long[s] = min(target, can), min(goal_long, allowed_long(self.me, s, mon))
            planned, done = (d.get(mon - WEEK, (0, 0))[0] for d in (self.me.planned[s], self.me.done[s]))
            if s == self.main() and can < target * .8 and i and not easy and mon == self.me.now and done < planned * .75 and not race_week:
                why.append(tr("This week is built on what you really did lately, so it is shorter than first planned. Nothing has to be caught up."))
            if rec:
                cut = .8 if s == "run" and self.plain(mon) else .7
                last = self.me.week(s, mon - WEEK)
                load[s], long[s] = min(load[s], last[0] or load[s]) * cut, min(long[s], last[1] or long[s]) * cut
            if soft and not rec:
                load[s] *= .85
            if phase == "Taper" and not race_week:
                last = self.total - 1 - i                           # weeks until the race week
                cut, cut_long = ((.72, .62) if last == 2 else (.52, .42)) if self.taper == 2 else (.62, .6)
                before = [self.me.week(s, mon - k * WEEK) for k in range(1, 5)]
                load[s], long[s] = min(load[s], max(x[0] for x in before) * cut), max(x[1] for x in before) * cut_long
        if self.taper == 0 and i == self.total - 2:                 # short races: only a slightly shorter week before
            load, long = {s: v * .85 for s, v in load.items()}, {s: v * .75 for s, v in long.items()}
        ctx = {"i": i, "mon": mon, "phase": phase, "rec": rec, "easy": easy, "soft": soft, "load": load, "long": long, "f": self.frac(i), "extra": self.more_now(i) and self.more}
        runner = self.runner = Runner({**paces(self.me, self.goal, self.gain(i), fit=self.fit), "easy": self.p["easy"]}, self.plain(mon), self.nonstop(i, mon))
        rider = Rider(self.ftp, self.sure, self.me.ride_speed())
        if race_week:
            main, extra, left = self.race_week(ctx, runner, rider), {}, []
        else:
            items = [x for make in (self.runs, self.rides, self.swims, self.strength) for x in make(ctx, runner, rider)]
            open_days = [d for d in range(7) if mon + dt.timedelta(days=d) >= self.first]
            if len(open_days) < 7:                                  # the plan begins in the middle of a week
                share, items = len(open_days) / 7, sorted(items, key=lambda x: ORDER.get(x["kind"], 3))
                items = [x for x in items if x["kind"] != "quality" or len(items) == 1][: max(1, math.ceil(len(items) * share - .2))]
            place = lambda: _layout(items, self.caps, self.rest_days, self.long_day, runner.plain or bool(easy), open_days, bool(self.prof.get("days")), self.habit, self.sunday)
            main, extra, left = place()
            for _ in range(8 if self.sport == "tri" else 0):        # no part of a triathlon may be crowded out by another one
                there = collections.Counter(x["sport"] for x in [*main.values(), *extra.values()])
                spare = [x for x in items if x["kind"] in ("easy", "endurance") and there[x["sport"]] > 1]
                if not spare or all(there[x["sport"]] for x in left if x["sport"] != "strength"):
                    break
                items.remove(max(spare, key=lambda x: there[x["sport"]]))
                main, extra, left = place()
            if len(open_days) == 7 and not rec:
                self.habit = {wd: (x["sport"], x["kind"]) for wd, x in main.items()}
            self.sunday = (main[6]["sport"], main[6]["kind"]) if 6 in main else None
        main, extra, race_note = self.around_races(mon, main, extra, runner)
        days: dict[int, Session] = {}
        seconds: dict[int, Session] = {}
        for where, out in ((main, days), (extra, seconds)):
            for wd, x in where.items():
                cap = self.caps[wd] if self.caps[wd] and not race_week else 999
                room = cap if where is main else cap * 1.15 - days[wd]["min"] if wd in days else cap
                if where is extra and self.prof.get("days") and room < 17:
                    left.append(x)
                    continue
                made = x["make"](min(x["min"], max(15, room)))
                if self.prof.get("days") and made["min"] > room * 1.12 + 3:     # does not fit into the minutes of that day
                    if where is extra:
                        left.append(x)
                        continue
                    if x["kind"] in ("quality", "brick"):
                        made = runner.easy(room, 0) if x["sport"] == "run" else rider.easy(room)
                out[wd] = made
        self.remember(mon, days, seconds)
        walks = any("min walking)" in str(x["text"]) for x in days.values() if x["sport"] == "run")
        why = self.reasons(ctx, walks, race_note) + why
        rows = {wd: (x["kind"], x["sport"], x["title"], x["intensity"]) for wd, x in days.items()}
        if race_week:
            rows[self.race.weekday()] = ("race", "multi" if self.sport == "tri" else self.sport, self.goal.get("name") or "", "hard")
        longest = next((x for x in days.values() if x["kind"] == "long" and x["sport"] == self.main()), None) or next((x for x in days.values() if x["kind"] == "long"), None)
        if longest and longest["sport"] == "run" and mon >= self.me.now:
            self.long_easy[mon] = longest["km"] * runner.e / 60
        return {"start": mon.isoformat(), "week": i + 1, "is_race_week": race_week, "recovery": rec, "note": "", "phase": phase, "scale": 1.0, "rel": self.frac(i),
                "long_km": round(longest["km"]) if longest else None, "long_sport": longest["sport"] if longest else self.main(), "long_min": round(longest["min"]) if longest else 0,
                "deload": rec, "week_no": i + 1, "total": self.total, "race_wd": self.race.weekday() if race_week else None,
                "runs": sum(1 for x in [*days.values(), *seconds.values()] if x["sport"] == "run"), "ramp_start": False, "ramp_week": None, "easy": list(easy), "why": why,
                "rows": {wd: rows.get(wd, REST) for wd in range(7)}, "days": days, "seconds": seconds, "left": [x["sport"] for x in left], "smart": True,
                "counts": {"sessions": dict(self.n), "rest_days": self.rest_days}}

    def main(self) -> str:
        return "bike" if self.sport == "tri" and self.n["bike"] else "run" if self.sport == "tri" else self.sport

    def remember(self, mon: dt.date, days: dict[int, Session], seconds: dict[int, Session]) -> None:
        """The weeks after this one are calculated from it."""
        sums: dict[str, list[float]] = {"run": [], "bike": [], "swim": []}
        for x in [*days.values(), *seconds.values()]:
            if x["sport"] == "swim":
                sums["swim"].append(x["km"] * 1000)
            elif x["kind"] == "brick":
                sums["bike"].append(x["min"] - x["run_min"] - 3)
                sums["run"].append(x["run_min"])
            elif x["sport"] in sums:
                sums[x["sport"]].append(x["min"])
        for s, xs in sums.items():
            self.me.planned[s][mon] = (sum(xs), max(xs, default=0.0))

    def reasons(self, ctx: dict[str, Any], walks: bool, race_note: str | None) -> list[str]:
        out, i = [], ctx["i"]
        back = {s: x for s, x in ctx["easy"].items() if s in self.peak or s == "run"}     # a pause of the sport next to it is no topic
        if back:
            s, (off, wait) = max(back.items(), key=lambda x: x[1][0])
            what = {"run": tr("running"), "bike": tr("cycling"), "swim": tr("swimming")}[s]
            if off:
                out.append(tr("{n} weeks without {sport} lie behind you, so it starts short and easy. Hard sessions come back once {wait} easy weeks went well.", n=off, sport=what, wait=wait)
                           if wait > 1 else tr("{n} weeks without {sport} lie behind you, so this week is still easy. Hard sessions come back next week.", n=off, sport=what))
            else:
                out.append(tr("You come back from an injury or illness, so the first three weeks stay easy. If something hurts, stop and have it looked at."))
        elif ctx["soft"]:
            out.append(tr("Last week was much shorter than planned. This one is a bit easier, nothing has to be caught up."))
        if ctx.get("breather"):
            out.append(tr("The long run is shorter this week on purpose. Three very long ones in a row would make you tired, not faster."))
        if self.more_now(i) and not (i and self.more_now(i - 1)):
            out.append(tr("From this week on you run {n} times a week, as you have set it. What is added is easy. Rest days a week: {r}.", n=self.n["run"], r=self.rest_days))
        if walks and i % 4 == 0:
            out.append(tr("Walking breaks let you stay out longer without overloading knees and tendons. They get shorter from month to month."))
        if race_note:
            out.append(race_note)
        return out

    # ----- running -----

    def runs(self, c: dict[str, Any], run: Runner, _: Rider) -> list[dict[str, Any]]:
        n, mon, i, phase = self.n["run"], c["mon"], c["i"], c["phase"]
        if not n:
            return []
        load, own = c["load"]["run"], self.sport in ("run", "tri")
        known = (self.prof.get("known") or {}).get("run") or {}
        have = known.get("n") if known.get("n") is not None else self.recent_runs()
        n = min(n, max(2, round(have or 0)) + 1 + i // 4)             # one run more every four weeks at most
        share_of = SHARE[min(7, n)] * (1.12 if self.km >= 30 and own else 1)      # a marathon needs the long run most
        if "run" in c["easy"]:
            n = min(n, max(2, self.n["run"] - 1))
        if not own:                                                 # running next to the bike stays easy
            return [self.item("run", "easy", min(60, max(20, load / n)), lambda m: run.easy(m)) for _k in range(n)]
        least = 15 if run.plain else 18
        fair = self.short if load >= 100 and phase != "Taper" and not (c["easy"] or c["soft"] or run.plain) else 0
        fair = max(least, fair * (.9 if c["rec"] else 1))            # an easy run that is worth putting the shoes on for
        if load / n < least - 1:
            n = max(min(2, n), int(load // least))
        steady = self.me.trained_weeks("run", mon, 60) >= 4 and load >= 80 and not c["easy"].get("run") and run.nonstop >= 35
        ready = self.me.trained_weeks("run", mon, 50) >= 3 and run.nonstop >= 22 and not c["easy"].get("run")
        load = max(load * .6, load - self.jog(c, run))              # the run after a ride counts, too
        part = min(.58 if n > 2 else 1, share_of * 1.08)
        if n > 2 and load:                                          # short weekdays: what does not fit there goes into the long run
            part = max(part, min(.58, 1 - sum(sorted(self.caps, reverse=True)[1:n]) / load))
            if self.km >= 30 and self.sport == "run":               # many short runs do not replace the long one before a marathon
                part = max(part, min(.55, 150 / load))
        long = min(c["long"]["run"], load * part) if n > 1 else min(c["long"]["run"], load)
        hard: list[Callable[[float], Session]] = []
        tri = self.sport == "tri"
        style, share, test, around = "easy", .25, False, 0.0
        if steady and not run.plain:
            two = n - (self.more if self.more_now(i) else 0) >= 4 and load >= 230 and phase in ("Build", "Peak") and self.timed and not (c["rec"] or c["soft"] or self.prof.get("slow") or tri)
            if not c["rec"] or load >= 150:
                hard = self.run_quality(c, run, 2 if two else 1, load)
            if n == 2 and not self.timed and i % 2:
                hard = []
            test = self.trial(i, load) and c["rec"]
            around = self.trial10(i, long, run) if test and n > 1 else 0
            if around:
                test, c["test"] = False, True
            elif test:
                hard = [lambda m: run.trial()]
            if self.km >= 15 and not tri and not c["rec"] and not c["soft"]:
                turn = (self.build_n - i) % 2 == 1                  # every second week, the last long one included
                if self.timed and phase in ("Build", "Peak") and turn:
                    style, share = ("blocks" if i % 4 < 2 else "finish"), (.22 if phase == "Build" else .4 if load >= 300 and self.km >= 30 else .3)
                    hard = hard[:1]
                elif not self.timed and phase == "Peak":
                    style, share = "rehearsal", .25
            if phase == "Taper":
                style = "easy"
        elif ready and not c["rec"] and phase != "Taper" and i % 2:
            hard = [lambda m: run.brisk((m - 15) / 3)]
        out = []
        if n > 1 or not hard:
            step = 5 if run.plain or run.walks(long) else None
            minutes = step * round(long / step) if step else math.floor(long * 60 / run.e + .35) * run.e / 60
            if around:
                out.append(self.item("run", "long", around + run.p["P10"] / 6, lambda m: run.trial10(around)))
            else:
                if less := self.breather(i, minutes, run):
                    minutes, style, c["breather"] = less, "easy", True
                out.append(self.item("run", "long", max(20, minutes), lambda m: run.long(m, style, share)))
        hard = hard[: max(0, n - len(out))]
        dose = min(80, max(38, 26 + .16 * load)) if steady else min(39, 15 + 3 * (4 + i // 3), load * .42)
        if c["rec"] or c["soft"] or phase == "Taper":
            dose = min(dose, 50) if dose > 50 else dose * .85
        short = fair * max(0, n - 1 - len(hard))
        most = max(load, min(load * 1.06, allowed(self.me, "run", mon), self.top["run"])) if fair > least else load       # a little more before the hard run shrinks
        if steady and most - long < dose + short:
            dose = max(35, most - long - short)
        dose = run.trial()["min"] if test else dose
        for make in hard:
            out.append(self.item("run", "quality", dose, make))
        rest = n - len(out)
        if rest > 0:
            room = (allowed(self.me, "run", mon) - long - dose * len(hard)) / rest      # a bit more than planned is fine, more than allowed is not
            each = max(least, min(fair, room), min(68 if n < 6 else 60, (load - long - dose * len(hard)) / rest, long / 1.15 if n > 1 and phase != "Taper" else 99))
            for k in range(rest):
                if c.get("extra") and k == rest - 1 and each > 45:   # the run that was added stays short, it is often the day before the long one
                    each = 45
                share_k = 1.15 if rest > 1 and k == 0 and each >= 32 else .85 if rest > 1 and k == 1 and each >= 32 else 1
                strides = 5 if k == 0 and steady and not run.plain and each >= 32 and not c["rec"] and len(hard) < 2 else 0
                out.append(self.item("run", "easy", 5 * round(each * share_k / 5) if each >= 20 else each, lambda m, s=strides: run.easy(m, s)))
        while phase == "Taper" and len(out) > 2 and sum(x["min"] for x in out) > load * 1.1 and out[-1]["kind"] == "easy":
            out.pop()
        return out

    def jog(self, c: dict[str, Any], run: Runner) -> float:
        """Minutes of the run right after a ride, 0 = no brick this week. It grows over the season and pauses in
        easy weeks, after breaks and in the taper."""
        n, i = self.n["bike"], c["i"]
        if (self.sport != "tri" or not n or "run" not in self.base or c["easy"] or c["rec"] or i < 2 or c["phase"] == "Taper"
                or not (n >= 3 or (self.build_n - i) % 2 == 0 or c["phase"] == "Peak")):
            return 0
        grow = min(1.0, i / max(4, self.build_n - 1))
        most = 10 + 10 * grow if self.km < 8 else 10 + 20 * grow if self.km < 15 else 12 + 33 * grow if self.km < 30 else 15 + 45 * grow
        return min(most, max(8, run.nonstop), max(8, .25 * c["load"].get("run", 60)))

    def short_run(self) -> float:
        """The least minutes of an easy run: a good part of what this person usually runs on a normal day."""
        weeks: dict[dt.date, list[float]] = collections.defaultdict(list)
        for s in sessions():
            if s["sport"] == "run" and s["min"] >= 10 and self.me.now - 8 * WEEK <= s["day"]:
                weeks[monday(s["day"])].append(s["min"])
        usual = [m for ms in weeks.values() for m in sorted(ms)[:-1]]            # all but the longest of each week
        return min(40.0, .8 * statistics.median(usual)) if len(usual) >= 4 else 0.0

    def recent_runs(self) -> float:
        first = self.start - 6 * WEEK
        return sum(1 for s in sessions() if s["sport"] == "run" and first <= s["day"] < self.start) / 6

    def run_quality(self, c: dict[str, Any], run: Runner, count: int, load: float) -> list[Callable[[float], Session]]:
        """The hard runs of the week. Which kind depends on the race and the phase, the dose on the size of the week."""
        km, phase, i, f = self.km, c["phase"], c["i"], .75 + .25 * c["f"]
        T = lambda m: run.threshold(min((m - 25) / 1.25, .12 * load * f, 40), i)
        V = lambda m: run.vo2(min((m - 25) / 1.6, .08 * load * f, 26), i)
        H = lambda m: run.hills(min((m - 25) / 3, 12))
        def R(m: float) -> Session:
            cap = (.075 if km < 8 else .09 if km < 15 else .15 if km < 30 else .2) * load
            return run.race_pace(max(1.6, min((m - 25) / (1.5 if km < 15 else 1.2), cap) * 60 / run.p["RP"]), km, i)
        if phase == "Taper":
            most = min(2.4 if km < 15 else 5 if km < 30 else 6, max(1.6, .2 * load * 60 / run.p["RP"]))
            return [lambda m: run.race_pace(max(1.2, min(most, (m - 25) * 60 / run.p["RP"])), km, 0, tr("Race pace, short"))]
        if self.sport == "tri":
            plan = {"Base": (T, H), "Build": (T, V), "Peak": (T, T)}[phase]
            return [plan[i % 2]]
        table = {
            5: {"Base": (H, T), "Build": (V, T, V, R), "Peak": (R, V)},
            10: {"Base": (T, H), "Build": (T, V, R), "Peak": (R, T)},
            21: {"Base": (T, H), "Build": (T, V, R), "Peak": (R, T)},
            42: {"Base": (T, H), "Build": (T, R, V), "Peak": (R, T)}}[5 if km < 8 else 10 if km < 15 else 21 if km < 30 else 42][phase]
        first = table[i % len(table)]
        if km < 15:                                                 # count without the easier weeks, otherwise race pace always lands in one of them
            first = T if c["rec"] else table[sum(1 for k in range(i) if not self.easier(k) and self.phase(k) == phase) % len(table)]
        out = [first]
        if count > 1:
            out.append(V if first is not V and phase != "Peak" else T if first is not T else V)
        return out

    @staticmethod
    def item(sport: str, kind: str, minutes: float, make: Callable[[float], Session], **more: Any) -> dict[str, Any]:
        return {"sport": sport, "kind": kind, "min": minutes, "make": make, **more}

    # ----- cycling -----

    def rides(self, c: dict[str, Any], run: Runner, ride: Rider) -> list[dict[str, Any]]:
        n, i, phase = self.n["bike"], c["i"], c["phase"]
        if not n:
            return []
        load, mon = c["load"]["bike"], c["mon"]
        if self.sport == "run":                                     # with few runs a hard ride spares the legs and still builds the engine
            out = [self.item("bike", "endurance", max(30, min(75, load / n)), lambda m: ride.easy(m)) for _ in range(n)]
            fit = self.me.trained_weeks("bike", mon, 40) >= 4 and self.me.trained_weeks("run", mon, 60) >= 4 and not c["easy"]
            if fit and self.usual_week[0]["run"] <= 3 and phase != "Taper" and not self.prof.get("slow"):
                make = {"Base": (lambda m: ride.sweetspot(min((m - 25) * .78, 36), i),), "Build": (lambda m: ride.threshold(min((m - 25) * .7, 30), i), lambda m: ride.vo2(min((m - 25) * .5, 20), i)),
                        "Peak": (lambda m: ride.sweetspot(min((m - 25) * .78, 36), i),)}[phase]
                if not c.get("test"):                               # fresh legs for the 10 km at the end of the week
                    out[0] = self.item("bike", "quality", 50 if c["rec"] else 65, make[i % len(make)])
            return out
        if load / n < 30:
            n = max(1, int(load // 30))
        tri, climb = self.sport == "tri", (self.prof.get("climb") or 0)
        steady = self.me.trained_weeks("bike", mon, 80) >= 3 and "bike" not in c["easy"]
        long = min(c["long"]["bike"], load * SHARE[min(7, n)] * 1.08) if n > 1 else min(c["long"]["bike"], load)
        long = max(40, long)
        big = self.peak["bike"]
        race_like = phase in ("Build", "Peak") and not c["rec"] and not c["soft"] and steady and (self.build_n - i) % 2 == 1
        hills = climb * min(1.0, long / max(60, big)) * .85 if climb >= 300 and phase != "Base" else climb * .3 if climb >= 300 else 0
        group = not tri and self.km >= 60 and phase in ("Build", "Peak") and not race_like
        out = [self.item("bike", "long", 5 * round(long / 5), lambda m: ride.long(m, hills * m / max(1, long), group, race_like))]
        left, rest = load - long, n - 1
        if rest <= 0:
            jog = self.jog(c, run)
            return [self.item("bike", "brick", out[0]["min"] + jog + 3, lambda m: self.brick(m, jog, run, ride, False))] if jog else out
        each = max(30, min(100, left / rest))
        brick = jog = self.jog(c, run)
        if brick:
            hard = steady and phase in ("Build", "Peak") and n >= 2
            out.append(self.item("bike", "brick", each + jog + 3, lambda m: self.brick(m, jog, run, ride, hard)))
            rest -= 1
        if rest > 0 and steady and not (brick and n == 2):
            count = 2 if not tri and n >= 4 and load >= 330 and phase in ("Build", "Peak") and self.timed and not (c["rec"] or c["soft"] or self.prof.get("slow")) else 1
            for make in self.ride_quality(c, ride, load)[:count]:
                out.append(self.item("bike", "quality", max(50, min(90, each)) if not c["rec"] else max(45, min(60, each)), make))
                rest -= 1
        for k in range(max(0, rest)):
            out.append(self.item("bike", "endurance", 5 * round(each / 5), lambda m, k=k: ride.easy(m, i + k if not tri or self.km < 15 else 0)))
        return out

    @staticmethod
    def brick(m: float, jog: float, run: Runner, ride: Rider, hard: bool) -> Session:
        jog = min(jog, max(8.0, (m - 3) * .4))                      # on a short day both parts get shorter
        return ride.brick(max(25, m - jog - 3), jog, run, hard and m - jog >= 50)

    def ride_quality(self, c: dict[str, Any], ride: Rider, load: float) -> list[Callable[[float], Session]]:
        phase, i, f = c["phase"], c["i"], .75 + .25 * c["f"]
        climb = (self.prof.get("climb") or 0) >= 300
        S = lambda m: ride.sweetspot(min((m - 25) * .78, .2 * load * f, 60), i)
        T = lambda m: ride.threshold(min((m - 25) * .7, .13 * load * f, 45), i)
        V = lambda m: ride.vo2(min((m - 25) * .5, .07 * load * f, 25), i)
        C = lambda m: ride.climbs(min((m - 25) * .65, .14 * load * f, 45))
        G = lambda m: ride.surges(min((m - 25) * .4, 10))
        if not self.sure and self.ftp and i == 1 and self.sport != "run":
            return [lambda m: ride.test()]
        if phase == "Taper":
            return [lambda m: ride.threshold(14, 1)]
        if self.sport == "tri":
            return [{"Base": (S, T), "Build": (T, S), "Peak": (S, T)}[phase][i % 2]]
        if climb:
            table = {"Base": (S, C), "Build": (C, T, G), "Peak": (C, G)}[phase]
        else:
            table = {"Base": (S, T), "Build": (T, V, G), "Peak": (G, T)}[phase]
        first = table[i % len(table)]
        return [first, S if first is not S else V]

    # ----- swimming and strength -----

    def swims(self, c: dict[str, Any], *_: Any) -> list[dict[str, Any]]:
        n = self.n["swim"]
        if not n:
            return []
        load, phase, per100 = c["load"]["swim"], c["phase"], self.me.swim_pace()
        n = max(1, min(n - (n > 2 and c["rec"]), int(load // 550)))     # two proper ones are better than three tiny ones
        can = self.prof.get("swim_nonstop")
        can = float(can if can is not None else (self.me.longest("swim", self.start) * .4 or 100)) + 40 * c["i"]
        if self.sport != "tri":
            focus = ["endurance"] * n
        else:
            focus = {"Base": ["technique", "endurance", "speed"], "Build": ["endurance", "speed", "technique"], "Peak": ["race", "speed", "technique"],
                     "Taper": ["race", "technique", "speed"]}[phase][:n]
            if n == 1:
                focus = [("technique", "endurance", "race")[c["i"] % 3] if phase != "Peak" else "race"]
        focus += ["endurance"] * (n - len(focus))
        metres = [max(600, min(4200, load / n * (1.1 if x in ("endurance", "race") else .9))) for x in focus]
        to_min = per100 / 60 / 100 * 1.08
        race_m = tri_legs(self.km)[0] if self.sport == "tri" else 0
        return [self.item("swim", "easy", m * to_min, lambda t, x=x: library.swim(t / to_min, per100, x, can, race_m)) for x, m in zip(focus, metres)]

    def strength(self, c: dict[str, Any], *_: Any) -> list[dict[str, Any]]:
        from .suggestions import STRENGTH
        from .workouts import BIG_MIN, _prescription
        n = min(2, self.n["strength"])
        light = c["rec"] or c["phase"] == "Taper" or bool(c["easy"])
        first_small = self.plain(c["mon"]) and self.sport != "bike" or max(self.caps) < BIG_MIN
        sizes = ["small" if first_small else "big", "small"][:n]
        if c["phase"] == "Taper":
            sizes = sizes[:1]

        def make(size: str) -> Callable[[float], Session]:
            kind, sport, title, intensity = STRENGTH[size]
            det = _prescription(sport, kind, title, {"monday": c["mon"], "light": light})
            full = {"kind": kind, "sport": sport, "title": title, "intensity": intensity, "blocks": None, "km": 0, "min": 52 if size == "big" else 25, **det}
            return lambda m: full if size == "small" or m >= BIG_MIN else make("small")(m)      # a short day only has room for the small one
        return [self.item("strength", "strength", 52 if s == "big" else 25, make(s), small=s == "small") for s in sizes]

    # ----- around the race -----

    def race_week(self, c: dict[str, Any], run: Runner, ride: Rider) -> dict[int, dict[str, Any]]:
        """Short, a little sharp, and the last full rest two days before the race."""
        wd, mon, n = self.race.weekday(), c["mon"], self.n
        per100, plan = self.me.swim_pace(), {}
        can = float(self.prof.get("swim_nonstop") or 400)
        broken = c["easy"] or self.off_lately()
        sharp = (lambda m: run.easy(30)) if broken else (lambda m: run.opener(self.km))
        if self.sport == "run":
            plan[5 if n["run"] >= 3 else 4] = self.item("run", "easy" if broken else "opener", 45, sharp)
            if n["run"] >= 3:
                plan[3] = self.item("run", "easy", 30, lambda m: run.easy(min(30, max(20, run.nonstop))))
            if n["run"] >= 4 and not run.plain:
                plan[1] = self.item("run", "easy", 20, lambda m: run.shakeout())
        elif self.sport == "bike":
            plan[4] = self.item("bike", "opener", 50, lambda m: ride.opener(50))
            if n["bike"] >= 3:
                plan[2] = self.item("bike", "endurance", 40, lambda m: ride.easy(40))
        else:
            plan[5] = self.item("bike", "opener", 45, lambda m: ride.opener(45))
            plan[4] = self.item("swim", "easy", 30, lambda m: library.swim(900, per100, "technique", max(can, 200)))
            plan[3] = self.item("run", "easy", 25, lambda m: run.easy(25, 0 if run.plain or run.walks(25) else 3))
            plan[1] = self.item("bike", "endurance", 30, lambda m: {**ride.easy(30), "title": tr("Check your bike and kit"), "text": tr(
                "20–30 min easy with a few brisk pedal strokes. Check brakes, gears and tyres, then pack your bag for both transitions.")})
        out = {}
        for before, x in plan.items():
            fits = lambda b: b <= wd and self.race - dt.timedelta(days=b) >= self.first and (self.caps[(wd - b) % 7] or b == 1) and wd - b not in out
            # no time on that day: the nearest one that works, but never the day before
            b = next((b for b in (before, before + 1, before - 1, before + 2, before - 2) if b >= 1 and (b > 1 or before == 1) and fits(b)), None)
            if b:
                out[wd - b] = x
        return out

    def known_parts(self) -> bool:
        """Are there recorded sessions or own goals for all three parts?"""
        return all(self.me.done[x] or (self.prof.get("legs") or {}).get(x) for x in ("swim", "bike", "run"))

    def off_lately(self) -> bool:
        """Hardly any training of the main sport in the last ten days before the race."""
        left = (self.race - dt.date.today()).days
        return not self.me.silent and 0 <= left <= 10 and self.me.days_off("run" if self.sport != "bike" else "bike") >= 8

    def around_races(self, mon: dt.date, main: dict[int, dict], extra: dict[int, dict], run: Runner) -> tuple[dict, dict, str | None]:
        """A smaller race on the way: easy days before it, it replaces the long session. The days after it come from recovery.py."""
        note = None
        for e in self.others:
            left = (dt.date.fromisoformat(e["date"]) - mon).days
            if not 0 <= left < 9:
                continue
            if left < 7:
                note = tr("“{name}” takes the place of the long session this week. The days before it stay easy.", name=e["name"])
            for wd in list(main):
                gap, x = left - wd, main[wd]
                if gap == 0 or (left < 7 and x["kind"] == "long") or gap == 1:
                    del main[wd]
                elif 0 < gap <= 3 and x["kind"] in ORDER:
                    main[wd] = self.item("run", "easy", 30, lambda m: run.easy(min(m, 30))) if x["sport"] == "run" else {**x, "kind": "endurance", "make": lambda m: Rider(
                        self.ftp, self.sure, self.me.ride_speed()).easy(40)}
            extra = {wd: x for wd, x in extra.items() if wd in main and left - wd > 2 or wd in main and wd > left}
        return main, extra, note


# ---------- what the rest of the app asks for ----------

def timeline(goal: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """(plan, Monday → week), in the form of planner.generate_plan() and suggestions._timeline()."""
    plan = season(goal)
    return plan, {} if plan.get("error") else {w["start"]: w for w in plan["weeks"]}


def find(week: dict[str, Any], wd: int, kind: str, sport: str, title: str | None = None, nth: int = 0) -> Session | None:
    """The session of that week for a weekday. Moved ones are found by their title, else by kind and sport in order."""
    pool = [week["days"][d] for d in sorted(week["days"])] + [week["seconds"][d] for d in sorted(week["seconds"])]
    own = week["days"].get(wd)
    if title:
        hit = next((x for x in pool if x["title"] == title and x["sport"] == sport and x["kind"] == kind), None)
        if own and own["title"] == title and own["sport"] == sport:
            return own
        if hit:
            return hit
    if own and own["kind"] == kind and own["sport"] == sport and not nth:
        return own
    same = [x for x in pool if x["kind"] == kind and x["sport"] == sport]
    return same[min(nth, len(same) - 1)] if same else None


def plain_run(goal: dict[str, Any], week: dict[str, Any], mon: dt.date) -> dict[str, Any] | None:
    """The easy run of a week without any extras, for a day on which the athlete asked for just that."""
    s, x = season(goal).get("season"), find(week, -1, "easy", "run")
    return detail(Runner(s.p, s.plain(mon), 99).easy(x["min"])) if s and x else None


def detail(x: Session) -> dict[str, Any]:
    """The part of a session that is shown and sent to the watch."""
    return {"dur": x["dur"], "dist": x["dist"], "text": x["text"], "fixed": True, "exercises": x.get("exercises"), "blocks": x.get("blocks")}
