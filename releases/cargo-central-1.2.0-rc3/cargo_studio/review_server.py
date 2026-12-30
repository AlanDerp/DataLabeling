"""Optional team review service for immutable Cargo Studio frame snapshots."""

from __future__ import annotations

import argparse
import base64
import binascii
from contextlib import contextmanager
from getpass import getpass
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import ssl
import tempfile
import time
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import BadZipFile, ZipFile
import zlib

from .split_task import write_frame_package
from .tasks import ConflictError, TaskError, TaskStore


MAX_REQUEST = 384 * 1024**2
MAX_JSON = 16_384
MAX_SCREENSHOT = 8 * 1024**2
MAX_SCREENSHOT_PIXELS = 8_500_000
MAX_ACTION_JSON = MAX_JSON + 4 * ((MAX_SCREENSHOT + 2) // 3)
ROLES = {"annotator", "reviewer"}
_MAIL_ATOM = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_MAIL_DOMAIN_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_MAIL_NAME = re.compile(rf"{_MAIL_ATOM}(?:\.{_MAIL_ATOM})*@{_MAIL_DOMAIN_LABEL}(?:\.{_MAIL_DOMAIN_LABEL})+")
FEEDBACK_ACTIONS = {"reject", "pause"}
TRANSITIONS = {
    "approve": ("pending", "approved"), "reject": ("pending", "rejected"),
    "pause": ("pending", "paused"), "resume": ("paused", "pending"),
}


class ReviewError(ValueError):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


def _screenshot_png(value: bytes) -> bytes:
    from PIL import Image

    if not isinstance(value, bytes) or not value.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ReviewError("审核截图必须是 PNG 图片。")
    if len(value) > MAX_SCREENSHOT:
        raise ReviewError("审核截图超过 8 MiB 限制。", 413)
    try:
        with Image.open(BytesIO(value), formats=("PNG",)) as image:
            if image.width * image.height > MAX_SCREENSHOT_PIXELS:
                raise ReviewError("审核截图像素总数超过限制。", 413)
            if image.is_animated:
                raise ReviewError("请附上静态 PNG 截图。")
            image.verify()
        with Image.open(BytesIO(value), formats=("PNG",)) as image:
            canonical = BytesIO()
            pixels = image.convert("RGB")
            pixels.info.clear()
            pixels.save(canonical, format="PNG")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        if isinstance(error, ReviewError):
            raise
        raise ReviewError("审核截图不是可读取的 PNG。") from error
    if canonical.tell() > MAX_SCREENSHOT:
        raise ReviewError("审核截图编码后超过 8 MiB 限制。", 413)
    return canonical.getvalue()


def _decode_screenshot(value):
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 4 * ((MAX_SCREENSHOT + 2) // 3):
        raise ReviewError("审核截图无效或超过 8 MiB 限制。", 413)
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ReviewError("审核截图编码无效。") from error


def snapshot(store: TaskStore, task_id: str, frame_id: str, revision: int, destination: Path):
    """Capture a complete saved revision, its source points and paired images."""
    task = store.get_task(task_id)
    frame = next((item for item in task.frames if item.id == frame_id), None)
    if frame is None:
        raise TaskError("找不到待提交的帧。")
    draft = store.load_draft(task_id, frame_id)
    if revision != draft.revision:
        raise ConflictError("草稿已更新，请重新打开这一帧后提交。")
    if set(draft.labels) - {item.id for item in task.classes if item.id != 0}:
        raise TaskError("请完成所有点的六类标注后提交审核。")
    _write_snapshot(task, frame, draft.labels, revision, task.name, destination)


def _write_snapshot(task, frame, labels, revision, task_name, destination):
    write_frame_package(task, frame, labels, destination, {"frame": frame.id, "revision": revision, "task": task_name})


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def _password_hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)


class ReviewStore:
    def __init__(self, directory: Path):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.files = self.directory / "snapshots"
        self.files.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = self.directory / "review.sqlite3"
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (name TEXT PRIMARY KEY, role TEXT NOT NULL, salt BLOB NOT NULL, password BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, name TEXT NOT NULL REFERENCES accounts(name), expires INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, frame TEXT NOT NULL, task TEXT NOT NULL,
                    source TEXT NOT NULL, revision INTEGER NOT NULL, status TEXT NOT NULL, updated INTEGER NOT NULL,
                    parent TEXT REFERENCES items(id), replacement TEXT REFERENCES items(id));
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY, item TEXT NOT NULL REFERENCES items(id), actor TEXT NOT NULL,
                    action TEXT NOT NULL, comment TEXT NOT NULL, time INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS event_screenshots (
                    event INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE, png BLOB NOT NULL);
            """)

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    def add_user(self, name, password, role):
        if not isinstance(name, str) or len(name) > 254 or not (
            re.fullmatch(r"[\w.-]{2,48}", name) or
            (len(name.partition("@")[0]) <= 64 and _MAIL_NAME.fullmatch(name))
        ):
            raise ReviewError("请输入常见格式的邮箱地址，或 2–48 字符的账号名称。名称支持字母、数字、汉字、点、连字符和下划线。")
        if not isinstance(password, str) or not 12 <= len(password) <= 128 or role not in ROLES:
            raise ReviewError("密码应为 12–128 个字符，角色应为 annotator 或 reviewer。")
        salt = secrets.token_bytes(16)
        with self.connect(write=True) as db:
            try:
                db.execute("INSERT INTO accounts VALUES (?, ?, ?, ?)", (name, role, salt, _password_hash(password, salt)))
            except sqlite3.IntegrityError as error:
                raise ReviewError("该账号已存在。", 409) from error

    def login(self, name, password):
        if not isinstance(name, str) or not isinstance(password, str) or len(name) > 254 or len(password) > 128:
            raise ReviewError("账号或密码错误。", 401)
        with self.connect() as db:
            record = db.execute("SELECT role, salt, password FROM accounts WHERE name = ?", (name,)).fetchone()
        attempt = _password_hash(password, record["salt"] if record else b"\0" * 16)
        if not record or not secrets.compare_digest(attempt, record["password"]):
            raise ReviewError("账号或密码错误。", 401)
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.connect(write=True) as db:
            db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
            db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (_digest(token), name, now + 8 * 3600))
        return {"token": token, "name": name, "role": record["role"]}

    def user(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ReviewError("请先登录审核服务。", 401)
        with self.connect() as db:
            record = db.execute("""SELECT accounts.name, accounts.role FROM sessions JOIN accounts USING(name)
                                   WHERE token = ? AND expires > ?""", (_digest(token), int(time.time()))).fetchone()
        if not record:
            raise ReviewError("登录已过期，请重新登录。", 401)
        return dict(record)

    def list_items(self, user):
        query = "SELECT *, (SELECT max(id) FROM events WHERE item = items.id) AS version FROM items"
        with self.connect() as db:
            if user["role"] == "reviewer":
                rows = db.execute(query + " ORDER BY updated DESC, id DESC").fetchall()
            else:
                rows = db.execute(query + " WHERE owner = ? ORDER BY updated DESC, id DESC", (user["name"],)).fetchall()
        return [{key: row[key] for key in row.keys() if key != "source"} for row in rows]

    @staticmethod
    def get_item(db, user, item_id):
        record = db.execute("SELECT *, (SELECT max(id) FROM events WHERE item = items.id) AS version FROM items WHERE id = ?", (item_id,)).fetchone()
        if not record or (user["role"] != "reviewer" and record["owner"] != user["name"]):
            raise ReviewError("找不到审核记录。", 404)
        return record

    def information(self, user, item_id):
        with self.connect() as db:
            row = self.get_item(db, user, item_id)
            events = db.execute("""SELECT id, actor, action, comment, time, screenshots.event IS NOT NULL AS screenshot
                                   FROM events LEFT JOIN event_screenshots AS screenshots ON screenshots.event = events.id
                                   WHERE item = ? ORDER BY id""", (item_id,)).fetchall()
        return {**{key: row[key] for key in row.keys() if key != "source"},
                "events": [{**dict(event), "screenshot": bool(event["screenshot"])} for event in events]}

    def submit(self, user, archive: Path, parent: str | None = None):
        if user["role"] != "annotator":
            raise ReviewError("只有标注员可以提交。", 403)
        item_id = uuid4().hex
        try:
            with ZipFile(archive) as incoming:
                if sum(member.file_size for member in incoming.infolist()) > MAX_REQUEST:
                    raise ReviewError("审核快照的展开大小超出单帧限制。", 413)
                member = incoming.getinfo("submission.json")
                if member.file_size > MAX_JSON:
                    raise ReviewError("提交清单过大。")
                doc = json.loads(incoming.read(member))
            name, frame_id, revision = doc["task"], doc["frame"], doc["revision"]
            if (not isinstance(name, str) or not 1 <= len(name) <= 160 or not isinstance(frame_id, str)
                or type(revision) is not int or not 0 <= revision < 2**63):
                raise ReviewError("提交清单的帧号、任务名称或版本无效。")
        except (BadZipFile, KeyError, RuntimeError, TypeError, UnicodeError, ValueError, OSError, zlib.error) as error:
            if isinstance(error, ReviewError):
                raise
            raise ReviewError("提交压缩内容缺少有效的清单。") from error

        with tempfile.TemporaryDirectory(prefix=".review-", dir=self.files) as temporary:
            stage = Path(temporary)
            store = TaskStore(stage / "store")
            task = store.import_package(archive)
            if len(task.frames) != 1 or task.frames[0].id != frame_id or {item.id for item in task.classes} != set(range(7)):
                raise ReviewError("审核包应包含一个与清单同号的帧，采用六类配置。")
            frame, = task.frames
            if frame.initial_labels_path is None:
                raise ReviewError("审核包缺少完整的逐点标签。")
            product = stage / "record"
            product.mkdir(mode=0o700)
            store.export_pcd(task.id, frame_id, product / "approved.pcd", expected_revision=0)
            draft = store.load_draft(task.id, frame_id)
            _write_snapshot(task, frame, draft.labels, revision, name, product / "snapshot.zip")
            digest = hashlib.sha256()
            with frame.pcd_path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024**2), b""):
                    digest.update(chunk)
            source = digest.hexdigest()
            now = int(time.time())
            destination = self.files / item_id
            moved = False
            try:
                with self.connect(write=True) as db:
                    if parent:
                        original = self.get_item(db, user, parent)
                        if original["status"] != "rejected" or original["replacement"] is not None:
                            raise ReviewError("只有尚未重提交的驳回记录可以作为上一版本。", 409)
                        if original["frame"] != frame_id or original["source"] != source:
                            raise ReviewError("重提交必须使用同一帧和原始点序。", 409)
                    db.execute("INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                               (item_id, user["name"], frame_id, name, source, revision, "pending", now, parent))
                    db.execute("INSERT INTO events(item, actor, action, comment, time) VALUES (?, ?, ?, ?, ?)",
                               (item_id, user["name"], "resubmit" if parent else "submit", "", now))
                    if parent:
                        db.execute("UPDATE items SET replacement = ?, updated = ? WHERE id = ?", (item_id, now, parent))
                    os.replace(product, destination)
                    moved = True
            except (OSError, sqlite3.Error):
                if moved:
                    shutil.rmtree(destination)
                raise
        return self.information(user, item_id)

    def transition(self, user, item_id, action, expected, version, comment, screenshot=None):
        if user["role"] != "reviewer":
            raise ReviewError("只有审核员可以改变审核状态。", 403)
        if not isinstance(action, str) or action not in TRANSITIONS or not isinstance(comment, str) or len(comment) > 1000:
            raise ReviewError("审核操作或备注无效。")
        if action in FEEDBACK_ACTIONS and not comment.strip():
            raise ReviewError("请填写驳回或挂起原因。")
        if screenshot is not None:
            if action not in FEEDBACK_ACTIONS:
                raise ReviewError("仅驳回或挂起操作可以附上截图。")
            screenshot = _screenshot_png(screenshot)
        before, after = TRANSITIONS[action]
        with self.connect(write=True) as db:
            item = self.get_item(db, user, item_id)
            if item["status"] != before or item["status"] != expected or item["version"] != version:
                raise ReviewError("审核状态已经变化，请刷新后重试。", 409)
            now = int(time.time())
            db.execute("UPDATE items SET status = ?, updated = ? WHERE id = ?", (after, now, item_id))
            event = db.execute("INSERT INTO events(item, actor, action, comment, time) VALUES (?, ?, ?, ?, ?)",
                               (item_id, user["name"], action, comment.strip(), now))
            event_id = event.lastrowid
            if screenshot is not None:
                db.execute("INSERT INTO event_screenshots VALUES (?, ?)", (event_id, screenshot))
        return {**self.information(user, item_id), "action_event_id": event_id}

    def screenshot(self, user, item_id, event_id):
        with self.connect() as db:
            self.get_item(db, user, item_id)
            row = db.execute("""SELECT png FROM event_screenshots JOIN events ON events.id = event_screenshots.event
                                WHERE events.item = ? AND events.id = ?""", (item_id, event_id)).fetchone()
        if row is None:
            raise ReviewError("找不到该条反馈的截图。", 404)
        return row["png"]

    def file(self, user, item_id, kind):
        with self.connect() as db:
            item = self.get_item(db, user, item_id)
        if kind == "pcd" and item["status"] != "approved":
            raise ReviewError("审核通过后才可以下载成品。", 409)
        return self.files / item_id / ("approved.pcd" if kind == "pcd" else "snapshot.zip")


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(60)
        super().setup()

    def send_json(self, value, status=200):
        content = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def length(self, limit):
        value = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"\d{1,12}", value) or not 0 < int(value) <= limit:
            raise ReviewError("请求体为空或超出服务大小限制。", 413)
        return int(value)

    def read_json(self, limit=MAX_JSON):
        try:
            value = json.loads(self.rfile.read(self.length(limit)))
            if not isinstance(value, dict):
                raise ValueError
            return value
        except (ValueError, UnicodeError) as error:
            if isinstance(error, ReviewError):
                raise
            raise ReviewError("请求体必须是 JSON 对象。") from error

    def receive_snapshot(self, user):
        if user["role"] != "annotator":
            raise ReviewError("只有标注员可以提交。", 403)
        count = self.length(MAX_REQUEST)
        parent = self.headers.get("X-Replaces")
        if parent is not None and not re.fullmatch(r"[0-9a-f]{32}", parent):
            raise ReviewError("上一个审核记录编号不正确。")
        with tempfile.TemporaryDirectory(prefix=".upload-", dir=self.server.store.files) as directory:
            path = Path(directory) / "snapshot.zip"
            with path.open("xb") as out:
                while count:
                    chunk = self.rfile.read(min(count, 1024**2))
                    if not chunk:
                        raise ReviewError("上传文件未传完。")
                    out.write(chunk)
                    count -= len(chunk)
            return self.server.store.submit(user, path, parent)

    def send_file(self, path):
        with path.open("rb") as source:
            digest = hashlib.sha256()
            for chunk in iter(lambda: source.read(1024**2), b""):
                digest.update(chunk)
            source.seek(0)
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("X-Content-SHA256", digest.hexdigest())
            self.end_headers()
            shutil.copyfileobj(source, self.wfile)

    def send_screenshot(self, png):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(png)))
        self.send_header("X-Content-SHA256", hashlib.sha256(png).hexdigest())
        self.end_headers()
        self.wfile.write(png)

    def dispatch(self):
        path = urlsplit(self.path).path
        store = self.server.store
        if self.command == "POST" and path == "/v1/login":
            body = self.read_json()
            return self.send_json(store.login(body.get("name"), body.get("password")))
        authorization = self.headers.get("Authorization", "")
        user = store.user(authorization[7:] if authorization.startswith("Bearer ") else "")
        if path == "/v1/items":
            if self.command == "GET":
                return self.send_json(store.list_items(user))
            if self.command == "POST":
                return self.send_json(self.receive_snapshot(user), 201)
        image = re.fullmatch(r"/v1/items/([0-9a-f]{32})/events/([1-9][0-9]{0,17})/screenshot", path)
        if self.command == "GET" and image:
            return self.send_screenshot(store.screenshot(user, image[1], int(image[2])))
        match = re.fullmatch(r"/v1/items/([0-9a-f]{32})(?:/(snapshot|pcd|action))?", path)
        if match:
            item, operation = match.groups()
            if self.command == "GET" and operation is None:
                return self.send_json(store.information(user, item))
            if self.command == "GET" and operation in ("snapshot", "pcd"):
                return self.send_file(store.file(user, item, operation))
            if self.command == "POST" and operation == "action":
                if user["role"] != "reviewer":
                    raise ReviewError("只有审核员可以改变审核状态。", 403)
                body = self.read_json(MAX_ACTION_JSON)
                return self.send_json(store.transition(user, item, body.get("action"), body.get("expected_status"),
                                                       body.get("expected_version"), body.get("comment", ""),
                                                       _decode_screenshot(body.get("screenshot_png"))))
        raise ReviewError("此审核接口不存在。", 404)

    def handle_api(self):
        try:
            self.dispatch()
        except ReviewError as error:
            self.send_json({"error": str(error)}, error.code)
        except (TaskError, ValueError, UnicodeError) as error:
            self.send_json({"error": str(error)}, 400)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except (OSError, sqlite3.Error) as error:
            self.log_error("%r", error)
            self.send_json({"error": "审核服务无法读取或写入数据，请检查服务端。"}, 500)

    do_GET = do_POST = handle_api


def make_server(store: ReviewStore, host: str, port: int, cert: Path | None = None, key: Path | None = None):
    if (cert is None) != (key is None):
        raise ReviewError("请同时指定 TLS 证书和私钥。")
    if not cert and host not in ("127.0.0.1", "localhost"):
        raise ReviewError("监听内网地址须配置 TLS 证书；反向代理请绑定 127.0.0.1。")
    if cert:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
    server = ThreadingHTTPServer((host, port), Handler)
    server.store = store
    if cert:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path.home() / ".local/share/cargo-studio-review", help="审核数据目录")
    sub = parser.add_subparsers(dest="mode", required=True)
    add = sub.add_parser("add-user", help="建立一个标注员或审核员账号")
    add.add_argument("name")
    add.add_argument("role", choices=sorted(ROLES))
    serve = sub.add_parser("serve", help="启动审核接口")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--cert", type=Path)
    serve.add_argument("--key", type=Path)
    args = parser.parse_args(argv)
    try:
        store = ReviewStore(args.data)
        if args.mode == "add-user":
            password = getpass("新账号密码（至少 12 字符）：")
            if getpass("再次输入：") != password:
                raise ReviewError("两次输入的密码不一致。")
            store.add_user(args.name, password, args.role)
            print(f"已建立账号 {args.name}（{args.role}）。")
            return
        with make_server(store, args.host, args.port, args.cert, args.key) as server:
            protocol = "https" if args.cert else "http"
            print(f"审核服务监听 {protocol}://{args.host}:{args.port}", flush=True)
            server.serve_forever()
    except (ReviewError, OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"审核服务：{error}\n")
    except KeyboardInterrupt:
        return


if __name__ == "__main__":
    main()
