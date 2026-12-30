"""Dust-only submissions. Private, immutable exports and independent review decisions."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from pathlib import Path
from urllib.parse import urlsplit
from zipfile import ZipFile, ZIP_DEFLATED
import gzip, hashlib, io, json, os, re, secrets, shutil, sqlite3, tempfile, threading, time, traceback, zlib
import numpy as np
from PIL import Image
import bundles
from cargo_central.store import Fault, require

PCD=np.dtype([('xyzi','<f4',4),('semantic','<u2'),('dust','u1')])
WIRE=np.dtype([('xyz','<f4',3),('mask','u1')])
SCHEMA="""
CREATE TABLE IF NOT EXISTS dust_reviews(
 id TEXT PRIMARY KEY, series TEXT, version INTEGER, scope TEXT, title TEXT, reviewer TEXT,
 author TEXT, created INTEGER, state TEXT, rev INTEGER, note TEXT, file TEXT, digest TEXT,
 total INTEGER, dust INTEGER, clear INTEGER, missing INTEGER, points INTEGER, dust_points INTEGER,
 UNIQUE(series,version));
CREATE INDEX IF NOT EXISTS dust_assignment ON dust_reviews(reviewer,created);
CREATE TABLE IF NOT EXISTS dust_frames(
 review TEXT, idx INTEGER, member TEXT, sha TEXT, metadata TEXT, robot BLOB,
 PRIMARY KEY(review,idx));
CREATE TABLE IF NOT EXISTS dust_checks(
 review TEXT, idx INTEGER, status TEXT, note TEXT, actor TEXT, updated INTEGER,
 PRIMARY KEY(review,idx));
CREATE TABLE IF NOT EXISTS dust_events(
 review TEXT, rev INTEGER, actor TEXT, at INTEGER, action TEXT, details TEXT, nonce TEXT,
 PRIMARY KEY(review,rev), UNIQUE(review,nonce));
CREATE TABLE IF NOT EXISTS dust_jobs(
 id TEXT PRIMARY KEY, source TEXT, nonce TEXT, payload TEXT, result TEXT,
 UNIQUE(source,nonce));
