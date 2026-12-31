"""Who the plan is for: what someone really trains, how fast they are and what a break has cost.

Everything comes from the recorded sessions. Only for a sport with too few recordings (see `recorded`) the answers
given when the plan was made ("known") stand in for the weeks before the plan, so it also works without any data. Weeks are the unit, because one missed
day says nothing and one jog during an injury does not make a trained runner.
"""
from __future__ import annotations

import datetime as dt
import json
import math
from typing import Any

from . import analytics, db

WEEK = dt.timedelta(weeks=1)
LOW = .35                       # a week with less than this share of the usual training does not count as trained


def monday(day: dt.date) -> dt.date:
    return day - dt.timedelta(days=day.weekday())


# ---------- oxygen and pace (Daniels & Gilbert) ----------

def _vo2(speed: float) -> float:
    return -4.60 + .182258 * speed + .000104 * speed * speed            # speed in m/min


def pace_at(vdot: float, share: float) -> float:
    """Seconds per km at this share of the VO2max."""
    a, b, c = .000104, .182258, -4.60 - share * vdot
    return 60000 / ((-b + math.sqrt(b * b - 4 * a * c)) / (2 * a))


def _vdot_from_easy(sec_per_km: float) -> float:
    """What somebody who runs this fast on easy days is good for at least. Slow runners work harder on easy days."""
    speed = 60000 / sec_per_km
    return max(18.0, _vo2(speed) / (.76 if sec_per_km > 440 else .72 if sec_per_km > 380 else .69))


# ---------- recorded sessions ----------

_cache: dict[str, Any] = {}


def _ftp_on(day: str) -> int | None:
    """The FTP that was valid before this day. The ride itself may have raised it."""
    rows = db.get_ftp()
    return next((w for d, w in reversed(rows) if d < day), rows[0][1] if rows else None) or db.get_setting("ftp_override") or db.get_setting("garmin_ftp")


def block_minutes(activity: int, ftp: int) -> float:
    """Minutes of a ride in blocks of four minutes or more at 86 % of the FTP and above. The watts are a mean of two
    minutes, so a climb that is over quickly does not count. Single missing readings are skipped, a gap of a minute ends a block."""
    if (activity, ftp) not in db.watts_cache:
        series, total = db.get_series(activity) or {}, 0.0
        rows = [(t, w) for t, w in zip(series.get("time_s") or [], series.get("power") or []) if t is not None and w is not None]
        added = [0.0]
        for _, w in rows:
            added.append(added[-1] + w)
        mean, lo, hi = [], 0, 0
        for t, _ in rows:
            while rows[lo][0] < t - 60:
                lo += 1
            while hi < len(rows) and rows[hi][0] <= t + 60:
                hi += 1
            mean.append((added[hi] - added[lo]) / (hi - lo))
        i = 0
        while i < len(rows):
            k = i
            while k < len(rows) and mean[k] >= .84 * ftp and (k == i or rows[k][0] - rows[k - 1][0] <= 60):
                k += 1
            if k > i and rows[k - 1][0] - rows[i][0] >= 240 and (added[k] - added[i]) / (k - i) >= .86 * ftp:
                total += (rows[k - 1][0] - rows[i][0]) / 60
            i = max(k, i + 1)
        db.watts_cache[activity, ftp] = total
    return db.watts_cache[activity, ftp]


def hard_watts(a: dict[str, Any], raw: dict[str, Any]) -> bool:
    """A session of sweet spot or more. The watch often calls it easy, because the pulse stays low on a trainer. Rides of
    more than two hours are long rides, there a few climbs do not make a hard session."""
    if a["sport"] != "bike" or not 20 * 60 <= (a.get("duration_s") or 0) <= 7200 or not (raw.get("avgPower") or raw.get("normPower")):
        return False
    ftp = _ftp_on(a["start_time"][:10])
    return bool(ftp) and (raw.get("maxAvgPower_300") or ftp) >= .8 * ftp and block_minutes(a["id"], int(ftp)) >= 18


