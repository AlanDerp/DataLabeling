"""Adapt RC3 role checks, submissions, frozen review and exports to the web timeline."""
import hashlib, io, json, os, sqlite3, tempfile, uuid, shutil
from http.cookies import SimpleCookie
from functools import lru_cache
from array import array
from pathlib import Path
from urllib.parse import urlsplit
import numpy as np
from PIL import Image
from precision import RC, create_tables, camera, trial, tasks, layers
from cargo_central.store import Store,require,Fault
from cargo_central import views
import frame_tags, bundles


def setup(output):
    s=CenterStore(output/'center')
    with s.db() as db:
        create_tables(db)
        frame_tags.setup(db)
        db.executescript('''
        CREATE TRIGGER IF NOT EXISTS split_frame_tags AFTER UPDATE OF pack ON frames BEGIN
          UPDATE frame_tags SET scope=new.pack WHERE scope=old.pack AND frame=old.id AND version=0;
        END;
        CREATE TRIGGER IF NOT EXISTS freeze_frame_tags AFTER INSERT ON frozen BEGIN
          INSERT INTO frame_tags SELECT scope,frame,new.version,label,span FROM frame_tags
          WHERE scope=new.pack AND frame=new.frame AND version=0;
        END;
        CREATE TABLE IF NOT EXISTS source_map(pack TEXT,frame TEXT,rec TEXT,idx INTEGER,PRIMARY KEY(pack,frame));
        CREATE TABLE IF NOT EXISTS frozen_layers(pack TEXT,frame TEXT,version INTEGER,rev INTEGER,PRIMARY KEY(pack,frame,version));
        CREATE TRIGGER IF NOT EXISTS freeze_layers AFTER INSERT ON frozen BEGIN
          INSERT INTO frozen_layers SELECT new.pack,new.frame,new.version,coalesce(max(version),0) FROM layers WHERE rec=new.pack AND frame=new.frame;
        END;
        CREATE TRIGGER IF NOT EXISTS move_extra AFTER UPDATE OF pack ON frames BEGIN
          UPDATE layers SET rec=new.pack WHERE rec=old.pack AND frame=new.id;
          UPDATE flags SET pack=new.pack WHERE pack=old.pack AND frame=new.id;
          UPDATE source_map SET pack=new.pack WHERE pack=old.pack AND frame=new.id;
        END;
        CREATE TRIGGER IF NOT EXISTS freeze_extra AFTER INSERT ON frozen BEGIN
          INSERT INTO flags SELECT pack,frame,new.version,data FROM flags WHERE pack=new.pack AND frame=new.frame AND version=0;
        END;
        ''')
    return s

@lru_cache(512)
def media(folder):
    cams=[cam for cam in views.cameras(folder) if next((folder/cam).glob('*.png'),None)]
    return dict(count=len(cams),calibrated=any((folder/(k+'_rectified.json')).is_file() for k in cams))

def auth(h):
    c=SimpleCookie();c.load(h.headers.get('Cookie',''))
    return c['glass_v2_sid'].value if 'glass_v2_sid' in c else ''

def check(s,db,token,pid):
    u=s.identity(db,token);p=s.pack(db,u,pid)
    require(u['role']=='annotator' and p['state'] in ['draft','rejected'],403,'该任务已锁定或无编辑权限')
    return u,p

def require_pack(s,db,token,pid,stamp=None):
    u,p=check(s,db,token,pid)
    data=[tuple(r) for r in db.execute('SELECT id,length(labels) FROM frames WHERE pack=? ORDER BY id',(pid,))]
    sig=hashlib.sha256(json.dumps(data).encode()).hexdigest()[:16]
    require(not stamp or stamp==sig,409,'小包帧集合已改变，请重新打开任务')
    return u,p,data,sig

