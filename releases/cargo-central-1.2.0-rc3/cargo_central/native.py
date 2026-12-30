"""Serve the original workbench on a private X display for each authorized session."""
import atexit
import json
import os
from pathlib import Path
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

from .store import Fault, require


_sessions = {}
_lock = threading.RLock()


def close(key):
    with _lock:
        session = _sessions.pop(key, None)
        if session is None:
            return
        for process in reversed(session['processes']):
            # The model launched by Qt shares its worker's process group.
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                continue
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        session['directory'].cleanup()


def cleanup():
    while True:
        time.sleep(15)
        with _lock:
            for key, session in list(_sessions.items()):
                idle = time.monotonic() - session['used'] > 120
                if idle or session['processes'][-1].poll() is not None:
                    close(key)


def close_all():
    for key in list(_sessions):
        close(key)


threading.Thread(target=cleanup, daemon=True).start()
atexit.register(close_all)


def authority(family, host, number, cookie):
    fields = (host, number, b'MIT-MAGIC-COOKIE-1', cookie)
    return struct.pack('!H', family) + b''.join(struct.pack('!H', len(value)) + value for value in fields)


def start(store, pid, token, key):
    directory = tempfile.TemporaryDirectory(prefix='cargo-view-')
    folder = Path(directory.name)
    auth = folder/'auth'
    cookie = os.urandom(16)
    auth.write_bytes(authority(65535, b'', b'', cookie))
    runtime = Path(os.environ.get('CARGO_DISPLAY_RUNTIME', store.root.parent))
    env = dict(os.environ, XAUTHORITY=str(auth), QT_QPA_PLATFORM='xcb', QT_X11_NO_MITSHM='1')
    env['PYTHONPATH'] = os.pathsep.join(filter(None, (
        str(Path(__file__).resolve().parent.parent), str(runtime/'qt-runtime'), env.get('PYTHONPATH'))))
    env['LD_LIBRARY_PATH'] = os.pathsep.join(filter(None, (str(runtime/'qt-libs'), env.get('LD_LIBRARY_PATH'))))
    display_bin = runtime/'Xvfb' if (runtime/'Xvfb').is_file() else 'Xvfb'
    processes = []
    _sessions[key] = {'directory': directory, 'processes': processes, 'used': time.monotonic(), 'socket': str(folder/'rpc')}
    try:
        reader, writer = os.pipe()
        with os.fdopen(reader, 'rb') as stream:
            try:
                processes.append(subprocess.Popen(
                    [display_bin, '-displayfd', str(writer), '-screen', '0', '1440x900x24',
                     '-nolisten', 'tcp', '-auth', str(auth)],
                    pass_fds=(writer,), env=env, start_new_session=True))
            finally:
                os.close(writer)
            require(select.select([stream], [], [], 8)[0], 503, '虚拟显示启动超时')
            number = stream.readline().strip()
        require(number.isdigit(), 503, '虚拟显示启动失败')
        env['DISPLAY'] = ':' + number.decode()
        # The server has read the wildcard record. Xlib needs a record for this display.
        auth.write_bytes(authority(256, socket.gethostname().encode(), number, cookie))
        worker = subprocess.Popen(
            [sys.executable, '-m', 'cargo_central.native_worker', str(store.root), pid, str(folder)],
            env=env, stdin=subprocess.PIPE, start_new_session=True)
        processes.append(worker)
        with worker.stdin as stdin:
            stdin.write(token.encode())
        for _ in range(1000):
            if (folder/'rpc').exists():
                return
            require(worker.poll() is None, 503, '原版标注工作台启动失败，请检查服务日志')
            time.sleep(.05)
        raise Fault(503, '工作台启动超时')
    except BaseException:
        close(key)
        raise


def request(store, pid, token, command, grant=None):
    key = (store.digest(token), pid, grant)
    with _lock:
        if key not in _sessions:
            require(len(_sessions) < 12, 503, '可用标注会话已满')
            start(store, pid, token, key)
        session = _sessions[key]
        session['used'] = time.monotonic()
        address = session['socket']
    try:
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(30)
            connection.connect(address)
            connection.sendall(json.dumps(command).encode() + b'\n')
            with connection.makefile('rb') as reply:
                blob = reply.read()
    except OSError as exc:
        raise Fault(503, '标注工作台暂时无法连接，请刷新') from exc
    if blob.startswith(b'ERR'):
        info = json.loads(blob[3:])
        raise Fault(info['status'], info['error'])
    require(blob.startswith(b'OK'), 503, '编辑会话已断开，请刷新')
    return blob[2:]
