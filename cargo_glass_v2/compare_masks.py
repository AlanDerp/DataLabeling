"""Read-only validation against independently stored point masks."""
import argparse
from pathlib import Path
import tempfile
import numpy as np
import server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', required=True, type=Path)
    parser.add_argument('--references', required=True, type=Path)
    args = parser.parse_args()
    total = count = changes = different_frames = predicted = biggest = 0
    with tempfile.TemporaryDirectory() as tmp:
        ds = server.Dataset(args.data,Path(tmp))
        engine = server.dust.DustEngine()
        try:
            indices = {rec: {str(f['message_id']): i for i,f in enumerate(frames)}
                       for rec,(_,frames,_) in ds.data.items()}
            for path in sorted(args.references.glob('*[0-9].npz')):
                rec, mid = path.stem.rsplit('_',1)
                raw, header = engine.predict(ds,rec,indices[rec][mid])
                mask = np.frombuffer(raw,'u1')
                with np.load(path,allow_pickle=False) as ref:
                    if mask.shape != ref['dust'].shape or np.any(mask[~ref['usable']]):
                        raise RuntimeError(f'Invalid mask: {path.name}')
                    diff = np.count_nonzero(mask!=ref['dust'])
                count += 1
                different_frames += int(diff>0)
                total += header['X-Usable']
                changes += diff
                predicted += header['X-Dust']
                biggest = max(biggest,diff)
                print(rec,mid,header['X-Dust'],diff,flush=True)
        finally:
            engine.pool.shutdown()
    if not count:
        raise SystemExit('No reference masks')
    print(dict(backend=header['X-Backend'],frames=count,usable=total,dust=predicted,
               differences=changes,changed_frames=different_frames,max_frame_diff=biggest))

if __name__=='__main__':
    main()
