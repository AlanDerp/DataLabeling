"""Start the actual launcher with isolated storage and run an HTTP round trip."""
import gzip
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MODELS = "--models" in sys.argv


def check(base, port):
    origin = f'http://127.0.0.1:{port}'
    cookie = ''
    def call(path, body=None, status=200):
        nonlocal cookie
        headers = {'Origin':origin,'X-Cargo':'1','Cookie':cookie}
        if isinstance(body,dict):
            headers['Content-Type']='application/json'
            body=json.dumps(body).encode()
        c=http.client.HTTPConnection('127.0.0.1',port,timeout=240 if MODELS else 15)
        try:
            c.request('GET' if body is None else 'POST',path,body,headers)
            r=c.getresponse()
            raw=r.read()
            if r.status!=status:
                raise RuntimeError((path,r.status,raw[:160]))
            if r.getheader('Set-Cookie'):
                cookie=r.getheader('Set-Cookie').split(';')[0]
            if r.getheader('Content-Encoding')=='gzip':
                raw=gzip.decompress(raw)
            return json.loads(raw) if 'application/json' in r.getheader('Content-Type') else raw
        finally:
            c.close()
    assert b'app.js' in call('/') and b'team.js' in call('/team.html')
    info=call('/api/list')
    assert Path(info['output'])==base
    rec=info['records'][0]['rec']
    frames=call('/api/index/'+rec)['frames']
    assert len(frames)==24
    n=frames[0]['n']
    assert len(call(f'/api/points/{rec}/0'))==8*n
    assert call(f'/api/photo/{rec}/0').startswith(b'\xff\xd8')
    assert len(call(f'/api/projection/{rec}/0',{'cam':'forward'}))>0
    if MODELS:
        mask=call(f'/api/dust/{rec}/0',b'')
        assert len(mask)==n and set(mask)<={0,1}
        for prompt in [dict(text='pile of rocks'),dict(mode='point',points=[[.5,.5,1]])]:
            result=call(f'/api/infer/{rec}/0',dict(cam='forward',code=1,**prompt))
            assert result['png'] and 0<=result['pixels']<=960*540
            print("PASS SAM 3",result["device"],prompt.get("mode","text"),result["pixels"])
        print("PASS dust",sum(mask),"/",n)
        assert call(f'/api/labels/{rec}/0')==bytes(n)
    assert call(f'/api/save/{rec}/0/0',bytes([9])*n)==1
    call(f'/api/save/{rec}/0/0',bytes(n),409)
    assert call(f'/api/labels/{rec}/0')==bytes([9])*n
    call(f'/api/tags/{rec}',dict(first=0,last=0,label='dust',rev=0))
    job=call(f'/api/handoff/{rec}',dict(index=0,rev=1,mode='all',tagRev=1,nonce=secrets.token_hex(12)))
    for _ in range(200):
        if job['state']!='running': break
        time.sleep(.1)
        job=call(f'/api/handoff/{rec}')
    assert job['state']=='done',job
    with zipfile.ZipFile(base/job['path']/job['file']) as archive:
        assert archive.testzip() is None and len(archive.namelist())==25
    accounts={}
    for line in (base/'demo-accounts.tsv').read_text().splitlines():
        name,role,pw=line.split('\t')
        accounts[role]=dict(name=name,password=pw)
    def login(role):
        call('/team/api/login',accounts[role])
        assert call('/team/api/tasks')['user']['role']==role
    login('admin')
    pid=call('/team/create',dict(rec=rec,index=0,last=0,annotator='labeler',reviewer='qa@example.test'))['id']
    login('annotator')
    key=call('/api/index/P'+pid)['rec']
    assert call(f'/api/labels/{key}/0')==bytes([9])*n
    call(f'/api/submit/{key}/0/0',dict(single=False))
    login('reviewer')
    p=call('/team/api/packs/'+pid)
    assert p['state']=='pending'
    call('/team/api/packs/'+pid,dict(action='accept',rev=p['rev'],nonce=secrets.token_hex(16)))
    assert call('/team/api/packs/'+pid)['state']=='accepted'
    print('PASS  HTTP, projection, edits, stale revision, ZIP, assignment, submission and acceptance')


def main():
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)/'state'
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port=sock.getsockname()[1]
        env=dict(os.environ,CARGO_STATE=str(base),CARGO_PORT=str(port),CARGO_DATA='',CARGO_PYTHON=sys.executable)
        proc=subprocess.Popen(['bash','deploy.sh','full' if MODELS else 'run'],cwd=ROOT,env=env,stdout=subprocess.PIPE,text=True)
        try:
            for line in proc.stdout:
                if f'http://127.0.0.1:{port}' in line:
                    check(base,port)
                    break
            else:
                raise RuntimeError('test server did not start')
        finally:
            proc.terminate()
            proc.wait(timeout=10)

if __name__=='__main__':
    if not __debug__:
        raise SystemExit('Run checks without PYTHONOPTIMIZE')
    main()
