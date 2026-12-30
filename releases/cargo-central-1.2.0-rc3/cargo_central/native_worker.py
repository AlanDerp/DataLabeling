"""Run the shipped Qt editor against an authenticated central draft."""
from base64 import b64decode
import json
from pathlib import Path
import secrets
import socket
import sys

from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W
from Xlib import X, XK, display
from Xlib.ext import xtest

from cargo_studio import reference_masks
from cargo_studio.app import Window
from cargo_studio.appearance import apply_style

from .drafts import CentralDrafts
from .store import Store, require


class Editor(Window):
    def __init__(self, folder, adapter):
        self.adapter = adapter
        with adapter.access() as (_, _, user):
            settings_dir = adapter.store.root/'preferences'/adapter.store.digest(user['name'])
        settings_dir.mkdir(parents=True, exist_ok=True)
        settings = C.QSettings(str(settings_dir/'editor.ini'), C.QSettings.Format.IniFormat)
        super().__init__(folder/'empty', settings)
        self.store = adapter
        self.reload_tasks()
        self.choose_task(adapter.pid, checked=True)
        if self.doc is None:
            raise ValueError('当前数据包无法在 1.1.0 标注工作台中打开')
        self.setWindowFlags(C.Qt.WindowType.FramelessWindowHint)
        self.setGeometry(0, 0, 1440, 900)
        for button in self.findChildren(W.QPushButton):
            if button.text() in ('打开任务', '导入 ZIP', '打开任务目录') or button.accessibleName() == '配置当前机位标定':
                button.hide()
            if button.text() == '团队审核':
                button.setText('提交当前帧')
        for splitter in (self.split, self.side_split):
            splitter.splitterMoved.connect(self.save_layout)

    def notify_error(self, title, exc):
        self.show_status(f'{title} · {exc}')

    def save_layout(self, *_):
        self.settings.setValue('layout/views', self.split.saveState())
        self.settings.setValue('layout/camera', self.side_split.saveState())

    def action(self, menu, title, slot, shortcut=None):
        if title in ('打开任务目录…', '导入任务压缩包…', '按帧拆分任务包…', '配置当前机位标定…'):
            return None
        if title == '载入二维参考标注…':
            slot = lambda: self.show_status('请使用浏览器工作台上方的“载入二维参考标注”选择 PNG 或 JSON。')
        if title == '团队审核…':
            super().action(menu, '提交整包', self.submit_pack)
            title = '提交当前帧'
        return super().action(menu, title, slot, shortcut)

    def configure(self):
        current = float(self.settings.value('threshold', .5))
        value, ok = W.QInputDialog.getDouble(self, '模型设置', '掩膜阈值', current, .01, .99, 2)
        if ok:
            self.settings.setValue('threshold', value)

    def review(self):
        if self.job or not self.save():
            return
        try:
            a = self.adapter
            submitted = a.store.submit_frame(a.token, a.pid, self.frame.id, self.revision)
            if submitted != a.pid:
                self.choose_task(a.pid, checked=True)
            self.show_status('当前帧已提交验收。')
        except Exception as exc:
            self.notify_error('提交未完成', exc)

    def submit_pack(self):
        if self.job or not self.save():
            return
        try:
            with self.adapter.access(True) as (db, pack, user):
                self.adapter.store.mutate(db, user, pack, {
                    'action': 'submit', 'rev': self.revision, 'nonce': secrets.token_hex()})
            self.show_status('已提交，请返回任务列表。')
        except Exception as exc:
            self.notify_error('提交未完成', exc)

    def export(self):
        if not self.save():
            return
        try:
            path = self.adapter.export(self.frame, self.revision)
            self.show_status('已在中心服务导出 ' + path.name)
        except Exception as exc:
            self.notify_error('导出未完成', exc)

    def read_reference(self, path):
        pix = self.photo.base.pixmap()
        masks = reference_masks.read(path, self.frame.id, self.current_cam,
                                     (pix.width(), pix.height()), self.classes.currentData())
        self.masks.setdefault(self.current_cam, {}).update(masks)
        self.candidate_dirty = True
        self.project()
        require(self.save(), 409, '草稿保存失败')


KEYS = {'Control_L', 'Shift_L', 'Escape', 'Return', 'BackSpace', 'Delete', 'Tab',
        'Left', 'Right', 'Up', 'Down', 'Home', 'End', 'space', 'minus', 'period'}


def send_text(app, text):
    widget = app.focusWidget()
    if isinstance(widget, (W.QLineEdit, W.QTextEdit, W.QPlainTextEdit)):
        event = G.QInputMethodEvent()
        event.setCommitString(text)
        app.sendEvent(widget, event)


