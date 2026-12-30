import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W

from cargo_central import views
from cargo_studio import tasks
from cargo_studio.app import Window
from cargo_studio.upstream.selection import SelectionSnapshot


class BrushAndPaletteTests(unittest.TestCase):
    def test_existing_preset_and_custom_palette(self):
        source = Path(tasks.__file__).with_name('classes.json')
        preset = views.classes(source.parent)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'classes.json'
            data = json.loads(source.read_text())
            items = data['segmentation']['classes']
            self.assertEqual([item['color'] for item in preset[1:]],
                             ['#FFFF00', '#0000FF', '#00FF00', '#FF0000', '#00FFFF', '#FF00FF'])
            for previous in tasks._LEGACY_PALETTES:
                for item, old in zip(items, previous):
                    item['color'] = old
                path.write_text(json.dumps(data))
                self.assertEqual(views.classes(path.parent), preset)
            items[1]['color'] = '#DECADE'
            path.write_text(json.dumps(data))
            self.assertEqual(views.classes(path.parent), items)

    def test_radius_controls_change_selected_points(self):
        self.app = W.QApplication.instance() or W.QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            settings = C.QSettings(tmp+'/editor.ini', C.QSettings.Format.IniFormat)
            settings.setValue('brush/radius', 1)
            editor = Window(Path(tmp)/'work', settings)
            self.addCleanup(editor.deleteLater)
            editor.select_cloud_tool('brush')
            self.assertFalse(editor.brush_controls.isHidden())
            view = editor.cloud
            slider = editor.brush_controls.findChild(W.QSlider)
            self.assertEqual((view._brush_radius, slider.value(), editor.brush_radius.value()), (1,1,1))
            xy = np.array([[20,20],[25,20],[35,20],[20,20]], dtype=np.float32)
            snapshot = SelectionSnapshot.create(xy,np.array([.2,.3,.3,.8]),
                np.ones(4,dtype=bool),64,64,1,'surface')
            def hit():
                view._snapshot = snapshot
                view._brush_segment((20,20),(20,20))
                ids = list(view._preview)
                view.cancel_selection()
                return ids
            self.assertEqual(hit(), [0])
            slider.setValue(10)
            self.assertEqual(hit(), [0,1])
            event = G.QWheelEvent(C.QPointF(20,20),C.QPointF(20,20),C.QPoint(),C.QPoint(0,120),
                C.Qt.MouseButton.NoButton,C.Qt.KeyboardModifier.ControlModifier,
                C.Qt.ScrollPhase.ScrollUpdate,False)
            view._wheel(event)
            self.assertEqual((editor.brush_radius.value(),slider.value()), (11,11))
            editor.brush_radius.setValue(100)
            self.assertEqual(hit(), [0,1,2])
            self.assertEqual(settings.value('brush/radius',type=int),100)
            editor.select_cloud_tool('browse')
            self.assertTrue(editor.brush_controls.isHidden())
