"""Exercise two packages through the center using independently authenticated sessions."""
import json
import secrets
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from .store import Store, Fault
from .drafts import CentralDrafts


class Flow(unittest.TestCase):
    def test_two_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'sample';(src/'points').mkdir(parents=True)
            from cargo_studio import tasks
            (src/'classes.json').write_bytes(Path(tasks.__file__).with_name('classes.json').read_bytes())
            (src/'points/f.pcd').write_bytes(b'FIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH 2\nPOINTS 2\nDATA binary\n'+np.array([[0,0,1],[1,1,2]],dtype='<f4').tobytes())
            s=Store(root/'server');tokens={}
            for name,role in [('a','annotator'),('b','annotator'),('q@example.org','reviewer'),('ops','admin')]:
                pw=secrets.token_urlsafe();s.user(name,role,pw);tokens[name]=s.login(name,pw)
            reviewer='q@example.org'
            one=s.ingest(src,'A','a',reviewer);two=s.ingest(src,'B','b',reviewer)
            def call(name,act,rev,n=None,**extra):
                with s.db(True) as db:
                    user=s.identity(db,tokens[name]);p=s.pack(db,user,one)
                    return s.mutate(db,user,p,dict(action=act,rev=rev,nonce=n or secrets.token_hex(),**extra))
            with s.db() as db:
                with self.assertRaises(Fault):s.pack(db,s.identity(db,tokens['a']),two)
            polygon=[[0,0],[1,0],[1,1],[0,1]]
            drafts=CentralDrafts(s,one,tokens['a'])
            drafts.save_draft(one,'f',[1,1],expected_revision=0)
            result=call('a','submit',1,'same');self.assertEqual(call('a','submit',1,'same'),result)
            with self.assertRaises(Fault):call('a','accept',2)
            with self.assertRaises(Fault):call(reviewer,'submit',2)
            call(reviewer,'hold',2);call(reviewer,'resume',3)
            call(reviewer,'reject',4,note='请擦除',frame='f',view='俯视',polygon=polygon)
            drafts.save_draft(one,'f',[0,0],expected_revision=5)
            with self.assertRaises(Fault):call('a','submit',6)
            drafts.save_draft(one,'f',[2,2],expected_revision=6)
            call('a','submit',7);call(reviewer,'accept',8)
            with s.db() as db:
                p=s.pack(db,s.identity(db,tokens['a']),one)
                self.assertEqual(s.labels(db,p,'f',1),bytes([1,1]))
                self.assertEqual(s.labels(db,p,'f',2),bytes([2,2]))
            call('ops','assign',9,annotator='b',reviewer=reviewer)
            with self.assertRaises(Fault):drafts.load_draft(one,'f')

    def test_native_drafts_and_independent_frame_submission(self):
        from cargo_studio import tasks, session_state
        from zipfile import ZipFile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = Store(root/'center')
            credentials = {}
            for name, role in [('operator', 'annotator'), ('second', 'annotator'), ('qa@example.org', 'reviewer')]:
                password = secrets.token_urlsafe()
                s.user(name, role, password)
                credentials[name] = s.login(name, password)
            header = b'FIELDS x y z intensity label_id\nSIZE 4 4 4 4 2\nTYPE F F F F U\nWIDTH 2\nHEIGHT 1\nPOINTS 2\nDATA ascii\n'
            photo = root/'camera.jpg'
            Image.new('RGB', (12, 8)).save(photo)
            archive = root/'test.zip'
            with ZipFile(archive, 'w') as handle:
                handle.write(Path(tasks.__file__).with_name('classes.json'), 'classes.json')
                for frame in ('f', 'g'):
                    handle.writestr('velodyne/'+frame+'.pcd', header+b'0 0 1 12 1\n1 1 2 11 0\n')
                handle.write(photo, 'image_02/f.jpg')
            pid = s.ingest(archive, 'two frames', 'operator', 'qa@example.org')
            token = credentials['operator']
            drafts = CentralDrafts(s, pid, token)
            frame = drafts.get_task(pid).frames[0]
            self.assertEqual(frame.cameras[0].name, 'image_02')
            self.assertIsNone(frame.cameras[0].calibration_path)
            self.assertEqual(list(drafts.load_draft(pid, 'f').labels), [1, 0])
            with self.assertRaises(Fault):
                drafts.export(frame, 0)
            with self.assertRaises(Fault):
                s.submit_frame(token, pid, 'f', 0)
            masks = {'image_02': {1: np.ones((8,12), dtype=bool)}}
            state = session_state.encode(masks, {})
            drafts.save_draft(pid, 'f', [1, 2], expected_revision=0, candidate_state=state)
            self.assertEqual(drafts.load_candidate_state(pid, 'f', 1), state)
            with self.assertRaises(Fault):
                drafts.save_draft(pid, 'f', [6, 6], expected_revision=0)
            output = drafts.export(frame, 1)
            layout, data = tasks._read_cloud(output)
            np.testing.assert_array_equal(tasks._column(layout,data,'label_id'), [1,2])
            np.testing.assert_array_equal(tasks._column(layout,data,'intensity'), [12,11])
            for name in ('second', 'qa@example.org'):
                with self.assertRaises(Fault):
                    CentralDrafts(s, pid, credentials[name]).get_task(pid)
                with self.assertRaises(Fault):
                    s.submit_frame(credentials[name], pid, 'f', 1)
            review = s.submit_frame(token, pid, 'f', 1)
            self.assertNotEqual(review, pid)
            self.assertEqual([f.id for f in drafts.get_task(pid).frames], ['g'])
            with self.assertRaises(Fault):
                CentralDrafts(s, review, token).get_task(review)
            with s.db(True) as db:
                reviewer = s.identity(db, credentials['qa@example.org'])
                p = s.pack(db, reviewer, review)
                self.assertEqual(p['state'], 'pending')
                self.assertEqual(s.labels(db, p, 'f', 1), bytes([1,2]))
                s.mutate(db,reviewer,p,dict(action='reject',rev=1,nonce='reject',note='修正第二点',
                                            frame='f',view='俯视',polygon=[[0,0],[1,0],[0,1]]))
            returned = CentralDrafts(s, review, token)
            self.assertEqual(returned.load_candidate_state(review,'f',2), state)
            returned.save_draft(review,'f',[1,3],expected_revision=2)
            self.assertEqual(s.submit_frame(token,review,'f',3),review)
            with s.db() as db:
                p = s.pack(db, reviewer, review)
                self.assertEqual(s.labels(db,p,'f',1), bytes([1,2]))
                self.assertEqual(s.labels(db,p,'f',2), bytes([1,3]))
