"""Small offline tests of the model distribution path. No production models required."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import models


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Parts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root/'source'
        self.source.mkdir()
        self.target = self.root/'output/model.safetensors'
        self.target.parent.mkdir()
        self.data = [b'a'*48, b'b'*48, b'c'*17]
        self.expected = sha(b''.join(self.data))
        entries = {}
        for i, data in enumerate(self.data):
            key = f'{i}.part'
            (self.source/key).write_bytes(data)
            entries[key] = sha(data)
        for ctx in (patch.dict(os.environ,CARGO_MODEL_SOURCE=str(self.source)),
                    patch.object(models,'BLOCK',1),patch.object(models,'manifest',return_value=entries)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.release = models.Release()

    def test_resume_incomplete_part(self):
        self.target.with_suffix('.safetensors.partial').write_bytes(self.data[0]+b'partial')
        (self.source/'0.part').unlink()
        models.assemble(self.release,self.expected,self.target)
        self.assertEqual(self.target.read_bytes(),b''.join(self.data))
        models.assemble(self.release,self.expected,self.target)

    def test_corrupt_chunk_is_not_published(self):
        (self.source/'1.part').write_bytes(b'bad')
        with self.assertRaises(OSError):
            models.assemble(self.release,self.expected,self.target)
        self.assertFalse(self.target.exists())
        (self.source/'1.part').write_bytes(self.data[1])
        models.assemble(self.release,self.expected,self.target)
        self.assertEqual(models.digest(self.target),self.expected)

    def test_existing_checkpoint_is_preserved(self):
        self.target.write_bytes(b'custom checkpoint')
        with self.assertRaises(RuntimeError):
            models.assemble(self.release,self.expected,self.target)
        self.assertEqual(self.target.read_bytes(),b'custom checkpoint')

    def test_bad_whole_digest(self):
        with self.assertRaises(RuntimeError):
            models.assemble(self.release,'0'*64,self.target)
        self.assertFalse(self.target.exists())


if __name__=='__main__':
    unittest.main()
