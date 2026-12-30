import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest

from cargo_studio.split_task import split_packages
from cargo_studio.tasks import TaskError, TaskStore
from cargo_studio.test_tasks import pcd_header


class SplitTests(unittest.TestCase):
    def test_two_files_reimport_with_latest_labels_and_no_overwrite(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            clouds = source / "points"
            labels = source / "labels"
            clouds.mkdir(parents=True)
            labels.mkdir()
            (source / "classes.json").write_text(json.dumps({"version": 1, "segmentation": {"classes": [
                {"id": 0, "name": "未标注", "color": "#FFDD00"}, {"id": 1, "name": "矿石", "color": "#FFF100"},
            ]}}), encoding="utf-8")
            names = ("frame_01", "frame_02")
            for index, name in enumerate(names):
                header = pcd_header("x y z", "4 4 4", "F F F", "binary")
                (clouds / f"{name}.pcd").write_bytes(header + struct.pack("<ffffff", index, 2, 3, 4, 5, 6))
                (labels / f"{name}.label").write_bytes(struct.pack("<II", 0, 1))
            settings = {
                "schema_version": 1, "image_size": [1, 1], "camera_model": "pinhole",
                "camera_matrix": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                "T_pointcloud_to_camera": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
                "distortion_model": "none", "distortion_coefficients": [],
            }
            for camera in ("forward", "forward_hd"):
                (source / camera).mkdir()
                (source / f"{camera}_rectified.json").write_text(json.dumps(settings), encoding="utf-8")
                for name in names:
                    (source / camera / f"{name}.png").write_bytes((camera + name).encode())
            store = TaskStore(root / "workbench")
            task = store.import_package(source)
            store.save_draft(task.id, names[0], [1, 1], expected_revision=0)
            out = root / "output"
            out.mkdir()
            collision = out / f"{names[1]}.zip"
            collision.write_bytes(b"existing content")
            with self.assertRaisesRegex(TaskError, "已存在"):
                split_packages(store, task.id, out)
            self.assertEqual(collision.read_bytes(), b"existing content")
            self.assertEqual(len(tuple(out.iterdir())), 1)
            collision.unlink()
            self.assertEqual(split_packages(store, task.id, out, lambda index, total: index == 0), ())
            self.assertFalse(tuple(out.iterdir()))
            exported = split_packages(store, task.id, out)
            self.assertEqual(tuple(path.stem for path in exported), names)
            for name, path, expected in zip(names, exported, ([1, 1], [0, 1]), strict=True):
                child = store.import_package(path)
                frame, = child.frames
                self.assertEqual(frame.pcd_path.read_bytes(), (clouds / f"{name}.pcd").read_bytes())
                self.assertEqual(store.load_draft(child.id, frame.id).labels.tolist(), expected)
                self.assertEqual(tuple(camera.name for camera in frame.cameras), ("forward", "forward_hd"))
                for camera in frame.cameras:
                    self.assertEqual(camera.image_path.read_bytes(), (camera.name + name).encode())
                    self.assertEqual(json.loads(camera.calibration_path.read_bytes()), settings)


if __name__ == "__main__":
    unittest.main()
