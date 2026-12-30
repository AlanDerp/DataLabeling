"""Initialize local demo and private credentials once, or validate an external input."""
import os
import secrets
from pathlib import Path
import sys
import team
from demo import generate

def prepare(data, state, demo):
    if demo:
        generate(data)
    if not next(data.glob('full_calib_*/workspace/index.json'), None):
        raise SystemExit(f'未找到 DustCloud 索引，请检查 CARGO_DATA={data}')
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = state / '.data-root'
    if marker.exists():
        if marker.read_text() != str(data.resolve()):
            raise SystemExit('此状态目录已绑定其它数据源，请使用独立的 CARGO_STATE。')
    else:
        with marker.open('x') as f:
            f.write(str(data.resolve()))
    if not demo:
        return
    accounts = state/'demo-accounts.tsv'
    store = team.setup(state)
    with store.db(True) as db:
        if not db.execute('SELECT 1 FROM users LIMIT 1').fetchone():
            if not accounts.exists():
                with accounts.open('x') as f:
                    for name, role in [('admin','admin'),('labeler','annotator'),('qa@example.test','reviewer')]:
                        print(name,role,secrets.token_urlsafe(18),sep='\t',file=f)
            for line in accounts.read_text().splitlines():
                store.create_account(db,'server',*line.split('\t'))
    print(f'合成演示 · 本机账号文件 {accounts}',flush=True)

if __name__=='__main__':
    os.umask(0o077)
    prepare(Path(sys.argv[1]),Path(sys.argv[2]),sys.argv[3]=='demo')
