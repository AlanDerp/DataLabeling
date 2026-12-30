from test_source import source, FIRST, REC, CORPUS
"""Run from cargo_glass against the local read-only dataset."""
import tempfile, unittest
import numpy as np
from server import Dataset, HERE, Path, persistent_review_pin

class ReviewPinTests(unittest.TestCase):
    def test_private_and_persistent(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            pin=persistent_review_pin(state)
            self.assertRegex(pin,r'^[A-Z2-9]{20}$')
            self.assertEqual((state/'tailscale-review.pin').stat().st_mode & 0o777,0o600)
            self.assertEqual(persistent_review_pin(state),pin)

    def test_invalid_pin_is_not_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            state=Path(tmp)
            path=state/'tailscale-review.pin'
            path.write_text('invalid')
            path.chmod(0o600)
            self.assertRaises(ValueError,persistent_review_pin,state)
            self.assertEqual(path.read_text(),'invalid')
            path.chmod(0o644)
            self.assertRaises(PermissionError,persistent_review_pin,state)

class DataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.ds = Dataset(source(cls.temp.name),Path(cls.temp.name))
        cls.key = REC
    def test_read(self):
        self.assertEqual(len(self.ds.list),40 if CORPUS else 1)
        n=0
        for r in self.ds.list:
            rec=r['rec']
            meta=self.ds.index(rec)
            i=r['n']//2
            self.assertEqual(len(self.ds.points(rec,i)),meta['frames'][i]['n']*8)
            n+=r['n']
        self.assertEqual(n,29272 if CORPUS else 5)
        if not CORPUS:
            self.assertEqual(self.ds.index(self.key)["frames"][0]["id"],6419)
            return
        f=self.ds.index(self.key)['frames']
        self.assertEqual((f[136]['id'],f[136]['image'],f[136]['group']),(6419,6426,3))
        self.assertIsNone(f[-6]['image'])
        self.assertIsNone(f[-5]['pose'])
    def test_labels(self):
        key=self.key
        ws,f=self.ds.source(key,FIRST)
        rev,buf=self.ds.latest(key,FIRST)
        self.assertEqual(rev,0)
        a=bytearray(buf);a[0]=8;a[1111]=11;a[-1]=6
        self.assertEqual(self.ds.save(key,FIRST,rev,bytes(a)),1)
        self.assertIsNone(self.ds.save(key,FIRST,rev,buf))
        self.assertEqual(self.ds.latest(key,FIRST),(1,bytes(a)))
        self.assertEqual(self.ds.latest(key,FIRST+1)[0],0)
        self.assertIsNone(self.ds.export(key,FIRST,0))
        result=self.ds.export(key,FIRST,1)
        raw=(self.ds.output/result['path']/result['file']).read_bytes().split(b'DATA binary\n',1)[1]
        result=np.frombuffer(raw,dtype=[('xyzi','<f4',4),('label','<u2'),('dust','u1')])
        with np.load(ws/f['file']) as src:
            np.testing.assert_array_equal(src['xyzi'],result['xyzi'])
        self.assertEqual((result['label']+8*result['dust']).astype('u1').tobytes(),bytes(a))
        for bad in (b'',b'\x07'+buf[1:],b'\xff'+buf[1:]):
            self.assertRaises(ValueError,self.ds.save,key,FIRST,1,bad)
if __name__=='__main__':unittest.main()
