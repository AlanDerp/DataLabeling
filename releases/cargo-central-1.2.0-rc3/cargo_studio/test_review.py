from array import array
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

from cargo_studio.review_server import ReviewError, ReviewStore, make_server, snapshot
from cargo_studio.tasks import TaskError, TaskStore
from cargo_studio.test_tasks import FRAME, PACKAGE


class AccountTests(unittest.TestCase):
    def test_email_and_legacy_logins(self):
        with TemporaryDirectory() as directory:
            server = ReviewStore(Path(directory))
            password = "test-password-0123"
            for name in ("中文账号_02", "operator.first+qa@example.com", "a" * 48 + "@staff.example.cn"):
                server.add_user(name, password, "annotator")
                session = server.login(name, password)
                self.assertEqual(server.user(session["token"])["name"], name)
            for name in ("person@example", "invalid..local@example.com", "person@<example>.com"):
                with self.assertRaisesRegex(ReviewError, "邮箱地址"):
                    server.add_user(name, password, "reviewer")


@unittest.skipUnless(PACKAGE.with_suffix(".zip").is_file(), "真实任务包未放在工作区")
class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.server = ReviewStore(self.root / "server")
        self.password = "local-test-only-pass"
        for name, role in (("第一标注员", "annotator"), ("第二标注员", "annotator"), ("审核人员", "reviewer")):
            self.server.add_user(name, self.password, role)
        self.annotator = self.server.user(self.server.login("第一标注员", self.password)["token"])
        self.other = self.server.user(self.server.login("第二标注员", self.password)["token"])
        self.reviewer = self.server.user(self.server.login("审核人员", self.password)["token"])
        self.local = TaskStore(self.root / "local")
        self.task = self.local.import_package(PACKAGE.with_suffix(".zip"))
        self.labels = array("H", [1]) * self.task.frames[0].point_count

    def make_snapshot(self, filename, expected):
        self.local.save_draft(self.task.id, FRAME, self.labels, expected_revision=expected)
        path = self.root / filename
        snapshot(self.local, self.task.id, FRAME, expected + 1, path)
        return path

    def decide(self, item, action, reason=""):
        return self.server.transition(self.reviewer, item["id"], action, item["status"], item["version"], reason)

    def test_immutable_versions_and_durable_approval(self):
        with self.assertRaisesRegex(TaskError, "完成所有点"):
            snapshot(self.local, self.task.id, FRAME, 0, self.root / "unfinished.zip")
        first = self.make_snapshot("first.zip", 0)
        item = self.server.submit(self.annotator, first)
        original_zip = self.server.file(self.reviewer, item["id"], "snapshot")
        original_hash = sha256(original_zip.read_bytes()).hexdigest()
        with self.assertRaisesRegex(ReviewError, "审核通过"):
            self.server.file(self.reviewer, item["id"], "pcd")
        with self.assertRaisesRegex(ReviewError, "找不到"):
            self.server.file(self.other, item["id"], "snapshot")
        with self.assertRaisesRegex(ReviewError, "只有审核员"):
            self.server.transition(self.annotator, item["id"], "approve", "pending", item["version"], "")
        paused = self.decide(item, "pause", "等待补图")
        self.assertEqual(paused["status"], "paused")
        resumed = self.decide(paused, "resume")
        with self.assertRaisesRegex(ReviewError, "状态已经变化"):
            self.decide(item, "approve")
        rejected = self.decide(resumed, "reject", "补标复核区域")
        self.assertEqual(rejected["status"], "rejected")
        self.labels[7] = 5
        second = self.make_snapshot("second.zip", 1)
        new = self.server.submit(self.annotator, second, rejected["id"])
        self.assertEqual(new["parent"], rejected["id"])
        with self.assertRaisesRegex(ReviewError, "尚未重提交"):
            self.server.submit(self.annotator, second, rejected["id"])
        approved = self.decide(new, "approve", "已复核")
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(sha256(original_zip.read_bytes()).hexdigest(), original_hash)
        with ZipFile(self.server.file(self.reviewer, new["id"], "snapshot")) as copied:
            doc = json.loads(copied.read("submission.json"))
            self.assertEqual(doc["revision"], 2)
            self.assertEqual(struct.unpack_from("<I", copied.read(f"labels/{FRAME}.label"), 4 * 7)[0], 5)
        reopened = ReviewStore(self.server.directory)
        out = reopened.file(self.annotator, approved["id"], "pcd")
        source = self.task.frames[0].pcd_path.read_bytes().split(b"DATA binary\n", 1)[1]
        result = out.read_bytes().split(b"DATA binary\n", 1)[1]
        self.assertEqual(b"".join(result[index:index+16] for index in range(0, len(result), 18)), source)
        self.assertEqual(struct.unpack_from("<H", result, 7*18 + 16)[0], 5)
        self.assertEqual(reopened.list_items(self.other), [])
        self.assertEqual(reopened.information(self.annotator, rejected["id"])["replacement"], approved["id"])
        self.assertEqual([event["action"] for event in approved["events"]], ["resubmit", "approve"])
        with self.assertRaisesRegex(ReviewError, "TLS"):
            make_server(reopened, "0.0.0.0", 0)

    @unittest.skipUnless(os.environ.get("CARGO_REVIEW_HTTP_TEST") == "1", "需启用本机回环网络测试")
    def test_auth_upload_http_and_checksummed_download(self):
        bundle = self.make_snapshot("upload.zip", 0)
        with make_server(self.server, "127.0.0.1", 0) as service:
            thread = Thread(target=service.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{service.server_port}"
            try:
                def call(route, token="", payload=None, archive=None):
                    headers = {"Authorization": f"Bearer {token}"} if token else {}
                    if payload is not None:
                        headers["Content-Type"] = "application/json"
                        payload = json.dumps(payload).encode("utf-8")
                    if archive:
                        headers["Content-Type"] = "application/zip"
                        headers["Content-Length"] = str(archive.stat().st_size)
                        with archive.open("rb") as request_body:
                            with urlopen(Request(base + route, headers=headers, data=request_body), timeout=15) as response:
                                return response.read(), response.headers
                    with urlopen(Request(base + route, headers=headers, data=payload), timeout=15) as response:
                        return response.read(), response.headers

                with self.assertRaises(HTTPError) as unauthenticated:
                    call("/v1/items")
                self.assertEqual(unauthenticated.exception.code, 401)
                annotator = json.loads(call("/v1/login", payload={"name": self.annotator["name"], "password": self.password})[0])
                reviewer = json.loads(call("/v1/login", payload={"name": self.reviewer["name"], "password": self.password})[0])
                item = json.loads(call("/v1/items", annotator["token"], archive=bundle)[0])
                route = f"/v1/items/{item['id']}"
                call(route + "/action", reviewer["token"], {"action": "approve", "expected_status": "pending",
                                                              "expected_version": item["version"]})
                product, headers = call(route + "/pcd", annotator["token"])
                self.assertEqual(sha256(product).hexdigest(), headers["X-Content-SHA256"])
                self.assertIn(b"FIELDS x y z intensity label_id", product.split(b"DATA binary\n", 1)[0])
            finally:
                service.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
