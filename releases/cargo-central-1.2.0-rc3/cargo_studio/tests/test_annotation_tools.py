import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from cargo_studio.calibration_edit import make_variant
from cargo_studio.delivery import write_review_package
from cargo_studio.reference_masks import read
from cargo_studio.tasks import TaskStore

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT/'pointcloud_pilot/dec02_pairing/历史真值样本'


@unittest.skipUnless(SAMPLE.is_dir(), '工作区未提供已配对的真实样本')
class AnnotationTools(unittest.TestCase):
    def test_current_view_rejects_other_camera(self):
        frame = '1787629086187803934'
        path = ROOT/'舱内图像分割1144'/(frame+'_forward.json')
        masks = read(path,frame,'forward',(3840,2160),1)
        self.assertIn(1,masks)
        self.assertTrue(masks[1].any())
        with self.assertRaisesRegex(ValueError,'机位'):
            read(path,frame,'forward_hd',(3840,2160),1)

    def test_calibration_variant_and_delivery(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = TaskStore(root/'任务')
            task = store.import_package(SAMPLE)
            frame = task.frames[0]
            cam = frame.cameras[0]
            initial = cam.calibration_path.read_bytes()
            config = json.loads(initial)
            config['camera_matrix'][0][2] += 8
            variant = make_variant(store,task,frame,cam.name,json.dumps(config),0)
            self.assertNotEqual(task.id,variant.id)
            self.assertEqual(cam.calibration_path.read_bytes(),initial)
            self.assertEqual(json.loads(variant.frames[0].cameras[0].calibration_path.read_bytes()),config)
            self.assertEqual(store.load_draft(task.id,frame.id).labels,store.load_draft(variant.id,frame.id).labels)
            pcd = store.export_pcd(task.id,frame.id,root/'输出.pcd',expected_revision=0)
            target = root/'交付包.zip'
            meta = dict(status='approved',task=task.name,frame=frame.id,updated=100,id='test',revision=1,
                        owner='标注员',events=[dict(actor='审核员',action='approve')])
            write_review_package(pcd,target,meta)
            with ZipFile(target) as result:
                report = json.loads(result.read('manifest.json'))
                self.assertEqual(sum(report['class_counts'].values()),97043)
                self.assertEqual(report['reviewer'],'审核员')
                self.assertEqual(hashlib.sha256(result.read(report['file'])).hexdigest(),report['sha256'])
            with self.assertRaises(FileExistsError):
                write_review_package(pcd,target,meta)
