import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from cargo_studio import tasks
from PIL import Image

from . import views

ROLES = ('admin','annotator','reviewer')
STATES = {'submit':('annotator',('draft','rejected'),'pending'),
          'accept':('reviewer',('pending',),'accepted'), 'reject':('reviewer',('pending',),'rejected'),
          'hold':('reviewer',('pending',),'held'), 'resume':('reviewer',('held',),'pending')}


class Fault(Exception):
    def __init__(self,status,msg):
        super().__init__(msg)
        self.status=status


def require(ok,status,msg):
    if not ok:
        raise Fault(status,msg)


def password_hash(password,salt):
    return hashlib.scrypt(password.encode(),salt=salt,n=16384,r=8,p=1)


class Store:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        info = self.root.stat()
        require(info.st_uid == os.geteuid() and not (info.st_mode & 0o077), 400,
                '请选择服务账号独占的数据目录，所有者应为当前账号，权限为 0700')
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY,role TEXT NOT NULL,salt BLOB,hash BLOB,enabled INTEGER);
            CREATE TABLE IF NOT EXISTS account_versions(name TEXT PRIMARY KEY, revision INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user TEXT,expires REAL);
            CREATE TABLE IF NOT EXISTS packs(id TEXT PRIMARY KEY,title TEXT,annotator TEXT,reviewer TEXT,state TEXT,rev INTEGER,version INTEGER);
            CREATE TABLE IF NOT EXISTS frames(pack TEXT,id TEXT,labels BLOB,PRIMARY KEY(pack,id));
            CREATE TABLE IF NOT EXISTS frozen(pack TEXT,version INTEGER,frame TEXT,labels BLOB,PRIMARY KEY(pack,version,frame));
            CREATE TABLE IF NOT EXISTS review_screens(pack TEXT,version INTEGER,jpeg BLOB NOT NULL,PRIMARY KEY(pack,version));
            CREATE TABLE IF NOT EXISTS events(pack TEXT,actor TEXT,action TEXT,version INTEGER,detail TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS candidates(pack TEXT,frame TEXT,state BLOB,PRIMARY KEY(pack,frame));
            CREATE TABLE IF NOT EXISTS receipts(pack TEXT,user TEXT,nonce TEXT,request TEXT,result TEXT,PRIMARY KEY(pack,user,nonce));
            ''')

    @contextmanager
    def db(self,write=False):
        db=sqlite3.connect(self.root/'central.db',timeout=20)
        db.row_factory=sqlite3.Row
        try:
            db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield db
            db.commit()
        finally:
            db.close()

    def user(self,name,role,password):
        with self.db(True) as db:
            self.create_account(db, 'server', name, role, password)

    @staticmethod
    def check_role(name, role):
        require(isinstance(name, str) and 0 < len(name) <= 160 and name == name.strip()
                and name.isprintable() and role in ROLES, 400, '账号或角色无效')
        require(role != 'reviewer' or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', name),
                400, '验收员须使用需求方提供的邮箱')

    def create_account(self, db, actor, name, role, password):
        self.check_role(name, role)
        require(isinstance(password, str) and 12 <= len(password) <= 1024, 400, '密码长度须为 12 至 1024 个字符')
        require(not db.execute('SELECT 1 FROM users WHERE name=?', (name,)).fetchone(), 409, '账号已存在')
        salt = os.urandom(16)
        db.execute('INSERT INTO users VALUES(?,?,?,?,1)', (name, role, salt, password_hash(password, salt)))
        self.event(db, '', actor, 'create_account', 0, {'name': name, 'role': role})

    @staticmethod
    def directory(db):
        return [dict(row) for row in db.execute('''
            SELECT u.name,u.role,u.enabled,coalesce(v.revision,0) AS revision
            FROM users u LEFT JOIN account_versions v ON v.name=u.name ORDER BY u.name''')]

    def update_account(self, db, actor, name, role, enabled, revision):
        self.check_role(name, role)
        require(type(enabled) is bool, 400, '请选择启用或停用')
        current = db.execute('''SELECT role,enabled,coalesce(revision,0) FROM users
            LEFT JOIN account_versions USING(name) WHERE name=?''', (name,)).fetchone()
        require(current, 404, '账号不存在')
        require(type(revision) is int and revision == current[2], 409, '账号已更新，请刷新')
        if role == current[0] and enabled == current[1]:
            return
        if current[0] == 'admin' and current[1] and (role != 'admin' or not enabled):
            require(db.execute("SELECT 1 FROM users WHERE role='admin' AND enabled AND name<>?",
                               (name,)).fetchone(), 409, '请先启用另一位管理员')
        if role != current[0] and current[0] in ('annotator', 'reviewer'):
            active = db.execute("SELECT 1 FROM packs WHERE state<>'accepted' AND " + current[0] + "=? LIMIT 1",
                                (name,)).fetchone()
            require(not active, 409, '请先将该账号未完成的小包改派给其他人')
        db.execute('UPDATE users SET role=?,enabled=? WHERE name=?', (role, enabled, name))
        db.execute('INSERT OR REPLACE INTO account_versions VALUES(?,?)', (name, revision + 1))
        db.execute('DELETE FROM sessions WHERE user=?', (name,))
        self.event(db, '', actor, 'update_account', revision + 1,
                   {'name': name, 'role': role, 'enabled': enabled, 'previous_role': current[0]})

    def login(self,name,password):
        with self.db(True) as db:
            u=db.execute('SELECT * FROM users WHERE name=?',(name,)).fetchone()
            candidate=password_hash(password,u['salt'] if u else bytes(16))
            require(u and u['enabled'] and hmac.compare_digest(candidate,u['hash']),401,'账号或密码无效')
            raw=secrets.token_urlsafe(32)
            db.execute('DELETE FROM sessions WHERE expires<=?',(time.time(),))
            db.execute('INSERT INTO sessions VALUES(?,?,?)',(self.digest(raw),name,time.time()+8*3600))
            return raw

    @staticmethod
    def digest(raw):
        return hashlib.sha256(raw.encode()).hexdigest()

    def identity(self,db,token):
        row=db.execute('SELECT name,role FROM users JOIN sessions ON user=name WHERE enabled AND token=? AND expires>?',(self.digest(token),time.time())).fetchone()
        require(row,401,'请重新登录')
        return dict(row)

    def accounts(self,db,annotator,reviewer):
        for name,role in ((annotator,'annotator'),(reviewer,'reviewer')):
            require(db.execute('SELECT 1 FROM users WHERE name=? AND enabled AND role=?',(name,role)).fetchone(),400,'指派账号无效')

    def ingest(self,src,title,annotator,reviewer,session=None):
        src = Path(src).resolve()
        require(not self.root.is_relative_to(src), 400, '请选择独立的数据源')
        with tempfile.TemporaryDirectory(prefix='cargo-import-') as staging:
            stage = Path(staging)
            if src.suffix.lower() == '.zip':
                from cargo_studio import capture
                sessions = capture.sessions(src)
                if sessions:
                    if session is None and len(sessions) == 1:
                        session = sessions[0]
                    require(session in sessions, 400, '请选择 --session，候选为 ' + ', '.join(sessions))
                    src = capture.prepare(src, session, stage)
            imported = tasks.TaskStore(stage/'staged').import_package(src, required_ids=range(7))
            pid = uuid.uuid4().hex
            dest = self.root/pid
            dest.mkdir(mode=0o700)
            try:
                (dest/'points').mkdir()
                config = {'version': 1, 'segmentation': {'classes': [vars(c) for c in imported.classes]}}
                (dest/'classes.json').write_text(json.dumps(config, ensure_ascii=False))
                # Validate/copy the package before opening a central write transaction.
                rows = []
                for frame in imported.frames:
                    target = dest/'points'/(frame.id+'.pcd')
                    shutil.copyfile(frame.pcd_path, target)
                    views.points(target)
                    initial = tasks._initial_labels(target, frame.point_count, frame.initial_labels_path, set(range(7)))
                    label_file = stage / ('initial-' + str(len(rows)))
                    label_file.write_bytes(bytes(iter(initial)))
                    rows.append((frame.id, label_file))
                    for cam in frame.cameras:
                        folder = dest/cam.name
                        folder.mkdir(exist_ok=True)
                        target_image = folder/(frame.id+'.png')
                        if cam.image_path.suffix.lower() == '.png':
                            shutil.copyfile(cam.image_path, target_image)
                        else:
                            with Image.open(cam.image_path) as img:
                                img.convert('RGB').save(target_image)
                        if cam.calibration_path:
                            shutil.copyfile(cam.calibration_path, dest/(cam.name+'_rectified.json'))
                        views.projection(dest,frame.id,cam.name)
                with self.db(True) as db:
                    self.accounts(db,annotator,reviewer)
                    db.execute('INSERT INTO packs VALUES(?,?,?,?,?,?,?)',(pid,title,annotator,reviewer,'draft',0,0))
                    db.executemany('INSERT INTO frames VALUES(?,?,?)',
                                   ((pid,fid,path.read_bytes()) for fid,path in rows))
                    self.event(db,pid,'server','import',0,{'annotator':annotator,'reviewer':reviewer})
                return pid
            except BaseException:
                shutil.rmtree(dest)
                raise

    @staticmethod
    def event(db,pid,user,action,version,detail):
        db.execute('INSERT INTO events VALUES(?,?,?,?,?,?)',(pid,user,action,version,json.dumps(detail,ensure_ascii=False),time.time()))

    def pack(self,db,u,pid):
        p=db.execute('SELECT * FROM packs WHERE id=?',(pid,)).fetchone()
        role=u['role']
        require(p and (role=='admin' or p[role]==u['name']),403,'无权访问此小包')
        return dict(p)

    def labels(self,db,p,frame,version=None):
        if version is None:
            row=db.execute('SELECT labels FROM frames WHERE pack=? AND id=?',(p['id'],frame)).fetchone()
        else:
            row=db.execute('SELECT labels FROM frozen WHERE pack=? AND version=? AND frame=?',(p['id'],version,frame)).fetchone()
        require(row,404,'帧或版本不存在')
        return row[0]

    def submit_frame(self,token,pid,frame,revision):
        """Detach a completed frame as its own review package, retaining the remaining draft."""
        child_dir = None
        try:
            with self.db(True) as db:
                actor = self.identity(db,token)
                pack = self.pack(db,actor,pid)
                require(actor['role']=='annotator' and pack['state'] in ('draft','rejected'),403,'当前任务不可提交')
                require(pack['rev']==revision,409,'已有新草稿，请重新打开任务')
                labels = self.labels(db,pack,frame)
                require(0 not in labels,409,'当前帧仍有未标注点')
                n = db.execute('SELECT count(*) FROM frames WHERE pack=?',(pid,)).fetchone()[0]
                if n > 1:
                    require(not pack['version'],409,'驳回的多帧包请从审核菜单重新提交整包，以便与旧版对照')
                    child = uuid.uuid4().hex
                    child_dir = self.root/child
                    child_dir.mkdir(mode=0o700)
                    src = self.root/pid
                    assets = [Path('classes.json'),Path('points')/(frame+'.pcd')]
                    for camera in views.cameras(src):
                        photo = Path(camera)/(frame+'.png')
                        if (src/photo).is_file():
                            assets.append(photo)
                            calibration = Path(camera+'_rectified.json')
                            if (src/calibration).is_file():
                                assets.append(calibration)
                    for asset in assets:
                        (child_dir/asset).parent.mkdir(exist_ok=True)
                        os.link(src/asset,child_dir/asset)
                    db.execute('INSERT INTO packs VALUES(?,?,?,?,?,?,?)',
                               (child,pack['title']+' / '+frame,actor['name'],pack['reviewer'],'draft',0,0))
                    db.execute('UPDATE frames SET pack=? WHERE pack=? AND id=?',(child,pid,frame))
                    db.execute('UPDATE candidates SET pack=? WHERE pack=? AND frame=?',(child,pid,frame))
                    db.execute('UPDATE packs SET rev=rev+1 WHERE id=?',(pid,))
                    self.event(db,pid,actor['name'],'split',0,{'frame':frame,'child':child})
                    self.event(db,child,actor['name'],'split',0,{'frame':frame,'source':pid})
                    pack = self.pack(db,actor,child)
                self.mutate(db,actor,pack,dict(action='submit',rev=pack['rev'],nonce=secrets.token_hex()))
                return pack['id']
        except BaseException:
            if child_dir is not None:
                shutil.rmtree(child_dir,ignore_errors=True)
            raise

    def polygon(self,v):
        require(isinstance(v,list) and 3<=len(v)<=512 and all(isinstance(pt,list) and len(pt)==2 and all(type(n) in (int,float) and 0<=n<=1 for n in pt) for pt in v),400,'需要至少三个有效顶点')

    def mutate(self,db,u,p,d):
        name,role=u['name'],u['role']
        pid=p['id']; action=d['action']; nonce=d['nonce']
        require(isinstance(nonce,str) and 1<=len(nonce)<=100,400,'请求标识无效')
        fingerprint=self.digest(json.dumps(d,sort_keys=True))
        receipt=db.execute('SELECT request,result FROM receipts WHERE pack=? AND user=? AND nonce=?',(pid,name,nonce)).fetchone()
        if receipt:
            require(receipt[0]==fingerprint,409,'请求标识已用于其他操作')
            return json.loads(receipt[1])
        require(d['rev']==p['rev'],409,'小包已更新，请刷新')
        state=p['state']; version=p['version']; detail={}
        if action=='assign':
            require(role=='admin',403,'需要管理员权限')
            self.accounts(db,d['annotator'],d['reviewer'])
            # Keep separation of duties after account role changes and package splitting.
            for account, actions in ((d['reviewer'], ('mark','submit')), (d['annotator'], ('reject','accept','hold','resume'))):
                history = db.execute('SELECT action FROM events WHERE pack=? AND actor=?', (pid, account))
                require(not any(row[0] in actions for row in history), 409, '该账号已在此小包承担过另一角色')
            for row in db.execute("SELECT detail FROM events WHERE pack=? AND action='split'", (pid,)):
                split = json.loads(row[0])
                if 'source' in split:
                    marks = db.execute("SELECT detail FROM events WHERE pack=? AND actor=? AND action='mark'",
                                       (split['source'], d['reviewer']))
                    require(not any(json.loads(m[0]).get('frame') == split['frame'] for m in marks),
                            409, '该账号参与过此帧标注，不能指派为验收员')
            db.execute('UPDATE packs SET annotator=?,reviewer=? WHERE id=?',(d['annotator'],d['reviewer'],pid))
            detail={k:d[k] for k in ('annotator','reviewer')}
        else:
            require(action in STATES,400,'未知操作')
            expected,allowed,new=STATES[action]
            require(role==expected,403,'当前角色无权执行')
            require(state in allowed,409,'当前状态不允许此操作')
            if action=='submit':
                incomplete=db.execute('SELECT id FROM frames WHERE pack=? AND instr(labels,zeroblob(1))>0 LIMIT 1',(pid,)).fetchone()
                require(not incomplete,409,'仍有未归类点，请先完成全部帧再提交')
                version+=1
                db.execute('INSERT INTO frozen SELECT pack,?,id,labels FROM frames WHERE pack=?',(version,pid))
            if action=='reject':
                labels = self.labels(db,p,d['frame'],version)
                folder = self.root / pid
                view = d['view']
                require(view in self.views(pid) and (view in views.CLOUD or (folder/view/(d['frame']+'.png')).is_file())
                        and isinstance(d['note'],str) and 0<len(d['note'].strip())<=2000,400,'需要当前帧的视图和问题说明')
                detail={k:d[k] for k in ('frame','view','note')}
                if d.get('evidence','polygon') == 'screen':
                    jpeg = views.image_bytes(folder, d['frame'], view, labels)
                    db.execute('INSERT INTO review_screens VALUES(?,?,?)', (pid,version,jpeg))
                    detail['evidence'] = 'screen'
                else:
                    require(d.get('evidence','polygon') == 'polygon', 400, '批注类型无效')
                    self.polygon(d['polygon'])
                    detail['polygon'] = d['polygon']
            state=new
        db.execute('UPDATE packs SET state=?,rev=rev+1,version=? WHERE id=?',(state,version,pid))
        self.event(db,pid,name,action,version,detail)
        out={'rev':p['rev']+1,'state':state,'version':version}
        db.execute('INSERT INTO receipts VALUES(?,?,?,?,?)',(pid,name,nonce,fingerprint,json.dumps(out)))
        return out

    def views(self,pid):
        return list(views.CLOUD)+views.cameras(self.root/pid)