def review_image(s,db,p,fid,view,version,with_dust=True):
    pid=p['id'];folder=s.root/pid
    labels=s.labels(db,p,fid,version)
    require(view in s.views(pid) and (view in views.CLOUD or (folder/view/(fid+'.png')).is_file()),400,'无效视图')
    dust=db.execute('SELECT data FROM flags WHERE pack=? AND frame=? AND version=?',(pid,fid,version or 0)).fetchone()
    values=np.frombuffer(labels,'u1').copy()
    if dust and with_dust:values[np.frombuffer(dust[0],'u1')!=0]=7
    idx,xy,base=views.projection(folder,fid,view)
    if view not in views.CLOUD:
        cal=db.execute('SELECT data FROM layers WHERE rec=? AND frame=? AND version<=? ORDER BY version DESC LIMIT 1',
            (pid,fid,2**31 if not version else (db.execute('SELECT rev FROM frozen_layers WHERE pack=? AND frame=? AND version=?',(pid,fid,version)).fetchone() or [0])[0])).fetchone()
        custom=json.loads(cal[0]).get(view,{}).get('calibration') if cal else None
        if custom:
            from precision import projection
            proj=projection(views.points(folder/'points'/(fid+'.pcd')),custom,tuple(custom['image_size']))
            idx=proj.indices
            xy=(proj.pixels*(np.array(base.size)/proj.image_size)).astype(int)
    from PIL import ImageColor
    palette=np.zeros((8,3),'u1')
    for item in views.classes(folder):
        if item['id']<7:palette[item['id']]=ImageColor.getrgb(item['color'])
    palette[7]=[255,137,46]
    buf=np.array(base)
    v=values[idx];keep=(v>0) if view not in views.CLOUD else np.ones(len(idx),bool)
    buf[xy[keep,1],xy[keep,0]]=palette[v[keep]]
    out=io.BytesIO();Image.fromarray(buf).save(out,'JPEG',quality=90)
    return out.getvalue()

class CenterStore(Store):
    def update_account(self,db,actor,name,role,enabled,revision):
        if role!='reviewer' or not enabled:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='dust_reviews'").fetchone():
                require(not db.execute("SELECT 1 FROM dust_reviews WHERE reviewer=? AND state IN ('pending','held')",
                                       (name,)).fetchone(),409,'请先改派该账号的扬尘复核包')
        return super().update_account(db,actor,name,role,enabled,revision)

    def mutate(self,db,u,p,d):
        result=super().mutate(db,u,p,d)
        if d.get('action')=='reject' and d.get('evidence')=='screen' and d['rev']==p['rev']:
            data=review_image(self,db,p,d['frame'],d['view'],p['version'],d.get('dust',True))
            db.execute('UPDATE review_screens SET jpeg=? WHERE pack=? AND version=?',(data,p['id'],p['version']))
        return result

def review_request(h,pid,deliver=False):
    from urllib.parse import parse_qs
    q=parse_qs(urlsplit(h.path).query);s=h.server.store
    with s.db() as db:
        u=s.identity(db,auth(h));p=s.pack(db,u,pid)
        require(u['role']!='admin' and (u['role']!='reviewer' or p['version']>0),403,'无权查看')
        fid=q['frame'][0]
        v=int(q['version'][0]) if 'version' in q else (p['version'] if u['role']=='reviewer' else None)
        tag=db.execute('SELECT label FROM frame_tags WHERE scope=? AND frame=? AND version=?',(pid,fid,v or 0)).fetchone()
        label=tag[0] if tag else ''
        if not deliver:
            data=review_image(s,db,p,fid,q['view'][0],v,q.get('dust',['1'])[0]!='0')
            return h.send(data,kind='image/jpeg',headers={'X-Frame-Label':label})
        require(p['state']=='accepted' and v==p['version'],409,'仅能交付已验收版本')
        labels=s.labels(db,p,fid,v)
        dust=db.execute('SELECT data FROM flags WHERE pack=? AND frame=? AND version=?',(pid,fid,v)).fetchone()
        flags=(np.frombuffer(dust[0],'u1')>>3).tobytes() if dust else bytes(len(labels))
        path=s.root/pid/'points'/(fid+'.pcd')
        layout,data=tasks._read_cloud(path)
        if db.execute('SELECT 1 FROM source_map WHERE pack=? AND frame=?',(pid,fid)).fetchone():
            data=bytearray(data)
            field=next(x for x in layout.fields if x.name=='dust')
            data[field.offset::layout.stride]=flags
        receipt=db.execute("SELECT actor,at FROM events WHERE pack=? AND action='accept' AND version=?",(pid,v)).fetchone()
        who=db.execute("SELECT actor FROM events WHERE pack=? AND action='submit' AND version=?",(pid,v)).fetchone()
        from zipfile import ZipFile,ZIP_DEFLATED
        buf=io.BytesIO()
        tasks._write_cloud(buf,layout,data,array('H',iter(labels)))
        binary=buf.getvalue()
        manifest=dict(task=pid,frame=fid,frame_label=label,version=v,reviewer=receipt[0],annotator=who[0],approved_at=receipt[1],
                      points=len(labels),sha256=hashlib.sha256(binary).hexdigest(),
                      dust_sha256=hashlib.sha256(flags).hexdigest(),dust=flags.count(1),
                      class_counts={str(i):labels.count(i) for i in range(1,7)})
        out=s.root/'approved'/pid;out.mkdir(exist_ok=True,parents=True)
        target=out/f'{fid}-v{v}.zip'
        with tempfile.NamedTemporaryFile(dir=out,delete=False) as tmp:
            with ZipFile(tmp,'w',compression=ZIP_DEFLATED,compresslevel=1) as z:
                z.writestr(fid+'.pcd',binary);z.writestr(fid+'.dust',flags)
                z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
        os.replace(tmp.name,target)
        return h.send(dict(path=str(target.relative_to(s.root.parent))))

