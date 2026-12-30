import unittest

import numpy as np

from cargo_studio.lasso import select_lasso
from cargo_studio.upstream.selection import SelectionSnapshot


class LassoTests(unittest.TestCase):
    def test_concave_hidpi_selection_respects_surface_and_visibility(self):
        screen = np.array([[12,12],[12,12],[28,28],[12,28],[28,12],[12,20]],dtype=np.float32)
        snapshot = SelectionSnapshot.create(screen,np.array([.2,.8,.3,.3,.3,.3]),
            np.array([1,1,1,1,1,0],dtype=bool),40,40,1,'surface')
        loop = [(4,4),(16,4),(16,9),(9,9),(9,16),(4,16),(4,4)]
        np.testing.assert_array_equal(select_lasso(snapshot,loop,2),[0,3,4])
        self.assertEqual(len(select_lasso(snapshot,[(0,0),(3,3),(6,6)],1)),0)
