"""Qt entry point for the optional team review service."""

from __future__ import annotations

import base64
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W

from .review_server import FEEDBACK_ACTIONS, MAX_SCREENSHOT, ReviewError, snapshot
from .snapshot_view import inspect as inspect_snapshot
from .tasks import TaskStore


_STATUS = {"pending": "待审", "approved": "已通过", "rejected": "已驳回", "paused": "已挂起"}
_ACTION = {"submit": "提交", "resubmit": "重提交", "approve": "通过", "reject": "驳回", "pause": "挂起", "resume": "恢复"}
_ROLES = {"annotator": "标注员", "reviewer": "审核员"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _Client:
    def __init__(self, url):
        try:
            parsed = urlsplit(url.strip())
            if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError
            if parsed.scheme != "https" and (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1"}):
                raise ValueError
            if parsed.port is not None and not parsed.port:
                raise ValueError
        except ValueError as error:
            raise ReviewError("请填写 HTTPS 审核服务地址，本机地址可使用 HTTP。") from error
        self.url = url.strip().rstrip("/")
        self.token = ""
        self.opener = build_opener(ProxyHandler({}), _NoRedirect())

    def request(self, route, *, body=None, upload=None, parent=None, download=None, image=False):
        headers = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if body is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        try:
            if upload is not None:
                headers["Content-Type"] = "application/zip"
                headers["Content-Length"] = str(upload.stat().st_size)
                if parent:
                    headers["X-Replaces"] = parent
                with upload.open("rb") as data:
                    with self.opener.open(Request(self.url + route, data=data, headers=headers), timeout=90) as response:
                        return json.load(response)
            with self.opener.open(Request(self.url + route, data=body, headers=headers), timeout=90) as response:
                if image:
                    header = response.headers.get("Content-Length", "")
                    if (response.headers.get_content_type() != "image/png" or not header.isdecimal() or
                        len(header) > 9 or not 0 < int(header) <= MAX_SCREENSHOT):
                        raise ReviewError("审核服务返回了无效的图片附件。")
                    png = response.read(int(header))
                    if len(png) != int(header) or sha256(png).hexdigest() != response.headers.get("X-Content-SHA256"):
                        raise ReviewError("审核截图校验失败，请重新打开。")
                    return png
                if download is not None:
                    with download.open("xb") as out:
                        digest = sha256()
                        for chunk in iter(lambda: response.read(1024**2), b""):
                            out.write(chunk)
                            digest.update(chunk)
                    if digest.hexdigest() != response.headers.get("X-Content-SHA256"):
                        raise ReviewError("下载文件校验失败，请重新下载。")
                    return download
                return json.load(response)
        except HTTPError as error:
            try:
                message = json.loads(error.read(16384))["error"]
            except (ValueError, KeyError, TypeError):
                message = f"审核服务返回 HTTP {error.code}。"
            raise ReviewError(message, error.code) from error
        except (URLError, TimeoutError) as error:
            raise ReviewError(f"连接审核服务失败，请检查地址、网络和 TLS 证书。\n{error}") from error


class _Signals(C.QObject):
    done = C.pyqtSignal(object, object)


class _Worker(C.QRunnable):
    def __init__(self, operation):
        super().__init__()
        self.operation = operation
        self.signals = _Signals()

    def run(self):
        try:
            value = self.operation()
        except Exception as error:
            self.signals.done.emit(None, error)
        else:
            self.signals.done.emit(value, None)


def _show_image(parent, png):
    picture = G.QPixmap()
    if not picture.loadFromData(png, "PNG"):
        W.QMessageBox.warning(parent, "审核截图", "无法显示该反馈的截图。")
        return
    dialog = W.QDialog(parent)
    dialog.setWindowTitle("审核反馈截图")
    dialog.resize(min(1100, picture.width() + 42), min(760, picture.height() + 72))
    layout = W.QVBoxLayout(dialog)
    scroll = W.QScrollArea()
    scroll.setAlignment(C.Qt.AlignmentFlag.AlignCenter)
    label = W.QLabel()
    label.setPixmap(picture)
    scroll.setWidget(label)
    layout.addWidget(scroll, 1)
    close = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Close)
    close.rejected.connect(dialog.reject)
    layout.addWidget(close)
    dialog.exec()


class _FeedbackDialog(W.QDialog):
    def __init__(self, parent, action, png):
        super().__init__(parent)
        self.setWindowTitle(_ACTION[action])
        self.resize(520, 260)
        layout = W.QVBoxLayout(self)
        layout.addWidget(W.QLabel("审核意见（必填）"))
        self.comment = W.QPlainTextEdit()
        layout.addWidget(self.comment, 1)
        self.attach = W.QCheckBox("附上这条记录的已截取画面")
        self.attach.setEnabled(png is not None)
        layout.addWidget(self.attach)
        if png is None:
            layout.addWidget(W.QLabel("先打开只读检查快照，即可截取当前审核图。"))
        else:
            preview = W.QPushButton("预览已截取画面")
            preview.clicked.connect(lambda: _show_image(self, png))
            layout.addWidget(preview)
        buttons = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok | W.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(W.QDialogButtonBox.StandardButton.Ok).setText("提交反馈")
        buttons.button(W.QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.comment.setFocus()

    def accept(self):
        comment = self.comment.toPlainText().strip()
        if not comment or len(comment) > 1000:
            W.QMessageBox.warning(self, "审核意见", "请填写 1–1000 字的原因后再提交。")
            return
        super().accept()


class _HistoryDialog(W.QDialog):
    def __init__(self, parent, item, events):
        super().__init__(parent)
        self.setWindowTitle("审核记录")
        self.resize(620, 440)
        layout = W.QVBoxLayout(self)
        self.events = events
        self.listing = W.QListWidget()
        for event in events:
            stamp = datetime.fromtimestamp(event["time"]).strftime("%Y-%m-%d %H:%M:%S")
            image_hint = "　有截图" if event.get("screenshot") else ""
            self.listing.addItem(f"{stamp}  {event['actor']}  {_ACTION[event['action']]}{image_hint}")
        layout.addWidget(self.listing, 1)
        self.comment = W.QPlainTextEdit()
        self.comment.setReadOnly(True)
        layout.addWidget(self.comment)
        self.image_button = W.QPushButton("打开本条反馈截图")
        self.image_button.clicked.connect(lambda: parent.open_screenshot(item, events[self.listing.currentRow()], self))
        layout.addWidget(self.image_button)
        close = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        layout.addWidget(close)
        self.listing.currentRowChanged.connect(self.show_event)
        self.listing.setCurrentRow(len(events) - 1)
        self.show_event(self.listing.currentRow())

    def show_event(self, row):
        event = self.events[row] if row >= 0 else {}
        self.comment.setPlainText(event.get("comment", ""))
        self.image_button.setEnabled(bool(event.get("screenshot")))


class _ReviewDialog(W.QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.client = None
        self.user = None
        self.items = []
        self.worker = None
        self.captured = None
        self.setWindowTitle("团队审核")
        self.resize(780, 550)

        panel = W.QVBoxLayout(self)
        config = W.QFormLayout()
        panel.addLayout(config)
        self.url = W.QLineEdit(window.settings.value("review/url", "http://127.0.0.1:8765"))
        self.name = W.QLineEdit(window.settings.value("review/name", ""))
        self.password = W.QLineEdit()
        self.password.setEchoMode(W.QLineEdit.EchoMode.Password)
        config.addRow("服务地址", self.url)
        config.addRow("账号", self.name)
        config.addRow("密码", self.password)

        session = W.QHBoxLayout()
        panel.addLayout(session)
        self.login_button = self.button(session, "登录", self.login)
        self.refresh_button = self.button(session, "刷新记录", self.refresh)
        self.status = W.QLabel("请登录后使用团队审核。")
        session.addWidget(self.status, 1)

        self.table = W.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["帧号", "工作包", "标注员", "草稿版本", "状态"])
        self.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(W.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(self.update_controls)
        panel.addWidget(self.table, 1)

        operations = W.QHBoxLayout()
        panel.addLayout(operations)
        self.submit_button = self.button(operations, "提交当前帧", lambda: self.submit(False))
        self.resubmit_button = self.button(operations, "重提交当前帧", lambda: self.submit(True))
        self.inspect_button = self.button(operations, "只读检查快照", self.inspect)
        self.download_button = self.button(operations, "下载审核成品", self.download)

        decisions = W.QHBoxLayout()
        panel.addLayout(decisions)
        self.actions = {action: self.button(decisions, _ACTION[action], lambda code=action: self.transition(code))
                        for action in ("approve", "reject", "pause", "resume")}
        self.history_button = self.button(decisions, "审核记录", self.history)
        self.update_controls()

    @staticmethod
    def button(layout, title, callback):
        button = W.QPushButton(title)
        button.clicked.connect(lambda checked=False: callback())
        layout.addWidget(button)
        return button

    def current(self):
        row = self.table.currentRow()
        return self.items[row] if 0 <= row < len(self.items) else None

    def update_controls(self, *_):
        idle = self.worker is None
        user = self.user if idle else None
        item = self.current()
        state = item["status"] if item else None
        annotator = user and user["role"] == "annotator"
        reviewer = user and user["role"] == "reviewer"
        self.login_button.setEnabled(idle)
        self.refresh_button.setEnabled(bool(user))
        available_frame = self.window.frame and not self.window.job
        self.submit_button.setEnabled(bool(annotator and available_frame))
        self.resubmit_button.setEnabled(bool(annotator and available_frame and state == "rejected" and not item["replacement"]))
        self.inspect_button.setEnabled(bool(user and item))
        self.history_button.setEnabled(bool(user and item))
        self.download_button.setEnabled(bool(user and state == "approved"))
        for name, button in self.actions.items():
            button.setEnabled(bool(reviewer and state == ("paused" if name == "resume" else "pending")))

    def start(self, operation, done):
        self.worker = _Worker(operation)
        def finish(value, error):
            self.worker = None
            if error is not None:
                self.status.setText("操作失败")
                W.QMessageBox.warning(self, "团队审核", str(error))
            else:
                self.status.setText(f"已登录，{self.user['name']}（{_ROLES[self.user['role']]}）" if self.user else "已连接")
                done(value)
            self.update_controls()
        self.worker.signals.done.connect(finish)
        self.status.setText("正在与审核服务通信…")
        self.update_controls()
        C.QThreadPool.globalInstance().start(self.worker)

    def login(self):
        try:
            client = _Client(self.url.text())
        except ReviewError as error:
            W.QMessageBox.warning(self, "登录失败", str(error))
            return
        name, password = self.name.text().strip(), self.password.text()
        self.password.clear()
        def operation():
            user = client.request("/v1/login", body={"name": name, "password": password})
            client.token = user["token"]
            return user, client.request("/v1/items")
        def done(value):
            self.user, items = value
            self.client = client
            self.captured = None
            self.window.settings.setValue("review/url", client.url)
            self.window.settings.setValue("review/name", name)
            self.status.setText(f"已登录，{name}（{_ROLES[self.user['role']]}）")
            self.fill(items)
        self.start(operation, done)

    def fill(self, items):
        current = self.current()
        self.table.blockSignals(True)
        self.items = items
        self.table.setRowCount(len(items))
        row_to_select = 0
        for row, item in enumerate(items):
            fields = (item["frame"], item["task"], item["owner"], str(item["revision"]), _STATUS[item["status"]])
            for column, value in enumerate(fields):
                self.table.setItem(row, column, W.QTableWidgetItem(value))
            if current and item["id"] == current["id"]:
                row_to_select = row
        if items:
            self.table.setCurrentCell(row_to_select, 0)
        self.table.blockSignals(False)
        self.update_controls()

    def refresh(self):
        self.start(lambda: self.client.request("/v1/items"), self.fill)

    def submit(self, replacement):
        item = self.current() if replacement else None
        if item and item["frame"] != self.window.frame.id:
            W.QMessageBox.information(self, "重提交", "请先返回工作台打开这条驳回记录对应的原始帧。")
            return
        if not self.window.save():
            return
        store, task, frame, revision = self.window.store, self.window.task.id, self.window.frame.id, self.window.revision
        def operation():
            with tempfile.TemporaryDirectory(prefix="cargo-review-submit-") as directory:
                path = Path(directory) / "snapshot.zip"
                snapshot(store, task, frame, revision, path)
                self.client.request("/v1/items", upload=path, parent=item["id"] if item else None)
            return self.client.request("/v1/items")
        self.start(operation, self.fill)

    def inspect(self):
        item = self.current()
        if not item:
            return
        def operation():
            temporary = tempfile.TemporaryDirectory(prefix="cargo-review-view-")
            try:
                directory = Path(temporary.name)
                path = self.client.request(f"/v1/items/{item['id']}/snapshot", download=directory / "snapshot.zip")
                store = TaskStore(directory / "store")
                return temporary, store, store.import_package(path)
            except BaseException:
                temporary.cleanup()
                raise
        def done(result):
            temporary, store, task = result
            def captured(png):
                self.captured = (item["id"], item["version"], png)
                self.status.setText("已截取当前审核图，驳回或挂起时可选用。")

            callback = captured if self.user["role"] == "reviewer" and item["status"] == "pending" else None
            try:
                inspect_snapshot(self, task, store, on_screenshot=callback)
            except Exception as error:
                W.QMessageBox.warning(self, "查看快照失败", str(error))
            finally:
                temporary.cleanup()
        self.start(operation, done)

    def transition(self, action):
        item = self.current()
        if not item:
            return
        body = {"action": action, "expected_status": item["status"], "expected_version": item["version"]}
        if action in FEEDBACK_ACTIONS:
            key = (item["id"], item["version"])
            png = self.captured[2] if self.captured and self.captured[:2] == key else None
            feedback = _FeedbackDialog(self, action, png)
            if not feedback.exec():
                return
            body["comment"] = feedback.comment.toPlainText()
            if png is not None and feedback.attach.isChecked():
                body["screenshot_png"] = base64.b64encode(png).decode("ascii")
        else:
            comment, confirmed = W.QInputDialog.getMultiLineText(self, _ACTION[action], "审核意见（可留空）")
            if not confirmed:
                return
            body["comment"] = comment

        def operation():
            response = self.client.request(f"/v1/items/{item['id']}/action", body=body)
            if "screenshot_png" in body and not any(
                event.get("id") == response.get("action_event_id") and event.get("screenshot")
                for event in response.get("events", [])
            ):
                raise ReviewError("服务已返回审核操作结果，但未确认保存截图。请刷新记录后核对，并检查服务版本。")
            return self.client.request("/v1/items")

        def done(items):
            if self.captured and self.captured[0] == item["id"]:
                self.captured = None
            self.fill(items)
        self.start(operation, done)

    def history(self):
        item = self.current()
        def done(data):
            _HistoryDialog(self, item, data["events"]).exec()
        self.start(lambda: self.client.request(f"/v1/items/{item['id']}"), done)

    def open_screenshot(self, item, event, dialog):
        if self.worker or not event.get("screenshot"):
            return
        event_id = event.get("id")
        if type(event_id) is not int or event_id < 1:
            W.QMessageBox.warning(dialog, "审核截图", "该条反馈的截图编号无效。")
            return
        def done(png):
            if dialog.isVisible():
                _show_image(dialog, png)
        self.start(lambda: self.client.request(f"/v1/items/{item['id']}/events/{event_id}/screenshot", image=True), done)

    def download(self):
        item = self.current()
        pcd_format, zip_format = "点云文件 (*.pcd)", "带审核清单的交付包 (*.zip)"
        string, selected_format = W.QFileDialog.getSaveFileName(
            self, "保存审核通过的成品", item["frame"] + "_已通过.pcd", f"{pcd_format};;{zip_format}", pcd_format)
        if not string:
            return
        destination = Path(string)
        if selected_format == zip_format and destination.suffix.lower() == ".pcd":
            destination = destination.with_suffix(".zip")
        elif destination.suffix.lower() not in {".pcd", ".zip"}:
            destination = destination.with_name(destination.name + (".zip" if selected_format == zip_format else ".pcd"))
        def operation():
            with tempfile.TemporaryDirectory(prefix=".cargo-review-", dir=destination.parent) as directory:
                local = self.client.request(f"/v1/items/{item['id']}/pcd", download=Path(directory) / "file.pcd")
                if destination.suffix.lower() == ".zip":
                    from .delivery import write_review_package
                    details = self.client.request(f"/v1/items/{item['id']}")
                    bundle = Path(directory) / "delivery.zip"
                    write_review_package(local, bundle, details)
                    os.replace(bundle, destination)
                else:
                    os.replace(local, destination)
        self.start(operation, lambda _: self.status.setText(f"已保存 {destination.name}"))

    def reject(self):
        if not self.worker:
            super().reject()


def open_review(window):
    """Open the review dialog from the main Cargo Studio window."""
    _ReviewDialog(window).exec()
