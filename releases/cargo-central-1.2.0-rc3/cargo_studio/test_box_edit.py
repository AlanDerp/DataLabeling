from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from cargo_studio.box_edit import BoxParameters, constrain_indices, exit_local, local_mask, open_box, set_local
from cargo_studio.upstream.model import AnnotationDocument, Frame


class BoxTests(unittest.TestCase):
    def test_rotation_selects_original_indices_and_local_mask_can_expire(self):
        points = np.array([[0, 1.2, 0, 0], [1.2, 0, 0, 0], [0, 0, 0, 0]])
        box = BoxParameters((0, 0, 0), (3, 1, 1), (0, 0, 90))
        self.assertEqual(BoxParameters.decode(box.encode()), box)
        self.assertEqual(box.mask(points).tolist(), [True, False, True])

        class Cloud:
            def set_visible_mask(self, values):
                self.visible = values.tolist()

        class Window:
            cloud = Cloud()
            frame = object()

            def refresh_cloud(self):
                pass

            def show_status(self, _):
                pass

        window = Window()
        window.points = points
        set_local(window, box.mask(points))
        self.assertEqual(window.cloud.visible, [True, False, True])
        self.assertEqual(constrain_indices(window, [2, 1, 0, 2]).tolist(), [2, 0, 2])
        exit_local(window)
        self.assertEqual(window.cloud.visible, [True, True, True])
        set_local(window, box.mask(points))
        window.frame = object()
        self.assertIsNone(local_mask(window))

    def test_dialog_accept_cancel_and_isolate(self):
        try:
            from PyQt6 import QtCore as C, QtWidgets as W
        except ImportError:
            self.skipTest("需 PyQt6 测试控件")
        app = W.QApplication.instance() or W.QApplication([])
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        class Cloud:
            def set_visible_mask(self, values):
                self.visible = values.tolist()

            def set_colors(self, values, indices):
                self.colors = values
                self.highlighted = indices.tolist()

            def set_view(self, _):
                pass

        class Window(W.QMainWindow):
            def __init__(self):
                super().__init__()
                self.points = np.array([[0, 0, 0, 0], [1.5, 0, 0, 0], [5, 0, 0, 0]])
                self.frame = Frame(Path("sample.pcd"), self.points, np.array([0, 0, 0]))
                self.doc = AnnotationDocument(self.frame)
                self.job = None
                self.cloud = Cloud()
                self.classes = W.QComboBox()
                self.classes.addItem("矿石", 1)
                self.settings = C.QSettings(str(Path(directory.name) / "settings.ini"), C.QSettings.Format.IniFormat)
                self.settings.setValue("box/parameters", BoxParameters((0, 0, 0), (4, 1, 1), (0, 0, 0)).encode())

            def refresh_cloud(self):
                pass

            def refresh_photo(self):
                pass

            def show_status(self, message):
                self.message = message

        window = Window()
        window.show()
        from PyQt6.QtCore import QTimer

        def click(title):
            errors = []
            def trigger():
                try:
                    dialog = app.activeModalWidget()
                    self.assertIsNotNone(dialog)
                    self.assertEqual(window.cloud.highlighted, [0, 1])
                    button = next(item for item in dialog.findChildren(W.QPushButton) if item.text() == title)
                    self.assertTrue(button.isEnabled())
                    button.click()
                except Exception as error:
                    errors.append(error)
                    if app.activeModalWidget():
                        app.activeModalWidget().reject()
            QTimer.singleShot(0, trigger)
            open_box(window)
            if errors:
                raise errors[0]

        click("取消")
        self.assertEqual(window.doc.labels.tolist(), [0, 0, 0])
        click("给框内点赋类")
        self.assertEqual(window.doc.labels.tolist(), [1, 1, 0])
        self.assertTrue(window.doc.undo())
        self.assertEqual(window.doc.labels.tolist(), [0, 0, 0])
        click("只显示框内点")
        self.assertEqual(window.cloud.visible, [True, True, False])
        click("退出局部模式")
        self.assertEqual(window.cloud.visible, [True, True, True])
        window.close()


if __name__ == "__main__":
    unittest.main()
