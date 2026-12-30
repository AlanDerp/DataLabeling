"""Cargo Studio · DustCloud time-series annotation service."""
import argparse, collections, functools, gzip, hmac, io, ipaddress, json, os, re, secrets
import sqlite3, stat, subprocess, tempfile, threading, time, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
import ssl
import precision, team, frame_tags, dust, bundles, dust_review
from cargo_central.store import Fault, require
from cargo_central.__main__ import Handler as LegacyHandler
import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
# Local coordinates: screen-right, boom-forward, vertical. Sensor at 2.201824 m.
basis = np.array([[-.00822584,.99996617,0],[.67552788,.00555697,.7373135],
                  [.73728856,.00606502,-.67555074]])
offset = np.array([0.,0.,2.201824])
def read(p):
    return json.loads(p.read_text())

def frameinfo(f):
    t = f['T_fixed_lidar']
    pose = None
    if f['pose_valid'] and t:
        t = np.array(t)
        rot = t[:3,:3] @ basis.T
        pose = np.column_stack((rot,t[:3,3]-rot@offset)).round(8).flatten().tolist()
    return dict(t=f['time_s'], id=f['message_id'], n=f['points'], group=f['continuity'],
                pose=pose, image=int(Path(f['image_file']).stem[4:]) if f['image_file'] else None,
                dt=round(f['image_delta_ms'],3) if f['image_file'] else None)

class LegacyResponse:
    def __init__(self,h):
        self.h=h;self.path=h.path[5:]
        self.headers=h.headers.__class__()
        for k,v in h.headers.items():
            if k.lower()!='cookie':self.headers[k]=v
        self.headers['Cookie']='sid='+team.auth(h)
    def send_header(self,name,value):
        if name=='Set-Cookie':value=value.replace('sid=','glass_v2_sid=',1)
        return self.h.send_header(name,value)
    def __getattr__(self,key):return getattr(self.h,key)
    def send(self,code,data,mime='application/json',cookie=None):
        if isinstance(data,dict) and 'packs' in data:
            for item in data['packs']:
                item['media']=team.media(self.server.store.root/item['id'])
        return LegacyHandler.send(self,code,data,mime,cookie)

