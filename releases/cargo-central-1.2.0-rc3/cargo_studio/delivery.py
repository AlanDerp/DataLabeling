"""把一份验收通过的 PCD 和可校验的清单作为同一个文件交付。"""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from .tasks import _read_cloud, _column, _valid_path_parts


def write_review_package(pcd: Path, destination: Path, item: dict):
    if item['status'] != 'approved':
        raise ValueError('只有通过审核的帧可以生成交付包。')
    frame, = _valid_path_parts(item['frame'])
    filename = frame + '.pcd'
    layout, data = _read_cloud(pcd)
    counts = Counter(_column(layout, data, 'label_id'))
    if set(counts) - set(range(1,7)) or sum(counts.values()) != layout.count:
        raise ValueError('PCD 的逐点类别不符合六类交付要求。')
    with pcd.open('rb') as source:
        digest = hashlib.sha256()
        for part in iter(lambda:source.read(1024*1024), b''):
            digest.update(part)
    manifest = dict(schema_version=1, task=item['task'], frame=frame, file=filename,
                    points=layout.count, class_counts={str(i):counts[i] for i in range(1,7)},
                    sha256=digest.hexdigest(), review_id=item['id'], revision=item['revision'],
                    status='approved', annotator=item['owner'],
                    approved_at=datetime.fromtimestamp(item['updated'],timezone.utc).isoformat())
    approval = next((e for e in reversed(item.get('events',[])) if e['action']=='approve'),None)
    if approval:
        manifest['reviewer'] = approval['actor']
    with tempfile.TemporaryDirectory(dir=destination.parent) as directory:
        local = Path(directory)/'交付.zip'
        with ZipFile(local,'x',compression=ZIP_DEFLATED,compresslevel=1) as package:
            package.write(pcd,filename)
            package.writestr('manifest.json',json.dumps(manifest,ensure_ascii=False,indent=2)+'\n')
        os.link(local,destination)
    return destination
