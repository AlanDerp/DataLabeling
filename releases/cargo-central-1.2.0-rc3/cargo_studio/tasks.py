"""Import X-AnyLabeling tasks and persist edits to original point indices."""

from __future__ import annotations

from array import array
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
import json
import math
import operator
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import stat
import struct
import sys
import tempfile
from typing import TYPE_CHECKING
from uuid import uuid4
from zipfile import BadZipFile, ZipFile
import zlib

if TYPE_CHECKING:
    import numpy as np


_MAX_PACKAGE_FILES = 20_000
_MAX_PACKAGE_BYTES = 8 * 1024**3
_MAX_CANDIDATE_BYTES = 64 * 1024**2
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp"}
_FIELD_TYPES = {
    ("F", 4): "f", ("F", 8): "d",
    ("I", 1): "b", ("I", 2): "h", ("I", 4): "i", ("I", 8): "q",
    ("U", 1): "B", ("U", 2): "H", ("U", 4): "I", ("U", 8): "Q",
}


class TaskError(ValueError):
    """The package or requested operation is invalid."""


class ConflictError(TaskError):
    """The frame has been saved after the caller loaded it."""


@dataclass(frozen=True)
class ClassDefinition:
    id: int
    name: str
    color: str


@dataclass(frozen=True)
class Camera:
    name: str
    image_path: Path
    calibration_path: Path | None


@dataclass(frozen=True)
class Frame:
    id: str
    pcd_path: Path
    point_count: int
    cameras: tuple[Camera, ...]
    initial_labels_path: Path | None


@dataclass(frozen=True)
class TaskPackage:
    id: str
    name: str
    classes: tuple[ClassDefinition, ...]
    frames: tuple[Frame, ...]


@dataclass(frozen=True)
class Draft:
    labels: array
    revision: int


@dataclass(frozen=True)
class _Field:
    name: str
    size: int
    kind: str
    count: int
    offset: int


@dataclass(frozen=True)
class _PCD:
    header: tuple[bytes, ...]
    fields: tuple[_Field, ...]
    count: int
    stride: int
    encoding: str


def _read_header(stream) -> _PCD:
    lines = []
    keywords = {}
    for _ in range(128):
        line = stream.readline(16_385)
        if not line or len(line) > 16_384:
            break
        lines.append(line)
        parts = line.split(b"#", 1)[0].decode("ascii").split()
        if not parts:
            continue
        key, *values = parts
        key = key.upper()
        if key in keywords:
            raise TaskError(f"PCD 文件头重复定义 {key}。")
        keywords[key] = values
        if key == "DATA":
            break
    else:
        raise TaskError("PCD 文件头过长。")

    try:
        fields = keywords.get("FIELDS", keywords.get("COLUMNS"))
        if not fields:
            raise ValueError
        sizes = [int(value) for value in keywords["SIZE"]]
        kinds = keywords["TYPE"]
        counts = [int(value) for value in keywords.get("COUNT", ["1"] * len(fields))]
        width, = map(int, keywords["WIDTH"])
        height, = map(int, keywords.get("HEIGHT", ["1"]))
        count, = map(int, keywords.get("POINTS", [str(width * height)]))
        encoding, = keywords["DATA"]
        if width < 1 or height < 1 or count != width * height:
            raise ValueError
        names = {name for name in fields if name != "_"}
        if len(names) != sum(name != "_" for name in fields):
            raise ValueError
        if not {"x", "y", "z"} <= names or encoding not in {"ascii", "binary", "binary_compressed"}:
            raise ValueError
        parsed = []
        offset = 0
        for name, size, kind, components in zip(fields, sizes, kinds, counts, strict=True):
            if (kind, size) not in _FIELD_TYPES or components < 1:
                raise ValueError
            if name in {"x", "y", "z", "intensity", "label_id"} and components != 1:
                raise ValueError
            parsed.append(_Field(name, size, kind, components, offset))
            offset += size * components
        if count * offset > _MAX_PACKAGE_BYTES:
            raise TaskError("PCD 解码大小超出任务包限制。")
        return _PCD(tuple(lines), tuple(parsed), count, offset, encoding)
    except (ValueError, KeyError) as error:
        if isinstance(error, TaskError):
            raise
        raise TaskError("PCD 文件头无效，或缺少可用的 XYZ 字段。") from error