class Dataset:
    def __init__(self, root, output):
        self.root, self.output = root.resolve(),output.resolve()
        self.data = {}
        self.list = []
        self.output.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.db = self.output/'edits.sqlite3'
        self.bundles = bundles.Exports(self)
        with sqlite3.connect(self.db) as db:
            db.execute('PRAGMA journal_mode=WAL')
            precision.create_tables(db)
            frame_tags.setup(db)
            db.execute('CREATE TABLE IF NOT EXISTS edits (rec TEXT, frame INTEGER, rev INTEGER, stamp INTEGER, labels BLOB, PRIMARY KEY(rec,frame,rev))')
        for ws in sorted(self.root.glob('full_calib_*/workspace')):
            rec=ws.parent.name[11:]
            if not re.fullmatch(r'\d{8}_\d{6}',rec): continue
            idx=read(ws/'index.json')
            seg=read(ws/'segments.json')
            raw=idx['frames']
            frames=[frameinfo(f) for f in raw]
            segs=[{k:s[k] for k in ('name','role','start','end')} for s in seg['segments']]
            summary=dict(rec=rec,n=len(raw),duration=idx['duration_s'],dust=sum(s['role']=='dust' for s in segs),
                         clean=sum(s['role']=='clean' for s in segs),version=seg['revision'])
            self.list.append(summary)
            self.data[rec]=(ws,raw,dict(**summary,frames=frames,segments=segs,gaps=idx['gaps']))
        if not self.list: raise ValueError('未找到 DustCloud 工作区')
    def source(self,rec,i):
        ws,fr,_=self.data[rec]
        return ws,fr[i]
    def index(self,rec):
        with sqlite3.connect(self.db) as db:
            versions=dict(db.execute('SELECT frame,max(rev) FROM edits WHERE rec=? GROUP BY frame',(rec,)))
            masks={int(r[0].split('_')[-1]):1 for r in db.execute('SELECT DISTINCT frame FROM layers WHERE rec=?',(rec,))}
            db.execute('BEGIN')
            tags=frame_tags.read(db,rec,[f['id'] for f in self.data[rec][1]])
        return dict(**self.data[rec][2],versions=versions,masks=masks,tags=tags)
    @functools.lru_cache(64)
    def points(self,rec,i):
        ws,f=self.source(rec,i)
        with np.load(ws/f['file']) as a:
            p=a['xyzi']
            q=p[:,:3]@basis.T+offset
            r=np.empty(len(p),dtype=[('xyz','<i2',3),('brightness','u1'),('flags','u1')])
            r['xyz']=np.clip(np.rint(q*1000),-32767,32767)
            r['brightness']=np.clip(np.log1p(np.maximum(0,p[:,3])*2500)*43,0,255)
            r['flags']=a['usable'].astype('u1')+2*a['robot'].astype('u1')
            r['flags'][~np.isfinite(q).all(axis=1) | (np.abs(q)>32.767).any(axis=1)] = 4
            return r.tobytes()
    def photo(self,rec,i):
        ws,f=self.source(rec,i)
        if not f['image_file']: raise KeyError()
        return (ws/f['image_file']).read_bytes()
    def review_projection(self,data,query):
        """Project the entire submitted cloud. Preserve occluded classes for the filter buttons."""
        params=parse_qs(query,max_num_fields=5)
        yaw,pitch,zoom,dx,dy=(float(params.get(k,[v])[0]) for k,v in
                             zip(('yaw','pitch','zoom','dx','dy'),(0,.89,1,0,0)))
        require(all(abs(v)<=1e6 for v in (yaw,pitch,dx,dy)) and .08<=zoom<=22,400,'视角参数无效')
        a=np.frombuffer(data,dust_review.WIRE)
        xyz=(a['xyz']@basis.T+offset).astype('f4').astype('f8')
        x,y,z=xyz[:,0],xyz[:,1]-1.85,xyz[:,2]-.72
        s,c,p,q=np.sin(yaw),np.cos(yaw),np.sin(pitch),np.cos(pitch)
        d=x*s+y*c
        w,h=720,360
        u=np.floor(w*.5+dx+60*zoom*(x*c-y*s))
        v=np.floor(h*.55+dy-60*zoom*(p*d+q*z))
        valid=(u>=0)&(u<w)&(v>=0)&(v<h)
        k=(v[valid]*w+u[valid]).astype(np.intp)
        depth=(z*p-d*q)[valid]
        masks=a['mask'][valid]
        nearest=np.full(w*h,-np.inf)
        np.maximum.at(nearest,k,depth)
        # The first point wins ties, as in the browser's depth buffer.
        visible=np.flatnonzero(depth==nearest[k])
        first=np.full(w*h,len(k),np.intp)
        np.minimum.at(first,k[visible],visible)
        pixels=np.zeros(w*h,'u1')
        covered=first<len(k)
        top=masks[first[covered]]
        # Low bits: 1 non-dust, 2 dust, 3 dust on vehicle. Bits 2/3: each class present.
        pixels[covered]=np.where(top&1,2+(top>>1),1)
        np.bitwise_or.at(pixels,k,np.where(masks&1,4,8).astype('u1'))
        return pixels.tobytes()
    @functools.lru_cache(32)
    def strip(self,rec,first,last):
        _,fr,meta=self.data[rec]
        if not 0<=first<last<len(fr):raise ValueError()
        times=np.array([f['t'] for f in meta['frames']])
        strip=Image.new('RGB',(32*112,63),'#233044')
        for j,t in enumerate(np.linspace(times[first],times[last],32,endpoint=False)+(times[last]-times[first])/64):
            i=int(np.argmin(abs(times-t)))
            if fr[i]['image_file'] and abs(times[i]-t)<.16:
                with Image.open(io.BytesIO(self.photo(rec,i))) as img:
                    img.draft('RGB',(112,63))
                    strip.paste(img.resize((112,63)),(j*112,0))
        out=io.BytesIO()
        strip.save(out,'JPEG',quality=80)
        return out.getvalue()
    def latest(self,rec,i):
        _,f=self.source(rec,i)
        with sqlite3.connect(self.db) as db:
            row=db.execute('SELECT rev,labels FROM edits WHERE rec=? AND frame=? ORDER BY rev DESC LIMIT 1',(rec,f['message_id'])).fetchone()
        return (row[0],zlib.decompress(row[1])) if row else (0,bytes(f['points']))
    def save(self,rec,i,rev,buf):
        _,f=self.source(rec,i)
        if len(buf)!=f['points'] or max(buf)>14 or 7 in buf: raise ValueError()
        with sqlite3.connect(self.db,timeout=8) as db:
            db.execute('BEGIN IMMEDIATE')
            key=(rec,f['message_id'])
            cur=db.execute('SELECT max(rev) FROM edits WHERE rec=? AND frame=?',key).fetchone()[0] or 0
            if cur!=rev: return None
            db.execute('INSERT INTO edits VALUES (?,?,?,?,?)',(*key,rev+1,int(time.time()),zlib.compress(buf,2)))
        return rev+1
    def export(self,rec,i,version):
        _,f=self.source(rec,i)
        rev,buf=self.latest(rec,i)
        if rev!=version:return None
        stem=f"{rec}_{f['id']}_r{rev}"
        dest=self.output/'exports'/rec
        dest.mkdir(exist_ok=True,parents=True)
        with bundles.atomic_file(dest/(stem+'.pcd')) as out:
            self.write_pcd(rec,i,buf,out)
        return dict(file=stem+'.pcd',path='exports/'+rec+'/',n=f['points'],rev=rev)
    def write_pcd(self,rec,i,buf,out):
        ws,f=self.source(rec,i)
        labels=np.frombuffer(buf,dtype='u1')
        with np.load(ws/f['file']) as data:
            n=f['points']
            require(labels.size==n,409,'点云与标签长度不符')
            arr=np.empty(n,dtype=[('xyzi','<f4',4),('label_id','<u2'),('dust','u1')])
            xyzi=data['xyzi']
            require(xyzi.shape==(n,4),409,'原始点云尺寸不符')
            arr['xyzi']=xyzi
            arr['label_id']=labels&7
            arr['dust']=labels>>3
            out.write((f'# Cargo Studio draft {rec} {f["id"]} {f["timestamp_ns"]}\nVERSION .7\nFIELDS x y z intensity label_id dust\nSIZE 4 4 4 4 2 1\nTYPE F F F F U U\nCOUNT 1 1 1 1 1 1\nWIDTH {n}\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS {n}\nDATA binary\n').encode())
            out.write(arr.tobytes())

