"""One-time migration. Snapshot the old metadata, reference immutable source packages."""
from pathlib import Path
import os, sqlite3, re, sys
def migrate(src,dest):
    if dest.exists():raise FileExistsError('目标库已存在，禁止覆盖')
    os.umask(0o077)
    stage=dest.with_name(dest.name+'.migrating')
    stage.mkdir(parents=True,mode=0o700)
    with sqlite3.connect((src/'central.db').resolve().as_uri()+'?mode=ro',uri=True) as old,sqlite3.connect(stage/'central.db') as db:
        old.backup(db)
        db.execute('DELETE FROM sessions')
        rows=db.execute('SELECT id FROM packs').fetchall()
        for pid, in rows:
            if not re.fullmatch('[a-f0-9]{32}',pid) or not (src/pid/'points').is_dir():raise ValueError(pid)
            (stage/pid).symlink_to((src/pid).resolve(),target_is_directory=True)
        assert db.execute('pragma quick_check').fetchone()[0]=='ok'
        print('packs',len(rows),'frames',db.execute('select count(*) from frames').fetchone()[0])
    db.close()
    stage.rename(dest)
if __name__=='__main__':migrate(Path(sys.argv[1]),Path(sys.argv[2]))