def _pcd_layout(path: Path) -> _PCD:
    try:
        with path.open("rb") as stream:
            layout = _read_header(stream)
            remaining = path.stat().st_size - stream.tell()
            if layout.encoding == "binary" and remaining != layout.count * layout.stride:
                raise TaskError("二进制 PCD 数据长度与点数不符。")
            if layout.encoding == "binary_compressed":
                _compressed_sizes(stream, layout, remaining)
            if layout.encoding == "ascii":
                _ascii_rows(stream, layout)
            return layout
    except (OSError, UnicodeError, TaskError) as error:
        raise TaskError(f"无法读取 {path.name}：{error}") from error


def _compressed_sizes(stream, layout: _PCD, remaining: int) -> tuple[int, int]:
    sizes = stream.read(8)
    if len(sizes) == 8:
        compressed, raw = struct.unpack("<II", sizes)
        expected = layout.count * sum(f.size * f.count for f in layout.fields if f.name != "_")
        if compressed and compressed == remaining - 8 and raw == expected:
            return compressed, raw
    raise TaskError("压缩 PCD 数据长度与字段定义不符。")


def _lzf_decode(source: bytes, size: int) -> bytes:
    decoded = bytearray(size)
    i = written = 0
    try:
        while i < len(source):
            control = source[i]
            i += 1
            if control < 32:
                length = control + 1
                if i + length > len(source) or written + length > size:
                    raise ValueError
                decoded[written:written + length] = source[i:i + length]
                i += length
                written += length
                continue
            length = control >> 5
            if length == 7:
                length += source[i]
                i += 1
            length += 2
            start = written - ((control & 31) << 8) - source[i] - 1
            i += 1
            if start < 0 or written + length > size:
                raise ValueError
            for j in range(length):
                decoded[written + j] = decoded[start + j]
            written += length
        if written != size:
            raise ValueError
    except (IndexError, ValueError) as error:
        raise TaskError("压缩 PCD 的 LZF 数据损坏。") from error
    return bytes(decoded)


def _ascii_rows(stream, layout: _PCD) -> list[list[bytes]]:
    width = sum(field.count for field in layout.fields)
    result = []
    for line in stream:
        tokens = line.split(b"#", 1)[0].split()
        if not tokens:
            continue
        if len(tokens) != width:
            raise TaskError("ASCII PCD 的数据列数与文件头不符。")
        result.append(tokens)
        if len(result) > layout.count:
            break
    if len(result) != layout.count:
        raise TaskError("ASCII PCD 的数据行数与点数不符。")
    return result


def _read_cloud(path: Path):
    try:
        with path.open("rb") as stream:
            layout = _read_header(stream)
            if layout.encoding == "ascii":
                return layout, _ascii_rows(stream, layout)
            if layout.encoding == "binary":
                data = stream.read()
                if len(data) != layout.count * layout.stride:
                    raise TaskError("二进制 PCD 数据长度与点数不符。")
                return layout, data
            compressed, raw = _compressed_sizes(stream, layout, path.stat().st_size - stream.tell())
            return layout, _lzf_decode(stream.read(compressed), raw)
    except (OSError, UnicodeError, TaskError) as error:
        raise TaskError(f"无法读取 {path.name}：{error}") from error


