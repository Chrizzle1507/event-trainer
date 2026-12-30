"""Languages. The code speaks English only; other languages live in app/locales/<code>.json.

`tr("Long run ({km} km)", km=12)` returns a normal string (the English text) that also
remembers how it was built. All planning logic compares English texts, and `localize()`
turns a finished answer into the reader's language right before it leaves the server.

Adding a language: copy locales/de.json, translate the right-hand sides, add it to NAMES.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable

LOCALES = Path(__file__).resolve().parent / "locales"
NAMES = {"en": "English", "de": "Deutsch"}
COMMA = {"de"}                       # languages that write 1,5 instead of 1.5
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class Msg(str):
    """An English string that can say the same thing in another language."""
    render: Callable[[str], str]

    def __add__(self, other: str) -> "Msg":
        return _msg(lambda lang: say(self, lang) + say(other, lang))

    def __radd__(self, other: str) -> "Msg":
        return _msg(lambda lang: say(other, lang) + say(self, lang))


def _msg(render: Callable[[str], str]) -> Msg:
    out = Msg(render("en"))
    out.render = render
    return out


def say(x: Any, lang: str) -> Any:
    return x.render(lang) if isinstance(x, Msg) else x


@functools.lru_cache(maxsize=None)
def catalog(lang: str) -> dict[str, dict[str, str]]:
    """{"server": {English: translation}, "ui": {...}}; "ui" is what the page itself says."""
    if lang == "en" or lang not in NAMES:
        return {"server": {}, "ui": {}}
    return json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))


def tr(text: str, /, **args: Any) -> Msg:
    def render(lang: str) -> str:
        both = catalog(lang)
        found = both["server"].get(text) or both["ui"].get(text) or text
        return found.format(**{k: say(v, lang) for k, v in args.items()})
    return _msg(render)


def join(sep: str, parts: Iterable[str]) -> Msg:
    parts = list(parts)
    return _msg(lambda lang: say(sep, lang).join(say(p, lang) for p in parts))


def apply(fn: Callable[[str], str], text: str) -> str:
    """fn(text), done separately for every language."""
    return _msg(lambda lang: fn(str(say(text, lang)))) if isinstance(text, Msg) else fn(text)


def num(x: float, digits: int = 1) -> Msg:
    """1.50 → 1.5 (en) or 1,5 (de), with a real minus sign."""
    s = f"{x:.{digits}f}"
    s = (s.rstrip("0").rstrip(".") if "." in s else s).replace("-", "−")
    return _msg(lambda lang: s.replace(".", ",") if lang in COMMA else s)


def day(d: dt.date) -> Msg:
    """30 Dec (en) or 30.12. (de)."""
    return _msg(lambda lang: f"{d:%d.%m.}" if lang == "de" else f"{d.day} {MONTHS[d.month - 1]}")


def why(e: Exception) -> str:
    """Text of an error, still translatable."""
    return e.args[0] if e.args and isinstance(e.args[0], Msg) else str(e)


def localize(x: Any, lang: str) -> Any:
    """The same answer with every text in `lang`."""
    if isinstance(x, Msg):
        return x.render(lang)
    if isinstance(x, dict):
        return {say(k, lang): localize(v, lang) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [localize(v, lang) for v in x]
    return x


# ---------- texts that were stored ----------
# A session you picked by hand is saved with its title, in whatever language the page had.

RENAMED = {"Strength (big)": "Full-body strength", "Kraft groß": "Full-body strength",       # titles of older versions
           "Strength (small)": "Core strength", "Kraft klein": "Core strength"}


@functools.lru_cache(maxsize=None)
def _known() -> tuple[dict[str, str], list[tuple[re.Pattern[str], str]]]:
    exact: dict[str, str] = dict(RENAMED)
    patterns: list[tuple[re.Pattern[str], str]] = []
    for lang in NAMES:
        for part in ("ui", "server"):
            for en, other in catalog(lang)[part].items():
                for text in (en, other):
                    if "{" not in text:
                        exact[text] = en
                    elif part == "server" and en.startswith("Long run"):
                        rx = re.sub(r"\\\{(\w+)\\\}", r"(?P<\1>.+?)", re.escape(text))
                        patterns.append((re.compile(rx), en))
    return exact, patterns


def canon(text: str | None) -> str:
    """A stored title in any language → the translatable English one."""
    exact, patterns = _known()
    if not text:
        return text or ""
    if text in exact:
        return tr(exact[text])
    for rx, en in patterns:
        if m := rx.fullmatch(text):
            return tr(en, **m.groupdict())
    return text


INTENSITY = {"leicht": "easy", "mittel": "moderate", "hart": "hard"}     # stored before the app spoke English


def pick(header: str | None) -> str:
    """First language of an Accept-Language header that exists here."""
    for part in (header or "").split(","):
        code = part.split(";")[0].strip()[:2].lower()
        if code in NAMES:
            return code
    return "en"


DAY_NAMES = [tr("Mon"), tr("Tue"), tr("Wed"), tr("Thu"), tr("Fri"), tr("Sat"), tr("Sun")]
