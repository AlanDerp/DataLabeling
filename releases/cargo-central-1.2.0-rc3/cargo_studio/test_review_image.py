import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from PIL import Image, PngImagePlugin

from cargo_studio.review_server import ReviewError, ReviewStore, make_server


OWNER = {"name": "owner", "role": "annotator"}
OTHER = {"name": "other", "role": "annotator"}
REVIEWER = {"name": "reviewer", "role": "reviewer"}
FIRST = "a" * 32
SECOND = "b" * 32


def png(color, size=(32, 20), metadata=False):
    stream = BytesIO()
    notes = PngImagePlugin.PngInfo()
    if metadata:
        notes.add_text("unexpected", "private metadata")
    Image.new("RGB", size, color).save(stream, format="PNG", pnginfo=notes)
    return stream.getvalue()


class ReviewScreenshotTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = ReviewStore(Path(temporary.name))
        with self.store.connect(write=True) as db:
            for item in (FIRST, SECOND):
                db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, 0, 'pending', 0, NULL, NULL)",
                           (item, OWNER["name"], "frame", "task", "source"))
                db.execute("INSERT INTO events(item, actor, action, comment, time) VALUES (?, ?, 'submit', '', 0)",
                           (item, OWNER["name"]))
        self.first = self.store.information(OWNER, FIRST)

    def decide(self, item, action, reason="", image=None, user=REVIEWER):
        return self.store.transition(user, item["id"], action, item["status"], item["version"], reason, image)

    def assert_code(self, code, action):
        with self.assertRaises(ReviewError) as error:
            action()
        self.assertEqual(error.exception.code, code)

    def test_screenshot_scoped_to_action_and_authorized_item(self):
        first = self.first
        self.assertFalse(first["events"][0]["screenshot"])
        paused = self.decide(first, "pause", "补拍区域", png("red", metadata=True))
        resumed = self.decide(paused, "resume")
        rejected = self.decide(resumed, "reject", "需重新标注", png("green"))
        events = rejected["events"]

        self.assertEqual([event["screenshot"] for event in events], [False, True, False, True])
        reopened = ReviewStore(self.store.directory)
        for event, expected in ((events[1], (255, 0, 0)), (events[3], (0, 128, 0))):
            stored = reopened.screenshot(OWNER, FIRST, event["id"])
            self.assertEqual(reopened.screenshot(REVIEWER, FIRST, event["id"]), stored)
            with Image.open(BytesIO(stored)) as image:
                self.assertEqual(image.getpixel((0, 0)), expected)
                self.assertNotIn("unexpected", image.info)
            self.assert_code(404, lambda: reopened.screenshot(OTHER, FIRST, event["id"]))
            self.assert_code(404, lambda: reopened.screenshot(OWNER, SECOND, event["id"]))
        self.assert_code(404, lambda: reopened.screenshot(OWNER, FIRST, events[2]["id"]))

    def test_invalid_stale_or_unauthorized_feedback_leaves_no_attachment(self):
        first = self.first
        self.assert_code(400, lambda: self.decide(first, "reject", "", png("red")))
        self.assert_code(400, lambda: self.decide(first, "approve", "同意", png("red")))
        self.assert_code(400, lambda: self.decide(first, "pause", "原因", b"not an image"))
        self.assert_code(400, lambda: self.decide(first, "pause", "原因", png("red")[:30]))
        self.assert_code(403, lambda: self.decide(first, "pause", "原因", png("red"), user=OWNER))
        with patch("cargo_studio.review_server.MAX_SCREENSHOT_PIXELS", 100):
            self.assert_code(413, lambda: self.decide(first, "pause", "原因", png("red")))
        with patch("cargo_studio.review_server.MAX_SCREENSHOT", 50):
            self.assert_code(413, lambda: self.decide(first, "pause", "原因", png("red")))
        self.assertEqual(self.store.information(OWNER, FIRST), first)
        self.decide(first, "pause", "无截图也可提交")
        self.assert_code(409, lambda: self.decide(first, "reject", "过期反馈", png("red")))
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM event_screenshots").fetchone()[0], 0)

    def test_attachment_failure_rolls_back_state_and_event(self):
        with self.store.connect(write=True) as db:
            db.execute("""CREATE TRIGGER fail_attachment BEFORE INSERT ON event_screenshots
                          BEGIN SELECT RAISE(ABORT, 'missing storage'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, "missing storage"):
            self.decide(self.first, "reject", "应全量回滚", png("black"))
        self.assertEqual(self.store.information(OWNER, FIRST), self.first)

    def test_http_requires_login_and_checks_attachment_bytes(self):
        password = "review-image-test-password"
        tokens = {}
        for account in (OWNER, OTHER, REVIEWER):
            self.store.add_user(account["name"], password, account["role"])
            tokens[account["name"]] = self.store.login(account["name"], password)["token"]
        try:
            service = make_server(self.store, "127.0.0.1", 0)
        except PermissionError:
            self.skipTest("执行环境未开放本机回环端口")
        with service:
            thread = Thread(target=service.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{service.server_port}"
            route = f"/v1/items/{FIRST}"
            try:
                def call(suffix, actor=None, data=None):
                    headers = {"Authorization": "Bearer " + tokens[actor["name"]]} if actor else {}
                    if data is not None:
                        headers["Content-Type"] = "application/json"
                    payload = json.dumps(data).encode("utf-8") if data is not None else None
                    with urlopen(Request(base + suffix, data=payload, headers=headers), timeout=10) as response:
                        return response.read(), response.headers

                feedback = {"action": "pause", "expected_status": "pending", "expected_version": self.first["version"],
                            "comment": "核对点云边界", "screenshot_png": base64.b64encode(png("blue")).decode("ascii")}
                with self.assertRaises(HTTPError) as error:
                    call(route + "/action", OWNER, feedback)
                self.assertEqual(error.exception.code, 403)
                with self.assertRaises(HTTPError) as error:
                    call(route + "/action", REVIEWER, {**feedback, "screenshot_png": "!"})
                self.assertEqual(error.exception.code, 400)
                item = json.loads(call(route + "/action", REVIEWER, feedback)[0])
                image_event = item["events"][-1]
                self.assertEqual(item["action_event_id"], image_event["id"])
                self.assertTrue(image_event["screenshot"])
                self.assertEqual(json.loads(call(route, OWNER)[0])["events"][-1]["id"], image_event["id"])
                attachment = route + f"/events/{image_event['id']}/screenshot"
                for denied, code in ((None, 401), (OTHER, 404)):
                    with self.assertRaises(HTTPError) as error:
                        call(attachment, denied)
                    self.assertEqual(error.exception.code, code)
                with self.assertRaises(HTTPError) as error:
                    call(attachment.replace(FIRST, SECOND), OWNER)
                self.assertEqual(error.exception.code, 404)
                data, headers = call(attachment, OWNER)
                self.assertEqual(headers["Content-Type"], "image/png")
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertEqual(headers["X-Content-SHA256"], sha256(data).hexdigest())
                self.assertEqual(Image.open(BytesIO(data)).getpixel((0, 0)), (0, 0, 255))
            finally:
                service.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