def _column(layout: _PCD, data, name: str):
    column = offset = 0
    for field in layout.fields:
        if field.name == name:
            if layout.encoding == "ascii":
                convert = float if field.kind == "F" else int
                try:
                    return [convert(row[column]) for row in data]
                except ValueError as error:
                    raise TaskError(f"PCD 的 {name} 列包含无效数值。") from error
            unpack = struct.Struct("<" + _FIELD_TYPES[field.kind, field.size]).unpack_from
            if layout.encoding == "binary":
                return [unpack(data, field.offset + index * layout.stride)[0] for index in range(layout.count)]
            return [unpack(data, offset + index * field.size)[0] for index in range(layout.count)]
        column += field.count
        if field.name != "_":
            offset += field.size * field.count * layout.count
    return None


def read_xyzi(frame: Frame) -> np.ndarray:
    """Return float32 XYZI in file order, with zero if intensity is absent."""
    import numpy as np

    layout, data = _read_cloud(frame.pcd_path)
    if layout.count != frame.point_count:
        raise TaskError("源 PCD 点数已变更，请重新导入任务。")
    points = np.zeros((layout.count, 4), dtype=np.float32)
    for index, name in enumerate(("x", "y", "z", "intensity")):
        values = _column(layout, data, name)
        if values is not None:
            points[:, index] = values
    if not np.isfinite(points[:, :3]).all():
        raise TaskError("源 PCD 含有无效 XYZ 坐标，请保留原点序并检查文件。")
    return points


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise TaskError(f"无法读取 JSON 文件 {path.name}：{error}") from error


# Retain project-specific palettes. Recognize the original seven-class preset as a whole.
_LEGACY_PALETTES = (
    ('#808080', '#E8A640', '#708CC4', '#55BA80', '#EC5555', '#29C9D5', '#955CAA'),
    ('#8693A0', '#FF8700', '#397BFF', '#8AE600', '#FF3838', '#00DBFF', '#BF40FF'),
)


@lru_cache(maxsize=1)
def _standard_classes():
    entries = _json(Path(__file__).with_name('classes.json'))['segmentation']['classes']
    return tuple(ClassDefinition(item['id'], item['name'], item['color']) for item in entries)


def _read_classes(path: Path) -> tuple[ClassDefinition, ...]:
    try:
        doc = _json(path)
        if doc["version"] != 1:
            raise ValueError
        entries = doc["segmentation"]["classes"]
        classes = tuple(ClassDefinition(item["id"], item["name"], item["color"]) for item in entries)
        ids = {item.id for item in classes}
        if len(ids) != len(classes) or 0 not in ids or len(ids) < 2:
            raise ValueError
        for item in classes:
            if type(item.id) is not int or not 0 <= item.id <= 65535:
                raise ValueError
            if not isinstance(item.name, str) or not item.name.strip():
                raise ValueError
            if not re.fullmatch(r"#[0-9A-Fa-f]{6}", item.color):
                raise ValueError
        classes = tuple(sorted(classes, key=lambda item: item.id))
        if tuple(c.color.upper() for c in classes) in _LEGACY_PALETTES:
            preset = _standard_classes()
            if [(c.id, c.name) for c in classes] == [(c.id, c.name) for c in preset]:
                return preset
        return classes
    except (KeyError, TypeError, ValueError) as error:
        raise TaskError("classes.json 必须是版本 1 的分割类别配置，包含未标注类别 0 和有效的唯一类别 ID。") from error


def _valid_path_parts(name: str) -> tuple[str, ...]:
    raw_parts = name.rstrip("/").split("/")
    windows_devices = {"CON", "PRN", "AUX", "NUL", *(f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10))}
    if "\\" in name or any(
        part in ("", ".", "..") or any(ord(char) < 32 or char in ':<>"|?*' for char in part)
        or part.rstrip(". ") != part or part.split(".", 1)[0].upper() in windows_devices
        for part in raw_parts
    ):
        raise TaskError(f"任务包包含不安全的路径：{name}")
    return PurePosixPath(name).parts


