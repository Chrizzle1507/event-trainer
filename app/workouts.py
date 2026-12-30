"""The sessions themselves: what to run, ride, swim or lift, with paces, watts and exercises.

The watch export (garmin_sync.py) reads repeats, minutes, watts and paces from these texts.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from .i18n import apply, tr

BIG_MIN = 45                    # a big strength session is never shorter


def _lerp(rel: float, lo: int, hi: int) -> int:
    return round(lo + (hi - lo) * max(0.0, min(1.0, rel)))


def _size(title: str) -> str:
    """'big' / 'small' for a planned strength session (old titles count as big)."""
    t = title.lower()
    return "small" if "small" in t or "stabi" in t else "big"


def _scale_detail(det: dict[str, str], f: float) -> dict[str, str]:
    """Scale a session by factor f (shortening). dur/dist scale numerically; the
    workout TEXT scales its *volume* — rep count, or the main block's minutes —
    while intensity targets (watts, paces in parentheses / M:SS) stay untouched."""
    if not f or abs(f - 1.0) < 0.01 or det.get("fixed"):   # strength keeps its length
        return det

    def sc_num(s: str) -> str:
        return re.sub(r"\d+(?:[.,]\d+)?",
                      lambda m: f"{round(float(m.group().replace(',', '.')) * f):g}", s)

    def sc_text(s: str) -> str:
        if not s:
            return s
        holds: list[str] = []

        def stash(m):
            holds.append(m.group())
            return f"\x00{len(holds) - 1}\x00"

        s = re.sub(r"\([^)]*\)", stash, s)   # protect targets like (~204–216 W)
        s = re.sub(r"\d+:\d+", stash, s)      # protect pace/time tokens like 3:56

        reps = re.search(r"\d+(?:[–\-]\d+)?\s*[×x]", s)
        if reps:                              # interval session → scale rep count(s)
            def rep_sub(m):
                a = max(1, round(int(m.group(1)) * f))
                if m.group(2):
                    b = max(a, round(int(m.group(2)) * f))
                    return f"{a}–{b}{m.group(3)}" if b > a else f"{a}{m.group(3)}"
                return f"{a}{m.group(3)}"
            s = re.sub(r"(\d+)(?:[–\-](\d+))?(\s*[×x])", rep_sub, s)
        else:                                 # continuous block → scale its longest minutes
            ranges = list(re.finditer(r"(\d+)[–\-](\d+)(\s*min)", s))
            if ranges:                        # e.g. "20–30 min" → scale both bounds
                top = max(ranges, key=lambda m: int(m.group(2)))
                a = max(1, round(int(top.group(1)) * f))
                b = max(a, round(int(top.group(2)) * f))
                s = s[:top.start()] + f"{a}–{b}{top.group(3)}" + s[top.end():]
            else:
                mins = list(re.finditer(r"(\d+)(\s*min)", s))
                if mins:
                    top = max(mins, key=lambda m: int(m.group(1)))
                    s = s[:top.start()] + f"{max(1, round(int(top.group(1)) * f))}{top.group(2)}" + s[top.end():]

        return re.sub(r"\x00(\d+)\x00", lambda m: holds[int(m.group(1))], s)

    return {"dur": apply(sc_num, det["dur"]), "dist": apply(sc_num, det["dist"]), "text": apply(sc_text, det.get("text", ""))}


def _run_workout(role: str, phase: str, rel: float, p: dict[str, Any], long_km: int,
                 week: int = 0, race: float = 42.195) -> dict[str, str]:
    """A specific, phase- and progression-aware running workout (Pfitzinger/Daniels-style).

    role: 'long' | 'q1' (threshold/LT) | 'q2' (intervals/VO2max) | 'opener' (race week). `race` = the running
    distance trained for: up to 15 km, half marathon and marathon get their own sessions. rel = 0..1 overall
    progression so reps/volume grow week to week; paces come from the athlete's data.
    `week` rotates between real workout variants so consecutive weeks aren't
    carbon copies — the same physiological target, different session.
    """
    e_min = p.get("e_min", 5.6) if p else 5.6
    P = (lambda k, d: (p or {}).get(k, d))
    T, I, MP, HM, E = P('T', '4:05'), P('I', '3:49'), P('MP', '4:20'), P('T', '4:12'), P('E', '5:30')
    TEN, FAST, RP = P('P10', '3:55'), P('F', '3:40'), P('RP', MP)     # 10k pace, faster than 5k pace, race pace
    short, half = race < 15, 15 <= race < 30

    def pick(variants):  # rotate within each list by week
        t = variants[week % len(variants)]
        return {"dur": t[1], "dist": t[2], "_title": t[0], "text": t[3]}

    if role == "long":
        km = long_km
        mins = round(km * e_min)
        if phase == "Peak" and km < 18 and not short and not half:
            phase = "Build"                          # too short for long blocks at race pace
        if phase == "Build" and km < 12 and not short:
            phase = "Base"
        if phase == "Base" or (short and phase != "Taper"):
            variants = [
                (tr("Long run (easy)"), f"~{mins} min", f"{km} km", tr("steady all the way at {E}/km (zone 2), aerobic base.", E=E)),
                (tr("Long run (progressive)"), f"~{mins} min", f"{km} km", tr("first half easy, second half building steadily to {E}/km.", E=E)),
                (tr("Long run + strides"), f"~{mins} min", f"{km} km", tr("easy at {E}/km, then 6×100 m strides to finish fresh.", E=E)),
            ]
            if phase != "Base":
                variants.append((tr("Long run (fast finish)"), f"~{mins} min", f"{km} km", tr("steady, the last {n} km quick towards half marathon pace ({HM}/km).", n=min(3, km // 4), HM=HM)))
        elif half and phase in ("Build", "Peak"):
            n = _lerp(rel, 3, 6) if phase == "Build" else _lerp(rel, 5, 8)
            n = min(n, km // 2)
            variants = [
                (tr("Long run (easy)"), f"~{mins} min", f"{km} km", tr("steady all the way at {E}/km (zone 2), aerobic base.", E=E)),
                (tr("Long run + {n} km at half marathon pace", n=n), f"~{mins} min", f"{km} km", tr("easy, the last {n} km at half marathon pace ({RP}/km).", n=n, RP=RP)),
                (tr("Long run (half marathon blocks)"), f"~{mins} min", f"{km} km", tr("{a}×2 km at half marathon pace ({RP}/km) spread out, the rest easy.", a=max(2, n // 2), RP=RP)),
            ]
        elif phase == "Build":
            mp = min(_lerp(rel, 4, 12), km // 2)
            variants = [
                (tr("Long run + {mp} km at MP", mp=mp), f"~{mins} min", f"{km} km", tr("easy, the last {mp} km at marathon pace ({MP}/km).", mp=mp, MP=MP)),
                (tr("Long run (negative split)"), f"~{mins} min", f"{km} km", tr("km {a}–{km} brisk, towards marathon pace ({MP}/km).", a=max(2, km - mp), km=km, MP=MP)),
                (tr("Long run (MP blocks)"), f"~{mins} min", f"{km} km", tr("{a}×2 km at marathon pace ({MP}/km) spread out, the rest easy.", a=max(2, mp // 2), MP=MP)),
                (tr("Long run (fast finish)"), f"~{mins} min", f"{km} km", tr("steady, the last {n} km quick towards half marathon pace ({HM}/km).", n=3, HM=HM)),
            ]
        elif phase == "Peak":
            block = min(_lerp(rel, 12, 18), round(km * .6)); a = max(2, km - block)
            variants = [
                (tr("Long run (race simulation)"), f"~{mins} min", f"{km} km", tr("km {a}–{km} at marathon pace ({MP}/km), the rest easy.", a=a, km=km, MP=MP)),
                (tr("Long run (HM+MP combo)"), f"~{mins} min", f"{km} km", tr("5 km @ half marathon pace ({HM}/km) in the middle, then {a} km @ MP ({MP}/km).", HM=HM, a=max(3, block // 2), MP=MP)),
                (tr("Long run (long MP blocks)"), f"~{mins} min", f"{km} km", tr("3×{a} km @ marathon pace ({MP}/km), 2 km easy in between.", a=max(3, block // 3), MP=MP)),
            ]
        else:  # Taper
            variants = [(tr("Long run (taper)"), f"~{mins} min", f"{km} km", tr("short and easy, pick it up to {MP}/km for the last 3 km.", MP=RP))]
        out = pick(variants)
        if phase in ("Build", "Peak") and km >= 20:  # the gut needs training too
            out["text"] += tr(" Practise fuelling: from ~40 min on, every 30 min one gel and a sip of water, as on race "
                              "day.")
        return out

    if role == "q1":  # threshold / marathon-specific family
        if phase == "Base":
            m = _lerp(rel, 12, 22)
            return pick([
                (tr("Tempo run"), "~50 min", "~10 km", tr("15 min warm-up · {m} min at threshold pace ({T}/km) · 10 min cool-down.", m=m, T=T)),
                (tr("Cruise intervals"), "~50 min", "~10 km", tr("15 min warm-up · 3×{a} min @ {T}/km, 90 s jog · cool-down.", a=max(4, m // 3), T=T)),
                (tr("Progression run"), "~55 min", "~11 km", tr("build steadily to threshold pace over the last {a} min ({T}/km).", a=max(6, m // 2), T=T)),
                (tr("Steady-state run"), "~55 min", "~11 km", tr("20 min warm-up · {a} min brisk and even, just below threshold ({MP}/km) · cool-down.", a=max(6, m - 4), MP=MP)),
            ])
        if phase == "Build":
            b = _lerp(rel, 12, 20)
            if short or half:
                return pick([
                    (tr("LT intervals (threshold)"), "~60 min", "~12 km", tr("15 min warm-up · 2×{b} min at threshold ({T}/km), 3 min jog · cool-down.", b=b, T=T)),
                    (tr("Threshold cruise"), "~60 min", "~12 km", tr("15 min warm-up · {a}×5 min @ {T}/km, 60–90 s jog · cool-down.", a=max(3, b // 4), T=T)),
                    (tr("Kilometres at 10k pace"), "~55 min", "~11 km", tr("15 min warm-up · {a}×1 km @ 10k pace ({TEN}/km), 90 s jog · cool-down.", a=max(4, b // 3), TEN=TEN)) if short else
                    (tr("Half marathon pace blocks"), "~60 min", "~12 km", tr("15 min warm-up · {a}×2 km at half marathon pace ({RP}/km), 2 min jog · cool-down.", a=max(3, b // 4), RP=RP)),
                    (tr("Continuous tempo run"), "~60 min", "~12 km", tr("15 min warm-up · {a} min non-stop at threshold pace ({T}/km) · cool-down.", a=b + 4, T=T)),
                ])
            return pick([
                (tr("LT intervals (threshold)"), "~60 min", "~12 km", tr("15 min warm-up · 2×{b} min at threshold ({T}/km), 3 min jog · cool-down.", b=b, T=T)),
                (tr("Threshold cruise"), "~60 min", "~12 km", tr("15 min warm-up · {a}×5 min @ {T}/km, 60–90 s jog · cool-down.", a=max(3, b // 4), T=T)),
                (tr("Continuous tempo run"), "~60 min", "~12 km", tr("15 min warm-up · {a} min non-stop at threshold pace ({T}/km) · cool-down.", a=b + 4, T=T)),
                (tr("Alternating pace (MP/HM)"), "~65 min", "~13 km", tr("15 min warm-up · {a}×(1 km @ HM {HM} / 1 km @ MP {MP}) · cool-down.", a=max(3, b // 3), HM=HM, MP=MP)),
                (tr("Marathon strength"), "~70 min", "~14 km", tr("15 min warm-up · {a}×1 km @ marathon pace ({MP}/km), only 400 m jog · cool-down (Hansons).", a=max(4, b // 3), MP=MP)),
            ])
        if phase == "Peak":
            km = _lerp(rel, 6, 10)
            if short:
                n, dist = (_lerp(rel, 4, 6), 1) if race < 8 else (_lerp(rel, 3, 5), 2)
                return pick([
                    (tr("Race pace intervals"), "~55 min", "~11 km", tr("15 min warm-up · {n}×{dist} km at race pace ({RP}/km), 2 min jog · cool-down.", n=n, dist=dist, RP=RP)),
                    (tr("Threshold cruise"), "~60 min", "~12 km", tr("15 min warm-up · {a}×5 min @ {T}/km, 60–90 s jog · cool-down.", a=4, T=T)),
                    (tr("Short race pace repeats"), "~50 min", "~10 km", tr("15 min warm-up · {n}×{m} m at race pace ({RP}/km), 60 s jog · cool-down.", n=10 if race < 8 else 12, m=400 if race < 8 else 600, RP=RP)),
                ])
            if half:
                return pick([
                    (tr("Race pace run"), "~65 min", "~13 km", tr("15 min warm-up · {km} km at half marathon pace ({RP}/km) · cool-down.", km=km, RP=RP)),
                    (tr("Threshold cruise"), "~60 min", "~12 km", tr("15 min warm-up · {a}×5 min @ {T}/km, 60–90 s jog · cool-down.", a=5, T=T)),
                    (tr("Half marathon pace blocks"), "~60 min", "~12 km", tr("15 min warm-up · {a}×2 km at half marathon pace ({RP}/km), 2 min jog · cool-down.", a=max(4, km // 2), RP=RP)),
                ])
            return pick([
                (tr("Race pace run"), "~65 min", "~13 km", tr("15 min warm-up · {km} km at marathon pace ({MP}/km) · cool-down.", km=km, MP=MP)),
                (tr("Marathon pace blocks"), "~65 min", "~13 km", tr("15 min warm-up · 2×{a} km @ {MP}/km, 3 min jog · cool-down.", a=max(2, km // 2), MP=MP)),
                (tr("Half marathon pace test"), "~60 min", "~12 km", tr("15 min warm-up · {a} km at half marathon pace ({HM}/km) · cool-down.", a=max(4, km - 2), HM=HM)),
                (tr("Long MP/HM alternation"), "~70 min", "~14 km", tr("15 min warm-up · {a}×(2 km @ MP {MP} / 1 km @ HM {HM}) · cool-down.", a=max(2, km // 3), MP=MP, HM=HM)),
            ])
        # taper: less of it, but still at race pace (Bosquet 2007: cut the volume, keep the intensity)
        return pick([(tr("Race pace, short"), "~50 min", "~10 km", tr("15 min warm-up · {n}×{dist} km at race pace ({RP}/km), 2 min jog · cool-down.",
                                                                       n=4 if rel > .65 else 3, dist=1 if short else 2, RP=RP))])

    if role == "opener":  # race week
        if short:
            return pick([(tr("Sharpener"), "~30 min", "~6 km", tr("5×1 min brisk ({I}/km) / 2 min easy, to wake up the legs.", I=I))])
        return pick([(tr("Short opener"), "~40 min", "~8 km", tr("15 min warm-up · 3×1 km at race pace ({RP}/km), 2 min jog · 10 min cool-down.", RP=RP))])

    # role == "q2": VO2max / interval family
    if phase == "Base":
        r = _lerp(rel, 6, 10)
        return pick([
            (tr("Fartlek"), "~45 min", "~9 km", tr("{r}×(1 min brisk / 1 min easy) on rolling terrain, by feel.", r=r)),
            (tr("Strides + short efforts"), "~45 min", "~9 km", tr("6×100 m strides · then {a}×1 min brisk ({I}/km) / 2 min jog.", a=max(4, r - 2), I=I)),
            (tr("Hill sprints"), "~40 min", "~8 km", tr("{a}×20 s hard uphill / easy jog back down · focus on form.", a=r + 2)),
            (tr("Strides + 200s"), "~45 min", "~9 km", tr("easy · {a}×200 m quick ({I}/km) / 200 m jog, for leg speed.", a=max(4, r - 1), I=I)),
        ])
    if phase == "Build":
        r = _lerp(rel, 5, 8)
        return pick([
            (tr("Strength endurance intervals"), "~55 min", "~11 km", tr("15 min warm-up · {r}×1000 m @ {T}/km (400 m jog) · cool-down.", r=r, T=T)),
            (tr("VO₂max 800s"), "~55 min", "~11 km", tr("15 min warm-up · {a}×800 m @ {I}/km (2 min jog) · cool-down.", a=r + 2, I=I)),
            (tr("3-min intervals"), "~55 min", "~11 km", tr("15 min warm-up · {a}×3 min @ {I}/km / 2 min jog · cool-down.", a=max(4, r), I=I)),
            (tr("Yasso 800s"), "~60 min", "~12 km", tr("15 min warm-up · {a}×800 m evenly hard ({I}/km) / 400 m jog · cool-down (Yasso).", a=r + 2, I=I)),
            (tr("Mile repeats"), "~60 min", "~12 km", tr("15 min warm-up · {a}×1600 m @ 10k pace ({T}/km) (600 m jog) · cool-down.", a=max(3, r - 1), T=TEN)),
        ])
    if phase == "Peak":
        r = _lerp(rel, 5, 6); rep = 1000 if rel < 0.6 else 1200
        return pick([
            (tr("VO₂max intervals"), "~55 min", "~11 km", tr("15 min warm-up · {r}×{rep} m @ {I}/km (2–3 min jog) · cool-down.", r=r, rep=rep, I=I)),
            (tr("1200s @ VO₂max"), "~55 min", "~11 km", tr("15 min warm-up · 5×1200 m @ {I}/km (3 min jog) · cool-down.", I=I)),
            (tr("400 m sets"), "~50 min", "~10 km", tr("15 min warm-up · 3×(4×400 m) @ {I}/km fast, 200 m jog / 3 min between sets · cool-down.", I=FAST)),
            (tr("2000s @ 5-10k"), "~60 min", "~12 km", tr("15 min warm-up · 3×2000 m @ 5–10k pace ({I}/km) (3 min jog) · cool-down.", I=P('P7', I))),
        ])
    return pick([(tr("Short 400s"), "~40 min", "~8 km", tr("15 min warm-up · {n}×400 m @ {I}/km, 200 m jog · 10 min cool-down.", n=8 if rel > .65 else 6, I=I))])


def _bike_workout(role: str, phase: str, rel: float, ftp: int | None, long_km: int,
                  week: int = 0) -> dict[str, str]:
    """Progressive cycling workout (Sweetspot → Threshold → VO2max) with watts.
    `week` rotates between variants so consecutive weeks differ."""
    w = (lambda lo, hi: f" (~{round(ftp * lo)}–{round(ftp * hi)} W)" if ftp else "")
    v = week % 3
    if role == "long":
        mins = round(long_km / 28 * 60)
        dur = f"~{mins} min" if mins < 90 else f"~{round(mins / 60, 1):g} h"
        if phase == "Base":
            text = tr("steady in zone 2{a}, even effort, cadence 85–95.", a=w(.56, .75))
        elif phase == "Build":
            m = _lerp(rel, 20, 45)
            text = tr("long ride with {m} min at sweet spot{a} mixed in.", m=m, a=w(.88, .93))
        elif phase == "Peak":
            text = tr("race simulation: 3×15 min at race watts{a}, practise fuelling.", a=w(.9, .98))
        else:
            text = tr("shorter and easy, 3×2 min openers{a}.", a=w(.95, 1.05))
        return {"dur": dur, "dist": f"~{long_km} km", "text": text, "_title": tr("Long bike ride")}
    if role == "opener":
        return {"dur": "~40 min", "dist": "~16 km", "_title": tr("Bike – sharpener"),
                "text": tr("4×1 min brisk{a} / 2 min easy.", a=w(1.05, 1.15))}
    if role in ("q1", "q2") and phase == "Taper":       # shorter, just as hard
        return {"dur": "~50 min", "dist": "~23 km", "_title": tr("Bike – short threshold"),
                "text": tr("15 min warm-up · {n}×6 min at threshold{a} (4 min easy) · cool-down.", n=3 if rel > .65 else 2, a=w(.97, 1.03))}
    if role == "q1":  # sweetspot / threshold
        if phase == "Base":
            r = _lerp(rel, 3, 4)
            return {"dur": "~75 min", "dist": "~35 km", "_title": tr("Bike – sweet spot"),
                    "text": tr("20 min warm-up · {r}×12 min sweet spot{a} (5 min easy) · cool-down.", r=r, a=w(.88, .93))}
        if phase == "Build":
            r = _lerp(rel, 2, 3)
            bvar = [
                (tr("Bike – threshold"), tr("20 min warm-up · {r}×20 min at threshold{a} (5 min easy) · cool-down.", r=r, a=w(.95, 1.05))),
                (tr("Bike – over-unders"), tr("20 min warm-up · {a}×10 min (2 min over/1 min under threshold{b}) · cool-down.", a=max(2, r), b=w(.95, 1.08))),
                (tr("Bike – long sweet spot"), tr("20 min warm-up · {a}×15 min sweet spot{b} (4 min easy) · cool-down.", a=r + 1, b=w(.88, .94))),
            ][v]
            return {"dur": "~80 min", "dist": "~38 km", "_title": bvar[0], "text": bvar[1]}
        if phase == "Peak":
            return {"dur": "~80 min", "dist": "~38 km", "_title": tr("Bike – race watts"),
                    "text": tr("20 min warm-up · 3×12 min at race watts{a} · cool-down.", a=w(.9, .98))}
    if role == "q2":  # the hard trainer session (joint-friendly intensity), rotating
        def pick(vs):
            t = vs[week % len(vs)]
            return {"dur": t[1], "dist": t[2], "_title": t[0], "text": t[3]}
        if phase == "Base":
            r = _lerp(rel, 3, 4)
            return pick([
                (tr("Bike – sweet spot"), "~70 min", "~32 km", tr("15 min warm-up · {r}×12 min sweet spot{a} (4 min easy) · cool-down.", r=r, a=w(.88, .93))),
                (tr("Bike – tempo blocks"), "~70 min", "~32 km", tr("15 min warm-up · 2×{a} min tempo{b} (5 min easy) · cool-down.", a=15 + 5 * (r - 3), b=w(.76, .87))),
                (tr("Bike – over-unders"), "~65 min", "~30 km", tr("15 min warm-up · {r}×6 min (2 min over{a} / 1 min under{b}) · cool-down.", r=r, a=w(1.0, 1.05), b=w(.88, .92))),
                (tr("Bike – cadence + sprints"), "~65 min", "~28 km", tr("10 min warm-up · 5×1 min cadence 110+ (1 min easy) · 6×15 s sprints{a} (75 s easy) · 2×10 "
                                                                           "min sweet spot{b} (4 min easy) · cool-down.", a=w(1.2, 1.6), b=w(.88, .93))),
            ])
        if phase == "Build":
            r = _lerp(rel, 4, 6)
            return pick([
                (tr("Bike – VO₂max 3 min"), "~65 min", "~30 km", tr("15 min warm-up · {r}×3 min VO₂max{a} (3 min easy) · cool-down.", r=r, a=w(1.06, 1.15))),
                (tr("Bike – 30/30"), "~60 min", "~28 km", tr("15 min warm-up · 3×{a}×(30 s hard{b} / 30 s easy), 5 min between sets · cool-down.", a=r + 4, b=w(1.15, 1.3))),
                (tr("Bike – VO₂max 5 min"), "~70 min", "~32 km", tr("15 min warm-up · {a}×5 min VO₂max{b} (4 min easy) · cool-down.", a=max(3, r - 1), b=w(1.05, 1.12))),
                (tr("Bike – threshold"), "~70 min", "~32 km", tr("15 min warm-up · 2×{a} min at threshold{b} (5 min easy) · cool-down.", a=12 + 2 * (r - 4), b=w(.95, 1.03))),
            ])
        if phase == "Peak":
            r = _lerp(rel, 5, 6)
            return pick([
                (tr("Bike – VO₂max 4 min"), "~65 min", "~30 km", tr("15 min warm-up · {r}×4 min hard{a} (4 min easy) · cool-down.", r=r, a=w(1.06, 1.2))),
                (tr("Bike – 40/20"), "~60 min", "~28 km", tr("15 min warm-up · 3×8×(40 s hard{a} / 20 s easy), 5 min between sets · cool-down.", a=w(1.1, 1.25))),
                (tr("Bike – short threshold"), "~60 min", "~28 km", tr("15 min warm-up · 3×8 min at threshold{a} (4 min easy) · cool-down.", a=w(.97, 1.03))),
            ])
    # brick
    return {"dur": "~90 min", "dist": "~40 km + 3 km", "_title": tr("Brick (bike→run)"),
            "text": tr("60–75 min on the bike at race effort{a}, then straight into a 3–5 km run, building to race "
                       "pace.", a=w(.85, .95))}


def _prescription(sport: str, kind: str, title: str, ctx: dict[str, Any]) -> dict[str, str]:
    """Return {dur, dist, text} — concrete, with explicit duration & distance."""
    p = ctx.get("paces")
    long_km = ctx.get("long_km")
    tl = title.lower()
    if kind == "rest":
        return {"dur": tr("Rest day"), "dist": "", "text": tr("Mobility, stretching, maybe strength or core. Recovery is part of training.")}
    if sport == "strength":
        big, light = _size(title) == "big", bool(ctx.get("light"))
        return {"dur": f"{BIG_MIN}–60 min" if big else "20–30 min", "dist": "", "fixed": True,
                "text": _strength_text(big, light, BIG_MIN), "exercises": _exercises(big, ctx.get("monday"), light)}
    if sport == "run":
        emin = p["easy_min_per_km"] if p else 5.6
        km = lambda mn: round(mn / emin)
        if kind == "long":
            k = max(long_km or 0, 12)  # sensible floor – a longrun is never 3 km
            return {"dur": f"~{round(k * emin)} min", "dist": f"{k:g} km",
                    "text": tr("steady at {a}–{b}/km, zone 2, even effort, able to talk.", a=p['easy_lo'], b=p['easy_hi']) if p else tr("steady long run, zone 2.")}
        if kind == "quality" and ("interval" in tl or "vo" in tl):
            return {"dur": "~60 min", "dist": "~12 km",
                    "text": tr("15 min warm-up · 5–6×1000 m @ {a}/km (10k pace), 2–3 min jog · 10 min cool-down.", a=p['interval']) if p else tr("15 min warm-up · 5–6×1000 m hard · 10 min cool-down.")}
        if kind == "quality":
            return {"dur": "~55 min", "dist": "~11 km",
                    "text": tr("15 min warm-up · 20–30 min at threshold pace {a}–{b}/km · 10 min cool-down.", a=p['tempo_lo'], b=p['tempo_hi']) if p else tr("15 min warm-up · 25 min tempo · 10 min cool-down.")}
        if kind == "recovery":
            return {"dur": "30–40 min", "dist": f"{km(30)}–{km(40)} km",
                    "text": tr("very easy, slower than {a}/km, recovery only.", a=p['easy_hi']) if p else tr("very easy, recovery only.")}
        return {"dur": "45–60 min", "dist": f"{km(45)}–{km(60)} km",
                "text": tr("easy at {a}–{b}/km, zone 2 (you can still chat).", a=p['easy_lo'], b=p['easy_hi']) if p else tr("easy run, zone 2.")}
    if sport == "bike":
        ftp = ctx.get("ftp")
        w = lambda lo, hi: f" (~{round(ftp * lo)}–{round(ftp * hi)} W)" if ftp else ""
        if kind == "long":
            lk = ctx.get("long_km")
            if lk:
                mins = round(lk / 28 * 60)  # ~28 km/h GA1
                dur = f"~{mins} min" if mins < 90 else f"~{round(mins / 60, 1):g} h"
                dist = f"~{lk:g} km"
            else:
                dur, dist = "2–3 h", "~60–90 km"
            return {"dur": dur, "dist": dist, "text": tr("steady in zone 2{a}, cadence 85–95, eat and drink every 20–30 min.", a=w(0.56, 0.75))}
        if kind == "opener":
            return {"dur": "~40 min", "dist": "~18 km", "text": tr("20 min easy · 3×2 min brisk / 3 min easy · spin down (wake up the legs).")}
        if kind == "quality" and "sweet" in tl:
            return {"dur": "~75 min", "dist": "~35 km", "text": tr("20 min warm-up · 3×12 min sweet spot{a} / 5 min easy · spin down.", a=w(0.88, 0.93))}
        if kind == "quality":
            return {"dur": "~75 min", "dist": "~38 km", "text": tr("20 min warm-up · 2×20 min threshold{a} (or 5×4 min VO₂max{b}) · spin down.", a=w(0.95, 1.05), b=w(1.06, 1.2))}
        if kind == "recovery":
            return {"dur": "45 min", "dist": "~18 km", "text": tr("very easy spin, zone 1{a}, to loosen the legs.", a=w(0.3, 0.55))}
        return {"dur": "60–90 min", "dist": "~28–42 km", "text": tr("endurance zone 2{a}, even effort, smooth high cadence.", a=w(0.56, 0.75))}
    if sport == "swim":
        if kind == "quality":
            return {"dur": "~45 min", "dist": "~1800 m", "text": tr("200 m warm-up · 8–10×100 m brisk / 20 s rest · 100 m cool-down (keep your form).")}
        return {"dur": "~40 min", "dist": "1500–2500 m", "text": tr("easy with a focus on technique (push-offs, calm body position).")}
    return {"dur": "45 min", "dist": "", "text": tr("Mobility / strength.")}


# ---------- strength: two short programmes per size that take turns by week ----------
# Made for runners and cyclists: legs, hips, back and core, nothing that needs a coach.

# (exercise, sets, repeats, what the repeats are): "" plain, "side" per side, "s" seconds, "s side" seconds per side
BIG = [
    [(tr("Squat"), 3, 6, ""), (tr("Romanian deadlift"), 3, 8, ""), (tr("Bulgarian split squat"), 3, 8, "side"),
     (tr("Standing calf raise"), 3, 12, ""), (tr("Row"), 3, 10, ""), (tr("Plank"), 3, 45, "s")],
    [(tr("Deadlift"), 3, 5, ""), (tr("Step-up onto a box"), 3, 8, "side"), (tr("Hip thrust"), 3, 10, ""),
     (tr("Seated calf raise"), 3, 15, ""), (tr("Pull-up or lat pulldown"), 3, 8, ""), (tr("Side plank"), 3, 30, "s side")],
]
SMALL = [
    [(tr("Single-leg glute bridge"), 3, 10, "side"), (tr("Side plank"), 3, 30, "s side"), (tr("Dead bug"), 3, 10, "side"),
     (tr("Single-leg calf raise"), 2, 15, "side")],
    [(tr("Lunge"), 3, 10, "side"), (tr("Plank"), 3, 45, "s"), (tr("Bird dog"), 3, 10, "side"),
     (tr("Side leg raise with a band"), 2, 15, "side")],
]


def _exercises(big: bool, monday: dt.date | None, light: bool) -> list[dict[str, Any]]:
    """The list for that week. In a light week one set less."""
    plan = (BIG if big else SMALL)[(monday.toordinal() // 7 if monday else 0) % 2]
    out = []
    for name, sets, n, unit in plan:
        sets = max(2, sets - 1) if light else sets
        amount = {"": f"{sets} × {n}", "s": f"{sets} × {n} s", "side": tr("{sets} × {n} per side", sets=sets, n=n),
                  "s side": tr("{sets} × {n} s per side", sets=sets, n=n)}[unit]
        out.append({"name": name, "sets": amount})
    return out


def _strength_text(big: bool, light: bool, minutes: int) -> str:
    if not big:
        return tr("Core, hips and stability, no weights needed. Fine to skip if it does not fit.")
    if light:
        return tr("10 min warm-up, then one set less and clearly lighter weights than usual. At least {minutes} min including mobility.", minutes=minutes)
    return tr("10 min warm-up, then heavy but clean: stop when you could still do two more. 2 min rest between sets, at least {minutes} min. "
              "Dumbbells work just as well.", minutes=minutes)
