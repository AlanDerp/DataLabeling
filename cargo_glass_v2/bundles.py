"""Server-local draft exports. Each job uses one snapshot and streams one PCD at a time."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, closing
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import errno, json, os, secrets, sqlite3, tempfile, threading, time, traceback, zlib
import numpy as np
import frame_tags
from cargo_central.store import Fault, require


@contextmanager
def atomic_file(target):
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.pcd-') as tmp:
        part = Path(tmp)/'data.part'
        with part.open('wb') as out:
            yield out
        os.replace(part, target)


def tags(db, scope):
    return dict(db.execute('SELECT frame,label FROM frame_tags WHERE scope=? AND version=0', (scope,)))


def snapshot(ds, rec, pack, index, revision, *, dust_only=False, tag_rev=None, single=False):
    def read_tags(db, scope):
        if tag_rev is not None:
            require(tag_rev==frame_tags.revision(db,scope),409,'帧标签有更新，请刷新后再提交')
        return tags(db,scope)

    # Center edits replace mutable rows. Copy them in a single short read transaction.
    if pack:
        with pack.s.db() as db:
            p = pack.access(db)
            require(p['rev']==revision, 409, '任务已更新，请重新载入')
            rows = []
            for fid, n in ([pack.rows[index]] if single else pack.rows):
                buf = pack.read_labels(db, p, fid)
                require(dust_only or np.all(np.frombuffer(buf,'u1') & 7), 409, f'{fid} 未完成语义分类，请先完成整包')
                rows.append((fid, n, revision, buf))
            return rows, read_tags(db, pack.pid)
    # Recording revisions are append-only. Pin revision numbers, fetch blobs as needed.
    frames = ds.data[rec][1]
    with closing(sqlite3.connect(ds.db)) as db:
        db.execute('BEGIN')
        versions = dict(db.execute('SELECT frame,max(rev) FROM edits WHERE rec=? GROUP BY frame', (rec,)))
        rows = [(f['id'], f['points'], versions.get(f['message_id'],0), None) for f in frames]
        require(rows[index][2]==revision, 409, '当前帧已更新，请重新载入')
        return ([rows[index]] if single else rows), read_tags(db, rec)


def revision_bytes(db, ds, rec, index, rev, n):
    if not rev:
        return bytes(n)
    mid=ds.source(rec,index)[1]['message_id']
    row=db.execute('SELECT labels FROM edits WHERE rec=? AND frame=? AND rev=?',(rec,mid,rev)).fetchone()
    require(row,409,'缺少指定帧修订')
    return zlib.decompress(row[0])


class Exports:
    def __init__(self, ds):
        self.ds = ds
        self.lock = threading.Lock()
        self.jobs = {}
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='pcd')

    def handle(self, rec, pack, body):
        # The HTTP handler authenticates Package on every request, including polls.
        n = len(pack.rows if pack else self.ds.data[rec][1])
        with self.lock:
            job = self.jobs.get(rec, dict(state='idle'))
            if body is None:
                return job.copy()
            if 'cancel' in body:
                require(job.get('id') and job['id']==body['cancel'], 409, '任务已变化，请重新查看')
                if job['state']=='running':
                    job['state']='cancelling'
                return job.copy()
            index, revision = body.get('index'), body.get('rev')
            require(type(index) is int and 0<=index<n and type(revision) is int and revision>=0,
                    400, '帧索引或修订无效')
            if job['state'] in ('running','cancelling'):
                return job.copy()
            require(sum(j['state'] in ('running','cancelling') for j in self.jobs.values())<2,
                    429, '已有两个整包任务，请稍后重试')
            rows, labels = snapshot(self.ds, rec, pack, index, revision)
            job = dict(state='running', id=secrets.token_hex(6), done=0, total=n)
            self.jobs[rec] = job
            self.pool.submit(self.write, rec, pack, rows, labels, job)
            return job.copy()

    def write(self, rec, pack, rows, labels, job):
        scope = pack.pid if pack else rec
        path = ('center/' if pack else '')+'exports/'+scope+'/'
        filename = f"{scope}_{time.strftime('%Y%m%d_%H%M%S')}_{job['id']}.zip"
        dest = self.ds.output/path
        manifest = dict(scope=scope, kind='task' if pack else 'recording', draft=True,
                        total=len(rows), frames=[])
        try:
            dest.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=dest, prefix='.bundle-') as tmp:
                part = Path(tmp)/'draft.part'
                with ZipFile(part,'w',compression=ZIP_DEFLATED,compresslevel=1) as z, \
                        closing(sqlite3.connect(self.ds.db)) as db:
                    for i,(fid,n,rev,buf) in enumerate(rows):
                        with self.lock:
                            if job['state']=='cancelling':
                                break
                        name = f'{fid}-r{rev}.pcd' if pack else f'{rec}_{fid}_r{rev}.pcd'
                        require(Path(name).name==name and '\\' not in name, 400, '帧名无效')
                        if not pack:
                            buf = revision_bytes(db,self.ds,rec,i,rev,n)
                        with z.open(name,'w') as out:
                            if pack:
                                pack.write_pcd(i,buf,out)
                            else:
                                self.ds.write_pcd(rec,i,buf,out)
                        flags = np.frombuffer(buf,'u1') >> 3
                        entry = dict(index=i, frame=fid, file=name, rev=rev, points=n,
                                     frame_label=labels.get(fid,''), dust=int(flags.sum()))
                        if pack and fid not in pack.origin:
                            entry['sidecar'] = name+'.dust'
                            z.writestr(entry['sidecar'],flags.tobytes())
                        manifest['frames'].append(entry)
                        with self.lock:
                            job['done'] = i+1
                    z.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2))
                if pack:
                    with pack.s.db() as db:
                        pack.access(db)
                with self.lock:
                    if job['state']=='cancelling':
                        job['state']='cancelled'
                    else:
                        size=part.stat().st_size
                        os.replace(part,dest/filename)
                        job.update(state='done',path=path,file=filename,size=size)
        except Exception as exc:
            if isinstance(exc, Fault):
                msg=str(exc)
            elif isinstance(exc, OSError) and exc.errno==errno.ENOSPC:
                msg='磁盘空间不足'
            elif isinstance(exc, FileNotFoundError):
                msg='缺少源文件'
            else:
                traceback.print_exc()
                msg='读取点云或写入压缩包失败，请检查服务日志'
            with self.lock:
                job.update(state='failed',error=f"已处理 {job['done']} 帧，{msg}")