def _hard(a: dict[str, Any], raw: dict[str, Any]) -> bool:
    if raw.get("trainingEffectLabel") in ("LACTATE_THRESHOLD", "VO2MAX", "ANAEROBIC_CAPACITY", "SPEED") or hard_watts(a, raw):
        return True
    z45 = (raw.get("hrTimeInZone_4") or 0) + (raw.get("hrTimeInZone_5") or 0)
    return bool(a.get("duration_s")) and z45 / a["duration_s"] > .25


def sessions() -> list[dict[str, Any]]:
    """Every run, ride and swim up to today, oldest first: day, sport, minutes, km, hard, watts."""
    today = dt.date.today()
    key = (str(db.DB_PATH), db.version(), today.isoformat())
    if _cache.get("key") != key:
        out = []
        for a in reversed(db.get_activities(None)):
            day, minutes = dt.date.fromisoformat(a["start_time"][:10]), (a.get("duration_s") or 0) / 60
            if day > today or minutes < 8 or a["sport"] not in ("run", "bike", "swim"):
                continue
            raw = json.loads(a["raw"]) if a.get("raw") else {}
            out.append({"id": a["id"], "day": day, "sport": a["sport"], "min": minutes, "km": (a.get("distance_m") or 0) / 1000,
                        "hard": _hard(a, raw), "watts": raw.get("normPower") or raw.get("avgPower") or 0, "best20": raw.get("maxAvgPower_1200") or 0,
                        "climb": a.get("elevation_m") or 0, "watch": raw.get("deviceId") or None, "te": raw.get("aerobicTrainingEffect") or 0,
                        "hr": a.get("avg_hr") or 0, "top": a.get("max_hr") or 0})
        _cache.update(key=key, rows=out, any=bool(out))
    return _cache["rows"]


def recorded(sport: str) -> bool:
    """Is there enough data to read the level of this sport from it? Then the answers of a questionnaire do not count."""
    rows, today = sessions(), dt.date.today()
    if not rows or (today - rows[0]["day"]).days < 42 or (today - rows[-1]["day"]).days > 56:      # a new watch, or it stays in the drawer
        return False
    return sum(1 for s in rows if s["sport"] == sport and (today - s["day"]).days <= 365) >= 4


def longest_ever(sport: str, days: int = 365, by: str = "km") -> dict[str, Any] | None:
    """The longest session of this sport in the last `days`, by "km" or by "min"."""
    since = dt.date.today() - dt.timedelta(days=days)
    return max((s for s in sessions() if s["sport"] == sport and s["day"] >= since), key=lambda s: s[by], default=None)


