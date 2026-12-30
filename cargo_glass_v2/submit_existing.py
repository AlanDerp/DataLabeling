"""Local operator command for an explicitly selected V2 recording ZIP."""
import argparse, re, time, secrets, os
from pathlib import Path
import server, team, dust_review

def main():
    os.umask(0o077)
    cli=argparse.ArgumentParser()
    cli.add_argument('--data',type=Path,required=True)
    cli.add_argument('archive',type=Path)
    cli.add_argument('--sha256',required=True)
    cli.add_argument('--reviewer',required=True)
    cli.add_argument('--state',type=Path,default=server.HERE/'state')
    a=cli.parse_args()
    scope=a.archive.parent.name
    if (not re.fullmatch(r'\d{8}_\d{6}',scope) or not re.fullmatch(scope+r'_\d{8}_\d{6}_[a-f0-9]{12}\.zip',a.archive.name)
            or not re.fullmatch('[a-f0-9]{64}',a.sha256) or a.archive.is_symlink()
            or a.archive.resolve().parent!=a.state.resolve()/'exports'/scope):
        cli.error('仅接受指定导出目录内的录制 ZIP 和完整 SHA-256')
    ds=server.Dataset(a.data,a.state)
    store=team.setup(ds.output)
    q=dust_review.Queue(ds,store,recover=False)
    with store.db() as db:
        old=db.execute('SELECT id,missing FROM dust_reviews WHERE digest=? AND scope=?',(a.sha256,scope)).fetchone()
        if old:
            print('已存在',dict(old));return
        if db.execute("SELECT 1 FROM dust_jobs WHERE source=? AND json_extract(result,'$.state')='running'",(scope,)).fetchone():
            cli.error('该录制有正在进行的提交')
    r=q.handle(scope,None,dict(nonce='import_'+secrets.token_hex(16),mode='all'),a.archive,a.sha256,a.reviewer)
    while r['state']=='running':
        print(r['done'],'/',r['total'],flush=True)
        time.sleep(3)
        r=q.handle(scope,None,None)
    q.pool.shutdown()
    print(r)
    if r['state']!='done':raise SystemExit(1)

if __name__=='__main__':main()
