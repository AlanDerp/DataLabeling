"""Isolated frame tag, snapshot, concurrency and CSV tests."""
import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
import team,frame_tags
from cargo_central.store import Fault


class RangeTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=team.setup(self.root)
        self.ids=['frame_00006419','frame_00006463','frame_00006497','frame_00006533','frame_00006591']
    def edit(self,rev,tag,a=0,b=4,stamp=''):
        with self.store.db(True) as db:
            return frame_tags.edit(db,'sample',self.ids,dict(rev=rev,label=tag,first=a,last=b),stamp)
    def test_overlap_and_restore(self):
        whole=self.edit(0,'dust')
        sub=self.edit(1,'clear',1,3)
        self.assertEqual(sub['ranges'],[dict(first=0,last=0,label='dust'),
            dict(first=1,last=3,label='clear'),dict(first=4,last=4,label='dust')])
        self.assertEqual(self.edit(2,'restore')['ranges'],whole['ranges'])
        self.assertEqual(self.edit(3,'restore')['ranges'],sub['ranges'])
        self.assertEqual(self.edit(4,'remove',1,3)['ranges'],sub['ranges'][::2])
    def test_separate_keyframes_csv(self):
        self.edit(0,'dust',0,1)
        r=self.edit(1,'dust',2,2)
        self.assertEqual(len(r['ranges']),2)
        with frame_tags.export(self.root,self.ids,r).open() as f:
            rows=list(csv.DictReader(f))
        self.assertEqual([i['label'] for i in rows],['dust','dust','dust','',''])
        self.assertEqual(rows[1]['end_frame'],self.ids[1])
        self.assertEqual(rows[2]['start_frame'],self.ids[2])
    def test_reject_invalid_and_stale(self):
        for tag,a,b in [('clean',0,1),('clear',-1,0),('clear',3,2),('dust',0,5),('dust',False,1)]:
            self.assertRaises(Fault,self.edit,0,tag,a,b)
        self.edit(0,'clear',stamp='original')
        self.assertRaises(Fault,self.edit,0,'dust')
        self.assertRaises(Fault,self.edit,1,'restore',stamp='split')
    def test_move_and_freeze(self):
        self.edit(0,'dust')
        with self.store.db(True) as db:
            db.execute("INSERT INTO frames VALUES('sample',?,?)",(self.ids[0],bytes([4])))
            db.execute("UPDATE frames SET pack='child'")
            db.execute("INSERT INTO frozen SELECT pack,1,id,labels FROM frames")
            frame_tags.edit(db,'child',self.ids[:1],dict(rev=0,label='clear',first=0,last=0))
            rows=db.execute("SELECT version,label FROM frame_tags WHERE scope='child' ORDER BY version")
            self.assertEqual([tuple(x) for x in rows],[(0,'clear'),(1,'dust')])
            self.assertEqual(frame_tags.read(db,'sample',self.ids)['ranges'][0]['first'],1)
            self.assertEqual(db.execute('SELECT labels FROM frames').fetchone()[0],bytes([4]))
            self.assertEqual(db.execute('SELECT count(*) FROM flags').fetchone()[0],0)

if __name__=='__main__':unittest.main()