def input_events(app, connection, events, held):
    for event in events[:100]:
        kind = event[0]
        if kind == 'move':
            x = max(0, min(1439, int(event[1])))
            y = max(0, min(899, int(event[2])))
            xtest.fake_input(connection, X.MotionNotify, x=x, y=y)
        elif kind in ('down', 'up') and event[1] in (1, 2, 3, 4, 5):
            if kind == 'down':
                held.add(('button', event[1]))
            else:
                held.discard(('button', event[1]))
            xtest.fake_input(connection, X.ButtonPress if kind == 'down' else X.ButtonRelease, event[1])
        elif kind in ('keyDown', 'keyUp'):
            key = event[1]
            if key in KEYS or (len(key) == 1 and key.isascii() and key.isalnum()):
                code = connection.keysym_to_keycode(XK.string_to_keysym(key))
                if code:
                    if kind == 'keyDown':
                        held.add(('key', code))
                    else:
                        held.discard(('key', code))
                    xtest.fake_input(connection, X.KeyPress if kind == 'keyDown' else X.KeyRelease, code)
            elif kind == 'keyDown' and len(key) == 1 and key.isprintable():
                send_text(app, key)
    connection.sync()


def main():
    root, pid, folder = sys.argv[1:]
    folder = Path(folder)
    adapter = CentralDrafts(Store(root), pid, sys.stdin.read())
    app = W.QApplication(['cargo-central'])
    app.setQuitOnLastWindowClosed(False)
    apply_style(app)
    # The browser supplies reference files. The worker must never open a host file picker.
    W.QFileDialog.getOpenFileName = lambda *a, **k: ('', '')
    W.QFileDialog.getSaveFileName = lambda *a, **k: ('', '')
    W.QFileDialog.getExistingDirectory = lambda *a, **k: ''
    editor = Editor(folder, adapter)
    editor.show()
    display_conn = display.Display()
    held = set()
    listener = socket.socket(socket.AF_UNIX)
    listener.bind(str(folder/'rpc'))
    listener.listen(8)
    listener.setblocking(False)

    def dispatch(command):
        with adapter.access():
            pass
        kind = command['type']
        if kind == 'screen':
            pixmap = app.primaryScreen().grabWindow(0)
            buffer = C.QBuffer()
            buffer.open(C.QIODevice.OpenModeFlag.WriteOnly)
            pixmap.save(buffer, 'JPEG', 82)
            return bytes(buffer.data())
        if kind == 'attach':
            # A tab can be closed midway through a drag or modifier chord.
            for device, code in held:
                xtest.fake_input(display_conn, X.ButtonRelease if device == 'button' else X.KeyRelease, code)
            display_conn.sync()
            held.clear()
        elif kind == 'save':
            require(editor.can_leave(), 409, '草稿保存失败或模型仍在运行')
        elif kind == 'reload':
            require(not editor.job, 409, '请等待或取消推理')
            editor.choose_task(pid, checked=True)
        elif kind == 'text':
            send_text(app, command['text'][:2000])
        elif kind == 'reference':
            require(command['format'] in ('png', 'json'), 400, '参考格式无效')
            require(editor.current_cam and not editor.job, 409, '请先选择机位并等待推理完成')
            path = folder/('reference.' + command['format'])
            try:
                path.write_bytes(b64decode(command['data'], validate=True))
                editor.read_reference(path)
            finally:
                path.unlink(missing_ok=True)
        elif kind == 'input':
            input_events(app, display_conn, command['events'], held)
        return b''

    def process():
        try:
            connection, _ = listener.accept()
        except BlockingIOError:
            return
        with connection:
            try:
                connection.settimeout(15)
                with connection.makefile('rb') as stream:
                    command = json.loads(stream.readline(90 * 1024 * 1024 + 1))
                connection.sendall(b'OK' + dispatch(command))
            except Exception as exc:
                info = {'status': getattr(exc, 'status', 400), 'error': str(exc)[:300]}
                try:
                    connection.sendall(b'ERR' + json.dumps(info, ensure_ascii=False).encode())
                except OSError:
                    pass

    def autosave():
        if (editor.doc.dirty or editor.candidate_dirty) and not app.activeModalWidget():
            try:
                with adapter.access():
                    pass
                editor.save()
            except Exception:
                app.quit()

    timer = C.QTimer()
    timer.timeout.connect(process)
    timer.start(8)
    saver = C.QTimer()
    saver.timeout.connect(autosave)
    saver.start(2500)
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
