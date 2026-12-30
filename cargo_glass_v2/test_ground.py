import unittest
from unittest.mock import patch
from types import SimpleNamespace

import numpy as np
import precision
import ground


class GroundTests(unittest.TestCase):
    def test_exclusion(self):
        raw = np.ones((64,96),bool)
        ore = np.zeros_like(raw)
        ore[10:30,10:30] = True
        arm = np.zeros_like(raw)
        arm[:,44:47] = True
        allow = np.zeros_like(raw)
        allow[12:,:] = True
        result = ground.refine(raw,ore,arm,allow)
        self.assertTrue(result[40,60])
        self.assertFalse((result & (ore|arm|~allow)).any())
        self.assertTrue(raw.all())
        self.assertFalse(ground.refine(raw,raw,arm).any())

    def test_support(self):
        yy,xx = np.indices((48,64))
        uv = np.column_stack([xx.ravel(),yy.ravel()])
        p = SimpleNamespace(pixels=uv, indices=np.arange(len(uv)))
        support = ground.support_image(p,(xx<31).ravel(),(64,48))
        self.assertTrue(support[12,15])
        self.assertFalse(support[12,31])
        self.assertFalse(support[12,50])
        self.assertFalse(ground.support_image(p,np.zeros(len(uv),bool),(64,48)).any())

    def test_ore_and_custom_mask(self):
        floor = np.ones((64,64),bool)
        ore = np.zeros_like(floor); ore[:,:12] = True
        manual = np.zeros_like(floor); manual[:,44:] = True
        results = {name:dict(png=precision.encode(mask),pixels=int(mask.sum()),device='cpu')
                   for name,mask in [('exposed floor',floor),('pile of rocks',ore),
                                     ('excavator arm',np.zeros_like(floor))]}
        cam = dict(forward=dict(path='test',size=(64,64)))
        body = dict(cam='forward',code=3,ore=precision.encode(manual),text='exposed floor')
        with patch.object(precision.model,'run',side_effect=lambda p,s:results[s['text']]):
            r=precision.process('infer',body,cam,None,'f')
            other=precision.process('infer',dict(body,code=6),cam,None,'f')
        m=precision.decode(r['png'],(64,64))
        self.assertTrue(m[24,24])
        self.assertFalse((m&(ore|manual)).any())
        self.assertFalse(r['ground']['geometry'])
        self.assertEqual(other['pixels'],floor.size)

    def test_ground_only_projection(self):
        xyz = (np.array([-2.20,-2.21,-2.0,-2.5])[:,None]*ground.UP)
        support = np.array([True,False,True,True])
        p=SimpleNamespace(indices=np.arange(4),pixels=np.arange(8).reshape(4,2))
        cam=dict(forward=dict(size=(64,64),base={'mock':True}))
        with patch.object(precision,'projection',return_value=p):
            for enabled,n in [(False,4),(True,1)]:
                data=precision.process('projection',dict(cam='forward',ground=enabled),cam,lambda:xyz,'f',lambda:(xyz,support))
                self.assertEqual(len(data),8*n)
                self.assertEqual(int.from_bytes(data[:4],'little'),0)
