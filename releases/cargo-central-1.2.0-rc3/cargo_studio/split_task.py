"""Write one standard X-AnyLabeling task ZIP per source frame."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

from .tasks import TaskError


def write_frame_package(task, frame, labels, destination, metadata=None):
    """Write one standard task archive with the source PCD and a 32-bit sidecar."""
    classes = {"version": 1, "segmentation": {"classes": [asdict(item) for item in task.classes]}}
    packed = bytearray(4 * len(labels))
    for index, value in enumerate(labels):
        struct.pack_into("<I", packed, 4 * index, value)
    with ZipFile(destination, "x", compression=ZIP_STORED) as archive:
        archive.writestr("classes.json", json.dumps(classes, ensure_ascii=False))
        archive.write(frame.pcd_path, f"points/{frame.id}.pcd")
        archive.writestr(f"labels/{frame.id}.label", packed)
        if metadata:
            archive.writestr("submission.json", json.dumps(metadata, ensure_ascii=False))
        for camera in frame.cameras:
            archive.write(camera.image_path, f"{camera.name}/{frame.id}{camera.image_path.suffix.lower()}")
            if camera.calibration_path:
                archive.write(camera.calibration_path, f"{camera.name}/calibration.json")


def split_packages(store, task_id, destination, progress=None) -> tuple[Path, ...]:
    """Save distinct, importable child ZIPs while preserving existing files."""
    task = store.get_task(task_id)
    destination = Path(destination)
    if not destination.is_dir():
        raise TaskError("请选择已存在的拆分输出目录。")
    outputs = tuple(destination / (frame.id + ".zip") for frame in task.frames)
    existing = next((path for path in outputs if os.path.lexists(path)), None)
    if existing is not None:
        raise TaskError(f"输出已存在，请选择空目录或移走同名文件：{existing.name}")

    try:
        with TemporaryDirectory(prefix=".cargo-split-", dir=destination) as directory:
            staged = tuple(Path(directory) / output.name for output in outputs)
            for index, (frame, path) in enumerate(zip(task.frames, staged, strict=True)):
                if progress is not None and not progress(index, len(outputs)):
                    return ()
                labels = store.load_draft(task_id, frame.id).labels
                write_frame_package(task, frame, labels, path)
            if progress is not None and not progress(len(outputs), len(outputs)):
                return ()
            linked = []
            try:
                for source, output in zip(staged, outputs, strict=True):
                    os.link(source, output)
                    linked.append((source, output))
            except BaseException:
                for source, output in linked:
                    if output.exists() and output.samefile(source):
                        output.unlink()
                raise
    except FileExistsError as error:
        raise TaskError("拆分输出的同名文件已存在，请换一个目录。") from error
    except OSError as error:
        raise TaskError(f"拆分任务包失败：{error}") from error
    return outputs


def open_split(window):
    """Show the split export dialog from the workbench's Task menu."""
    from PyQt6 import QtCore as C, QtWidgets as W

    if window.task is None:
        window.show_status("请先打开一个任务。")
        return
    if window.job:
        window.show_status("请先取消推理或等待结果再拆分。")
        return
    if not window.save():
        return
    target = W.QFileDialog.getExistingDirectory(window, "选择逐帧子包输出目录")
    if not target:
        return

    task_id = window.task.id
    dialog = W.QProgressDialog("正在导出逐帧 ZIP…", "取消", 0, len(window.task.frames), window)
    dialog.setWindowTitle("拆分任务包")
    dialog.setWindowModality(C.Qt.WindowModality.WindowModal)
    dialog.setMinimumDuration(0)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)

    def progress(index, total):
        dialog.setLabelText(f"正在导出逐帧 ZIP，已准备 {index} / {total} 帧")
        dialog.setValue(index)
        W.QApplication.processEvents()
        return not dialog.wasCanceled()

    try:
        outputs = split_packages(window.store, task_id, target, progress)
    except TaskError as error:
        window.notify_error("拆分任务包失败", error)
    else:
        window.show_status(f"已导出 {len(outputs)} 个可重新导入的子包。" if outputs else "已取消拆分。")
    finally:
        dialog.close()