TAILNET=ipaddress.ip_network('100.64.0.0/10')

def persistent_review_pin(state):
    path=state/'tailscale-review.pin'
    try:
        meta=path.lstat()
    except FileNotFoundError:
        # Publish a complete owner-only file without overwriting another startup's password.
        with tempfile.NamedTemporaryFile(dir=state,mode='w',encoding='ascii') as tmp:
            tmp.write(''.join(secrets.choice('ABCDEFGHJKLMNPQRSTUVWXYZ23456789') for _ in range(20))+'\n')
            tmp.flush()
            os.fsync(tmp.fileno())
            try:os.link(tmp.name,path)
            except FileExistsError:pass
        meta=path.lstat()
    if not stat.S_ISREG(meta.st_mode) or meta.st_uid!=os.getuid() or meta.st_mode&0o077:
        raise PermissionError(f'{path} 应为服务用户专有的普通文件，权限设为 600')
    pin=path.read_text(encoding='ascii').strip()
    if not re.fullmatch('[A-Z0-9]{16,64}',pin):
        raise ValueError(f'{path} 应包含 16 至 64 位大写英文字母或数字')
    return pin

def review_address():
    # Only the local node's own IPv4 address. Never bind the wildcard interface.
    addr=ipaddress.IPv4Address(subprocess.check_output(
        ['tailscale','ip','-4'],text=True,timeout=6).strip())
    if addr not in TAILNET:raise ValueError('Tailscale IPv4 地址异常')
    return str(addr)

