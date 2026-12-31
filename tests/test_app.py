"""The web side: every page answers, other websites are kept out, the translation is complete."""
import ast
import asyncio
import json
import re
import unittest
from pathlib import Path

from tests.base import Case

from app import db, i18n, main, workouts

ROOT = Path(__file__).resolve().parent.parent
OWN = "127.0.0.1:8771"


def call(method: str, path: str, body: dict | None = None, **headers: str) -> int:
    """One request straight into the app, without a server. → status code"""
    head = {"host": OWN, "content-type": "application/json", **{k.replace("_", "-").lower(): v for k, v in headers.items()}}
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "path": path, "raw_path": path.encode(),
             "query_string": b"", "root_path": "", "scheme": "http", "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8771),
             "headers": [(k.encode(), v.encode()) for k, v in head.items()]}
    status = []

    async def run() -> None:
        sent = iter([{"type": "http.request", "body": json.dumps(body).encode() if body else b"", "more_body": False}])

        async def receive() -> dict:
            return next(sent, {"type": "http.disconnect"})

        async def send(message: dict) -> None:
            if message["type"] == "http.response.start":
                status.append(message["status"])

        await main.app(scope, receive, send)

    asyncio.run(asyncio.wait_for(run(), 30))
    return status[0]


class Web(Case):
    def setUp(self) -> None:
        super().setUp()
        self.train(8)

    def test_pages(self) -> None:
        eid = self.event(42.195, 14)["id"]
        for path in ("/", "/plan", "/api/events", "/api/week-config", "/api/focus", f"/api/plan-overview/{eid}"):
            self.assertEqual(call("GET", path), 200, path)

    def test_page_asks_only_for_files_that_exist(self) -> None:
        page = main._page("en")
        for name in re.findall(r'(?:src|href)="/static/([^"?]+)', page):
            self.assertTrue((main.BASE / "static" / name).exists(), name)
        self.assertEqual("local.css" in page, (main.BASE / "static" / "local.css").exists())

    def test_first_start_shows_no_invented_plan(self) -> None:
        with db.get_conn() as con:
            con.execute("DELETE FROM activities")
            con.execute("DELETE FROM settings")
        self.assertTrue(main.status()["fresh"])
        db.set_setting("week_config", {"sessions": {"run": 3}})
        self.assertFalse(main.status()["fresh"])

    def test_own_page_may_write(self) -> None:
        body = {"name": "A", "date": "2027-06-06", "sport": "run", "target_distance_km": 10}
        self.assertEqual(call("POST", "/api/events", body, origin=f"http://{OWN}"), 200)
        self.assertEqual(call("POST", "/api/events", body, host="localhost:8771", origin="http://localhost:8771"), 200)

    def test_other_websites_may_not(self) -> None:
        self.assertEqual(call("GET", "/api/events", host="evil.example"), 403)
        week = {"week_monday": "2027-03-01"}
        for headers in ({"origin": "https://evil.example"}, {"origin": "null"}, {"origin": "http://127.0.0.1:9999"}, {"sec_fetch_site": "cross-site"}):
            self.assertEqual(call("POST", "/api/plan/rebalance", week, **headers), 403, headers)


class Translation(unittest.TestCase):
    def test_stored_strength_titles(self) -> None:
        for titles, now in ((("Strength (big)", "Kraft groß", "Full-body strength", "Ganzkörperkraft"), ("Full-body strength", "Ganzkörperkraft", "big")),
                            (("Strength (small)", "Kraft klein", "Core strength", "Rumpfkraft"), ("Core strength", "Rumpfkraft", "small"))):
            for found in map(i18n.canon, titles):
                self.assertEqual((i18n.localize(found, "en"), i18n.localize(found, "de"), workouts._size(found)), now)

    def test_german_is_complete(self) -> None:
        catalog = json.loads((ROOT / "app/locales/de.json").read_text(encoding="utf-8"))
        known = set(catalog["server"]) | set(catalog["ui"])
        for file in (ROOT / "app").glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args and isinstance(node.args[0], ast.Constant):
                    self.assertIn(node.args[0].value, known, file.name)


if __name__ == "__main__":
    unittest.main()
