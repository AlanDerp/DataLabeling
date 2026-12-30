"""Deterministic synthetic DustCloud recording. No source captures or model dependencies."""
import json
from pathlib import Path
import tempfile
import numpy as np
import cv2
from PIL import Image
from server import basis, offset
from precision import trial

REC = '20260101_120000'


def generate(root, count=24):
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = root / ('full_calib_' + REC)
    if target.exists():
        if not (target / 'workspace/index.json').is_file():
            raise RuntimeError(f'Incomplete demo directory: {target}')
        return
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp) / 'recording'
        ws = folder / 'workspace'
        (ws / 'frames').mkdir(parents=True)
        (ws / 'images').mkdir()
        frames = []
        rng = np.random.default_rng(20260101)
        y, x = np.mgrid[.45:5.2:120j, -3:3:150j]
        z = (1.18*np.exp(-((x+.68)**2+(y-2.75)**2)*1.15)
             + .63*np.exp(-((x-1.2)**2+(y-3.55)**2)*1.6))
        z += rng.normal(0, .018, z.shape)
        floor = np.stack([x,y,z],axis=-1).reshape(-1,3)
        h, u = np.mgrid[0:2:48j, -3:3:150j]
        wall = np.stack([u, np.full_like(u,5.2), h],axis=-1).reshape(-1,3)
        scene = np.vstack([floor,wall])
        color = np.where(scene[:,2:3]>.12, [178,112,57], [121,144,151])
        color[len(floor):] = [86,107,121]
        color = np.clip(color+rng.integers(-25,26,(len(scene),1)),0,255)
        cal = trial()
        T = np.asarray(cal['T_pointcloud_to_camera'])
        rot = cv2.Rodrigues(T[:3,:3])[0]
        for i in range(count):
            mid = [6419,6463,6497,6533,6591][i] if i<5 else 6591+40*(i-4)
            fid = f'frame_{mid:08d}'
            dust = rng.normal([-.55+.05*i,2.5,1.4],[.38,.22,.15],(1300 if i>=6 else 0,3))
            local = np.vstack([scene,dust])
            xyz = (local-offset) @ np.linalg.inv(basis.T)
            colors = np.vstack([color,np.tile([207,193,164],(len(dust),1))]).astype('u1')
            xyzi = np.column_stack([xyz,colors[:,0]/12500]).astype('<f4')
            file = f'frames/{fid}.npz'
            np.savez(ws/file, xyzi=xyzi, usable=np.ones(len(xyz),bool), robot=np.zeros(len(xyz),bool))
            photo = f'images/img_{mid+7:08d}.jpg'
            uv = cv2.projectPoints(xyz,rot,T[:3,3],np.array(cal['camera_matrix']),
                                   np.array(cal['distortion_coefficients']))[0][:,0].round().astype(int)
            img = np.full((540,960,3),[31,43,53],dtype='u1')
            for (a,b),rgb in zip(uv,colors):
                if 0<=a<960 and 0<=b<540:
                    img[max(0,b-2):b+3,max(0,a-2):a+3] = rgb
            cv2.putText(img, f'SYNTHETIC   /   {i+1:02d}', (24,44), cv2.FONT_HERSHEY_SIMPLEX,
                        .68, (230,238,244), 1, cv2.LINE_AA)
            Image.fromarray(img).save(ws/photo,quality=91)
            frames.append(dict(message_id=mid,id=fid,time_s=i/10,timestamp_ns=1767268800000000000+i*100000000,
                continuity=1,pose_valid=True,T_fixed_lidar=np.eye(4).tolist(),points=len(xyz),
                file=file,image_file=photo,image_delta_ms=0))
        (ws/'index.json').write_text(json.dumps(dict(frames=frames,gaps=[],duration_s=count/10)))
        segments = [dict(name='clean',role='clean',start=0,end=min(6,count)/10)]
        if count>6:
            segments.append(dict(name='dust',role='dust',start=.6,end=count/10))
        (ws/'segments.json').write_text(json.dumps(dict(revision=1,segments=segments)))
        folder.rename(target)
