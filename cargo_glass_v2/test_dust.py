"""Synthetic sensor inputs, no CUDA needed."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

import precision  # Load the RC3 dependencies as server.py does.
from dust import previous, read_points


class TestPair(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        xyzi = np.ones((4, 4), "f")
        xyzi[1, 0] = np.nan
        np.savez(root / "p.npz", xyzi=xyzi, usable=[1, 1, 1, 0], robot=[0, 0, 1, 0])
        self.frames = [dict(pose_valid=True, T_fixed_lidar=np.eye(4), continuity=1,
                            time_s=i/10, message_id=10+i, file="p.npz", points=4)
                       for i in range(2)]
        self.ds = SimpleNamespace(source=lambda rec,i: (root,self.frames[i]))

    def test_exclusions(self):
        pts, m = read_points(self.ds, 'r', 0)
        self.assertEqual(m.tolist(), [True,False,False,False])
        self.assertEqual(pts.shape, (1, 4))

    def test_transform(self):
        self.frames[1]["T_fixed_lidar"][0,3] = 3.
        pts, T, frame = previous(self.ds, 'r', 1)
        self.assertEqual(frame, 10)
        self.assertEqual(T[0,3], -3.)

    def test_fallback(self):
        self.assertEqual(previous(self.ds, 'r', 0), (None,)*3)
        for change in [dict(time_s=0), dict(time_s=.151), dict(continuity=3),
                       dict(pose_valid=False), dict(T_fixed_lidar=np.zeros((4,4))),
                       dict(T_fixed_lidar=None)]:
            with self.subTest(change=change):
                saved = self.frames[1]
                self.frames[1] = dict(saved, **change)
                self.assertEqual(previous(self.ds, 'r', 1), (None,)*3)
                self.frames[1] = saved