CREATE TABLE IF NOT EXISTS dust_settings(key TEXT PRIMARY KEY,value TEXT);
"""
def sha(data):
    return hashlib.sha256(data).hexdigest()

def send_resumable(h,data,kind,headers):
    # Recheck session/assignment on every request. Resume only the same representation.
    etag='"'+sha(data)+'"'
    headers.update({'ETag':etag,'Accept-Ranges':'bytes'})
    match=re.fullmatch(r'bytes=(\d{1,12})-',h.headers.get('Range',''))
    if match and h.headers.get('If-Range')==etag:
        start=int(match[1])
        require(start<len(data),416,'下载偏移超出帧长度')
        headers['Content-Range']=f'bytes {start}-{len(data)-1}/{len(data)}'
        return h.send(data[start:],status=206,kind=kind,headers=headers)
    return h.send(data,kind=kind,headers=headers)

def packed_points(data):
    # Group identical byte positions for lossless compression of the 13-byte XYZ/mask records.
    planes=np.frombuffer(data,'u1').reshape(-1,WIRE.itemsize).T
    return gzip.compress(planes.tobytes(),compresslevel=3,mtime=0)

def digest(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):
            h.update(b)
    return h.hexdigest()

def valid_reviewer(db,name):
    require(db.execute("SELECT 1 FROM users WHERE role='reviewer' AND name=? AND enabled=1",(name,)).fetchone(),
            409,'验收员未启用，请由管理员检查指派')
    return name

def recipient(db,pack=None):
    if pack:
        return valid_reviewer(db,pack.access(db)['reviewer'])
    default=db.execute("SELECT value FROM dust_settings WHERE key='reviewer'").fetchone()
    if default:return valid_reviewer(db,default[0])
    names=db.execute("SELECT name FROM users WHERE role='reviewer' AND enabled=1").fetchall()
    require(len(names)==1,409,'请管理员在任务中心设置扬尘验收员')
    return names[0][0]

def nonce(body):
    v=body.get('nonce')
    require(isinstance(v,str) and re.fullmatch('[a-zA-Z0-9_-]{12,80}',v),400,'缺少有效请求编号')
    return v

def archive_fields(raw,n):
    head,sep,binary=raw.partition(b'DATA binary\n')
    require(sep and len(binary)==n*19 and b'FIELDS x y z intensity label_id dust\n' in head and
            b'SIZE 4 4 4 4 2 1\n' in head and b'TYPE F F F F U U\n' in head and
            f'POINTS {n}\n'.encode() in head,409,'PCD 结构或点数不匹配')
    return np.frombuffer(binary,PCD)

def frame_meta(ds,src,fid,n,rev,label,raw,flags,folder,idx,legacy=None,verify=False):
    require(label in ('','dust','clear') and len(flags)==n and flags.max()<=1,409,'帧标签或点标记不合法')
    meta=dict(frame=fid,points=n,rev=rev,tag=label,dust=int(flags.sum()),robotDust=0,source=None)
    bits=b''
    if src:
        rec,i=src
        ws,f=ds.source(rec,i)
        require(f['id']==fid and f['points']==n,409,'帧与源录制不匹配')
        records=archive_fields(raw,n)
        require(np.array_equal(records['dust'],flags) and records['semantic'].max()<=6,409,'PCD 标签不一致')
        with np.load(ws/f['file'],allow_pickle=False) as data:
            robot=data['robot'].astype(bool)
            if verify:
                require(records['xyzi'].tobytes()==data['xyzi'].astype('<f4',copy=False).tobytes(),409,'原始点序不符')
        bits=zlib.compress(np.packbits(robot).tobytes(),1)
        meta.update(source=[rec,i],id=f['message_id'],t=f['time_s'],group=f['continuity'],
                    robotDust=int(flags[robot].sum()),image=bool(f['image_file'] and (ws/f['image_file']).is_file()))
    else:
        # Legacy tasks may be ASCII or have extra fields; freeze original XYZ and the independent sidecar.
        xyz=legacy()
        require(xyz.shape[0]==n,409,'旧任务帧点数不符')
        wire=np.empty(n,WIRE)
        wire['xyz']=xyz[:,:3];wire['mask']=flags
        view=wire.tobytes()
        (folder/str(idx)).write_bytes(view)
        meta.update(id=fid,view_sha=sha(view),image=False)
    return meta,bits

def build(ds,pack,rec,rows,labels,job,folder,artifact):
    frames=[]
    scope=pack.pid if pack else rec
    manifest=dict(scope=scope,kind='task' if pack else 'recording',draft=True,total=len(rows),frames=[])
    single=job['single']
    with (nullcontext(None) if single else ZipFile(artifact,'w',compression=ZIP_DEFLATED,compresslevel=1)) as z, closing(sqlite3.connect(ds.db)) as db:
        for j,(fid,n,rev,buf) in enumerate(rows):
            if job['state']=='cancelling':return None
            i=job['index'] if single else j
            name=f'{fid}-r{rev}.pcd' if pack else f'{rec}_{fid}_r{rev}.pcd'
            require(Path(name).name==name and '\\' not in name,400,'帧名无效')
            out=io.BytesIO()
            if pack:
                src=pack.origin.get(fid)
                pack.write_pcd(i,buf,out,dust_only=True)
            else:
                src=(rec,i)
                buf=bundles.revision_bytes(db,ds,rec,i,rev,n)
                ds.write_pcd(rec,i,buf,out)
            raw=out.getvalue()
            flags=np.frombuffer(buf,'u1')>>3
            tag=labels.get(fid,'')
            meta,bits=frame_meta(ds,src,fid,n,rev,tag,raw,flags,folder,j,lambda:pack.xyz(i))
            entry=dict(index=j,frame=fid,file=name,rev=rev,points=n,frame_label=tag,dust=meta['dust'])
            if single:artifact.write_bytes(raw)
            else:z.writestr(name,raw)
            if not src:
                entry['sidecar']=name+'.dust'
                if single:(folder/'source.dust').write_bytes(flags.tobytes())
                else:z.writestr(entry['sidecar'],flags.tobytes())
            frames.append((name,sha(raw),meta,bits))
            manifest['frames'].append(entry)
            job['done']=j+1
        if z:z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
    return frames

def inspect_existing(ds,scope,archive,folder,job):
    """Read only the exact V2 flat recording format, never extract archive paths."""
    frames=[]
    raw=ds.data[scope][1]
    with ZipFile(archive) as z:
        names=z.namelist()
        require(len(names)==len(set(names))==len(raw)+1 and z.getinfo('manifest.json').file_size<8_000_000,
                400,'ZIP 重名或文件数量异常')
        m=json.loads(z.read('manifest.json'))
        require(m['scope']==scope and m['kind']=='recording' and m['draft'] is True and
                m['total']==len(m['frames'])==len(raw),400,'导出清单不匹配')
        for i,(e,f) in enumerate(zip(m['frames'],raw)):
            if job['state']=='cancelling':return None
            rev=e['rev'];n=f['points'];fid=f['id']
            name=f'{scope}_{fid}_r{rev}.pcd'
            require(type(rev) is int and rev>=0 and (e['index'],e['frame'],e['points'],e['file'])==(i,fid,n,name)
                    and z.getinfo(name).file_size<=n*19+4096,400,'帧数据不匹配')
            data=z.read(name)
            require(data.startswith(f'# Cargo Studio draft {scope} {fid} {f["timestamp_ns"]}\n'.encode()),400,'采集时间不符')
            flags=archive_fields(data,n)['dust']
            meta,bits=frame_meta(ds,(scope,i),fid,n,rev,e['frame_label'],data,flags,folder,i,verify=True)
            require(meta['dust']==e['dust'],400,'清单尘点数与实际不符')
            frames.append((name,sha(data),meta,bits))
            job['done']=i+1
    return frames

class Queue:
    def __init__(self,ds,store,recover=True):
        self.ds,self.store=ds,store
        self.root=store.root/'dust_reviews'
        self.root.mkdir(exist_ok=True,mode=0o700)
        self.lock=threading.RLock()
        self.jobs={}
        self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='dust-submit')
        with store.db(True) as db:
            db.executescript(SCHEMA)
            for row in db.execute('SELECT * FROM dust_jobs ORDER BY rowid'):
                job=json.loads(row['result'])
                if recover and job['state'] in ('running','cancelling'):
                    job.update(state='failed',error='后台服务已重启，请重新提交')
                    self.persist(db,job)
                self.jobs[row['source']]=job

    def persist(self,db,job):
        db.execute('UPDATE dust_jobs SET result=? WHERE id=?',(json.dumps(job),job['id']))

    def handle(self,rec,pack,body,prior=None,expected=None,reviewer=None):
        ds=self.ds
        n=len(pack.rows if pack else ds.data[rec][1])
        with self.lock:
            last=self.jobs.get(rec,dict(state='idle'))
            if body is None:return last.copy()
            if 'cancel' in body:
                require(last.get('id')==body['cancel'] and last.get('id'),409,'当前提交已更换')
                if last['state']=='running':last['state']='cancelling'
                return last.copy()
            key=nonce(body);payload=json.dumps(body,sort_keys=True)
            with self.store.db() as db:
                existing=db.execute('SELECT payload,result FROM dust_jobs WHERE source=? AND nonce=?',(rec,key)).fetchone()
                if existing:
                    require(existing[0]==payload,409,'请求编号重复')
                    job=json.loads(existing[1])
                    return last.copy() if job['id']==last.get('id') else job
                qa=recipient(db,pack)
                require(not reviewer or qa==reviewer,409,'验收员已变更')
            require(last['state'] not in ('running','cancelling'),409,'此录制正在提交，请稍后查看')
            require(sum(j['state'] in ('running','cancelling') for j in self.jobs.values())<2,429,'已有两项提交，请稍后重试')
            single=body.get('mode')=='single'
            i=body.get('index')
            if prior:
                require(not pack and not single and expected and prior.is_file() and not prior.is_symlink(),400,'归档无效')
                rows=labels=None
            else:
                require(body.get('mode') in ('single','all') and type(i) is int and 0<=i<n and
                        type(body.get('rev')) is int and type(body.get('tagRev')) is int,400,'提交范围或修订无效')
                rows,labels=bundles.snapshot(ds,rec,pack,i,body['rev'],dust_only=True,tag_rev=body['tagRev'],single=single)
            job=dict(id=secrets.token_hex(16),state='running',single=single,index=i,total=1 if single else n,done=0)
            with self.store.db(True) as db:
                db.execute('INSERT INTO dust_jobs VALUES(?,?,?,?,?)',(job['id'],rec,key,payload,json.dumps(job)))
            self.jobs[rec]=job
            self.pool.submit(self.worker,rec,pack,qa,rows,labels,job,prior,expected)
            return job.copy()

    def worker(self,rec,pack,qa,rows,labels,job,prior,expected):
        ds=self.ds
        rid=job['id']
        dest=self.root/rid
        scope=pack.pid if pack else rec
        title=pack.p['title'] if pack else rec
        public=ds.output/('center/exports' if pack else 'exports')/scope
        created=[]
        try:
            public.mkdir(exist_ok=True,parents=True)
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                folder=Path(temp);artifact=folder/'source'
                if prior:
                    shutil.copyfile(prior,artifact)
                    artifact.chmod(0o600)
                    checksum=digest(artifact)
                    require(checksum==expected,409,'指定 ZIP 摘要已变化')
                    frames=inspect_existing(ds,rec,artifact,folder,job)
                    filename=prior.name
                else:
                    frames=build(ds,pack,rec,rows,labels,job,folder,artifact)
                    if frames:
                        checksum=digest(artifact)
                        stem=Path(frames[0][0]).stem if job['single'] else scope
                        filename=f"{stem}_{time.strftime('%Y%m%d_%H%M%S')}_{rid[:12]}"+('.pcd' if job['single'] else '.zip')
                        # A separate exported file can be moved without altering the private review snapshot.
                        for suffix in ['', '.dust']:
                            source=folder/('source'+suffix)
                            if source.exists():
                                target=public/(filename+suffix)
                                with bundles.atomic_file(target) as out, source.open('rb') as data:
                                    shutil.copyfileobj(data,out)
                                created.append(target)
                with self.lock:
                    if job['state']=='cancelling' or not frames:
                        with self.store.db(True) as db:
                            job['state']='cancelled';self.persist(db,job)
                        return
                    with self.store.db(True) as db:
                        require(recipient(db,pack)==qa,409,'验收员已变化，请重新提交')
                        if pack:require(pack.access(db)['annotator']==pack.u['name'],409,'标注员已变化')
                        series=scope+'/'+('frame/'+frames[0][2]['frame'] if job['single'] else 'all')
                        version=db.execute('SELECT coalesce(max(version),0)+1 FROM dust_reviews WHERE series=?',(series,)).fetchone()[0]
                        total=len(frames)
                        counts=[sum(m['tag']==tag for _,_,m,_ in frames) for tag in ('dust','clear','')]
                        points=sum(m['points'] for _,_,m,_ in frames)
                        dust=sum(m['dust'] for _,_,m,_ in frames)
                        author=pack.u['name'] if pack else None
                        now=int(time.time())
                        db.execute('INSERT INTO dust_reviews VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (rid,series,version,scope,title,qa,author,now,'pending',0,'',filename,checksum,total,*counts,points,dust))
                        db.executemany('INSERT INTO dust_frames VALUES(?,?,?,?,?,?)',
                            ((rid,j,name,h,json.dumps(m),bits) for j,(name,h,m,bits) in enumerate(frames)))
                        db.execute('INSERT INTO dust_events VALUES(?,?,?,?,?,?,?)',
                            (rid,0,author or '共享录制',now,'submit',json.dumps(dict(sha256=checksum,prior=bool(prior))),rid))
                        result=dict(job,state='done',review=rid,version=version,missing=counts[2],path=str(public.relative_to(ds.output))+'/',
                                    file=filename,size=artifact.stat().st_size,sidecar=(folder/'source.dust').exists())
                        self.persist(db,result)
                        os.replace(folder,dest)
                    job.update(result)
        except Exception as exc:
            msg=str(exc) if isinstance(exc,Fault) else '导出或登记失败，请检查原始数据、磁盘及服务日志'
            if not isinstance(exc,Fault):traceback.print_exc()
            with self.lock:
                job.update(state='failed',error=msg)
                with self.store.db(True) as db:self.persist(db,job)
        finally:
            if job['state']!='done':
                for target in created:target.unlink(missing_ok=True)
                if dest.exists():shutil.rmtree(dest)

    def authorize(self,db,user,rid,write=False):
        row=db.execute('SELECT * FROM dust_reviews WHERE id=?',(rid,)).fetchone()
        require(row,404,'复核包不存在')
        assigned=user['role']=='reviewer' and row['reviewer']==user['name']
        owner=user['role']=='annotator' and row['author']==user['name']
        require(assigned or (not write and (owner or user['role']=='admin')),403,'未获此复核包权限')
        return dict(row)

    def listing(self,db,user):
        role=user['role']
        where,args={'admin':('',()),'reviewer':('WHERE reviewer=?',(user['name'],)),
                    'annotator':('WHERE author=?',(user['name'],))}[role]
        rows=db.execute('SELECT r.*, (SELECT count(*) FROM dust_checks WHERE review=r.id) checked '
                        'FROM dust_reviews r '+where+' ORDER BY created DESC, rowid DESC',args)
        data=dict(items=[dict(row) for row in rows],user=user)
        if role=='admin':
            data['reviewers']=[r[0] for r in db.execute("SELECT name FROM users WHERE enabled=1 AND role='reviewer' ORDER BY name")]
            try:data['default']=recipient(db)
            except Fault:data['default']=''
        return data

    def detail(self,db,user,rid):
        review=self.authorize(db,user,rid)
        review['frames']=[]
        for row in db.execute('''SELECT f.metadata,c.status,c.note FROM dust_frames f LEFT JOIN dust_checks c
               ON f.review=c.review AND f.idx=c.idx WHERE f.review=? ORDER BY f.idx''',(rid,)):
            meta=json.loads(row[0])
            meta.update(status=row[1] or '',note=row[2] or '')
            review['frames'].append(meta)
        review['history']=[dict(r) for r in db.execute(
            "SELECT action,actor,at,details FROM dust_events WHERE review=? AND action!='check' ORDER BY rev DESC",(rid,))]
        return review

    def mutate(self,db,user,rid,body):
        action=body.get('action')
        p=self.authorize(db,user,rid,write=action!='assign')
        key=nonce(body)
        actor=user['name']
        details=json.dumps(body,sort_keys=True)
        prior=db.execute('SELECT actor,details FROM dust_events WHERE review=? AND nonce=?',(rid,key)).fetchone()
        if prior:
            require(tuple(prior)==(actor,details),409,'请求编号冲突')
            return dict(rev=p['rev'],state=p['state'])
        require(type(body.get('rev')) is int and p['rev']==body['rev'],409,'复核进度已更新，请刷新复核包')
        state,reviewer=p['state'],p['reviewer']
        require(state in ('pending','held'),409,'该包已有正式结论')
        note=body.get('note','')
        require(isinstance(note,str) and len(note)<=2000,400,'说明最多 2000 字')
        note=note.strip()
        now=int(time.time())
        if action=='assign':
            require(user['role']=='admin',403,'须管理员指派')
            reviewer=valid_reviewer(db,body['reviewer'])
            require(reviewer!=p['author'],409,'返修人与验收员不可相同')
        elif action=='resume':
            require(state=='held',409,'该包未挂起')
            state='pending'
        else:
            require(state=='pending',409,'请先恢复复核')
            if action=='check':
                i,status=body['index'],body['status']
                require(type(i) is int and 0<=i<p['total'] and status in ('ok','issue',''),400,'复核帧无效')
                if status=='issue':require(note,400,'请填写当前帧的问题说明')
                if status=='ok':
                    tag=json.loads(db.execute('SELECT metadata FROM dust_frames WHERE review=? AND idx=?',(rid,i)).fetchone()[0])['tag']
                    require(tag in ('dust','clear'),409,'帧标签缺失，请标为问题并返修')
                if status:
                    db.execute('INSERT OR REPLACE INTO dust_checks VALUES(?,?,?,?,?,?)',(rid,i,status,note,actor,now))
                else:db.execute('DELETE FROM dust_checks WHERE review=? AND idx=?',(rid,i))
            elif action=='hold':state='held'
            elif action=='reject':
                require(db.execute("SELECT 1 FROM dust_checks WHERE review=? AND status='issue'",(rid,)).fetchone(),
                        409,'请至少标记一个问题帧并填写原因')
                state='rejected'
            elif action=='accept':
                require(p['missing']==0,409,'存在未标 dust / clear 的帧，不能通过')
                count=db.execute("SELECT count(*) FROM dust_checks WHERE review=? AND status='ok'",(rid,)).fetchone()[0]
                require(count==p['total'],409,'请逐帧完成复核并处理所有问题')
                state='accepted'
            else:raise Fault(400,'未知复核操作')
        rev=p['rev']+1
        db.execute('UPDATE dust_reviews SET state=?,reviewer=?,rev=?,note=? WHERE id=?',
                   (state,reviewer,rev,note if action in ('reject','accept','hold') else p['note'],rid))
        db.execute('INSERT INTO dust_events VALUES(?,?,?,?,?,?,?)',(rid,rev,actor,now,action,details,key))
        return dict(rev=rev,state=state)

    def view(self,rid,i,f):
        folder=self.root/rid
        meta=json.loads(f['metadata'])
        n=meta['points']
        if not meta['source']:
            data=(folder/str(i)).read_bytes()
            require(sha(data)==meta['view_sha'],409,'复核视图摘要不符')
            return data
        artifact=folder/'source'
        if f['single']:raw=artifact.read_bytes()
        else:
            with ZipFile(artifact) as z:
                info=z.getinfo(f['member'])
                require(info.file_size<=19*n+4096,409,'帧长度异常')
                raw=z.read(info)
        require(sha(raw)==f['sha'],409,'归档帧摘要不符，请联系管理员')
        records=archive_fields(raw,n)
        robot=np.unpackbits(np.frombuffer(zlib.decompress(f['robot']),'u1'),count=n)
        data=np.empty(n,WIRE)
        data['xyz']=records['xyzi'][:,:3]
        data['mask']=records['dust'] | (robot<<1)
        return data.tobytes()

    def dispatch(self,h,path,post,size,token):
        require(size<=12000,413,'复核请求过大')
        body=json.loads(h.rfile.read(size)) if post else None
        require(not post or isinstance(body,dict),400,'请求格式无效')
        match=re.fullmatch(r'/team/api/dust-reviews(?:/([0-9a-f]{32}|default)(?:/(points|packed|projection|photo|thumb)/(\d+))?)?',path)
        require(match,404,'接口不存在')
        rid,action,ii=match.groups()
        with self.store.db(post) as db:
            u=self.store.identity(db,token)
            if h.server.review_only:
                require(u['role']=='reviewer',403,'此入口仅允许验收员复核已指派的包')
            if rid=='default':
                require(post and u['role']=='admin' and not action,403,'须管理员设置')
                qa=valid_reviewer(db,body['reviewer'])
                db.execute("INSERT OR REPLACE INTO dust_settings VALUES('reviewer',?)",(qa,))
                self.store.event(db,'',u['name'],'dust_default',0,dict(reviewer=qa))
                result={'default':qa}
            elif not rid:
                require(not post,405,'仅支持查询')
                result=self.listing(db,u)
            elif action:
                require(not post,405,'仅支持查询')
                p=self.authorize(db,u,rid)
                i=int(ii)
                row=db.execute('SELECT * FROM dust_frames WHERE review=? AND idx=?',(rid,i)).fetchone()
                require(row,404,'复核帧不存在')
                f=dict(row,single=p['file'].endswith('.pcd'))
            elif post:result=self.mutate(db,u,rid,body)
            else:result=self.detail(db,u,rid)
        if not action:return h.send(result)
        m=json.loads(f['metadata'])
        headers={'X-Review':rid,'X-Index':i}
        if action in ('photo','thumb'):
            require(m.get('image') and m.get('source'),404,'本帧无配图')
            src=m['source']
            require(self.ds.source(*src)[1]['id']==m['frame'],409,'源图帧号已变化')
            photo=self.ds.photo(*src)
            if action=='thumb':
                with Image.open(io.BytesIO(photo)) as im:
                    im.thumbnail((288,192))
                    buf=io.BytesIO()
                    im.convert('RGB').save(buf,'JPEG',quality=58,optimize=True)
                return h.send(buf.getvalue(),kind='image/jpeg',headers=headers)
            return send_resumable(h,photo,'image/jpeg',headers)
        data=self.view(rid,i,f)
        headers['X-Points']=len(data)//WIRE.itemsize
        headers['X-Dust']=m['dust']
        if action=='projection':
            require(len(data)==m['points']*WIRE.itemsize and
                    int((np.frombuffer(data,WIRE)['mask']&1).sum())==m['dust'],409,'点云与快照不符')
            pixels=self.ds.review_projection(data,urlsplit(h.path).query)
            if 'gzip' in h.headers.get('Accept-Encoding',''):
                pixels=gzip.compress(pixels,5)
                headers['Content-Encoding']='gzip'
            return h.send(pixels,kind='application/octet-stream',headers=headers)
        if action=='packed':data=packed_points(data)
        return send_resumable(h,data,'application/octet-stream',headers)
