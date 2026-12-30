from array import array
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import stat
import struct
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from zipfile import ZipFile, ZipInfo

from cargo_studio.tasks import ConflictError, TaskError, TaskStore, read_xyzi


ROOT = Path(__file__).resolve().parents[1]
FRAME = "1787667961712473272"
PACKAGE = ROOT / "XAnyLabeling_独立计时样本"


def pcd_header(fields, size, kinds, encoding):
    return (f"# retained information\nVERSION .7\nFIELDS {fields}\nSIZE {size}\nTYPE {kinds}\n"
            f"WIDTH 2\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS 2\nDATA {encoding}\n").encode("ascii")


class TaskStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / "样本"
        (self.source / "points").mkdir(parents=True)
        (self.source / "labels").mkdir()
        (self.source / "classes.json").write_text(json.dumps({"version": 1, "segmentation": {"classes": [
            {"id": 0, "name": "未标注", "color": "#A0A0A0"},
            {"id": 1, "name": "矿石", "color": "#FFFFFF"},
            {"id": 5, "name": "自车", "color": "#BBBBBB"},
        ]}}), encoding="utf-8")
        self.store = TaskStore(self.base / "store")

    def cloud(self, name="first"):
        header = pcd_header("custom x z y", "1 4 4 4", "U F F F", "binary")
        body = struct.pack("<BfffBfff", 42, 1.5, 3, 2, 255, 4, 6, 5)
        path = self.source / "points" / (name + ".pcd")
        path.write_bytes(header + body)
        return path, body

    def test_task_folder_multiframe_and_camera_matching(self):
        first, _ = self.cloud()
        self.cloud("second")
        label_path = self.source / "labels" / "first.label"
        label_path.write_bytes(struct.pack("<II", (3 << 16) | 1, 5))
        for camera in ("forward", "forward_hd"):
            (self.source / camera).mkdir()
            (self.source / camera / "first.png").write_bytes(b"photo")
        task = self.store.import_package(self.source)
        self.assertEqual([frame.id for frame in task.frames], ["first", "second"])
        self.assertEqual([camera.name for camera in task.frames[0].cameras], ["forward", "forward_hd"])
        self.assertEqual(task.frames[1].cameras, ())
        self.assertEqual(self.store.load_draft(task.id, "first").labels.tolist(), [1, 5])
        self.assertEqual(self.store.load_draft(task.id, "second").labels.tolist(), [0, 0])
        self.assertNotEqual(task.frames[0].pcd_path, first)
        self.assertEqual(self.store.list_tasks(), (task,))

    def test_stale_revision_cannot_overwrite_atomic_draft(self):
        self.cloud()
        task = self.store.import_package(self.source)
        barrier = Barrier(2)

        def save(code):
            peer = TaskStore(self.store.root)
            draft = peer.load_draft(task.id, "first")
            barrier.wait(timeout=5)
            try:
                return peer.save_draft(task.id, "first", [code, code], expected_revision=draft.revision)
            except ConflictError:
                return None

        with ThreadPoolExecutor(2) as pool:
            drafts = [draft for draft in pool.map(save, (1, 5)) if draft]
        self.assertEqual(len(drafts), 1)
        reopened = TaskStore(self.store.root).load_draft(task.id, "first")
        self.assertEqual((reopened.revision, reopened.labels), (1, drafts[0].labels))
        with self.assertRaisesRegex(ConflictError, "已有更新"):
            self.store.export_pcd(task.id, "first", self.base / "stale.pcd", expected_revision=0)

    def test_candidate_state_is_versioned_and_cleared_atomically(self):
        self.cloud()
        task = self.store.import_package(self.source)
        self.assertIsNone(self.store.load_candidate_state(task.id, "first", 0))
        self.store.save_draft(task.id, "first", [0, 1], expected_revision=0, candidate_state=b"saved masks")
        reopened = TaskStore(self.store.root)
        self.assertEqual(reopened.load_candidate_state(task.id, "first", 1), b"saved masks")
        with self.assertRaises(ConflictError):
            reopened.save_draft(task.id, "first", [5, 5], expected_revision=0, candidate_state=b"stale")
        self.assertEqual(reopened.load_candidate_state(task.id, "first", 1), b"saved masks")
        reopened.save_draft(task.id, "first", [1, 1], expected_revision=1)
        with self.assertRaises(ConflictError):
            reopened.load_candidate_state(task.id, "first", 1)
        self.assertIsNone(reopened.load_candidate_state(task.id, "first", 2))

    def test_open_set_label_export_and_raw_binary_field_preservation(self):
        source, body = self.cloud()
        task = self.store.import_package(self.source)
        destination = self.base / "export.pcd"
        with self.assertRaisesRegex(TaskError, "未标注"):
            self.store.export_pcd(task.id, "first", destination, expected_revision=0)
        self.assertFalse(destination.exists())
        with self.assertRaisesRegex(TaskError, "超出任务配置"):
            self.store.save_draft(task.id, "first", [1, 7], expected_revision=0)
        with self.assertRaisesRegex(TaskError, "标签数量"):
            self.store.save_draft(task.id, "first", [1], expected_revision=0)
        source_before = source.read_bytes()
        self.store.save_draft(task.id, "first", [1, 5], expected_revision=0)
        self.store.export_pcd(task.id, "first", destination, expected_revision=1)
        header, exported = destination.read_bytes().split(b"DATA binary\n")
        self.assertIn(b"FIELDS custom x z y label_id", header)
        self.assertIn(b"# retained information", header)
        self.assertEqual(exported, body[:13] + b"\x01\x00" + body[13:] + b"\x05\x00")
        self.assertEqual(source.read_bytes(), source_before)
        with self.assertRaisesRegex(TaskError, "已存在"):
            self.store.export_pcd(task.id, "first", destination, expected_revision=1)

    def test_ascii_replaces_existing_label_in_original_column(self):
        file = self.source / "points" / "ascii.pcd"
        header = pcd_header("label_id z x y reflect", "2 4 4 4 8", "U F F F U", "ascii")
        file.write_bytes(header + b"1 3 -0.0 2 18446744073709551615\n5 6 4.125 5 3\n")
        task = self.store.import_package(self.source)
        self.assertEqual(self.store.load_draft(task.id, "ascii").labels.tolist(), [1, 5])
        self.store.save_draft(task.id, "ascii", [5, 1], expected_revision=0)
        dest = self.store.export_pcd(task.id, "ascii", self.base / "out.pcd", expected_revision=1)
        self.assertEqual(dest.read_bytes(), header + b"5 3 -0.0 2 18446744073709551615\n1 6 4.125 5 3\n")

    def test_lzf_field_major_round_trip(self):
        file = self.source / "points" / "compressed.pcd"
        header = pcd_header("x y z", "4 4 4", "F F F", "binary_compressed")
        planar = struct.pack("<ffffff", 1, 4, 2, 5, 3, 6)
        packed = bytes([len(planar) - 1]) + planar
        file.write_bytes(header + struct.pack("<II", len(packed), len(planar)) + packed)
        task = self.store.import_package(self.source)
        self.store.save_draft(task.id, "compressed", [5, 1], expected_revision=0)
        dest = self.store.export_pcd(task.id, "compressed", self.base / "out.pcd", expected_revision=1)
        self.assertEqual(dest.read_bytes().split(b"DATA binary\n")[1], struct.pack("<fffHfffH", 1, 2, 3, 5, 4, 5, 6, 1))

    def test_bad_zip_paths_and_zip_symlink_are_rejected(self):
        for unsafe in ("../escape.pcd", "C:/escape.pcd", "root/../../escape.pcd", "a\\escape.pcd"):
            path = self.base / "bad.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr(unsafe, "escape")
            with self.assertRaisesRegex(TaskError, "不安全的路径"):
                self.store.import_package(path)
        with ZipFile(path, "w") as archive:
            link = ZipInfo("points/link.pcd")
            link.create_system = 3
            link.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(link, "../../external")
        with self.assertRaisesRegex(TaskError, "常规文件"):
            self.store.import_package(path)
        self.assertFalse((self.base / "escape.pcd").exists())
        self.assertEqual(self.store.list_tasks(), ())
        self.assertEqual(tuple(self.store.packages.iterdir()), ())

    def test_mixed_and_nested_point_directories_are_rejected(self):
        source, _ = self.cloud()
        nested = source.parent / "session2"
        nested.mkdir()
        (nested / "hidden.pcd").write_bytes(source.read_bytes())
        with self.assertRaisesRegex(TaskError, "多会话"):
            self.store.import_package(self.source)
        (nested / "hidden.pcd").unlink()
        (self.source / "other.pcd").write_bytes(source.read_bytes())
        with self.assertRaisesRegex(TaskError, "统一放在"):
            self.store.import_package(self.source)

    @unittest.skipUnless(PACKAGE.with_suffix(".zip").is_file(), "真实任务包未放在工作区")
    def test_real_dual_camera_zip_and_bit_exact_export(self):
        task = self.store.import_package(PACKAGE.with_suffix(".zip"))
        frame, = task.frames
        self.assertEqual((frame.id, frame.point_count), (FRAME, 108144))
        self.assertEqual([item.id for item in task.classes], list(range(7)))
        self.assertEqual([camera.name for camera in frame.cameras], ["forward", "forward_hd"])
        self.assertTrue(all(camera.calibration_path and camera.calibration_path.stat().st_size > 0 for camera in frame.cameras))
        self.assertFalse(any(self.store.load_draft(task.id, FRAME).labels))
        reference = ROOT / "pointcloud_pilot" / "手工复核资料" / (FRAME + ".historical.label")
        if reference.is_file():
            labels = array("H", (point[0] for point in struct.iter_unpack("<I", reference.read_bytes())))
        else:
            labels = array("H", [1]) * frame.point_count
        draft = self.store.save_draft(task.id, FRAME, labels, expected_revision=0)
        self.assertEqual(draft.labels, labels)
        out = self.store.export_pcd(task.id, FRAME, self.base / "real.pcd", expected_revision=1)
        _, body = frame.pcd_path.read_bytes().split(b"DATA binary\n")
        _, result = out.read_bytes().split(b"DATA binary\n")
        for index, label in enumerate(labels):
            self.assertEqual(result[index * 18:(index + 1) * 18], body[index * 16:(index + 1) * 16] + struct.pack("<H", label))
        try:
            import numpy as np
        except ImportError:
            return
        points = read_xyzi(frame)
        self.assertEqual(points.dtype, np.dtype("float32"))
        self.assertEqual(points.tobytes(), body)


if __name__ == "__main__":
    unittest.main()
