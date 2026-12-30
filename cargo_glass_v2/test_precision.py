"""Offline regression tests. All writes go to temporary databases."""
import unittest, sqlite3, tempfile
from unittest.mock import patch
from pathlib import Path
import numpy as np
import precision as p
import team

class PrecisionTests(unittest.TestCase):
    def test_missing_sam_executable_is_not_missing_photo(self):
        with tempfile.TemporaryDirectory() as folder:
            image=Path(folder)/'image.png'
            p.Image.new('RGB',(3,2)).save(image)
            with patch.dict(p.os.environ, CARGO_SAM3_PYTHON=str(Path(folder)/'missing-python')):
                with self.assertRaises(p.Fault) as error:
                    p.Inference().run(image,dict(text='pile of rocks'))
            self.assertEqual(error.exception.status,503)
            self.assertIn('SAM 3',str(error.exception))
            with self.assertRaises(FileNotFoundError):
                p.Inference().run(Path(folder)/'missing.png',dict(text='pile of rocks'))

    def test_wrong_camera(self):
        with self.assertRaises(p.Fault) as error:
            p.process('infer',dict(cam='other'),{'forward':{}},None,'frame')
        self.assertEqual(error.exception.status,400)
        self.assertIn('机位',str(error.exception))

    def test_legacy_prompts(self):
        im=np.eye(4,dtype=bool)
        blob=p.session_state.encode({'forward':{5:im}},{5:{'forward':{'boxes':[[.2,.2,.4,.4]],'box_labels':[0]}}})
        old=p.migrate_layers(blob)
        p.check_layers(old,{'forward':dict(size=(4,4))})
        np.testing.assert_array_equal(p.decode(old['forward']['5']['png'],(4,4)),im)
        self.assertEqual(old['forward']['5']['boxes'][0][-1],0)
        self.assertRaises(p.Fault,p.decode,old['forward']['5']['png'],(3,4))
        self.assertRaises(p.Fault,p.prompt,{'boxes':[[.2,.2,.1,.4,1]]})
    def test_projection_original_indices(self):
        xyz=np.array([[0,0,4],[0,0,-1],[0,0,1],[.5,0,1.]])
        d=dict(image_size=[20,20],camera_matrix=[[10,0,10],[0,10,10],[0,0,1]],T_pointcloud_to_camera=np.eye(4).tolist())
        for dist in [[],[0,0,0,0]]:
            result=p.projection(xyz,dict(d,distortion_coefficients=dist),(20,20))
            self.assertEqual(set(result.indices),{2,3})
            for idx,point in zip(result.indices,result.pixels):
                self.assertEqual(list(point),[10 if idx==2 else 15,10])
        self.assertRaises(p.Fault,p.calibration,d,(21,20))
    def test_reference(self):
        img=dict(imageUrl='img_00006426.jpg',imageHeight=4,imageWidth=4,valid=True,frameIndex=1)
        pts=[dict(x=x,y=y) for x,y in [(0,0),(0,2),(2,2)]]
        shape=dict(shapeType='polygon',shape={'points':pts},frameIndex=1)
        item=dict(category='dust',children=[dict(cameras=[dict(frames=[shape])])])
        data=dict(appen=dict(frames=[dict(frames=[img])],instances=[item]))
        result=p.import_ref(data,(4,4),'forward','img_00006426',5)
        self.assertEqual(p.decode(result[7],(4,4)).sum(),6)
        self.assertRaises(p.Fault,p.import_ref,data,(4,4),'forward','img_00006438',7)
    def test_split_and_freeze(self):
        with tempfile.TemporaryDirectory() as folder:
            s=team.setup(Path(folder))
            with s.db(True) as db:
                db.execute("INSERT INTO frames VALUES('a','f',?)",(bytes([1,2]),))
                db.execute("INSERT INTO flags VALUES('a','f',0,?)",(bytes([8,0]),))
                db.execute("INSERT INTO layers VALUES('a','f',4,'{}')")
                db.execute("INSERT INTO source_map VALUES('a','f','rec',136)")
                db.execute("UPDATE frames SET pack='b' WHERE id='f'")
                db.execute("INSERT INTO frozen SELECT pack,1,id,labels FROM frames")
                db.execute("UPDATE flags SET data=zeroblob(2) WHERE version=0")
                self.assertEqual(db.execute("SELECT data FROM flags WHERE pack='b' AND version=1").fetchone()[0],bytes([8,0]))
                self.assertEqual(db.execute("SELECT rev FROM frozen_layers WHERE pack='b' AND version=1").fetchone()[0],4)
                self.assertEqual(db.execute("SELECT idx FROM source_map WHERE pack='b'").fetchone()[0],136)

if __name__=='__main__':unittest.main()
