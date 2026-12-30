"""Exercise the interactive Qt actions on a private copy of the real paired PCD."""
from pathlib import Path
import os
import sys
import tempfile
import time
import numpy as np
from PyQt6 import QtCore as C, QtWidgets as W, QtTest
from cargo_studio.app import Window, TITLE
from cargo_studio import tasks, capture


def wait(app, condition, timeout=150):
    end=time.monotonic()+timeout
    while not condition():
        if time.monotonic()>end:
            raise TimeoutError('界面验证等待超时')
        app.processEvents()
        time.sleep(.04)
    app.processEvents()


def verify(root, backend, screenshot):
    app=W.QApplication.instance() or W.QApplication([])
    tmp=tempfile.TemporaryDirectory()
    work=Path(tmp.name)
    settings=C.QSettings(str(work/'settings.ini'),C.QSettings.Format.IniFormat)
    settings.setValue('backend',str(backend))
    win=Window(work/'store',settings)
    warnings=[]
    win.notify_error=lambda title,reason:warnings.append(f'{title}: {reason}')
    win.show()
    app.processEvents()
    win.import_path(root/'XAnyLabeling_独立计时样本.zip')
    assert not warnings,warnings
    assert len(win.points)==108144 and set(win.projections)=={'forward','forward_hd'}
    if os.environ.get('QT_QPA_PLATFORM')!='offscreen':
        win.cloud.validate_rendering()
    # Two different classes in the same observed pixels must abstain.
    vertices=[(420,650),(2150,720),(1900,1700)]
    win.classes.setCurrentIndex(1)
    win.draw_mask(vertices,True)
    first=win.eligible().copy()
    assert len(first)>0
    win.classes.setCurrentIndex(3)
    win.draw_mask(vertices,True)
    assert len(win.preview.conflict_indices)==len(first) and len(win.eligible())==0
    win.draw_mask(vertices,False)
    win.classes.setCurrentIndex(1)
    win.add_box([450,700,580,810],1)
    assert win.save()
    win.activate(win.task,0)
    assert list(win.prompts[1])==['forward']
    assert np.array_equal(first,win.eligible())
    win.accept()
    assert np.all(win.doc.semantic_view[first]==1)
    win.history(False)
    assert np.count_nonzero(win.doc.semantic_view)==0
    win.history(True)
    assert np.count_nonzero(win.doc.semantic_view)==len(first)
    win.save()
    # A prelabelled independent task exercises real SAM, retention and full PCD export.
    win.clear_boxes()
    win.import_path(root/'pointcloud_pilot/dec02_pairing/历史真值样本')
    assert not warnings,warnings
    reference=win.doc.semantic_view.copy()
    win.classes.setCurrentIndex(1)
    win.predict()
    assert win.job is not None, '未启动模型子进程'
    wait(app,lambda:win.job is None)
    assert not warnings,warnings
    assert set(win.masks)=={'forward','forward_hd'} and win.preview.accepted_indices.size>0
    assert len(win.eligible())==0
    win.overwrite.setChecked(True)
    matches=len(win.eligible())
    assert matches>5000
    win.show_points.setChecked(True)
    win.refresh_photo()
    app.processEvents()
    if screenshot:
        win.grab().save(str(screenshot))
    win.accept()
    win.history(False)
    assert np.array_equal(win.doc.semantic_view,reference)
    assert win.save()
    output=work/'发布.pcd'
    win.store.export_pcd(win.task.id,win.frame.id,output,expected_revision=win.revision)
    sys.path.insert(0,str(root/'pointcloud_pilot'))
    from pcd import read_pcd
    with open(win.frame.pcd_path,'rb') as f: _,src=read_pcd(f)
    with open(output,'rb') as f: _,exported=read_pcd(f)
    assert np.array_equal(exported['label_id'],reference)
    assert all(src[n].tobytes()==exported[n].tobytes() for n in src.dtype.names)
    # Verify the capture archive adapter, independent of the editor-task layout.
    archive=root/'Remote/appen_20261202_3d.zip'
    member=next(n for n in capture.sessions(archive) if '20260825_113755' in n)
    converted=capture.prepare(archive,member,work)
    assert len(win.store.import_package(converted).frames)==2
    assert not warnings,warnings
    print(f'中文 Qt 流程通过；三维编辑 {len(first)} 点，双路 SAM 实际候选 {matches} 点；{len(exported)} 点完整导出；采集会话 2 帧。')
    win.close()
    tmp.cleanup()


if __name__=='__main__':
    verify(Path.cwd(),Path(sys.argv[1]),Path(sys.argv[2]) if len(sys.argv)>2 else None)
