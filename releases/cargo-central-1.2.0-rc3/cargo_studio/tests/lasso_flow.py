"""使用真实 Qt 鼠标事件验收手动套索，不写入操作员的任务。"""
import os
from pathlib import Path
import tempfile

import numpy as np
from PyQt6 import QtCore as C, QtWidgets as W, QtTest

from cargo_studio.app import Window


def verify():
    app = W.QApplication.instance() or W.QApplication([])
    mouse = C.Qt.MouseButton.LeftButton
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        win = Window(root/'store',C.QSettings(str(root/'test.ini'),C.QSettings.Format.IniFormat))
        win.show()
        win.import_path(Path('XAnyLabeling_独立计时样本'))
        QtTest.QTest.qWait(350)
        win.cloud.validate_rendering()
        win.lasso_button.click()
        win.lasso_class.setCurrentIndex(win.lasso_class.findData(3))
        surface = win.cloud._gl
        vertices = [(.31,.3),(.62,.31),(.60,.43),(.47,.44),(.46,.61),(.30,.56)]
        def draw():
            pts = [C.QPoint(round(surface.width()*x),round(surface.height()*y)) for x,y in vertices]
            QtTest.QTest.mousePress(surface,mouse,pos=pts[0])
            for p in pts[1:]:
                QtTest.QTest.mouseMove(surface,p,delay=12)
            QtTest.QTest.mouseRelease(surface,mouse,pos=pts[0])
            app.processEvents()
        before = win.doc.semantic_view.copy()
        draw()
        ids = win.lasso_ids.copy()
        assert 0 < len(ids) < len(before)
        assert np.array_equal(before,win.doc.semantic_view)
        win.clear_lasso_button.click()
        assert not len(win.lasso_ids) and np.array_equal(before,win.doc.semantic_view)
        draw()
        np.testing.assert_array_equal(win.lasso_ids,ids)
        if os.environ.get('LASSO_PREVIEW'):
            assert win.grab().save(os.environ['LASSO_PREVIEW'])
        win.apply_lasso_button.click()
        after = before.copy()
        after[ids] = 3
        np.testing.assert_array_equal(win.doc.semantic_view,after)
        win.history(False)
        np.testing.assert_array_equal(win.doc.semantic_view,before)
        win.history(True)
        np.testing.assert_array_equal(win.doc.semantic_view,after)
        win.save()
        win.activate(win.task,0)
        np.testing.assert_array_equal(win.doc.semantic_view,after)
        assert not len(win.lasso_ids) and win.job is None
        win.close()
        print(f'真实帧 {len(before)} 点，鼠标自由套索选中 {len(ids)} 点；预览、取消、赋类、圈外不变、撤销、重做、保存重载通过。')


if __name__=='__main__':
    verify()