class Handler(BaseHTTPRequestHandler):
    def limit_auth(self):
        addr=self.client_address[0]
        t=time.monotonic()
        attempts=self.server.fails[addr]
        while attempts and t-attempts[0]>60:attempts.popleft()
        require(len(attempts)<12,429,'请稍后再试')
        attempts.append(t)
    def extras(self,action,rec,i,pack,size,post):
        ds=self.server.ds
        if pack:
            fid,n=pack.rows[i];cams=pack.cams(fid);key=pack.pid
            def xyz():return pack.xyz(i)[:,:3]
        else:
            ws,f=ds.source(rec,i);fid=f['id'];key=rec
            cams={'forward':precision.camera(ws/f['image_file'],precision.trial(),True)} if f['image_file'] else {}
            def xyz():
                with np.load(ws/f['file']) as a:return a['xyzi'][:,:3]
        require(cams,400,'当前帧无可用照片')
        if action=='layers':
            if post:
                obj=json.loads(self.rfile.read(size))
                precision.check_layers(obj['layers'],cams)
            with (pack.s.db(post) if pack else sqlite3.connect(ds.db,timeout=10)) as db:
                if pack:p=pack.access(db)
                elif post:db.execute('BEGIN IMMEDIATE')
                version,layers=precision.layers(db,key,fid,pack)
                if post:
                    require(obj['version']==version,409,'其他窗口已更新二维草稿，请先重新载入')
                    version+=1
                    db.execute('INSERT INTO layers VALUES(?,?,?,?)',(key,fid,version,json.dumps(obj['layers'],separators=(',',':'))))
                    if pack:pack.s.event(db,key,pack.u['name'],'mark',p['version'],dict(frame=fid,layerRevision=version))
                    answer=dict(version=version)
                else:
                    answer=dict(version=version,layers=layers,cams={k:{a:v for a,v in c.items() if a!='path'} for k,c in cams.items()})
            return self.send(answer)
        body=json.loads(self.rfile.read(size))
        if not pack:fid=Path(f['image_file']).stem
        source=pack.origin.get(fid) if pack else (rec,i)
        def ground_source():
            folder,raw=ds.source(*source)
            if pack:
                require(raw['id']==fid and raw['points']==n,409,'任务与原始帧不匹配')
            with np.load(folder/raw['file']) as data:
                points=data['xyzi']
                usable=data['usable'].astype(bool) & ~data['robot'].astype(bool)
                return points[:,:3], usable & np.isfinite(points).all(axis=1)
        out=precision.process(action,body,cams,xyz,fid,ground_source if source else None)
        if pack:
            with pack.s.db() as db:pack.access(db)
        if isinstance(out,bytes):return self.send(out,kind='application/octet-stream')
        return self.send(out)

    protocol_version='HTTP/1.1'
    def setup(self):
        super().setup()
        self.connection.settimeout(20)
    def log_message(self,*a):pass
    def send(self,body,status=200,kind='application/json',headers=None):
        if kind=='application/json':
            body=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode()
        self.send_response(status)
        self.send_header('Content-Type',kind)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; frame-ancestors 'none'; base-uri 'none'")
        if len(body)>1536 and kind.startswith(('application/json','text/','image/svg+xml')) and 'gzip' in self.headers.get('Accept-Encoding',''):
            body=gzip.compress(body,4)
            self.send_header('Content-Encoding','gzip')
        for k,v in (headers or {}).items():self.send_header(k,str(v))
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        if self.server.review_only and len(body)>8192:
            self.connection.settimeout(120)
            try:self.wfile.write(body)
            finally:self.connection.settimeout(20)
        else:self.wfile.write(body)
    def error(self,status,msg):
        self.close_connection=True
        self.send(dict(error=msg),status)
    def handle_request(self,post):
        srv=self.server
        host=self.headers.get('Host','')
        if host not in srv.hosts or ipaddress.ip_address(self.client_address[0]) not in srv.net:
            return self.error(403,'仅限本机或同一局域网访问')
        if post and (self.headers.get('Origin')!=('https://' if srv.secure else 'http://')+host or self.headers.get('X-Cargo')!='1'):
            return self.error(403,'请求来源不符')
        path=urlsplit(self.path).path
        if srv.review_only:
            if path=='/':path='/team.html'
            if not (path in ('/team.html','/team.css','/review.css','/team.js','/accounts.js','/review.js','/logo.svg',
                             '/api/login','/team/api/login','/team/api/logout','/team/api/tasks')
                    or path.startswith('/team/api/dust-reviews')):
                return self.error(403,'此入口仅限扬尘专项复核')
        static={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript'),'/cloud.js':('cloud.js','text/javascript'),'/style.css':('style.css','text/css'),'/logo.svg':('logo.svg','image/svg+xml')}
        for file in ['review.js','review.css','dust.js','dust.css','ranges.js','ranges.css','precision.js','precision.css','team.html','team.js','accounts.js','team.css']:
            static['/'+file]=(file,{'js':'text/javascript','html':'text/html; charset=utf-8','css':'text/css'}[file.split('.')[-1]])
        if path in static and not post:
            fn,mime=static[path]
            return self.send((HERE/'web'/fn).read_bytes(),kind=mime)
        size=int(self.headers.get('Content-Length',0))
        if not 0<=size<=(32*1024*1024 if path.startswith(('/api/layers/','/api/reference/','/api/infer/')) else 4000000): return self.error(413,'请求过大')
        if path=='/api/login' and post:
            if size>128:return self.error(400,'访问码格式错误')
            addr=self.client_address[0]
            t=time.monotonic()
            fails=srv.fails[addr]
            while fails and t-fails[0]>60:fails.popleft()
            if len(fails)>=10:return self.error(429,'请一分钟后重试')
            if not hmac.compare_digest(self.rfile.read(size),srv.pin.encode()):
                fails.append(t)
                return self.error(401,'访问码错误')
            return self.send({},headers={'Set-Cookie':f'cargo_v2={srv.key}; HttpOnly; SameSite=Strict; Path=/'+('; Secure' if srv.secure else '')})
        if not srv.local and f'cargo_v2={srv.key}' not in self.headers.get('Cookie','').split('; '):
            return self.error(401,'请输入 Tailscale 复核访问码' if srv.review_only else '请输入局域网访问码')
        ds=srv.ds
        if srv.review_only and path=='/team/api/tasks' and not post:
            with srv.store.db() as db:
                u=srv.store.identity(db,team.auth(self))
                require(u['role']=='reviewer',403,'请用验收员账号登录复核入口')
                return self.send(dict(user=dict(**u,dustOnly=True),packs=[]))
        if path.startswith('/team/api/dust-reviews'):
            return ds.reviews.dispatch(self,path,post,size,team.auth(self))
        review=re.fullmatch(r'/team/api/packs/([a-f0-9]{32})/(image|delivery)',path)
        if review and not post:return team.review_request(self,review[1],review[2]=='delivery')
        if path.startswith('/team/api/'):
            require(not path.endswith('/studio'),403,'请使用网页版编辑器')
            if path.endswith('/login'):self.limit_auth()
            require(path in ('/team/api/login','/team/api/logout','/team/api/tasks','/team/api/accounts') or
                    re.fullmatch('/team/api/packs/[a-f0-9]{32}(/feedback)?',path),404,'接口不存在')
            return LegacyHandler.dispatch(LegacyResponse(self))
        if path=='/team/create' and post:return team.make_package(self)
        if path=='/api/list' and not post:
            return self.send(dict(records=ds.list,lan=srv.lan,pin=srv.pin if srv.local else None,
                                  output=str(ds.output) if srv.local else 'state',
                                  tailReview=srv.tail_review if srv.local else None))
        m=re.fullmatch(r'/api/(index|tags|photo|points|strip|labels|save|export|bundle|handoff|example|layers|projection|reference|infer|dust|submit)/(\d{8}_\d{6}|P[a-f0-9]{32}(?:_[a-f0-9]{16})?)(?:/(\d+))?(?:/(\d+))?',path)
        if not m:raise KeyError()
        action,rec,ii,extra=m.groups()
        if action not in ('layers','tags','bundle','handoff') and post!=(action in ('save','export','projection','infer','dust','reference','submit')):raise KeyError()
        pack=team.Package(self,rec) if rec.startswith('P') else None
        if action=='index':return self.send(pack.index() if pack else ds.index(rec))
        require(not pack or len(rec)==50,409,'小包帧集合标识无效')
        if action in ('bundle','handoff'):
            require(ii is None and size<=1024,400,'整包请求无效')
            body=json.loads(self.rfile.read(size)) if post else None
            require(not post or isinstance(body,dict),400,'请求格式无效')
            return self.send((ds.reviews if action=='handoff' else ds.bundles).handle(rec,pack,body))
        if action=='tags':
            require(ii is None and size<=2048,400,'区间请求无效')
            body=json.loads(self.rfile.read(size)) if post else None
            require(not post or isinstance(body,dict),400,'请求格式无效')
            return self.send(frame_tags.handle(ds,rec,pack,body))
        i=int(ii)
        if action=='dust':
            require(size==0 and extra is None,400,'分割只需帧索引')
            source_rec,j=rec,i
            if pack:
                fid,n=pack.rows[i]
                require(fid in pack.origin,422,'旧任务缺少 DustCloud 原始掩码和位姿')
                source_rec,j=pack.origin[fid]
                f=ds.source(source_rec,j)[1]
                require(f['id']==fid and f['points']==n,409,'任务与原始帧不匹配')
            ds.source(source_rec,j)
            mask,headers=ds.dust.predict(ds,source_rec,j)
            if pack:
                with pack.s.db() as db:pack.access(db)
            return self.send(gzip.compress(mask,1),kind='application/octet-stream',
                             headers={**headers,'Content-Encoding':'gzip'})
        if action in ('layers','projection','reference','infer'):
            return self.extras(action,rec,i,pack,size,post)
        if pack:
            fid,n=pack.rows[i]
            if action=='labels':
                rev,buf=pack.labels(i)
                return self.send(gzip.compress(buf,1),kind='application/octet-stream',headers={'X-Revision':rev,'Content-Encoding':'gzip'})
            if action=='submit':
                data=json.loads(self.rfile.read(size))
                if data.get('single'):return self.send(dict(id=pack.s.submit_frame(pack.token,pack.pid,fid,int(extra))))
                with pack.s.db(True) as db:
                    p=pack.access(db)
                    out=pack.s.mutate(db,pack.u,p,dict(action='submit',rev=int(extra),nonce=secrets.token_hex()))
                return self.send(out)
            if action=='save':return self.send(pack.save(i,int(extra),self.rfile.read(size)))
            if action=='export':return self.send(pack.export(i,int(extra)))
            if action=='photo':
                cams=pack.cams(fid)
                cam=parse_qs(urlsplit(self.path).query).get('cam',[next(iter(cams),None)])[0]
                return self.send(cams[cam]['path'].read_bytes(),kind='image/png')
            if action=='points':
                if fid in pack.origin:
                    return self.send(ds.points(*pack.origin[fid]),kind='application/octet-stream')
                a=pack.xyz(i).copy()
                a[:,:3]=a[:,:3]@basis.T+offset
                return self.send(a.astype('<f4').tobytes(),kind='application/octet-stream')
            if action=='strip':return self.send(pack.strip(i,int(extra)),kind='image/jpeg')
            raise KeyError()
        if action=='points':return self.send(ds.points(rec,i),kind='application/octet-stream')
        if action=='photo':return self.send(ds.photo(rec,i),kind='image/jpeg')
        if action=='example' and rec=='20261119_144849' and i==136:
            return self.send((ds.data[rec][0]/'images/img_00006438.jpg').read_bytes(),kind='image/jpeg')
        if action=='strip':return self.send(ds.strip(rec,i,int(extra)),kind='image/jpeg')
        if action=='labels':
            rev,buf=ds.latest(rec,i)
            return self.send(gzip.compress(buf,1),kind='application/octet-stream',headers={'X-Revision':rev,'Content-Encoding':'gzip'})
        if action=='save':
            result=ds.save(rec,i,int(extra),self.rfile.read(size))
        elif action=='export':
            result=ds.export(rec,i,int(extra))
        else:raise KeyError()
        if result is None:return self.error(409,'其他窗口已更新此帧，请重新载入后再编辑')
        return self.send(result)
    def do_GET(self):
        try:self.handle_request(self.command=='POST')
        except (BrokenPipeError,ConnectionResetError,TimeoutError):self.close_connection=True
        except Fault as exc:self.error(exc.status,str(exc))
        except (IndexError,KeyError,FileNotFoundError):self.error(404,'未找到帧或配图')
        except (ValueError,TypeError,AttributeError):self.error(400,'帧数据无效')
        except Exception:
            import traceback
            traceback.print_exc()
            self.error(500,'服务器处理失败，请查看服务日志')
    do_POST=do_GET

def run():
    p=argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument('--data',type=Path,default=HERE.parent/'DustCloud/temp_20261119')
    p.add_argument('--state',type=Path,default=HERE/'state')
    p.add_argument('--port',type=int,default=8789)
    p.add_argument('--wifi',help='本机 Wi-Fi 的 IPv4/前缀长度')
    p.add_argument('--tailscale-review',action='store_true',help='在本机 Tailscale IPv4 上启用独立的扬尘复核入口')
    p.add_argument('--cert',default=os.getenv('CARGO_WIFI_CERT'))
    p.add_argument('--key',default=os.getenv('CARGO_WIFI_KEY'))
    args=p.parse_args()
    if bool(args.cert)!=bool(args.key):p.error('Wi-Fi HTTPS 需要同时指定证书和私钥')
    if args.cert:
        tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(args.cert,args.key)
    os.umask(0o077)
    ds=Dataset(args.data,args.state)
    ds.dust = dust.DustEngine()
    center=team.setup(ds.output)
    ds.reviews=dust_review.Queue(ds,center)
    lan=''
    binds=['127.0.0.1/8']
    if args.wifi:
        addr=ipaddress.IPv4Interface(args.wifi)
        if not addr.ip.is_private or addr.ip.is_loopback or addr.network.prefixlen<16:raise ValueError('请选择私有局域网')
        binds.append(args.wifi)
        lan=('https://' if args.cert else 'http://')+f'{addr.ip}:{args.port}'
    tail=None
    if args.tailscale_review:
        ip=review_address()
        binds.append(ip+'/10')
        tail=dict(url=f'http://{ip}:{args.port}/team.html',pin=persistent_review_pin(ds.output))
    pin=secrets.token_hex(5).upper()
    servers=[]
    for bind in binds:
        addr=ipaddress.IPv4Interface(bind)
        sv=ThreadingHTTPServer((str(addr.ip),args.port),Handler)
        sv.review_only=addr.network==TAILNET
        sv.tail_review=tail
        sv.store=center;sv.secure=bool(args.cert and not addr.ip.is_loopback and not sv.review_only)
        if sv.secure:sv.socket=tls.wrap_socket(sv.socket,server_side=True)
        sv.local=addr.ip.is_loopback
        sv.net=addr.network
        sv.hosts=[f'{addr.ip}:{args.port}']+([f'localhost:{args.port}'] if sv.local else [])
        sv.ds,sv.pin,sv.lan,sv.key=ds,tail['pin'] if sv.review_only else pin,lan,secrets.token_urlsafe(32)
        sv.fails=collections.defaultdict(collections.deque)
        servers.append(sv)
    print(f'Cargo Studio · http://127.0.0.1:{args.port}   {lan}',flush=True)
    for sv in servers[1:]:threading.Thread(target=sv.serve_forever,daemon=True).start()
    servers[0].serve_forever()
if __name__=='__main__':run()
