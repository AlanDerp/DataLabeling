"""Display a submitted revision in a separate read-only inspection window."""
import numpy as np
from PyQt6 import QtCore as C, QtWidgets as W, QtGui as G
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from .tasks import read_xyzi
from .geometry import load_calibration, project_points
from .review_server import MAX_SCREENSHOT, MAX_SCREENSHOT_PIXELS
from .upstream.viewport import PointCloudViewport
from .camera_view import CameraView


def capture_png(splitter, cloud):
    """Capture the displayed panes, including the GPU framebuffer of the cloud."""
    pixmap = splitter.grab()
    if pixmap.isNull():
        raise ValueError('审核画面尚未显示，请稍后再截图。')
    surface = cloud.findChild(QOpenGLWidget)
    if surface is not None and surface.isVisible() and surface.isValid():
        cloud_image = surface.grabFramebuffer()
        if not cloud_image.isNull():
            painter = G.QPainter(pixmap)
            painter.drawImage(C.QRect(surface.mapTo(splitter, C.QPoint()), surface.size()), cloud_image)
            painter.end()
    image = pixmap.toImage()
    if image.width() * image.height() > MAX_SCREENSHOT_PIXELS:
        image = image.scaled(3000, 2300, C.Qt.AspectRatioMode.KeepAspectRatio,
                             C.Qt.TransformationMode.SmoothTransformation)
    memory = C.QBuffer()
    memory.open(C.QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(memory, 'PNG'):
        raise ValueError('无法保存审核截图。')
    if memory.size() > MAX_SCREENSHOT:
        raise ValueError('审核截图超过 8 MiB，请缩小审核窗口后重试。')
    return bytes(memory.data())


def inspect(parent, task, store, *, on_screenshot=None):
    dlg = W.QDialog(parent)
    dlg.setWindowTitle('审核快照 · 只读 · '+task.name)
    dlg.resize(1240,760)
    layout = W.QVBoxLayout(dlg)
    frames = W.QComboBox()
    frames.addItems([f.id for f in task.frames])
    layout.addWidget(frames)
    splitter = W.QSplitter()
    cloud = PointCloudViewport()
    splitter.addWidget(cloud)
    panel = W.QWidget()
    right = W.QVBoxLayout(panel)
    cameras = W.QComboBox()
    right.addWidget(cameras)
    photo = CameraView()
    right.addWidget(photo,1)
    toggle = W.QCheckBox('照片叠加点标签')
    right.addWidget(toggle)
    splitter.addWidget(panel)
    layout.addWidget(splitter,1)
    label = W.QLabel()
    layout.addWidget(label)
    if on_screenshot is not None:
        capture_row = W.QHBoxLayout()
        screenshot_button = W.QPushButton('截取当前审核图')
        attachment_state = W.QLabel('可在本条驳回或挂起反馈中选用截图。')
        capture_row.addWidget(screenshot_button)
        capture_row.addWidget(attachment_state, 1)
        layout.addLayout(capture_row)

        def take_screenshot():
            try:
                on_screenshot(capture_png(splitter, cloud))
            except (OSError, ValueError) as error:
                W.QMessageBox.warning(dlg, '审核截图', str(error))
                return
            attachment_state.setText('已截取。提交驳回或挂起时可勾选此图。')

        screenshot_button.clicked.connect(take_screenshot)
    palette = np.zeros((max(c.id for c in task.classes)+1,3),np.uint8)
    for c in task.classes:
        palette[c.id] = G.QColor(c.color).getRgb()[:3]
    context = {}

    def show_photo():
        frame = task.frames[frames.currentIndex()]
        index = cameras.currentIndex()
        if index < 0:
            photo.hide()
            return
        camera = frame.cameras[index]
        photo.show()
        photo.load(camera.image_path)
        if toggle.isChecked() and camera.calibration_path:
            proj = project_points(context['points'][:,:3],load_calibration(camera.calibration_path))
            photo.render_points(proj,context['labels'],palette)

    def show_frame():
        frame = task.frames[frames.currentIndex()]
        pts = read_xyzi(frame)
        labs = np.asarray(store.load_draft(task.id,frame.id).labels)
        context.update(points=pts,labels=labs)
        cloud.set_cloud(pts)
        cloud.set_colors(palette[labs])
        cameras.blockSignals(True)
        cameras.clear()
        cameras.addItems([{'forward':'普通前视','forward_hd':'高清前视'}.get(c.name,c.name) for c in frame.cameras])
        cameras.blockSignals(False)
        label.setText('　'.join(f'{c.name} {int(np.count_nonzero(labs==c.id)):,}' for c in task.classes))
        show_photo()

    frames.currentIndexChanged.connect(show_frame)
    cameras.currentIndexChanged.connect(show_photo)
    toggle.toggled.connect(show_photo)
    show_frame()
    dlg.exec()
