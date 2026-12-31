"""Bundle the reviewed source ZIP and the exact release files, excluding all runtime state."""
import argparse
from pathlib import Path
import tempfile
from zipfile import ZipFile, ZIP_STORED
from models import ROOT, ENGINE_HASH, manifest, digest


def bundle(output):
    source = ROOT/'dist/DataLabeling-v2.zip'
    checksum = source.with_suffix('.zip.sha256').read_text().split()[0]
    if digest(source) != checksum:
        raise SystemExit('Invalid source archive')
    files = manifest('models.sha256')
    files['models/dust/original.engine'] = ENGINE_HASH
    if output.exists():
        raise FileExistsError(output)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        path = Path(folder)/'bundle.zip'
        with ZipFile(source) as src, ZipFile(path,'x',allowZip64=True) as dst:
            for entry in src.infolist():
                dst.writestr(entry,src.read(entry))
            for name,expected in files.items():
                if digest(ROOT/name) != expected:
                    raise ValueError('Failed model digest: '+name)
                dst.write(ROOT/name,'DataLabeling/'+name,compress_type=ZIP_STORED)
        with ZipFile(path) as archive:
            if archive.testzip():
                raise ValueError('ZIP integrity check failed')
        path.rename(output)
    output.with_suffix('.zip.sha256').write_text(digest(output)+'  '+output.name+'\n')
    print(output, output.stat().st_size, 'bytes')


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('output',type=Path)
    bundle(parser.parse_args().output)
