"""Model operation, candidate persistence and original-index projection."""
import base64, functools, hashlib, io, json, os, select, sqlite3, subprocess, sys, threading, time
from pathlib import Path
import cv2
import ground
import numpy as np
from PIL import Image, ImageDraw
from urllib.parse import urlsplit
HERE=Path(__file__).resolve().parent
RC=HERE.parent/'releases/cargo-central-1.2.0-rc3'
sys.path.insert(0,str(RC))
from cargo_studio import geometry, session_state, tasks
from cargo_central.store import Fault, require

def encode(mask):
    buf=io.BytesIO()
    Image.fromarray(mask.astype(bool)).save(buf,'PNG')
    return base64.b64encode(buf.getvalue()).decode()

def decode(value,size):
    data=base64.b64decode(value,validate=True)
    with Image.open(io.BytesIO(data),formats=['PNG']) as im:
        require(im.size==size,400,'掩膜分辨率与照片不符')
        a=np.asarray(im.convert('L'))
        require(np.isin(a,[0,1,255]).all(),400,'请使用二值 PNG')
        return a>0

def import_ref(body,size,cam,frame,code):
    if 'png' in body:return {code:encode(decode(body['png'],size))}
    obj=body['appen']
    image,=[f for s in obj['frames'] for f in s['frames']]
    name=Path(urlsplit(image['imageUrl']).path).stem
    require(name in [frame+'_'+cam,frame] and (image['imageWidth'],image['imageHeight'])==size and
        image['valid'] and not image.get('rotation',0),400,'Appen 帧号、相机或尺寸与当前图像不符')
    out={}
    for item in obj['instances']:
        key={'ore':1,'hold_wall':2,'ground':3,'person':4,'ego':5,'other':6,'dust':7}[item['category']]
        if key not in out:out[key]=Image.new('1',size)
        draw=ImageDraw.Draw(out[key])
        for child in item['children']:
            for camera in child['cameras']:
                for s in camera['frames']:
                    pts=s['shape']['points']
                    require(s['shapeType']=='polygon' and len(pts)>=3 and s['frameIndex']==image['frameIndex'],400,'多边形或帧号无效')
                    draw.polygon([(int(p['x']),int(p['y'])) for p in pts],fill=1)
    require(out,400,'没有可载入的多边形')
    return {k:encode(np.asarray(im)) for k,im in out.items()}

def prompt(d):
    mode=d.get('mode','text')
    text=d.get('text','').strip()
    threshold=d.get('threshold',.5)
    require(mode in ('point','text') and len(text)<=128 and .01<=threshold<=.99,400,'提示词或阈值无效')
    for name,n in [('boxes',5),('points',3)]:
        values=d.get(name,[])
        require(isinstance(values,list) and len(values)<=128,400,'每类最多 128 个提示')
        for row in values:
            require(len(row)==n and row[-1] in (0,1) and all(0<=v<=1 for v in row[:-1]),400,'提示坐标不合法')
            if n==5:require(row[0]<row[2] and row[1]<row[3],400,'请拖出有效的框选范围')
    return dict(mode=mode,text=text,threshold=threshold,boxes=d.get('boxes',[]),points=d.get('points',[]))

