"""在当前三维视图中按自由手绘轮廓选择可见原点。"""
import math

import numpy as np
from PIL import Image, ImageDraw
from PyQt6 import QtCore as C, QtGui as G

from .upstream.viewport import PointCloudViewport


def select_lasso(snapshot, vertices, pixel_ratio):
    pixels = np.floor(np.asarray(vertices, dtype=float) * pixel_ratio).astype(np.intp)
    if len(pixels) < 3:
        return np.empty(0, dtype=np.int64)
    offsets = pixels - pixels[0]
    dx, dy = offsets[np.argmax(np.sum(offsets ** 2, axis=1))]
    if not np.any(dx * offsets[:, 1] != dy * offsets[:, 0]):
        return np.empty(0, dtype=np.int64)

    # Rasterize at display resolution, including the border of a concave loop.
    width, height = snapshot.width, snapshot.height
    image = Image.new('1', (width, height))
    ImageDraw.Draw(image).polygon([tuple(point) for point in pixels], fill=1)
    mask = np.asarray(image)
    box = image.getbbox()
    if box is None:
        return np.empty(0, dtype=np.int64)

    def contains(x, y):
        # Footprints at the viewport edge can extend beyond the image.
        ix, iy = np.floor(x).astype(np.intp), np.floor(y).astype(np.intp)
        valid = (ix >= 0) & (ix < width) & (iy >= 0) & (iy < height)
        hits = np.zeros(valid.shape, dtype=bool)
        hits[valid] = mask[iy[valid], ix[valid]]
        return hits

    return snapshot.select(box, contains)


class LassoViewport(PointCloudViewport):
    def __init__(self,parent=None):
        super().__init__(parent)
        self._show_axes = False

    def fit_all(self):
        super().fit_all()
        if not len(self._points) or self._perspective:
            return
        right, up, _ = self._basis()
        xy = self._points[:,:3] @ np.stack((right,up),axis=1)
        low, high = xy.min(axis=0), xy.max(axis=0)
        middle = (low+high)/2
        self._center += (middle[0]-right@self._center)*right + (middle[1]-up@self._center)*up
        half = (high-low)*0.5
        aspect = self.width()/max(1,self.height())
        self._set_scale(max(half[0]/max(aspect,0.01),half[1],0.1)*1.15)
        self._update()

    def set_tool(self, tool):
        if tool != 'lasso':
            return super().set_tool(tool)
        super().set_tool('browse')
        self._tool = 'lasso'
        if self._gl:
            self._gl.setCursor(C.Qt.CursorShape.CrossCursor)

    def _mouse_press(self, event):
        if self._tool != 'lasso' or event.button() != C.Qt.MouseButton.LeftButton:
            return super()._mouse_press(event)
        if self._gl:
            self._gl.setFocus()
        if self._begin_selection():
            self._stroke = [(event.position().x(), event.position().y())]
            self._update()

    def _mouse_move(self, event):
        if self._tool != 'lasso' or not self._stroke:
            return super()._mouse_move(event)
        point = (event.position().x(), event.position().y())
        if math.dist(point, self._stroke[-1]) >= 2:
            self._stroke.append(point)
            self._update()

    def _mouse_release(self, event):
        if self._tool != 'lasso' or event.button() != C.Qt.MouseButton.LeftButton or not self._stroke:
            return super()._mouse_release(event)
        self._stroke.append((event.position().x(), event.position().y()))
        self._preview = select_lasso(self._snapshot, self._stroke, self.devicePixelRatioF())
        self._complete_selection()

    def _paint_overlay(self, painter):
        super()._paint_overlay(painter)
        if len(self._points) and not self._perspective:
            self._draw_reference(painter)
        if self._tool == 'lasso' and self._stroke:
            painter.setPen(G.QPen(G.QColor('#ffffff'), 2))
            painter.setBrush(G.QColor(255, 255, 255, 48))
            painter.drawPolygon(G.QPolygonF([C.QPointF(*point) for point in self._stroke]))

    def _draw_reference(self,painter):
        # The orthographic projection covers 2 * scale metres vertically.
        metres_per_pixel = 2*self._scale/max(1,self.height())
        ideal = 92*metres_per_pixel
        unit = 10**math.floor(math.log10(ideal))
        length = max(x for x in (1,2,5,10) if x <= ideal/unit+1e-9)*unit
        x,y = 18,self.height()-16
        end = x+length/metres_per_pixel
        painter.save()
        painter.setPen(G.QPen(G.QColor('#bed4df'),1.4))
        painter.drawLine(C.QLineF(x,y,end,y))
        for tick in (x,end):
            painter.drawLine(C.QLineF(tick,y-4,tick,y))
        painter.drawText(C.QPointF(x,y-7),f'{length:g} m')
        right,up,_ = self._basis()
        center = C.QPointF(self.width()-42,self.height()-41)
        for i,(axis,color) in enumerate(zip('XYZ',('#ef9b8e','#9bd5a4','#97b6f4'))):
            delta = C.QPointF(right[i]*20,-up[i]*20)
            painter.setPen(G.QPen(G.QColor(color),1.6))
            painter.drawLine(center,center+delta)
            if abs(delta.x())+abs(delta.y())>2:
                painter.drawText(center+delta*1.3+C.QPointF(-3,4),axis)
        painter.restore()