def _median(xs: list[float]) -> float | None:
    xs = sorted(xs)
    return xs[len(xs) // 2] if xs else None


def power(rested: bool = False) -> tuple[int | None, bool]:
    """What is there today: the measured FTP minus what weeks without cycling cost. rested=True leaves that out."""
    from .trend import lost
    ftp, sure = _measured_power()
    return (round(ftp * (1 - lost("bike"))) if ftp and not rested else ftp), sure


def _measured_power() -> tuple[int | None, bool]:
    """(FTP, is it reliable?). Your own value or Garmin's first. A best 20 minutes counts, a normal ride does not:
    from easy rides the FTP can only be guessed, they are ridden at about 75 % of it."""
    for key in ("ftp_override", "garmin_ftp"):
        if db.get_setting(key):
            return int(db.get_setting(key)), True
    since = dt.date.today() - dt.timedelta(days=240)
    rides = [s for s in sessions() if s["sport"] == "bike" and s["min"] >= 20 and s["watts"]]
    rides = [s for s in rides if s["day"] >= since] or rides
    if not rides:
        return None, False
    proof = max([s["best20"] * .95 for s in rides] + [s["watts"] * .95 for s in rides if s["hard"] and s["min"] <= 90])
    guess = (_median([s["watts"] for s in rides if not s["hard"]]) or 0) / .75
    return (round(proof), True) if proof >= guess * .97 else (round(guess), False)


class Athlete:
    """`profile` = answers of the plan (may be empty), `start` = first Monday of the plan."""

    def __init__(self, profile: dict[str, Any] | None = None, start: dt.date | None = None) -> None:
        self.profile = profile or {}
        self.now = monday(dt.date.today())
        self.start = start or self.now
        self.known = self.profile.get("known") or {}
        self.planned: dict[str, dict[dt.date, tuple[float, float]]] = {"run": {}, "bike": {}, "swim": {}}
        self.done: dict[str, dict[dt.date, tuple[float, float]]] = {"run": {}, "bike": {}, "swim": {}}
        rows = sessions()
        self.silent = not rows                      # nobody records anything: believe the plan
        for s in rows:
            week, amount = monday(s["day"]), s["km"] * 1000 if s["sport"] == "swim" else s["min"]
            load, long = self.done[s["sport"]].get(week, (0.0, 0.0))
            self.done[s["sport"]][week] = (load + amount, max(long, amount))

    # ----- weeks: minutes for running and cycling, metres for swimming -----

    def week(self, sport: str, mon: dt.date) -> tuple[float, float]:
        """(all of it, longest session)"""
        done, plan = self.done[sport].get(mon, (0.0, 0.0)), self.planned[sport].get(mon, (0.0, 0.0))
        if mon > self.now or (self.silent and mon >= self.start):
            return plan
        if mon == self.now and mon >= self.start:
            return max(done, plan)
        told = self.known.get(sport)
        if mon < self.start and told is not None and mon >= self.start - 6 * WEEK:
            return float(told.get("load") or 0), float(told.get("long") or 0)
        return done

    def usual(self, sport: str, mon: dt.date) -> float:
        """A good normal week of the last five months."""
        weeks = sorted((self.week(sport, mon - i * WEEK)[0] for i in range(1, 21)), reverse=True)
        best = [x for x in weeks[:8] if x]
        return sum(best) / max(4, len(best))

    def level(self, sport: str, mon: dt.date) -> float:
        """What the body is used to right now: the best of the last four weeks, unless it was an exception."""
        last = [self.week(sport, mon - i * WEEK)[0] for i in range(1, 5)]
        return min(max(last), 1.35 * sum(last) / 4 if sum(1 for x in last if x) > 2 else 1.7 * sum(last) / 4)

    def longest(self, sport: str, mon: dt.date) -> float:
        return max(self.week(sport, mon - i * WEEK)[1] for i in range(1, 6))

    def off(self, sport: str, mon: dt.date) -> tuple[int, int]:
        """(weeks the last break took, weeks of training since then). (0, 99) without a break in the last months.
        Cycling and swimming keep the heart going, but legs forget running, so every sport counts for itself."""
        usual = self.usual(sport, mon)
        if usual <= 0:
            return 0, 99
        low, back, gap = 0, 99, 0
        first = min([*self.done[sport], *([self.start - 6 * WEEK] if self.known.get(sport) else [])], default=self.start)
        for i in range(26, 0, -1):
            wk = mon - i * WEEK
            if wk < first:
                continue
            load, plan = self.week(sport, wk)[0], self.planned[sport].get(wk, (0.0, 0.0))[0]
            if load < LOW * usual and not (plan and load >= .4 * plan):        # a week that was planned small is no break
                low += 1
            else:
                if low:
                    gap, back = low, 0
                low, back = 0, min(99, back + 1)
        return (low, 0) if low else (gap, back)

    def days_off(self, sport: str) -> int:
        """Days since the last session of this sport."""
        last = max((s["day"] for s in sessions() if s["sport"] == sport), default=None)
        return (dt.date.today() - last).days if last else 999

    def pause(self, sport: str) -> int:
        """Days without this sport before the first session of this week (or up to today). Weeks alone hide a break that
        starts and ends in the middle of one."""
        days = [s["day"] for s in sessions() if s["sport"] == sport]
        before = max((d for d in days if d < self.now), default=None)
        return (min((d for d in days if d >= self.now), default=dt.date.today()) - before).days - 1 if before else 0

    def trained_weeks(self, sport: str, mon: dt.date, least: float) -> int:
        return sum(1 for i in range(1, 9) if self.week(sport, mon - i * WEEK)[0] >= least)

    # ----- running -----

    def easy_pace(self) -> float | None:
        """Usual pace of easy runs in s/km."""
        since = dt.date.today() - dt.timedelta(days=150)
        runs = [s for s in sessions() if s["sport"] == "run" and not s["hard"] and s["km"] >= 1.5 and s["min"] >= 10]
        recent = [s for s in runs if s["day"] >= since] or runs[-20:]
        told = (self.known.get("run") or {}).get("pace")
        return _median([s["min"] * 60 / s["km"] for s in recent]) or told

    def ceiling(self) -> float:
        """What the easy pace may be taken for at most. Many people run their easy runs too hard. The pulse shows it, and
        so does the best run of the last year: those who train little are not much faster than that on a race day."""
        today = dt.date.today()
        runs = [s for s in sessions() if s["sport"] == "run" and s["km"] >= 3 and s["min"] >= 10 and (today - s["day"]).days <= 365]
        if len(runs) < 8:
            return 99.0
        best = max(analytics.vdot_for_time(s["min"] * 60, s["km"]) for s in runs) * (1.06 + min(.16, self.usual("run", self.now) / 1250))
        tops = sorted((s["top"] for s in sessions() if s["sport"] == "run" and s["top"]), reverse=True)
        beats = [s for s in runs if s["hr"] and s["min"] >= 20 and (today - s["day"]).days <= 150]
        if len(tops) < 8 or len(beats) < 5:
            return best
        top = max(tops[2], 0 if any(s["hard"] for s in runs) else 180)      # the third highest, single peaks are often errors of the sensor
        share = lambda s: min(1.0, max(.45, (s["hr"] / top - .37) / .64))   # Swain: share of the VO2max from the share of the highest pulse
        return max(best, 1.05 * _median([_vo2(s["km"] * 1000 / s["min"]) / share(s) for s in beats]))

    def fitness(self, answers: bool = True) -> dict[str, Any]:
        """{"vdot", "source": race | runs | guess}. A race or a really hard run proves something. The fastest 5 km
        of someone who only jogs do not, there the usual easy pace says more."""
        from .trend import easy_now, lost, since
        efforts, told, today = [], (self.profile.get("race") or {}) if answers else {}, dt.date.today()
        if told.get("km") and told.get("s"):
            value = analytics.vdot_for_time(told["s"], told["km"])
            if recorded("run"):                                 # entered before there was data: now the recordings set the limit
                value = min(value, 1.08 * self.fitness(answers=False)["before"])
            efforts.append((value, self.start, value))
        hard = {s["id"] for s in sessions() if s["sport"] == "run" and s["hard"]}
        soft = []
        for days in (60, 150, 365, 540):                        # an old race still counts, with what became of the form since then
            for e in analytics.best_efforts(days):
                if 4.9 <= e["distance"] <= 21.2:
                    day = dt.date.fromisoformat(e["date"][:10])
                    raw = analytics.vdot_for_time(e["time"], e["distance"])
                    (efforts if e["activity_id"] in hard else soft).append((raw * since(day), day, raw))
        soft = [max(soft)[0]] if soft else []
        easy = easy_now(self.easy_pace())
        most = self.ceiling()
        by_easy = min(_vdot_from_easy(easy), most) if easy else 0
        watch = analytics._latest_vo2()
        if watch and not efforts:                               # the VO2max of the watch is usually a bit too kind
            soft.append(min(watch * .92, most))
        proof = raw = None
        if efforts:
            (best, proof, raw), source = max(efforts), "race"
            others = sorted({day: value for value, day, _ in sorted(efforts)}.values())
            if len(others) >= 3:                                # one single run far above all others does not decide alone
                best = min(best, others[-2] * 1.06)
            if by_easy > best * 1.12:                           # nobody jogs that fast, so it was no race
                best, source, raw = by_easy, "runs", None
        elif by_easy or soft:
            best, source = max([by_easy] + soft), "runs"
        else:
            told_load = float((self.known.get("run") or {}).get("load") or 0)       # who runs more is usually faster, too
            best, source = 30 + min(13.0, told_load / 28), "guess"
        loss = lost("run")                                      # days without running are already in the curve
        if loss or any(s["sport"] == "run" for s in sessions()):
            return {"vdot": max(18.0, best), "source": source, "loss": loss, "before": best / (1 - loss), "proof": raw and proof, "raw": raw}
        off, back = self.off("run", self.now)
        if off >= 3 and not (proof and proof >= self.now - back * WEEK):                                          # about 1 % per week off, and back in half the time
            loss = min(.12, .012 * off) * max(0.0, 1 - back / max(2, off * .6))
        return {"vdot": max(18.0, best * (1 - loss)), "source": source, "loss": loss, "before": best, "proof": raw and proof, "raw": raw}

    # ----- cycling and swimming -----

    def ride_speed(self) -> float:
        rides = [s for s in sessions() if s["sport"] == "bike" and s["km"] >= 10]
        told = (self.known.get("bike") or {}).get("speed")
        return min(38.0, max(14.0, told or _median([s["km"] / s["min"] * 60 for s in rides[-30:]]) or 24.0))

    def swim_pace(self) -> float:
        """Seconds per 100 m of a normal training swim, breaks included."""
        swims = [s for s in sessions() if s["sport"] == "swim" and s["km"] >= .3]
        told = (self.known.get("swim") or {}).get("pace")
        return min(300.0, max(80.0, told or _median([s["min"] * 6 / s["km"] for s in swims[-20:]]) or 165.0))


def facts(weeks: int = 6) -> dict[str, Any]:
    """What the recorded sessions say about the last weeks, to be confirmed when a plan is made."""
    me, today = Athlete(), dt.date.today()
    first = me.now - weeks * WEEK
    recent = [s for s in sessions() if s["day"] >= first]
    span = max(1.0, (today - first).days / 7)
    out: dict[str, Any] = {"any": bool(sessions()), "last": sessions()[-1]["day"].isoformat() if sessions() else None}
    for sport in ("run", "bike", "swim"):
        mine = [s for s in recent if s["sport"] == sport]
        amount = lambda s: s["km"] * 1000 if sport == "swim" else s["min"]
        off, back = me.off(sport, me.now)
        out[sport] = {"n": round(len(mine) / span, 1), "load": round(sum(map(amount, mine)) / span), "long": round(max(map(amount, mine), default=0)),
                      "km": round(sum(s["km"] for s in mine) / span, 1), "long_km": round(max((s["km"] for s in mine), default=0), 1),
                      "usual": round(me.usual(sport, me.now)), "break": off if back == 0 and off >= 2 else 0, "recorded": recorded(sport)}
        top = longest_ever(sport, by="km" if sport == "swim" else "min")
        out[sport]["top"] = round(amount(top)) if top else 0        # the longest of the last year
    pace, fit = me.easy_pace(), me.fitness()
    out["run"]["pace"] = round(pace) if pace else None
    out["race"] = {"km": 10, "s": round(analytics.vdot_race_time(fit["before"], 10))} if fit["source"] == "race" or recorded("run") and fit["source"] == "runs" else None
    ftp, sure = power()
    out["bike"].update(ftp=ftp, ftp_sure=sure, speed=round(me.ride_speed()))
    out["swim"]["pace"] = round(me.swim_pace())
    out["strength"] = round(len(db.get_activities("strength", since=first.isoformat())) / span, 1)
    return out