class Inference:
    def __init__(self):
        self.lock=threading.Lock()
        self.worker=None
    @functools.lru_cache(384)
    def predict(self,job):
        with self.lock:
            if not self.worker or self.worker.poll() is not None:
                exe=os.environ.get('CARGO_SAM3_PYTHON') or str(HERE.parent/'.venv-sam/bin/python')
                try:
                    self.worker=subprocess.Popen([exe,'-B',str(HERE/'worker.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
                except OSError as exc:
                    print(f'SAM 3 worker failed to start: {exc}',file=sys.stderr,flush=True)
                    raise Fault(503,'SAM 3 无法启动，请检查主机的 Python 环境和 CARGO_SAM3_PYTHON') from exc
            p=self.worker
            try:
                p.stdin.write(job+'\n');p.stdin.flush()
                if not select.select([p.stdout],[],[],200)[0]:
                    p.kill();p.wait()
                    raise Fault(504,'模型超时，请重试')
                line=p.stdout.readline()
                require(line,503,'SAM 3 进程已退出，请检查运行环境、显存及主机日志')
                out=json.loads(line)
                require('error' not in out,503,'SAM 3 推理失败，请查看主机日志')
                return out
            except BrokenPipeError:
                self.worker=None
                raise Fault(503,'模型连接中断，请重试')
    def run(self,path,spec):
        p=prompt(spec)
        if p['mode']=='point':
            require(any(k[-1] for k in p['points']),400,'点选分割需要至少一个正点')
        else:require(p['text'],400,'请输入英文提示词')
        return self.predict(json.dumps(dict(**p,image=str(path),mtime=path.stat().st_mtime_ns),sort_keys=True))
model=Inference()

def trial():
    # August source calibration, applied to resized raw JPEGs for explicitly marked previews only.
    return dict(image_size=[960,540],camera_matrix=[[476.9980613,0,479.9317816],[0,476.9936977,269.9595233],[0,0,1]],
        T_pointcloud_to_camera=[[.012494854,.999750099,-.018536938,-.028834707],[-.999785946,.012796742,.016257489,-.001595467],
                                [.016490639,.018329835,.999695992,-.037648014],[0,0,0,1]],
        distortion_coefficients=[.2800206353,-.1650190634,-.0000574276,-.0000248021,-.0105868466,.6430143339,-.1557179479,-.0521773557])

def calibration(d,size):
    k=np.asarray(d['camera_matrix'],dtype=float);t=np.asarray(d['T_pointcloud_to_camera'],dtype=float)
    dist=np.asarray(d.get('distortion_coefficients',[]),dtype=float)
    require(tuple(d['image_size'])==size and k.shape==(3,3) and t.shape==(4,4) and dist.ndim==1 and len(dist) in [0,4,5,8],400,'标定尺寸或矩阵形状不匹配')
    require(d.get('camera_model','pinhole')=='pinhole' and np.isfinite(k).all() and np.isfinite(t).all() and np.isfinite(dist).all() and
            min(k[0,0],k[1,1])>0 and np.allclose(k[2],[0,0,1]) and np.allclose(t[3],[0,0,0,1]) and
            np.allclose(t[:3,:3]@t[:3,:3].T,np.eye(3),atol=1e-5) and np.isclose(np.linalg.det(t[:3,:3]),1,atol=1e-5),400,'需要有效的相机内参与刚性变换')
    return k,t,dist

def projection(xyz,config,size):
    k,t,dist=calibration(config,size)
    if not len(dist):
        return geometry.project_points(xyz,geometry.Calibration(size,k,t),cell_px=max(2,size[0]//480))
    q=xyz@t[:3,:3].T+t[:3,3]
    ids=np.flatnonzero((q[:,2]>.1)&np.isfinite(q).all(axis=1))
    if not len(ids):return geometry.Projection(ids,np.empty((0,2),dtype=int),np.array([]),size)
    uv=cv2.projectPoints(q[ids],np.zeros(3),np.zeros(3),k,dist)[0][:,0]
    # Feed distorted centers to the same pixel z-buffer and cell-depth test.
    z=q[ids,2]
    local=geometry.project_points(np.column_stack((uv*z[:,None],z)),geometry.Calibration(size,np.eye(3),np.eye(4)),cell_px=max(2,size[0]//480))
    return geometry.Projection(ids[local.indices],local.pixels,local.depths,size)

def migrate_layers(blob):
    masks,prompts=session_state.decode(blob)
    result={}
    for cam,group in masks.items():
        for code,a in group.items():result.setdefault(cam,{})[str(code)]=dict(png=encode(a))
    for code,views in prompts.items():
        for cam,v in views.items():
            result.setdefault(cam,{}).setdefault(str(code),{})['boxes']=[[*b,l] for b,l in zip(v['boxes'],v['box_labels'])]
    return result

def create_tables(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS layers(rec TEXT,frame TEXT,version INTEGER,data TEXT,PRIMARY KEY(rec,frame,version));
    CREATE TABLE IF NOT EXISTS flags(pack TEXT,frame TEXT,version INTEGER,data BLOB,PRIMARY KEY(pack,frame,version));
    ''')

def layers(db,rec,fid,pack):
    row=db.execute('SELECT version,data FROM layers WHERE rec=? AND frame=? ORDER BY version DESC LIMIT 1',(rec,fid)).fetchone()
    if row:return row[0],json.loads(row[1])
    if pack:
        old=db.execute('SELECT state FROM candidates WHERE pack=? AND frame=?',(rec,fid)).fetchone()
        if old and old[0]:return 0,migrate_layers(old[0])
    return 0,{}

def check_layers(data,cams):
    require(isinstance(data,dict) and not data.keys()-cams.keys(),400,'候选机位不符')
    for cam,items in data.items():
        for code,d in items.items():
            if code=='calibration':
                calibration(d,cams[cam]['size'])
                continue
            require(code in '1234567' and len(code)==1,400,'类别无效')
            prompt(d)
            if d.get('png'):decode(d['png'],cams[cam]['size'])

def camera(path,config=None,trial_mode=False):
    with Image.open(path) as im:size=im.size
    return dict(path=path,size=size,base=config,trial=trial_mode)

def ground_infer(c,body,source):
    path,size=c['path'],c['size']
    # Reuse the same camera and cached image embedding. Never change the
    # cached SAM result, which is also used by other classes and users.
    raw=model.run(path,body)
    floor=decode(raw['png'],size)
    def exclude(words):
        return decode(model.run(path,dict(text=words,threshold=.5))['png'],size)
    ore=exclude('pile of rocks')
    if body.get('ore'):
        ore |= decode(body['ore'],size)
    arm=exclude('excavator arm')
    support=None
    if source:
        xyz,usable=source()
        proj=projection(xyz,body.get('config') or c['base'],size)
        support=ground.support_image(proj,ground.near_floor(xyz,usable),size)
    mask=ground.refine(floor,ore,arm,support)
    return dict(png=encode(mask),pixels=int(mask.sum()),device=raw['device'],
                ground=dict(raw=int(floor.sum()),ore=int((ore&floor).sum()),
                            geometry=support is not None))

def process(action,body,cams,points,fid,ground_source=None):
    cam=body.get('cam')
    require(isinstance(cam,str) and cam in cams,400,'当前帧没有所选机位，请重新选择相机')
    c=cams[cam];size=c['size']
    if action=='infer':
        if body.get('code') in (3,'3') or ('code' not in body and body.get('text')=='exposed floor'):
            return ground_infer(c,body,ground_source)
        return model.run(c['path'],body)
    if action=='reference':return import_ref(body,size,cam,fid,int(body['code']))
    if action=='projection':
        config=body.get('config') or c['base']
        require(config,400,'该机位缺少标定，请先导入标定 JSON')
        near=None
        if body.get('ground') and ground_source:
            xyz,usable=ground_source()
            near=ground.near_floor(xyz,usable)
        else:xyz=points()
        proj=projection(xyz,config,size)
        a=np.empty(len(proj.indices),dtype=[('idx','<u4'),('uv','<u2',2)])
        a['idx']=proj.indices;a['uv']=proj.pixels
        if near is not None:
            a=a[near[proj.indices]]
        return a.tobytes()
    raise KeyError()
