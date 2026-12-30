"""将历史二维多边形或二值 PNG 加入当前帧的候选区。"""
import json
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import numpy as np
from PIL import Image, ImageDraw
from PyQt6 import QtWidgets as W

CLASSES = {'ore':1,'hold_wall':2,'ground':3,'person':4,'ego':5,'other':6}


def read(path, frame_id, view, size, selected):
    if path.stat().st_size > 64 * 1024**2:
        raise ValueError('二维标注文件过大。')
    if path.suffix.lower() == '.png':
        if not selected:
            raise ValueError('请选择 PNG 掩膜的目标类别。')
        with Image.open(path) as image:
            if image.size != size:
                raise ValueError('掩膜尺寸与当前照片不一致。')
            values = np.asarray(image.convert('L'))
        if not np.isin(values, (0,1,255)).all():
            raise ValueError('当前入口需要单类二值 PNG，像素取 0、1 或 255。')
        return {selected:values!=0}
    data = json.loads(path.read_bytes())
    image, = [f for source in data['frames'] for f in source['frames']]
    name = PurePosixPath(urlsplit(image['imageUrl']).path).stem
    if (name != frame_id+'_'+view or (image['imageWidth'],image['imageHeight']) != size
            or not image['valid'] or image.get('rotation',0) != 0):
        raise ValueError('二维标注的帧号、机位或图像几何与当前照片不一致。')
    masks = {}
    for item in data['instances']:
        code = CLASSES[item['category']]
        if code not in masks:
            masks[code] = Image.new('1',size)
        draw = ImageDraw.Draw(masks[code])
        for child in item['children']:
            for camera in child['cameras']:
                for shape in camera['frames']:
                    points = shape['shape']['points']
                    if len(points)<3 or shape['shapeType']!='polygon' or shape['frameIndex']!=image['frameIndex']:
                        raise ValueError('二维标注含无效多边形。')
                    vertices = np.array([(v['x'],v['y']) for v in points],dtype=float)
                    if not np.isfinite(vertices).all():
                        raise ValueError('多边形含无效坐标。')
                    draw.polygon([tuple(p) for p in np.floor(vertices).astype(int)],fill=1)
    if not masks:
        raise ValueError('这份标注没有多边形。')
    return {k:np.asarray(v,dtype=bool).copy() for k,v in masks.items()}


def open_masks(window):
    if not window.frame or not window.current_cam or window.job:
        return
    path,_ = W.QFileDialog.getOpenFileName(window,'选择当前机位的二维参考标注','','二维标注 (*.json *.png)')
    if path:
        try:
            img = window.photo.base.pixmap()
            masks = read(Path(path),window.frame.id,window.current_cam,(img.width(),img.height()),window.classes.currentData())
            window.masks.setdefault(window.current_cam,{}).update(masks)
            window.candidate_dirty = True
            window.project()
            window.show_status(f'已载入 {len(masks)} 类二维参考标注。请核对三维候选。')
        except Exception as exc:
            window.notify_error('二维标注未导入',exc)
