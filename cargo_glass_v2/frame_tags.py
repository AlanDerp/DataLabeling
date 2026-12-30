"""Manual frame labels, independent of point labels and read-only source segments."""
import csv
import json
import os
import sqlite3
import tempfile
import uuid
from cargo_central.store import require


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS frame_tags(
            scope TEXT, frame TEXT, version INTEGER, label TEXT NOT NULL CHECK(label IN ('clear','dust')),
            span TEXT NOT NULL, PRIMARY KEY(scope,version,frame));
        CREATE TABLE IF NOT EXISTS tag_history(
            scope TEXT, rev INTEGER, stamp TEXT, previous TEXT, PRIMARY KEY(scope,rev));
    """)


def revision(db, scope):
    return db.execute('SELECT coalesce(max(rev),0) FROM tag_history WHERE scope=?',(scope,)).fetchone()[0]


def read(db, scope, ids):
    rows = {fid:(label,span) for fid,label,span in db.execute(
        'SELECT frame,label,span FROM frame_tags WHERE scope=? AND version=0',(scope,))}
    ranges=[]
    previous=None
    for i,fid in enumerate(ids):
        item=rows.get(fid)
        if item:
            if previous==item:
                ranges[-1]['last']=i
            else:
                ranges.append(dict(first=i,last=i,label=item[0]))
        previous=item
    return dict(rev=revision(db,scope),ranges=ranges)


def edit(db, scope, ids, data, stamp=''):
    """Apply an inclusive interval in index order, retaining the prior values for undo."""
    rev=revision(db,scope)
    require(type(data['rev']) is int and data['rev']==rev,409,'区间标签已更新，请重新核对')
    label=data['label']
    if label=='restore':
        last=db.execute('SELECT previous FROM tag_history WHERE scope=? AND rev=? AND stamp=?',
                        (scope,rev,stamp)).fetchone()
        require(last,409,'没有可恢复的区间')
        updates=json.loads(last[0])
    else:
        require(label in ('clear','dust','remove'),400,'无效的帧标签')
        a,b=data['first'],data['last']
        require(type(a) is int and type(b) is int and 0<=a<=b<len(ids),400,'关键帧超出范围')
        span=uuid.uuid4().hex
        updates={fid:None if label=='remove' else [label,span] for fid in ids[a:b+1]}
    old={fid:[tag,span] for fid,tag,span in db.execute(
        'SELECT frame,label,span FROM frame_tags WHERE scope=? AND version=0',(scope,))}
    before={fid:old.get(fid) for fid in updates}
    db.executemany('DELETE FROM frame_tags WHERE scope=? AND version=0 AND frame=?',
                   ((scope,fid) for fid in updates))
    db.executemany('INSERT INTO frame_tags VALUES(?,?,0,?,?)',
                   ((scope,fid,*item) for fid,item in updates.items() if item))
    db.execute('INSERT INTO tag_history VALUES(?,?,?,?)',(scope,rev+1,stamp,json.dumps(before)))
    return read(db,scope,ids)


def export(folder, ids, tags):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    path=folder/f"frame_labels_r{tags['rev']}.csv"
    values={}
    for span in tags['ranges']:
        a,b=span['first'],span['last']
        for i in range(a,b+1):
            values[i]=(span['label'],ids[a],ids[b])
    with tempfile.NamedTemporaryFile(dir=folder,mode='w',newline='',encoding='utf-8',delete=False) as out:
        w=csv.writer(out)
        w.writerow(('sequence','frame_id','label','start_frame','end_frame'))
        for i,fid in enumerate(ids):
            w.writerow((i+1,fid,*values.get(i,('','',''))))
    os.replace(out.name,path)
    return path


def handle(ds, rec, pack, data):
    scope=pack.pid if pack else rec
    ids=[row[0] for row in pack.rows] if pack else [f['id'] for f in ds.data[rec][1]]
    writing=data is not None and data.get('label')!='export'
    with (pack.s.db(writing) if pack else sqlite3.connect(ds.db,timeout=10)) as db:
        if pack:
            p=pack.access(db)
        else:
            db.execute('BEGIN IMMEDIATE' if writing else 'BEGIN')
        if not writing:
            result=read(db,scope,ids)
        else:
            result=edit(db,scope,ids,data,pack.stamp if pack else '')
            if pack:
                require(data.get('packRev')==p['rev'],409,'任务已有新修订，请重新加载任务')
                db.execute('UPDATE packs SET rev=rev+1 WHERE id=?',(scope,))
                result['packRev']=p['rev']+1
                pack.s.event(db,scope,pack.u['name'],'mark',p['version'],
                             dict(frameLabels=result['rev'],note='帧标签 · '+data['label']))
    if data is not None and not writing:
        require(data.get('rev')==result['rev'],409,'区间标签已更新，请重新核对')
        folder=(pack.s.root if pack else ds.output)/'exports'/scope
        path=export(folder,ids,result)
        return dict(path=str(path.relative_to(ds.output)))
    return result
