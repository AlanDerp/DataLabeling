"""在一次性工作区通过应用入口验证已安装的软件。"""
import json
from pathlib import Path
import tempfile
import time

import numpy as np
from PyQt6 import QtCore as C

from .app import Window
from .backend import default_backend


def verify(app, sample, screenshot):
    with tempfile.TemporaryDirectory(prefix='cargo-studio-check-') as temp:
        root = Path(temp)
        settings = C.QSettings(str(root/'配置.ini'), C.QSettings.Format.IniFormat)
        window = Window(root/'工作区', settings)
        errors = []
        window.notify_error = lambda title, message: errors.append(f'{title}：{message}')
        window.show()
        try:
            app.processEvents()
            if not default_backend():
                raise RuntimeError('未找到随包模型后端')
            window.import_path(sample.resolve())
            if errors or window.frame is None:
                raise RuntimeError('；'.join(errors) or '未载入帧')
            if len(window.projections) != 2:
                raise ValueError('离线验收样本需要两台已标定相机')
            window.cloud.validate_rendering()
            before = window.doc.semantic_view.copy()
            window.predict()
            if not window.job:
                raise RuntimeError('未能启动模型')
            deadline = time.monotonic() + 180
            while window.job and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(.03)
            if window.job:
                window.job.stop()
                raise TimeoutError('等待模型超时')
            if errors or window.preview is None:
                raise RuntimeError('；'.join(errors) or '未生成候选')
            window.overwrite.setChecked(True)
            indices = window.eligible()
            if not len(indices):
                raise ValueError('样本中未找到矿石候选')
            window.show_points.setChecked(True)
            window.refresh_photo()
            app.processEvents()
            if screenshot and not window.grab().save(str(screenshot)):
                raise OSError('无法写入截图')
            window.accept()
            if not np.array_equal(before,window.doc.semantic_view):
                window.history(False)
            if not np.array_equal(before,window.doc.semantic_view) or not window.save():
                raise RuntimeError('撤销或保存失败')
            window.store.export_pcd(window.task.id,window.frame.id,root/'已标注.pcd',expected_revision=window.revision)
            print(json.dumps(dict(状态='通过',帧=window.frame.id,原始点数=len(before),矿石候选点数=len(indices),
                                  机位=list(window.projections),模型程序=default_backend()),ensure_ascii=False),flush=True)
            return 0
        except Exception as exc:
            print(f'验收失败：{exc}',flush=True)
            return 1
        finally:
            window.hide()
