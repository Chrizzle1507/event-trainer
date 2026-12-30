"""Hands a bike session to Indoor TRAINer, a separate program that steers an indoor trainer. Optional: without it nothing here is shown."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from .i18n import tr

URL = os.environ.get("INDOOR_TRAINER_URL", "http://127.0.0.1:8791")
KINDS = ("easy", "endurance", "recovery", "long", "quality", "opener")
_open = urllib.request.build_opener(urllib.request.ProxyHandler({})).open       # never through a proxy, it is this computer


def running() -> bool:
    try:
        with _open(f"{URL}/api/hello", timeout=.5) as r:
            return json.loads(r.read()).get("app") == "indoor-trainer"
    except (OSError, ValueError, AttributeError):
        return False


def ride(day: dict[str, Any]) -> dict[str, Any] | None:
    """The open bike session of a day, first or second one."""
    return next((s for s in (day, day.get("second")) if s and s.get("sport") == "bike" and s.get("kind") in KINDS
                 and not (s.get("done") or s.get("skipped") or day.get("past"))), None)


def send(session: dict[str, Any], date: str) -> dict[str, Any]:
    body = json.dumps({"date": date, **{k: session.get(k) for k in ("sport", "kind", "title", "detail")}}).encode()
    try:
        with _open(urllib.request.Request(f"{URL}/api/inbox", body, {"Content-Type": "application/json"}), timeout=5) as r:
            return {"name": session["title"], "url": json.loads(r.read())["url"]}
    except urllib.error.HTTPError as e:
        raise RuntimeError(tr("Indoor TRAINer cannot read the steps of this session.")) from e
    except (OSError, ValueError, KeyError) as e:
        raise RuntimeError(tr("Indoor TRAINer does not answer. Start it and try again.")) from e
