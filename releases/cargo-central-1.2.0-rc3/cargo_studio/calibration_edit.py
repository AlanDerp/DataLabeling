"""将当前帧的标定变更保存为独立任务版本。"""
from pathlib import Path
import json
import shutil
import tempfile
from dataclasses import asdict

import numpy as np
from PyQt6 import QtGui as G, QtWidgets as W

from .geometry import load_calibration, project_points


def make_variant(store, task, frame, camera_name, payload, revision):
    camera = next(c for c in frame.cameras if c.name == camera_name)
    saved = store.load_draft(task.id, frame.id)
    state = store.load_candidate_state(task.id, frame.id, expected_revision=revision)
    if revision != saved.revision:
        raise ValueError('当前帧已被更新，请重新打开后再修改标定。')
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / (frame.id + '_标定修订')
        source.mkdir()
        config = source / (camera_name + '_rectified.json')
        config.write_text(payload, encoding='utf8')
        calibration = load_calibration(config)
        size = G.QImageReader(str(camera.image_path)).size()
        if calibration.image_size != (size.width(), size.height()):
            raise ValueError('标定尺寸和实际照片分辨率不一致。')
        project_points(np.empty((0,3)),calibration)
        (source/'classes.json').write_text(json.dumps({'version':1,'segmentation':{'classes':[asdict(c) for c in task.classes]}},ensure_ascii=False))
        (source/'points').mkdir()
        shutil.copyfile(frame.pcd_path, source/'points'/(frame.id+'.pcd'))
        (source/'labels').mkdir()
        (source/'labels'/(frame.id+'.label')).write_bytes(np.asarray(saved.labels, dtype='<u4').tobytes())
        for cam in frame.cameras:
            (source/cam.name).mkdir()
            shutil.copyfile(cam.image_path,source/cam.name/(frame.id+cam.image_path.suffix))
            if cam.name != camera_name and cam.calibration_path:
                shutil.copyfile(cam.calibration_path, source/(cam.name+'_rectified.json'))
        result = store.import_package(source)
        if state:
            store.save_draft(result.id,frame.id,saved.labels,expected_revision=0,candidate_state=state)
        return result


def edit(window):
    if not window.frame or not window.current_cam or not window.can_leave():
        return
    cam = next(c for c in window.frame.cameras if c.name==window.current_cam)
    dialog = W.QDialog(window)
    dialog.setWindowTitle('配置当前机位标定')
    dialog.resize(660,580)
    layout = W.QVBoxLayout(dialog)
    layout.addWidget(W.QLabel('编辑校正图内参及雷达到相机的变换矩阵。保存为当前帧的新任务版本。'))
    editor = W.QPlainTextEdit()
    if cam.calibration_path:
        editor.setPlainText(json.dumps(json.loads(cam.calibration_path.read_bytes()),ensure_ascii=False,indent=2))
    layout.addWidget(editor)
    load = W.QPushButton('读取标定 JSON…')
    def read():
        path,_ = W.QFileDialog.getOpenFileName(dialog,'选择当前机位的校正图标定','','标定文件 (*.json)')
        if path:
            try:
                editor.setPlainText(Path(path).read_text(encoding='utf-8-sig'))
            except (OSError,UnicodeError) as exc:
                window.notify_error('读取失败',exc)
    load.clicked.connect(read)
    layout.addWidget(load)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Save | W.QDialogButtonBox.StandardButton.Cancel)
    def save():
        try:
            variant = make_variant(window.store,window.task,window.frame,cam.name,editor.toPlainText(),window.revision)
        except Exception as exc:
            window.notify_error('标定未保存',exc)
            return
        dialog.accept()
        window.reload_tasks()
        window.choose_task(variant.id,checked=True)
        window.show_status('已按新标定重新计算投影，可对照原任务核验偏差。')
    buttons.accepted.connect(save)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    dialog.exec()
