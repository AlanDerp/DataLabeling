from test_source import source, FIRST, REC, CORPUS
import gzip, sqlite3, tempfile, time, unittest, secrets
import numpy as np
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile
from server import Dataset, HERE, Fault, team, dust_review, frame_tags, basis, offset


QA={'role':'reviewer','name':'review@example.test'}

class RemoteViewTests(unittest.TestCase):
    def test_projection_occlusion_and_filters(self):
        # Two points project onto each pixel. The near class determines the mask
        # and robot views, while each class must remain visible in its own filter.
        xyz=np.array([[.01,1.844,.72+d] for d in [0.,1.]]+
                     [[1.01,1.844,.72+d] for d in [0.,1.]]+
                     [[2.01,1.844,.72],[3.01,1.844,.72]])
        data=np.zeros(len(xyz),dust_review.WIRE)
        data['xyz']=(xyz-offset)@np.linalg.inv(basis.T)
        data['mask']=[0,3,1,2,1,0]
        pixels=Dataset.review_projection(None,data.tobytes(),'pitch=1.5707963267948966')
        row=np.frombuffer(pixels,'u1').reshape(360,720)[198]
        self.assertEqual(list(row[360::60][:4]),[15,13,6,9])
        self.assertRaises(Fault,Dataset.review_projection,None,data.tobytes(),'zoom=nan')
        self.assertRaises(Fault,Dataset.review_projection,None,data.tobytes(),'yaw=inf')
    def test_lossless_resume(self):
        data=bytes(range(13))*41
        packed=dust_review.packed_points(data)
        self.assertEqual(packed,dust_review.packed_points(data))
        req=SimpleNamespace(headers={},send=lambda body,**kw:(body,kw))
        send=dust_review.send_resumable
        full,meta=send(req,packed,'application/octet-stream',{})
        req.headers={'If-Range':meta['headers']['ETag'],'Range':'bytes=17-'}
        rest,answer=send(req,packed,'application/octet-stream',{})
        self.assertEqual(answer['status'],206)
        recovered=np.frombuffer(gzip.decompress(full[:17]+rest),'u1').reshape(13,-1).T.tobytes()
        self.assertEqual(data,recovered)
        self.assertEqual(send(req,b'changed','image/jpeg',{})[0],b'changed')
        req.headers['Range']='bytes=999999-'
        self.assertRaises(Fault,send,req,packed,'application/octet-stream',{})

