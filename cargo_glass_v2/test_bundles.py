from test_source import source, FIRST, REC, CORPUS
"""Exercise PCD drafts against temporary edit stores, including real center authorization."""
import json, sqlite3, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile
from server import Dataset, HERE, Fault, team


START = dict(index=0,rev=0)


class BundleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.ds=Dataset(source(tmp.name),Path(tmp.name))
        cls.addClassCleanup(cls.ds.bundles.pool.shutdown)
        ws,raw,meta=cls.ds.data[REC]
        cls.ds.data[REC]=(ws,raw[FIRST:FIRST+3],meta)
        cls.out=cls.ds.output

    def setUp(self):
        with sqlite3.connect(self.ds.db) as db:
            db.execute('DELETE FROM edits')
            db.execute('DELETE FROM frame_tags')

    def wait(self,rec=REC,pack=None,state='done'):
        until=time.monotonic()+8
        while time.monotonic()<until:
            job=self.ds.bundles.handle(rec,pack,None)
            if job['state'] not in ('running','cancelling'):
                self.assertEqual(job['state'],state,job)
                return job
            time.sleep(.02)
        self.fail('export timeout')

    def pause(self):
        started,release=threading.Event(),threading.Event()
        original=self.ds.write_pcd
        def write(*args):
            started.set()
            self.assertTrue(release.wait(5))
            original(*args)
        self.ds.write_pcd=write
        self.addCleanup(setattr,self.ds,'write_pcd',original)
        self.addCleanup(release.set)
        return started,release

    def test_snapshot(self):
        ds=self.ds
        f=ds.source(REC,2)[1]
        data=bytes([11])*f['points']
        self.assertEqual(ds.save(REC,2,0,data),1)
        with sqlite3.connect(ds.db) as db:
            db.execute('INSERT INTO frame_tags VALUES(?,?,0,?,?)',(REC,f['id'],'dust','a'))
        single=ds.export(REC,2,1)
        start,release=self.pause()
        job=ds.bundles.handle(REC,None,START)
        self.assertTrue(start.wait(2))
        self.assertEqual(ds.bundles.handle(REC,None,START)['id'],job['id'])
        ds.save(REC,2,1,bytes(len(data)))
        with sqlite3.connect(ds.db) as db:
            db.execute('DELETE FROM frame_tags')
        release.set()
        result=self.wait()
        with ZipFile(self.out/result['path']/result['file']) as z:
            rows=json.loads(z.read('manifest.json'))['frames']
            self.assertEqual([x['rev'] for x in rows],[0,0,1])
            self.assertEqual(rows[2]['frame_label'],'dust')
            self.assertEqual(rows[2]['dust'],len(data))
            self.assertEqual(z.read(rows[2]['file']),(self.out/single['path']/single['file']).read_bytes())
            self.assertEqual(len(z.namelist()),4)
            self.assertIsNone(z.testzip())
        self.assertRaises(Fault,ds.bundles.handle,REC,None,dict(index=2,rev=1))

    def test_cancel(self):
        start,release=self.pause()
        dest=self.out/'exports'/REC
        previous=set(dest.glob('*.zip'))
        job=self.ds.bundles.handle(REC,None,START)
        self.assertTrue(start.wait(2))
        self.assertRaises(Fault,self.ds.bundles.handle,REC,None,dict(cancel='stale'))
        self.ds.bundles.handle(REC,None,dict(cancel=job['id']))
        release.set()
        self.wait(state='cancelled')
        self.assertEqual(set(dest.glob('*.zip')),previous)

    def test_missing_source(self):
        dest=self.out/'exports'/REC
        previous=set(dest.glob('*.zip'))
        f=self.ds.source(REC,1)[1]
        self.addCleanup(f.update,file=f['file'])
        f['file']='missing.npz'
        self.ds.bundles.handle(REC,None,START)
        self.assertIn('缺少源文件',self.wait(state='failed')['error'])
        self.assertEqual(set(dest.glob('*.zip')),previous)

    def test_center(self):
        s=team.setup(self.out)
        s.user('tester','annotator','test-only-account')
        token=s.login('tester','test-only-account')
        pid='f'*32
        points=s.root/pid/'points'
        points.mkdir(parents=True)
        with s.db(True) as db:
            db.execute("INSERT INTO packs VALUES(?,?,?,?,'draft',0,0)",(pid,'test','tester','reviewer'))
            for i in range(2):
                f=self.ds.source(REC,i)[1]
                fid,n=f['id'],f['points']
                with (points/(fid+'.pcd')).open('wb') as out:
                    self.ds.write_pcd(REC,i,bytes(n),out)
                db.execute('INSERT INTO frames VALUES(?,?,?)',(pid,fid,bytes([i])*n))
                db.execute('INSERT INTO flags VALUES(?,?,0,?)',(pid,fid,bytes([8])*n))
                if i==0:
                    db.execute('INSERT INTO source_map VALUES(?,?,?,?)',(pid,fid,REC,i))
        h=SimpleNamespace(server=SimpleNamespace(store=s,ds=self.ds),headers={'Cookie':'glass_v2_sid='+token})
        pack=team.Package(h,'P'+pid)
        rec=pack.key+'_'+pack.stamp
        self.assertRaises(Fault,self.ds.bundles.handle,rec,pack,START)
        pack.save(0,0,bytes([10])*pack.rows[0][1])
        one=pack.export(0,1)
        self.ds.bundles.handle(rec,pack,dict(index=1,rev=1))
        result=self.wait(rec,pack)
        with ZipFile(self.out/result['path']/result['file']) as z:
            rows=json.loads(z.read('manifest.json'))['frames']
            self.assertEqual(z.read(rows[0]['file']),(self.out/one['path']/one['file']).read_bytes())
            self.assertEqual(z.read(rows[1]['sidecar']),bytes([1])*pack.rows[1][1])
            self.assertEqual([x['dust'] for x in rows],[r[1] for r in pack.rows])
        with s.db(True) as db:
            db.execute("UPDATE packs SET state='submitted'")
        self.assertRaises(Fault,self.ds.bundles.handle,rec,pack,dict(index=1,rev=1))


if __name__=='__main__':unittest.main()