def _extract_zip(source: Path, target: Path):
    with ZipFile(source) as archive:
        seen = set()
        members = archive.infolist()
        if len(members) > _MAX_PACKAGE_FILES or sum(member.file_size for member in members) > _MAX_PACKAGE_BYTES:
            raise TaskError("ZIP 文件数量或展开大小超出任务包限制。")
        for member in members:
            parts = _valid_path_parts(member.orig_filename)
            if member.flag_bits & 1:
                raise TaskError("任务包 ZIP 不能使用密码加密。")
            kind = stat.S_IFMT(member.external_attr >> 16)
            if kind not in (0, stat.S_IFDIR, stat.S_IFREG):
                raise TaskError("任务包 ZIP 仅允许常规文件与目录。")
            key = tuple(part.casefold() for part in parts)
            if key in seen:
                raise TaskError(f"ZIP 中有重名条目：{member.filename}")
            seen.add(key)
            destination = target.joinpath(*parts)
            if member.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as src, destination.open("xb") as out:
                    shutil.copyfileobj(src, out)


def _copy_package(source: Path, target: Path):
    size = entries = 0
    def raise_walk_error(error):
        raise error

    for current, dirs, files in os.walk(source, onerror=raise_walk_error, followlinks=False):
        folder = Path(current)
        for name in dirs + files:
            src = folder / name
            info = src.lstat()
            entries += 1
            if entries > _MAX_PACKAGE_FILES:
                raise TaskError("任务包文件数量超出限制。")
            parts = _valid_path_parts(src.relative_to(source).as_posix())
            dst = target.joinpath(*parts)
            if stat.S_ISDIR(info.st_mode):
                dst.mkdir()
            elif stat.S_ISREG(info.st_mode):
                size += info.st_size
                if size > _MAX_PACKAGE_BYTES:
                    raise TaskError("任务包文件总大小超出限制。")
                shutil.copyfile(src, dst)
            else:
                raise TaskError(f"任务包仅允许常规文件和目录：{name}")


def _matching_files(folder: Path, suffixes: set[str]) -> dict[str, Path]:
    if not folder.is_dir():
        return {}
    result = {}
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix.lower() in suffixes:
            if path.stem.casefold() in result:
                raise TaskError(f"目录 {folder.name} 中同一帧存在多份文件：{path.stem}")
            result[path.stem.casefold()] = path
    return result


def _choose_payload(staged: Path) -> Path:
    bases = [path.parent for path in staged.rglob("classes.json") if path.is_file()]
    if len(bases) != 1:
        raise TaskError("请选择一个 X-AnyLabeling 任务包，其中需要且只能有一个 classes.json。原始采集总包请先按任务整理。")
    return bases[0]


def _camera_inputs(base: Path):
    preferred = ("forward", "forward_hd")
    extras = sorted(path.name for path in base.iterdir() if path.is_dir() and re.fullmatch(r"image_\d+", path.name))
    for name in (*preferred, *extras):
        folder = base / name
        photos = _matching_files(folder, _IMAGE_SUFFIXES)
        if not photos:
            continue
        candidates = [base / f"{name}_rectified.json", base / f"{name}_provisional.json", base / f"{name}.json",
                      folder / "calibration.json", base / "calibration" / f"{name}.json"]
        if name == "image_02":
            candidates.append(base / "calibration.json")
        calibration = next((path for path in candidates if path.is_file()), None)
        if calibration:
            _check_calibration(calibration)
        yield name, photos, calibration


def _check_calibration(path: Path):
    data = _json(path)
    try:
        if data["camera_model"] != "pinhole" or data["schema_version"] != 1:
            raise ValueError
        image_size = data["image_size"]
        if len(image_size) != 2 or any(type(value) is not int or value < 1 for value in image_size):
            raise ValueError
        for key, side in (("camera_matrix", 3), ("T_pointcloud_to_camera", 4)):
            matrix = data[key]
            if len(matrix) != side or any(len(row) != side or not all(math.isfinite(value) for value in row) for row in matrix):
                raise ValueError
        distortion = {"none": 0, "opencv5": 5}[data["distortion_model"]]
        coefficients = data["distortion_coefficients"]
        if len(coefficients) != distortion or not all(math.isfinite(value) for value in coefficients):
            raise ValueError
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise TaskError(f"相机标定 {path.name} 的尺寸、矩阵或畸变参数不符合 X-AnyLabeling 格式。") from error