def make_package(h):
    s=h.server.store;ds=h.server.ds;token=auth(h)
    with s.db() as db:
        u=s.identity(db,token);require(u['role']=='admin',403,'需要管理员权限')
    d=json.loads(h.rfile.read(int(h.headers['Content-Length'])))
    rec=d['rec'];i=int(d['index']);j=int(d['last']);ann=d['annotator'];qa=d['reviewer']
    require(0<=i<=j<len(ds.data[rec][1]) and j-i<100,400,'一次可建 1 至 100 帧小包')
    pid=uuid.uuid4().hex;dest=s.root/pid
    dest.mkdir()
    try:
        with s.db() as db:s.accounts(db,ann,qa)
        shutil.copyfile(RC/'cargo_studio/classes.json',dest/'classes.json')
        (dest/'points').mkdir(); (dest/'forward').mkdir()
        items=[]
        with sqlite3.connect(ds.db) as db:
            tags={fid:(label,span) for fid,label,span in db.execute(
                'SELECT frame,label,span FROM frame_tags WHERE scope=? AND version=0',(rec,))}
        for n in range(i,j+1):
            ws,f=ds.source(rec,n)
            fid=f['id'];rev,buf=ds.latest(rec,n)
            file=ds.export(rec,n,rev)
            require(file,409,'帧已改变，请重试')
            shutil.copyfile(ds.output/file['path']/file['file'],dest/'points'/(fid+'.pcd'))
            if f['image_file']:
                with Image.open(ws/f['image_file']) as im:im.save(dest/'forward'/(fid+'.png'))
            with sqlite3.connect(ds.db) as db:
                lv,state=layers(db,rec,fid,False)
            items.append((fid,n,np.frombuffer(buf,'u1'),lv,state))
        with s.db(True) as db:
            u=s.identity(db,token);require(u['role']=='admin',403,'需要管理员权限');s.accounts(db,ann,qa)
            title=f'DustCloud {rec} · {i+1}–{j+1}'
            db.execute('INSERT INTO packs VALUES(?,?,?,?,?,?,?)',(pid,title,ann,qa,'draft',0,0))
            for fid,n,a,lv,state in items:
                if fid in tags:db.execute('INSERT INTO frame_tags VALUES(?,?,0,?,?)',(pid,fid,*tags[fid]))
                db.execute('INSERT INTO frames VALUES(?,?,?)',(pid,fid,(a&7).tobytes()))
                db.execute('INSERT INTO flags VALUES(?,?,0,?)',(pid,fid,(a&8).tobytes()))
                db.execute('INSERT INTO source_map VALUES(?,?,?,?)',(pid,fid,rec,n))
                if lv:db.execute('INSERT INTO layers VALUES(?,?,1,?)',(pid,fid,json.dumps(state)))
            s.event(db,pid,u['name'],'import',0,dict(annotator=ann,reviewer=qa,source=rec))
        return h.send(dict(id=pid))
    except Exception:
        if not (dest/'classes.json').exists():raise
        # Only this request's unpublished staging package can be removed.
        with s.db() as db:
            if not db.execute('SELECT 1 FROM packs WHERE id=?',(pid,)).fetchone():shutil.rmtree(dest)
        raise

@lru_cache(18)
def cloud(path,n):
    return tasks.read_xyzi(tasks.Frame(path.stem,path,n,(),None))

