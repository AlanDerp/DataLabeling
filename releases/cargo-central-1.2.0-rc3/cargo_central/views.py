"""Server-side projections for rectified cameras and orthographic cloud views."""
import io
from pathlib import Path
from functools import lru_cache

import numpy as np
from PIL import Image, ImageColor
from cargo_studio import tasks
from cargo_studio.geometry import load_calibration, project_points

CLOUD = {'俯视': (0, 1, 2), '正视': (0, 2, 1), '侧视': (1, 2, 0)}
CAMERAS = ('forward', 'forward_hd')


@lru_cache(maxsize=8)
def points(path):
    path = Path(path)
    frame = tasks.Frame(path.stem, path, tasks._pcd_layout(path).count, (), None)
    return tasks.read_xyzi(frame)[:, :3]


def cameras(folder):
    folder = Path(folder)
    return [name for name in (*CAMERAS, *sorted(p.name for p in folder.glob('image_[0-9]*')))
            if (folder / name).is_dir()]


@lru_cache(maxsize=32)
def projection(folder, frame, view):
    folder = Path(folder)
    xyz = points(folder/'points'/f'{frame}.pcd')
    if view not in CLOUD:
        config = folder / f'{view}_rectified.json'
        cal = load_calibration(config) if config.is_file() else None
        with Image.open(folder/view/f'{frame}.png') as src:
            if cal and src.size != cal.image_size:
                raise ValueError('影像与标定尺寸不符')
            src.thumbnail((1024,640))
            base = src.convert('RGB')
        if cal is None:
            return np.empty(0, dtype=int), np.empty((0, 2), dtype=int), base
        p = project_points(xyz, cal)
        xy = (p.pixels * (np.array(base.size)/cal.image_size)).astype(int)
        return p.indices, xy, base
    a,b,c = CLOUD[view]
    ids = np.flatnonzero(np.isfinite(xyz).all(axis=1))
    if not len(ids):
        raise ValueError('点云没有有效坐标')
    ids = ids[np.argsort(xyz[ids,c])]
    plane = xyz[ids][:,[a,b]]
    scale = min(980/max(np.ptp(plane[:,0]),.01),600/max(np.ptp(plane[:,1]),.01))
    xy = ((plane-(plane.max(0)+plane.min(0))/2)*[scale,-scale]+[512,320]).astype(int)
    return ids, xy, Image.new('RGB',(1024,640),'#10212b')


def classes(folder):
    return [vars(item) for item in tasks._read_classes(Path(folder)/'classes.json')]


def image_bytes(folder, frame, view, labels):
    ids,xy,base = projection(folder,frame,view)
    buf = np.array(base)
    lookup = np.zeros((256,3),dtype=np.uint8)
    for item in classes(folder):
        lookup[item['id']] = ImageColor.getrgb(item['color'])
    values = np.frombuffer(labels, dtype='u1')[ids]
    show = np.ones(len(ids),dtype=bool) if view in CLOUD else values!=0
    xy = xy[show]
    buf[xy[:,1],xy[:,0]] = lookup[values[show]]
    out = io.BytesIO()
    Image.fromarray(buf).save(out,'JPEG',quality=87)
    return out.getvalue()