def _manifest(wrapper: Path, path: Path, name: str, required_ids=None) -> dict:
    base = _choose_payload(path)
    classes_path = base / "classes.json"
    ids = {item.id for item in _read_classes(classes_path)}
    if required_ids is not None and ids != set(required_ids):
        raise TaskError("此舱内任务须包含 0（未标注）和 1 至 6 六个业务类别。")
    relative = lambda asset: asset.relative_to(wrapper).as_posix() if asset else None
    cloud_folders = (base / "points", base / "velodyne")
    for folder in cloud_folders:
        if any(path.suffix.lower() == ".pcd" and path.is_file() and path.parent != folder for path in folder.rglob("*")):
            raise TaskError(f"{folder.name} 只接受平铺的逐帧 PCD，请先按任务整理多会话目录。")
    populated = [matches for folder in (*cloud_folders, base) if (matches := _matching_files(folder, {".pcd"}))]
    if len(populated) != 1:
        raise TaskError("请将同一任务的 PCD 统一放在 points、velodyne 或任务根目录中的一处。")
    clouds, = populated
    labels = _matching_files(base / "labels", {".label"})
    camera_inputs = tuple(_camera_inputs(base))
    frames = []
    for stem, cloud in clouds.items():
        layout = _pcd_layout(cloud)
        label = labels.get(stem)
        if label is None and (sidecar := cloud.with_suffix(".label")).is_file():
            label = sidecar
        cameras = [dict(name=camera, image=relative(images[stem]), calibration=relative(calibration))
                   for camera, images, calibration in camera_inputs if stem in images]
        _initial_labels(cloud, layout.count, label, ids, layout)
        frames.append(dict(id=cloud.stem, pcd=relative(cloud), points=layout.count, initial=relative(label), cameras=cameras))
    return dict(name=name, classes=relative(classes_path), frames=frames)


def _decode_labels(raw: bytes, count: int, packed: bool = False) -> array:
    unit = 4 if packed else 2
    if len(raw) != count * unit:
        raise TaskError(f"标签文件长度与原始 PCD 的 {count} 个点不符。")
    labels = array("H")
    if packed:
        labels.extend(code & 65535 for (code,) in struct.iter_unpack("<I", raw))
    else:
        labels.frombytes(raw)
        if sys.byteorder != "little":
            labels.byteswap()
    return labels


def _encode_labels(labels: array) -> bytes:
    if sys.byteorder != "little":
        labels = labels[:]
        labels.byteswap()
    return labels.tobytes()


def _verify_labels(labels, count: int, valid: set[int]) -> array:
    result = array("H")
    try:
        for index, code in enumerate(labels):
            if index >= count:
                raise TaskError(f"标签数量与原始 PCD 的 {count} 个点不符。")
            value = operator.index(code)
            if value not in valid:
                raise TaskError(f"原始点索引 {index} 的类别 {value} 超出任务配置。")
            result.append(value)
    except (OverflowError, TypeError) as error:
        raise TaskError("逐点标签必须为整数序列。") from error
    if len(result) != count:
        raise TaskError(f"标签数量与原始 PCD 的 {count} 个点不符。")
    return result


def _initial_labels(pcd: Path, count: int, label: Path | None, ids: set[int], layout: _PCD | None = None) -> array:
    if label is not None:
        try:
            if label.stat().st_size != count * 4:
                raise TaskError(f"标签文件长度与原始 PCD 的 {count} 个点不符。")
            decoded = _decode_labels(label.read_bytes(), count, packed=True)
            return _verify_labels(decoded, count, ids)
        except (OSError, TaskError) as error:
            raise TaskError(f"无法读取初始标签 {label.name}：{error}") from error
    layout = layout or _pcd_layout(pcd)
    if any(field.name == "label_id" for field in layout.fields):
        layout, data = _read_cloud(pcd)
        embedded = _column(layout, data, "label_id")
        return _verify_labels(embedded, count, ids)
    return array("H", [0]) * count


