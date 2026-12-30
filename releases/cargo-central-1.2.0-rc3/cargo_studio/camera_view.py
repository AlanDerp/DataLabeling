"""双机位校正照片的缩放、平移、多边形修边和原点标签回显。"""
import numpy as np
from PIL import Image, ImageDraw
from PyQt6 import QtCore as C, QtGui as G, QtWidgets as W


def pixmap(array):
    data = np.ascontiguousarray(array, dtype=np.uint8)
    image = G.QImage(data.data, data.shape[1], data.shape[0], data.strides[0],
                     G.QImage.Format.Format_RGBA8888)
    return G.QPixmap.fromImage(image.copy())


class CameraView(W.QGraphicsView):
    polygon = C.pyqtSignal(object, bool)
    box = C.pyqtSignal(object, int)

    def __init__(self):
        super().__init__()
        self.setScene(W.QGraphicsScene(self))
        self.setBackgroundBrush(G.QColor('#14242b'))
        self.setRenderHint(G.QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(self.ViewportAnchor.AnchorUnderMouse)
        self.base = self.scene().addPixmap(G.QPixmap())
        self.overlay = self.scene().addPixmap(G.QPixmap())
        self.point_layer = self.scene().addPixmap(G.QPixmap())
        self.trace = self.scene().addPath(G.QPainterPath(), G.QPen(G.QColor('#ffcb47'), 4))
        self.vertices = []
        self.fit = True
        self.box_items = []
        self.set_mode('平移')

    def load(self, path):
        image = G.QPixmap(str(path))
        if image.isNull():
            raise ValueError('照片无法解码，请检查任务包。')
        self.base.setPixmap(image)
        self.scene().setSceneRect(self.base.boundingRect())
        self.overlay.setPixmap(G.QPixmap())
        self.point_layer.setPixmap(G.QPixmap())
        self.reset_view()

    def reset_view(self):
        self.fit = True
        self.fitInView(self.base, C.Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fit and not self.base.pixmap().isNull():
            self.reset_view()

    def set_mode(self, mode):
        self.mode = mode
        self.vertices = []
        self.trace.setPath(G.QPainterPath())
        self.setDragMode(self.DragMode.ScrollHandDrag if mode == '平移' else self.DragMode.NoDrag)
        self.setCursor(C.Qt.CursorShape.OpenHandCursor if mode == '平移' else C.Qt.CursorShape.CrossCursor)

    def mousePressEvent(self, event):
        if self.mode != '平移' and event.button() == C.Qt.MouseButton.LeftButton:
            p = self.mapToScene(event.pos())
            if self.base.boundingRect().contains(p):
                self.vertices.append((int(p.x()), int(p.y())))
                if self.mode in ('正提示框','负提示框') and len(self.vertices) == 2:
                    (ax,ay),(bx,by)=self.vertices
                    x0,x1=sorted((ax,bx)); y0,y1=sorted((ay,by))
                    if x1>x0 and y1>y0:
                        self.box.emit([x0,y0,x1,y1],int(self.mode=='正提示框'))
                    self.set_mode(self.mode)
                    return
                path = G.QPainterPath()
                path.moveTo(*self.vertices[0])
                for x, y in self.vertices[1:]:
                    path.lineTo(x, y)
                self.trace.setPath(path)
            return
        if event.button() == C.Qt.MouseButton.RightButton and self.mode != '平移':
            self.finish()
            return
        super().mousePressEvent(event)

    def finish(self):
        if self.mode in ('添加区域','扣除区域') and len(self.vertices) >= 3:
            self.polygon.emit(self.vertices.copy(), self.mode == '添加区域')
        self.set_mode(self.mode)

    def mouseDoubleClickEvent(self, event):
        if self.mode != '平移':
            self.finish()
        else:
            self.reset_view()

    def keyPressEvent(self, event):
        if event.key() in (C.Qt.Key.Key_Return, C.Qt.Key.Key_Enter):
            self.finish()
        elif event.key() == C.Qt.Key.Key_Escape:
            self.set_mode(self.mode)
        else:
            super().keyPressEvent(event)

    def wheelEvent(self, event):
        self.fit = False
        factor = 1.22 if event.angleDelta().y() > 0 else 1/1.22
        if .014 < self.transform().m11()*factor < 8:
            self.scale(factor, factor)

    def render_boxes(self, boxes, labels):
        for item in self.box_items:
            self.scene().removeItem(item)
        self.box_items.clear()
        w,h=self.base.pixmap().width(),self.base.pixmap().height()
        for (x0,y0,x1,y1), label in zip(boxes,labels):
            pen = G.QPen(G.QColor('#4fe487' if label else '#ff6089'))
            pen.setWidthF(2)
            pen.setCosmetic(True)
            self.box_items.append(self.scene().addRect(x0*w,y0*h,(x1-x0)*w,(y1-y0)*h,pen))

    def render_masks(self, masks, palette):
        if not masks:
            self.overlay.setPixmap(G.QPixmap())
            return
        shape = next(iter(masks.values())).shape
        rgba = np.zeros((*shape,4), np.uint8)
        for code, mask in masks.items():
            overlap = mask & (rgba[:,:,3] != 0)
            rgba[mask] = [*palette[code], 136]
            rgba[overlap] = [247, 72, 143, 160]
        self.overlay.setPixmap(pixmap(rgba))

    def render_points(self, projection, labels, palette):
        if projection is None:
            self.point_layer.setPixmap(G.QPixmap())
            return
        # A half-resolution point overlay preserves thin scanlines at overview zoom.
        size = self.base.pixmap().size()
        rgba = np.zeros(((size.height()+1)//2,(size.width()+1)//2,4), np.uint8)
        valid = labels[projection.indices] > 0
        x, y = (projection.pixels[valid]//2).T
        rgba[y,x,:3] = palette[labels[projection.indices[valid]]]
        rgba[y,x,3] = 235
        self.point_layer.setPixmap(pixmap(rgba))
        self.point_layer.setScale(2)


def polygon_mask(size, vertices):
    source = Image.new('L', size, 0)
    ImageDraw.Draw(source).polygon(vertices, fill=1)
    return np.asarray(source, dtype=bool)