class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.ds=Dataset(source(tmp.name),Path(tmp.name))
        ws,frames,m=cls.ds.data[REC]
        cls.ds.data[REC]=(ws,frames[FIRST:FIRST+3],m)
        cls.store=team.setup(cls.ds.output)
        cls.store.user(QA['name'],'reviewer','for-tests-only')
        cls.store.user('other@example.test','reviewer','for-tests-only')
        cls.store.user('tester','annotator','for-tests-only')
        cls.q=dust_review.Queue(cls.ds,cls.store)
        cls.addClassCleanup(cls.q.pool.shutdown)
        with cls.store.db(True) as db:
            db.execute("INSERT INTO dust_settings VALUES('reviewer',?)",(QA['name'],))
    def setUp(self):
        with sqlite3.connect(self.ds.db) as db:
            for table in ('edits','frame_tags','tag_history'):db.execute('DELETE FROM '+table)
        self.frames=self.ds.data[REC][1]
        self.ids=[f['id'] for f in self.frames]
        self.start=dict(mode='all',nonce=secrets.token_hex(12),index=0,rev=0,tagRev=0)
    def run_job(self,rec=REC,pack=None,**kwargs):
        job=self.q.handle(rec,pack,dict(self.start,**kwargs))
        until=time.monotonic()+6
        while job['state']=='running' and time.monotonic()<until:
            time.sleep(.03)
            job=self.q.handle(rec,pack,None)
        self.assertEqual(job['state'],'done',job)
        return job
    def action(self,id,rev,action,**fields):
        with self.store.db(True) as db:
            return self.q.mutate(db,QA,id,dict(rev=rev,action=action,nonce=secrets.token_hex(12),**fields))
    def test_snapshot(self):
        n=self.frames[0]['points']
        data=bytes([11,8])+bytes(n-2)
        self.ds.save(REC,0,0,data)
        with sqlite3.connect(self.ds.db) as db:
            frame_tags.edit(db,REC,self.ids,dict(label='dust',rev=0,first=0,last=0))
            frame_tags.edit(db,REC,self.ids,dict(label='clear',rev=1,first=1,last=1))
        self.assertRaises(Fault,self.q.handle,REC,None,dict(self.start,rev=1))
        job=self.run_job(rev=1,tagRev=2)
        rid=job['review']
        self.assertEqual(self.run_job(rev=1,tagRev=2)['review'],rid)
        self.assertEqual(job['missing'],1)
        self.ds.save(REC,0,1,bytes(n))
        with sqlite3.connect(self.ds.db) as db:
            frame_tags.edit(db,REC,self.ids,dict(label='clear',rev=2,first=0,last=2))
        export=self.ds.output/job['path']/job['file']
        with ZipFile(export) as z:self.assertIsNone(z.testzip())
        export.unlink()
        with self.store.db() as db:
            p=self.q.detail(db,QA,rid)
            self.assertEqual([f['tag'] for f in p['frames']],['dust','clear',''])
            self.assertEqual((p['dust_points'],p['missing']),(2,1))
            self.assertRaises(Fault,self.q.detail,db,dict(QA,name='other@example.test'),rid)
            row=dict(db.execute('SELECT * FROM dust_frames WHERE review=? AND idx=0',(rid,)).fetchone(),single=False)
        cloud=self.q.view(rid,0,row)
        self.assertEqual(len(cloud),13*n)
        self.assertEqual([v&1 for v in cloud[12::13]], [v>>3 for v in data])
        self.assertRaises(Fault,self.action,rid,0,'check',status='ok',index=2)
        self.assertRaises(Fault,self.action,rid,0,'accept')
        self.action(rid,0,'check',status='issue',index=2,note='缺标签')
        self.assertRaises(Fault,self.action,rid,0,'reject')
        self.assertEqual(self.action(rid,1,'reject')['state'],'rejected')
        self.assertRaises(Fault,self.action,rid,2,'hold')
    def test_single(self):
        with sqlite3.connect(self.ds.db) as db:
            frame_tags.edit(db,REC,self.ids,dict(label='clear',rev=0,first=1,last=1))
        r=self.run_job(index=1,mode='single',tagRev=1)
        self.assertTrue(r['file'].endswith('.pcd'))
        rid=r['review']
        with self.store.db() as db:
            self.assertEqual(self.q.detail(db,QA,rid)['frames'][0]['frame'],self.ids[1])
        self.assertRaises(Fault,self.action,rid,0,'accept')
        self.action(rid,0,'hold')
        self.assertRaises(Fault,self.action,rid,1,'check',index=0,status='ok')
        self.action(rid,1,'resume')
        self.action(rid,2,'check',index=0,status='ok')
        self.assertEqual(self.action(rid,3,'accept')['state'],'accepted')
    def test_center_no_semantics(self):
        pid=secrets.token_hex(16)
        dest=self.store.root/pid/'points'
        dest.mkdir(parents=True)
        token=self.store.login('tester','for-tests-only')
        with self.store.db(True) as db:
            db.execute("INSERT INTO packs VALUES(?,?,?,?,'draft',0,0)",(pid,'sample','tester',QA['name']))
            for i,f in enumerate(self.frames[:2]):
                fid,n=f['id'],f['points']
                with (dest/(fid+'.pcd')).open('wb') as out:self.ds.write_pcd(REC,i,bytes(n),out)
                db.execute('INSERT INTO frames VALUES(?,?,?)',(pid,fid,bytes(n)))
                db.execute('INSERT INTO flags VALUES(?,?,0,?)',(pid,fid,bytes([8])*n))
                if i==0:db.execute('INSERT INTO source_map VALUES(?,?,?,?)',(pid,fid,REC,i))
        h=SimpleNamespace(server=SimpleNamespace(store=self.store,ds=self.ds),headers={'Cookie':'glass_v2_sid='+token})
        pack=team.Package(h,'P'+pid)
        r=self.run_job(pack.key+'_'+pack.stamp,pack)
        with self.store.db() as db:
            p=self.q.detail(db,QA,r['review'])
            self.assertEqual(p['points'],p['dust_points'])
            self.assertEqual(p['author'],'tester')
            self.assertEqual(db.execute('SELECT state FROM packs WHERE id=?',(pid,)).fetchone()[0],'draft')
            for row in db.execute('SELECT * FROM dust_frames WHERE review=?',(r['review'],)):
                data=self.q.view(r['review'],row['idx'],dict(row,single=False))
                self.assertTrue(all(v&1 for v in data[12::13]))