def _header_for_export(layout: _PCD, append: bool) -> bytes:
    suffixes = {b"FIELDS": b"label_id", b"COLUMNS": b"label_id", b"SIZE": b"2", b"TYPE": b"U", b"COUNT": b"1"}
    output = []
    has_count = any(line.lstrip().upper().startswith((b"COUNT ", b"COUNT\t")) for line in layout.header)
    for line in layout.header:
        body, delimiter, comment = line.rstrip(b"\r\n").partition(b"#")
        tokens = body.split()
        key = tokens[0].upper() if tokens else None
        ending = b"\r\n" if line.endswith(b"\r\n") else b"\n"
        tail = b" " + delimiter + comment if delimiter else b""
        if append and key in suffixes:
            output.append(body.rstrip() + b" " + suffixes[key] + tail + ending)
            if key == b"TYPE" and not has_count:
                output.append(b"COUNT " + b" ".join([b"1"] * (len(layout.fields) + 1)) + ending)
        elif key == b"DATA" and layout.encoding == "binary_compressed":
            output.append(b"DATA binary" + tail + ending)
        elif key == b"DATA" and not line.endswith(b"\n"):
            output.append(line + ending)
        else:
            output.append(line)
    return b"".join(output)


def _write_cloud(stream, layout: _PCD, data, labels: array):
    field = next((field for field in layout.fields if field.name == "label_id"), None)
    if field is not None and (field.kind, field.size) != ("U", 2):
        raise TaskError("源 PCD 的 label_id 必须是 uint16，才能保留原字段格式。")
    stream.write(_header_for_export(layout, append=field is None))
    if layout.encoding == "ascii":
        index = sum(item.count for item in layout.fields if field is not None and item.offset < field.offset)
        for tokens, value in zip(data, labels, strict=True):
            encoded = str(value).encode("ascii")
            if field is None:
                tokens.append(encoded)
            else:
                tokens[index] = encoded
            stream.write(b" ".join(tokens) + b"\n")
        return

    stride = layout.stride + (2 if field is None else 0)
    label_offset = field.offset if field is not None else layout.stride
    target = bytearray(layout.count * stride)
    if layout.encoding == "binary":
        if stride == layout.stride:
            target[:] = data
        else:
            for index in range(layout.count):
                source = index * layout.stride
                output = index * stride
                target[output:output + layout.stride] = data[source:source + layout.stride]
    else:
        plane = 0
        for item in layout.fields:
            if item.name == "_":
                continue
            width = item.size * item.count
            for index in range(layout.count):
                source = plane + index * width
                output = index * stride + item.offset
                target[output:output + width] = data[source:source + width]
            plane += width * layout.count
    for index, value in enumerate(labels):
        struct.pack_into("<H", target, index * stride + label_offset, value)
    stream.write(target)


