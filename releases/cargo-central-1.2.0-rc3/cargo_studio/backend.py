"""Run a separately installed offline SAM worker without blocking Qt."""
import json
import os
from pathlib import Path
import sys
import tempfile
import numpy as np
from PIL import Image
from PyQt6 import QtCore as C


def default_backend():
    candidates = [
        Path(sys.executable).parent / 'cargo-sam3/run-sam3',
        Path(sys.executable).parent.parent / 'cargo-sam3/run-sam3',
        Path.home()/'.local/opt/cargo-sam3/run-sam3',
        Path('/opt/cargo-sam3/run-sam3'),
        Path(__file__).resolve().parent/'dist/cargo-sam3/run-sam3',
        Path(sys.executable).resolve().parent.parent.parent / 'run-sam3-local',
        Path(__file__).resolve().with_name('run-sam3-local'),
    ]
    return str(next((p for p in candidates if os.access(p, os.X_OK)), ''))


class SamJob(C.QObject):
    complete = C.pyqtSignal(object)
    failed = C.pyqtSignal(str)

    def __init__(self, program, images, code, prompt, threshold, checkpoint='', parent=None, view_boxes=None):
        super().__init__(parent)
        self.work = tempfile.TemporaryDirectory(prefix='cargo-model-')
        self.directory = Path(self.work.name)
        self.images = dict(images)
        self.views = list(images)
        self.code = code
        names = ['','ore','hold_wall','ground','person','ego','other']
        request = dict(images={k:str(v) for k,v in images.items()},
                       classes=[dict(id=code,name=names[code],text=prompt,threshold=threshold)])
        if view_boxes:
            request['classes'][0]['view_boxes'] = view_boxes
        req = self.directory/'request.json'
        req.write_text(json.dumps(request))
        self.proc = C.QProcess(self)
        environment = C.QProcessEnvironment.systemEnvironment()
        if getattr(sys, 'frozen', False):
            if environment.contains('LD_LIBRARY_PATH_ORIG'):
                environment.insert('LD_LIBRARY_PATH',environment.value('LD_LIBRARY_PATH_ORIG'))
            else:
                environment.remove('LD_LIBRARY_PATH')
        self.proc.setProcessEnvironment(environment)
        self.proc.setProgram(program)
        args = ['--request',str(req),'--output',str(self.directory/'out')]
        if checkpoint:
            args += ['--checkpoint',checkpoint]
        self.proc.setArguments(args)
        self.proc.finished.connect(self.finished)
        self.proc.errorOccurred.connect(self.process_error)
        self.cancelled = False
        self.done = False

    def process_error(self, error):
        if error == C.QProcess.ProcessError.FailedToStart and not self.done:
            self.done = True
            self.failed.emit('模型启动失败，请在模型设置中选择可执行的 run-sam3。')

    def finished(self, code, status):
        if self.done:
            return
        self.done = True
        if self.cancelled:
            self.failed.emit('模型任务已取消。')
            return
        if code:
            details = bytes(self.proc.readAllStandardError()).decode(errors='replace')[-1800:]
            self.failed.emit('本地模型推理失败。\n'+details)
            return
        try:
            out = self.directory/'out'
            result = json.loads((out/'result.json').read_text())
            masks = {}
            for camera in self.views:
                filename = result['views'][camera]['masks'][str(self.code)]
                path = (out/filename).resolve()
                if not path.is_relative_to(out.resolve()):
                    raise ValueError('掩膜路径超出输出目录。')
                with Image.open(self.images[camera]) as original, Image.open(path) as img:
                    if original.size != img.size:
                        raise ValueError('模型掩膜尺寸与原照片不一致。')
                    masks[camera] = np.array(img.convert('L')) > 0
            self.complete.emit(masks)
        except Exception as exc:
            self.failed.emit('读取模型结果失败。\n'+str(exc))

    def stop(self):
        self.cancelled = True
        self.proc.kill()