class Package:
    def __init__(self,h,key):
        self.s=h.server.store;self.token=auth(h);self.ds=h.server.ds
        self.pid=key[1:33];self.key=key
        self.root=self.s.root/self.pid
        with self.s.db() as db:
            self.u,self.p,self.rows,self.stamp=require_pack(self.s,db,self.token,self.pid,key[34:])
            self.origin={f:(rec,i) for f,rec,i in db.execute('SELECT frame,rec,idx FROM source_map WHERE pack=?',(self.pid,))}
    def access(self,db):
        return require_pack(self.s,db,self.token,self.pid,self.stamp)[1]
    def cams(self,fid):
        result={}
        for cam in views.cameras(self.root):
            path=self.root/cam/(fid+'.png')
            if not path.exists():continue
            cal=self.root/(cam+'_rectified.json')
            result[cam]=camera(path,json.loads(cal.read_text()) if cal.exists() else trial() if fid in self.origin else None,fid in self.origin)
        return result
    def index(self):
        meta=[]
        for i,(fid,n) in enumerate(self.rows):
            cams=list(self.cams(fid))
            if fid in self.origin:
                rec,j=self.origin[fid];f=dict(self.ds.data[rec][2]['frames'][j])
                f['t']-=self.ds.data[rec][2]['frames'][self.origin[self.rows[0][0]][1]]['t']
            else:f=dict(id=fid,t=i*.1,n=n,image=fid if cams else None,dt=None,pose=None,group=None)
            f.update(cams=cams,fid=fid)
            meta.append(f)
        with self.s.db() as db:
            self.access(db)
            tags=frame_tags.read(db,self.pid,[r[0] for r in self.rows])
            masks={r[0]:1 for r in db.execute('SELECT frame FROM layers WHERE rec=? UNION SELECT frame FROM candidates WHERE pack=?',(self.pid,self.pid))}
        return dict(tags=tags,masks=masks,viewer=self.u['name'],rec='P'+self.pid+'_'+self.stamp,pack=self.pid,title=self.p['title'],n=len(meta),duration=max(.1,meta[-1]['t']),
                    frames=meta,segments=[],gaps=[],versions={},ordered=not bool(self.origin),version=self.p['version'])
    def labels(self,i):
        with self.s.db() as db:
            p=self.access(db)
            return p['rev'],self.read_labels(db,p,self.rows[i][0])
    def read_labels(self,db,p,fid):
        val=self.s.labels(db,p,fid)
        flags=db.execute('SELECT data FROM flags WHERE pack=? AND frame=? AND version=0',(self.pid,fid)).fetchone()
        return (np.frombuffer(val,'u1')|np.frombuffer(flags[0],'u1')).tobytes() if flags else val
    def save(self,i,rev,buf):
        fid,n=self.rows[i];a=np.frombuffer(buf,'u1')
        require(len(buf)==n and np.all((a&7)!=7) and a.max()<=14,400,'标签无效')
        with self.s.db(True) as db:
            p=self.access(db)
            require(p['rev']==rev,409,'其他窗口已更新小包，请重新载入')
            db.execute('UPDATE frames SET labels=? WHERE pack=? AND id=?',((a&7).tobytes(),self.pid,fid))
            db.execute('INSERT OR REPLACE INTO flags VALUES(?,?,0,?)',(self.pid,fid,(a&8).tobytes()))
            db.execute('UPDATE packs SET rev=rev+1 WHERE id=?',(self.pid,))
            self.s.event(db,self.pid,self.u['name'],'mark',p['version'],dict(frame=fid))
            return rev+1
    def xyz(self,i):
        fid,n=self.rows[i]
        return cloud(self.root/'points'/(fid+'.pcd'),n)
    def export(self,i,rev):
        fid,n=self.rows[i];current,buf=self.labels(i)
        require(rev==current,409,'修订已变化')
        dest=self.s.root/'exports'/self.pid
        dest.mkdir(exist_ok=True,parents=True)
        filename=f'{fid}-r{rev}.pcd'
        with bundles.atomic_file(dest/filename) as out:
            self.write_pcd(i,buf,out)
            if fid not in self.origin:
                with bundles.atomic_file(dest/(filename+'.dust')) as flags:
                    flags.write((np.frombuffer(buf,'u1')>>3).tobytes())
        return dict(file=filename,path=f'center/exports/{self.pid}/',n=n,rev=rev,sidecar=fid not in self.origin)
    def write_pcd(self,i,buf,out,*,dust_only=False):
        fid,n=self.rows[i]
        a=np.frombuffer(buf,'u1')
        require(dust_only or np.all(a&7),409,f'{fid} 未完成语义分类')
        layout,data=tasks._read_cloud(self.root/'points'/(fid+'.pcd'))
        require(layout.count==n==len(buf),409,'点云与标签长度不符')
        if fid in self.origin:
            data=bytearray(data)
            field=next(f for f in layout.fields if f.name=='dust')
            data[field.offset::layout.stride]=(a>>3).tobytes()
        tasks._write_cloud(out,layout,data,array('H',iter(a&7)))
    def strip(self,first,last):
        require(0<=first<=last<len(self.rows),400,'时间范围无效')
        canvas=Image.new('RGB',(112*32,63),'#152039')
        prev=-1;thumb=None
        for j,k in enumerate(np.linspace(first,last,32).round().astype(int)):
            if prev!=k:
                prev=k;thumb=None;cams=self.cams(self.rows[k][0])
                if cams:
                    with Image.open(next(iter(cams.values()))['path']) as im:thumb=im.resize((112,63))
            if thumb:canvas.paste(thumb,(112*j,0))
        data=io.BytesIO();canvas.save(data,'JPEG');return data.getvalue()
