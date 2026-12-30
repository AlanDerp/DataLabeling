"""Exercise the public HTTP interface using a new, private data directory each time."""
import http.client
import json
import secrets
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from cargo_studio import tasks
from .__main__ import Handler
from .drafts import CentralDrafts
from .store import Store


class QuietHandler(Handler):
    def log_message(self, *_):
        pass


class Permissions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root/'data')
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), QuietHandler)
        self.server.store = self.store
        self.server.secure = False
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.secret = secrets.token_urlsafe()
        self.store.user('ops', 'admin', self.secret)
        self.admin = self.login('ops')
        self.alice = 'mark@example.org'
        self.qa = 'qa@example.org'
        for name, role in [(self.alice,'annotator'), ('second','annotator'), (self.qa,'reviewer')]:
            self.call('/api/accounts', self.admin, dict(action='create',name=name,role=role,password=self.secret))
        self.operator = self.login(self.alice)
        self.reviewer = self.login(self.qa)
        src = self.root/'source'
        (src/'points').mkdir(parents=True)
        (src/'classes.json').write_bytes(Path(tasks.__file__).with_name('classes.json').read_bytes())
        (src/'points/f.pcd').write_bytes(b'FIELDS x y z label_id\nSIZE 4 4 4 2\nTYPE F F F U\n'
            b'WIDTH 2\nHEIGHT 1\nPOINTS 2\nDATA ascii\n0 0 1 1\n1 1 2 2\n')
        self.pid = self.store.ingest(src, 'A', self.alice, self.qa)
        self.pack = '/api/packs/'+self.pid

    def call(self, path, cookie='', payload=None, status=200):
        conn = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            data = json.dumps(payload) if payload is not None else None
            conn.request('POST' if data else 'GET', path, data,
                         {'Content-Type':'application/json','Cookie':cookie})
            response = conn.getresponse()
            raw = response.read()
            self.assertEqual(response.status, status, (path, raw[:160]))
            if response.getheader('Content-Type') == 'image/jpeg':
                self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                return raw
            if path == '/api/login':
                return response.getheader('Set-Cookie').split(';')[0]
            return json.loads(raw)
        finally:
            conn.close()

    def login(self, name):
        return self.call('/api/login', payload={'name':name,'password':self.secret})

    def act(self, who, action, rev, status=200, **details):
        return self.call(self.pack, who, dict(action=action, rev=rev, nonce=secrets.token_hex(), **details), status)

    def update(self, name, role, enabled, revision, status=200):
        return self.call('/api/accounts', self.admin, dict(action='update', name=name,
                         role=role, enabled=enabled, revision=revision), status)

    def test_account_lifecycle(self):
        self.call('/api/accounts',status=401)
        self.call('/api/accounts',self.operator,status=403)
        self.call('/api/accounts',self.reviewer,{'action':'update'},403)
        accounts = self.call('/api/accounts', self.admin)['accounts']
        self.assertEqual(set(accounts[0]), {'name','role','enabled','revision'})
        self.call('/api/accounts',self.admin,dict(action='create',name='no-email',role='reviewer',password=self.secret),400)
        self.update('ops','admin',False,0,409)
        self.update(self.alice,'reviewer',True,0,409)
        self.update(self.alice,'annotator',False,0)
        self.call(self.pack,self.operator,status=401)
        self.update(self.alice,'annotator',True,0,409)
        self.update(self.alice,'annotator',True,1)
        self.call(self.pack,self.operator,status=401)
        self.call(self.pack,self.login(self.alice))
        with self.store.db() as db:
            entry = db.execute("SELECT actor, detail FROM events WHERE action='update_account' ORDER BY rowid DESC").fetchone()
            self.assertEqual(entry[0], 'ops')
            self.assertNotIn(self.secret, entry[1])

    def test_review_confidentiality_and_reassignment(self):
        stranger = self.login('second')
        self.call(self.pack,stranger,status=403)
        self.call(self.pack,self.reviewer,status=403)
        self.call(self.pack+'/studio',self.reviewer,status=403)
        self.call(self.pack+'/image?frame=f&view=forward',self.admin,status=403)
        self.call('/'+self.pid+'/points/f.pcd',self.operator,status=404)
        self.act(self.operator,'submit',0)
        self.act(self.operator,'accept',1,403)
        self.act(self.reviewer,'submit',1,403)
        self.act(self.reviewer,'hold',1)
        self.act(self.reviewer,'resume',2)
        self.act(self.reviewer,'reject',3,frame='f',view='俯视',note='请检查边缘',evidence='screen')
        path = self.pack+'/feedback?version=1'
        screenshot = self.call(path,self.operator)
        self.assertTrue(screenshot.startswith(b'\xff\xd8'))
        self.call(path,stranger,status=403)
        self.call(path,self.admin,status=403)
        drafts = CentralDrafts(self.store,self.pid,self.operator.split('=',1)[1])
        drafts.save_draft(self.pid,'f',[3,3],expected_revision=4)
        self.act(self.operator,'submit',5)
        self.assertEqual(self.call(path,self.reviewer),screenshot)
        self.act(self.admin,'assign',6,annotator='second',reviewer=self.qa)
        self.update(self.alice,'reviewer',True,0)
        self.call(self.pack,self.operator,status=401)
        self.act(self.admin,'assign',7,409,annotator='second',reviewer=self.alice)
        self.act(self.reviewer,'accept',7)

    def test_split_retains_original_frame_contributors(self):
        src = self.root/'source'
        (src/'points/g.pcd').write_bytes((src/'points/f.pcd').read_bytes())
        parent = self.store.ingest(src,'双帧',self.alice,self.qa)
        token = self.operator.split('=',1)[1]
        CentralDrafts(self.store,parent,token).save_draft(parent,'g',[2,3],expected_revision=0)
        self.pack = '/api/packs/'+parent
        self.act(self.admin,'assign',1,annotator='second',reviewer=self.qa)
        self.pack = '/api/packs/'+self.pid
        self.act(self.admin,'assign',0,annotator='second',reviewer=self.qa)
        second_token = self.login('second').split('=',1)[1]
        child = self.store.submit_frame(second_token,parent,'g',2)
        self.update(self.alice,'reviewer',True,0)
        self.pack = '/api/packs/'+child
        self.act(self.admin,'assign',1,409,annotator='second',reviewer=self.alice)
