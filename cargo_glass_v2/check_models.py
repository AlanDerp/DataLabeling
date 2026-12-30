"""Optional real inference on a single frame, without touching any existing state."""
import argparse
from pathlib import Path
import tempfile
import numpy as np
import server
import demo

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('model', choices=['sam','dust','both'])
    parser.add_argument('--data',type=Path)
    parser.add_argument('--rec',default=demo.REC)
    parser.add_argument('--index',type=int,default=0)
    parser.add_argument('--reference',type=Path)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        if not args.data:
            demo.generate(root,2)
        ds=server.Dataset(args.data or root,root/'state')
        ws,f=ds.source(args.rec,args.index)
        if args.model!='sam':
            engine=server.dust.DustEngine()
            result,header=engine.predict(ds,args.rec,args.index)
            engine.pool.shutdown()
            mask=np.frombuffer(result,'u1')
            assert len(mask)==f['points'] and mask.max()<=1
            print('Dust',header,flush=True)
            if args.reference:
                with np.load(args.reference) as ref:
                    np.testing.assert_array_equal(mask,ref['dust'])
                print('PASS frozen point mask')
        if args.model!='dust':
            for spec in (dict(text='pile of rocks'),dict(mode='point',points=[[.5,.5,1]])):
                out=server.precision.model.run(ws/f['image_file'],spec)
                size=server.precision.camera(ws/f['image_file'])['size']
                mask=server.precision.decode(out['png'],size)
                assert mask.sum()==out['pixels']
                print('SAM',out['device'],spec.get('mode','text'),out['pixels'],flush=True)
            worker=server.precision.model.worker
            worker.stdin.close()
            worker.wait(timeout=30)

if __name__=='__main__':
    main()