class TaskStore:
    """A local durable task store. The original import files remain untouched."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.packages = self.root / "tasks"
        self.database = self.root / "drafts.sqlite3"
        try:
            self.packages.mkdir(parents=True, exist_ok=True)
            with self._transaction() as connection:
                connection.execute("""CREATE TABLE IF NOT EXISTS draft (
                    task TEXT NOT NULL, frame TEXT NOT NULL, revision INTEGER NOT NULL,
                    labels BLOB NOT NULL, PRIMARY KEY(task, frame))""")
                connection.execute("""CREATE TABLE IF NOT EXISTS candidate_state (
                    task TEXT NOT NULL, frame TEXT NOT NULL, payload BLOB NOT NULL,
                    PRIMARY KEY(task, frame))""")
        except OSError as error:
            raise TaskError(f"无法建立任务存储：{error}") from error

    @contextmanager
    def _transaction(self, write: bool = False):
        connection = None
        try:
            connection = sqlite3.connect(self.database, timeout=10)
            if write:
                connection.execute("BEGIN IMMEDIATE")
            with connection:
                yield connection
        except sqlite3.Error as error:
            raise TaskError(f"草稿数据库操作失败：{error}") from error
        finally:
            if connection is not None:
                connection.close()

    def import_package(self, source: str | Path, *, required_ids=None) -> TaskPackage:
        source = Path(source).expanduser().absolute()
        package_id = uuid4().hex
        if not source.exists() or source.is_symlink():
            raise TaskError("请选择存在的任务文件夹或 ZIP 文件。")
        if source.is_dir() and self.root.is_relative_to(source.resolve()):
            raise TaskError("不能导入包含工作台任务存储的目录。")
        try:
            with tempfile.TemporaryDirectory(prefix=".import-", dir=self.packages) as temp:
                wrapper = Path(temp) / package_id
                payload = wrapper / "payload"
                payload.mkdir(parents=True)
                if source.is_dir():
                    _copy_package(source, payload)
                elif source.is_file() and source.suffix.lower() == ".zip":
                    _extract_zip(source, payload)
                else:
                    raise TaskError("请选择任务文件夹或扩展名为 .zip 的文件。")
                name = source.stem if source.is_file() else source.name
                doc = _manifest(wrapper, payload, name, required_ids)
                (wrapper / "manifest.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
                os.replace(wrapper, self.packages / package_id)
        except (BadZipFile, EOFError, NotImplementedError, OSError, RuntimeError, ValueError, zlib.error) as error:
            if isinstance(error, TaskError):
                raise
            raise TaskError(f"无法导入任务包 {source.name}：{error}") from error
        return self.get_task(package_id)

    def get_task(self, task_id: str) -> TaskPackage:
        if not isinstance(task_id, str) or not re.fullmatch(r"[0-9a-f]{32}", task_id):
            raise TaskError("任务编号无效。")
        base = self.packages / task_id
        manifest = base / "manifest.json"
        if not manifest.is_file():
            raise TaskError("找不到指定任务。")
        doc = _json(manifest)
        def asset(value):
            return base.joinpath(*_valid_path_parts(value)) if value else None
        try:
            frames = tuple(Frame(frame["id"], asset(frame["pcd"]), frame["points"],
                                 tuple(Camera(item["name"], asset(item["image"]), asset(item["calibration"])) for item in frame["cameras"]),
                                 asset(frame["initial"])) for frame in doc["frames"])
            return TaskPackage(task_id, doc["name"], _read_classes(asset(doc["classes"])), frames)
        except (KeyError, TypeError) as error:
            raise TaskError("任务清单损坏，请重新导入。") from error

    def list_tasks(self) -> tuple[TaskPackage, ...]:
        return tuple(self.get_task(path.name) for path in sorted(self.packages.iterdir())
                     if re.fullmatch(r"[0-9a-f]{32}", path.name) and (path / "manifest.json").is_file())

    def _find_frame(self, task_id, frame_id) -> tuple[Frame, set[int]]:
        task = self.get_task(task_id)
        frame = next((candidate for candidate in task.frames if candidate.id == frame_id), None)
        if frame is None:
            raise TaskError("找不到指定帧。")
        return frame, {item.id for item in task.classes}

    @staticmethod
    def _draft_row(connection, task_id, frame_id):
        return connection.execute("SELECT revision, labels FROM draft WHERE task = ? AND frame = ?",
                                  (task_id, frame_id)).fetchone()

    @staticmethod
    def _check_revision(current, expected):
        if type(expected) is not int or expected < 0:
            raise TaskError("草稿版本号无效。")
        if current != expected:
            raise ConflictError(f"此帧已有更新（当前版本 {current}），请重新载入后再编辑。")

    def load_draft(self, task_id: str, frame_id: str) -> Draft:
        frame, ids = self._find_frame(task_id, frame_id)
        with self._transaction() as connection:
            row = self._draft_row(connection, task_id, frame_id)
        if row is None:
            return Draft(_initial_labels(frame.pcd_path, frame.point_count, frame.initial_labels_path, ids), 0)
        revision, raw = row
        return Draft(_decode_labels(raw, frame.point_count), revision)

    def save_draft(self, task_id: str, frame_id: str, labels, *, expected_revision: int,
                   candidate_state: bytes | None = None) -> Draft:
        frame, ids = self._find_frame(task_id, frame_id)
        checked = _verify_labels(labels, frame.point_count, ids)
        if candidate_state is not None and (not isinstance(candidate_state, bytes) or len(candidate_state) > _MAX_CANDIDATE_BYTES):
            raise TaskError("临时候选须为不超过 64 MiB 的二进制数据。")
        with self._transaction(write=True) as connection:
            row = self._draft_row(connection, task_id, frame_id)
            current = row[0] if row else 0
            self._check_revision(current, expected_revision)
            revision = current + 1
            connection.execute("""INSERT INTO draft(task, frame, revision, labels) VALUES (?, ?, ?, ?)
                ON CONFLICT(task, frame) DO UPDATE SET revision = excluded.revision, labels = excluded.labels""",
                               (task_id, frame_id, revision, _encode_labels(checked)))
            if candidate_state is None:
                connection.execute("DELETE FROM candidate_state WHERE task = ? AND frame = ?", (task_id, frame_id))
            else:
                connection.execute("""INSERT INTO candidate_state(task, frame, payload) VALUES (?, ?, ?)
                    ON CONFLICT(task, frame) DO UPDATE SET payload = excluded.payload""", (task_id, frame_id, candidate_state))
        return Draft(checked, revision)

    def load_candidate_state(self, task_id: str, frame_id: str, expected_revision: int) -> bytes | None:
        self._find_frame(task_id, frame_id)
        with self._transaction() as connection:
            row = connection.execute("""SELECT draft.revision, candidate_state.payload
                FROM draft LEFT JOIN candidate_state ON draft.task = candidate_state.task AND draft.frame = candidate_state.frame
                WHERE draft.task = ? AND draft.frame = ?""", (task_id, frame_id)).fetchone()
        self._check_revision(row[0] if row else 0, expected_revision)
        return row[1] if row else None

    def export_pcd(self, task_id: str, frame_id: str, destination: str | Path, *, expected_revision: int) -> Path:
        frame, ids = self._find_frame(task_id, frame_id)
        destination = Path(destination).expanduser().resolve()
        if destination.suffix.lower() != ".pcd":
            raise TaskError("请为导出文件指定 .pcd 扩展名。")
        if destination.exists():
            raise TaskError("导出文件已存在，请换一个文件名。")
        with self._transaction(write=True) as connection:
            row = self._draft_row(connection, task_id, frame_id)
            revision = row[0] if row else 0
            self._check_revision(revision, expected_revision)
            labels = (_decode_labels(row[1], frame.point_count) if row else
                      _initial_labels(frame.pcd_path, frame.point_count, frame.initial_labels_path, ids))
            if 0 in labels:
                raise TaskError(f"还有 {labels.count(0)} 个未标注点，请完成归类后导出。")
            if set(labels) - ids:
                raise TaskError("存在类别越界点，请修正后导出。")
            layout, data = _read_cloud(frame.pcd_path)
            if layout.count != frame.point_count:
                raise TaskError("源 PCD 点数已变更，请重新导入任务。")
            try:
                with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".export-", delete=False) as stream:
                    staged = Path(stream.name)
                    try:
                        _write_cloud(stream, layout, data, labels)
                        stream.flush()
                        os.fsync(stream.fileno())
                        os.link(staged, destination)
                    finally:
                        staged.unlink(missing_ok=True)
            except FileExistsError as error:
                raise TaskError("导出文件已存在，请换一个文件名。") from error
            except OSError as error:
                raise TaskError(f"无法导出 PCD：{error}") from error
        return destination
