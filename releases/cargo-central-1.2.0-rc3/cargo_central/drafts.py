"""Adapt a single assigned central package to the Cargo Studio 1.1.0 editor."""
import os
import tempfile
from array import array
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from cargo_studio import tasks

from .store import require
from .views import cameras


class CentralDrafts:
    def __init__(self, store, pid, token):
        self.store = store
        self.pid = pid
        self.token = token

    @contextmanager
    def access(self, write=False):
        with self.store.db(write) as db:
            user = self.store.identity(db, self.token)
            pack = self.store.pack(db, user, self.pid)
            require(user['role'] == 'annotator' and pack['state'] in ('draft', 'rejected'),
                    403, '任务已锁定或权限已变更')
            yield db, pack, user

    def list_tasks(self):
        return [self.get_task(self.pid)]

    def get_task(self, pid):
        require(pid == self.pid, 403, '无权访问此小包')
        folder = self.store.root / pid
        with self.access() as (db, pack, _):
            frames = []
            camera_names = cameras(folder)
            for fid, count in db.execute('SELECT id,length(labels) FROM frames WHERE pack=? ORDER BY id', (pid,)):
                views = []
                for name in camera_names:
                    image = folder / name / (fid + '.png')
                    config = folder / (name + '_rectified.json')
                    if image.is_file():
                        views.append(tasks.Camera(name, image, config if config.is_file() else None))
                frames.append(tasks.Frame(fid, folder / 'points' / (fid + '.pcd'), count, tuple(views), None))
            return tasks.TaskPackage(pid, pack['title'], tasks._read_classes(folder/'classes.json'), tuple(frames))

    def load_draft(self, pid, frame):
        with self.access() as (db, pack, _):
            return tasks.Draft(array('H', iter(self.store.labels(db, pack, frame))), pack['rev'])

    def load_candidate_state(self, pid, frame, expected_revision):
        with self.access() as (db, pack, _):
            require(pack['rev'] == expected_revision, 409, '草稿已更新')
            row = db.execute('SELECT state FROM candidates WHERE pack=? AND frame=?',
                             (self.pid, frame)).fetchone()
            return row[0] if row else None

    def save_draft(self, pid, frame, labels, *, expected_revision, candidate_state=None):
        with self.access(True) as (db, pack, user):
            require(pid == self.pid, 403, '无权访问此小包')
            require(pack['rev'] == expected_revision, 409, '另一会话已更新草稿，请重新载入')
            values = np.asarray(labels)
            require(values.shape == (len(self.store.labels(db, pack, frame)),) and
                    np.issubdtype(values.dtype, np.integer) and np.isin(values, range(7)).all(),
                    400, '标签无效')
            db.execute('UPDATE frames SET labels=? WHERE pack=? AND id=?', (values.astype('u1').tobytes(), pid, frame))
            db.execute('INSERT OR REPLACE INTO candidates VALUES(?,?,?)', (pid, frame, candidate_state))
            db.execute('UPDATE packs SET rev=rev+1 WHERE id=?', (pid,))
            self.store.event(db, pid, user['name'], 'mark', pack['version'], {'frame': frame})
            return tasks.Draft(array('H', values), expected_revision + 1)

    def export(self, frame, revision):
        with self.access() as (db, pack, _):
            require(pack['rev'] == revision, 409, '草稿已更新，请重新载入')
            labels = self.store.labels(db, pack, frame.id)
            require(0 not in labels, 409, '仍有未标注点，请先完成当前帧')
            directory = self.store.root/'exports'/self.pid
            directory.mkdir(parents=True, exist_ok=True)
            target = directory/f'{frame.id}-r{revision}.pcd'
            layout, data = tasks._read_cloud(frame.pcd_path)
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
                staging = Path(stream.name)
                try:
                    tasks._write_cloud(stream, layout, data, array('H', iter(labels)))
                except BaseException:
                    staging.unlink(missing_ok=True)
                    raise
            try:
                os.replace(staging, target)
            finally:
                staging.unlink(missing_ok=True)
            return target
