"""按 manifest 读取原始采集 ZIP 的一个会话，生成标准校正图任务。"""
import json
from pathlib import Path, PurePosixPath
import re
import shutil
from zipfile import ZipFile
import numpy as np
import yaml

CAMERAS = ('forward', 'forward_hd')


def sessions(path):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('压缩包存在重名成员，请重新整理。')
        return sorted(n for n in names if re.fullmatch(r'(?:[\w.-]+/)*session_[\w-]+/manifest\.jsonl', n))


def calibration(archive, name, extrinsics, camera):
    info = archive.getinfo(name)
    if info.file_size > 128_000:
        raise ValueError('内参文件尺寸异常。')
    values = dict(re.findall(r'^(\w+)=\s*([\d.eE+-]+)',archive.read(info).decode().split('PixelSize')[0],re.M))
    fx, fy, cx, cy = [float(values[k]) for k in ('fx','fy','cx','cy')]
    pose = extrinsics['lidar_forward']['camera_'+camera]
    cr,cp,cyaw = np.cos([pose[k] for k in ('roll','pitch','yaw')])
    sr,sp,sy = np.sin([pose[k] for k in ('roll','pitch','yaw')])
    rot=np.array([[cyaw*cp,cyaw*sp*sr-sy*cr,cyaw*sp*cr+sy*sr],
                  [sy*cp,sy*sp*sr+cyaw*cr,sy*sp*cr-cyaw*sr],[-sp,cp*sr,cp*cr]])
    transform=np.eye(4)
    transform[:3,:3]=rot.T
    transform[:3,3]=-rot.T@np.array([pose[k] for k in ('x','y','z')])
    return dict(schema_version=1,camera_model='pinhole',image_size=[int(values['imageWidth']),int(values['imageHeight'])],
                camera_matrix=[[fx,0,cx],[0,fy,cy],[0,0,1]],T_pointcloud_to_camera=transform.tolist(),
                distortion_model='none',distortion_coefficients=[])


def prepare(path, manifest, target):
    base = PurePosixPath(manifest).parent
    dest = target/base.name
    dest.mkdir()
    shutil.copyfile(Path(__file__).with_name('classes.json'), dest/'classes.json')
    for sub in ('points',*CAMERAS):
        (dest/sub).mkdir()
    with ZipFile(path) as archive:
        names=set(archive.namelist())
        if archive.getinfo(manifest).file_size > 16_000_000:
            raise ValueError('采集清单过大，请拆分会话。')
        rows=[json.loads(line) for line in archive.read(manifest).splitlines() if line.strip()]
        used=set()
        size=0
        for row in rows:
            stamp=row['key']
            if not re.fullmatch(r'\d{1,22}',stamp) or stamp in used:
                raise ValueError('会话存在重复或无效时间戳。')
            used.add(stamp)
            files=[('points',row['cloud'],'.pcd')]
            files.extend((c,row['cameras'][c]['image'],'.png') for c in CAMERAS if c in row['cameras'])
            for sub,filename,suffix in files:
                expected=stamp+('_lidar_forward' if sub=='points' else '_'+sub)+suffix
                if filename!=expected:
                    raise ValueError('清单中的文件名与传感器不匹配：'+filename)
                info=archive.getinfo(str(base/filename))
                size+=info.file_size
                if size>8*1024**3:
                    raise ValueError('单会话展开超过 8 GiB，请拆分任务。')
                with archive.open(info) as src,(dest/sub/(stamp+suffix)).open('xb') as out:
                    shutil.copyfileobj(src,out)
        if not used:
            raise ValueError('会话中没有可标注的帧。')
        calib_dir = base.parent.parent/'calibration'
        candidates=[n for n in names if PurePosixPath(n).parent==calib_dir and n.endswith('.yaml')]
        if len(candidates)!=1 or archive.getinfo(candidates[0]).file_size>500_000:
            raise ValueError('未找到唯一的传感器外参。')
        ext=yaml.safe_load(archive.read(candidates[0]))
        for camera, prefix in zip(CAMERAS,('FRONT-H120','FRONT-H60')):
            if not any((dest/camera).iterdir()):
                continue
            matches=[n for n in names if PurePosixPath(n).parent==calib_dir and PurePosixPath(n).name.startswith(prefix) and n.endswith('.txt')]
            if len(matches)!=1:
                raise ValueError('未能唯一匹配相机内参：'+camera)
            cal=calibration(archive,matches[0],ext,camera)
            (dest/(camera+'_rectified.json')).write_text(json.dumps(cal,ensure_ascii=False))
    return dest
