"""Bike sessions for Indoor TRAINer: the right one is sent, and nothing breaks when the program is not there."""
import datetime as dt
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from tests.base import Case, Day, config

from app import db, i18n, indoor, main, suggestions


class Fake(BaseHTTPRequestHandler):
    got: list = []
    answer = 200

    def do_POST(self) -> None:
        Fake.got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.reply(Fake.answer, {"id": "x", "url": "http://127.0.0.1:1/"})

    def reply(self, code: int, body: dict) -> None:
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *_: object) -> None:
        pass


class Indoor(Case):
    def setUp(self) -> None:
        super().setUp()
        server = HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Fake.got, Fake.answer = [], 200
        p = patch.object(indoor, "URL", f"http://127.0.0.1:{server.server_port}")
        p.start()
        self.addCleanup(p.stop)

    def test_sends_the_steps(self) -> None:
        db.set_setting("language", "de")
        self.train(10)
        for days in range(1, 60, 3):
            self.activity((Day.now - dt.timedelta(days), "bike", 35, 80))
        self.event(90, 8, "bike", cfg=config(run=1, bike=3))
        plan = suggestions.build()
        day = next(d for d in plan["week"] + plan["next_week"] if indoor.ride(d) and d["kind"] == "quality")
        r = main.workout_indoor(main.WorkoutPushIn(date=day["date"]))
        self.assertTrue(r["url"])
        sent = Fake.got[0]
        self.assertEqual((sent["date"], sent["sport"], sent["kind"]), (day["date"], "bike", "quality"))
        self.assertTrue(sent["detail"]["blocks"])
        self.assertEqual(sent["title"], i18n.localize(day["title"], "de"))
        with patch.object(indoor, "URL", "http://127.0.0.1:9"), self.assertRaises(main.HTTPException) as e:
            main.workout_indoor(main.WorkoutPushIn(date=day["date"]))
        self.assertIn("nicht installiert", i18n.localize(e.exception.detail, "de"))         # the reason arrives in the reader's language

    def test_which_session(self) -> None:
        bike, run = {"sport": "bike", "kind": "easy"}, {"sport": "run", "kind": "easy"}
        self.assertEqual(indoor.ride({**run, "second": bike}), bike)
        for day in (run, {**bike, "done": True}, {**bike, "past": True}, {**bike, "skipped": True}, {**bike, "kind": "brick"}, {**bike, "kind": "rest"}):
            self.assertIsNone(indoor.ride(day))
        with self.assertRaises(main.HTTPException) as e:
            main.workout_indoor(main.WorkoutPushIn(date=Day.now.replace(year=2030).isoformat()))
        self.assertEqual(e.exception.status_code, 404)

    def test_refused_or_not_there(self) -> None:
        session = {"sport": "bike", "kind": "easy", "title": "x", "detail": {}}
        Fake.answer = 422
        with self.assertRaisesRegex(RuntimeError, "steps"):
            indoor.send(session, "2027-03-01")
        with patch.object(indoor, "URL", "http://127.0.0.1:9"):
            with self.assertRaisesRegex(RuntimeError, "Start it.*not installed"):
                indoor.send(session, "2027-03-01")


if __name__ == "__main__":
    unittest.main()
