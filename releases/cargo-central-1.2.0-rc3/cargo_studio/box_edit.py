"""Reusable oriented box selection over the original point indices."""

from __future__ import annotations

from dataclasses import dataclass
import json

import numpy as np

from .upstream.cuboid import Cuboid, MIN_SIZE


@dataclass(frozen=True)
class BoxParameters:
    center: tuple[float, float, float]
    size: tuple[float, float, float]
    degrees: tuple[float, float, float]

    def cuboid(self) -> Cuboid:
        return Cuboid(1, 1, self.center, self.size, tuple(np.deg2rad(self.degrees)))

    def mask(self, points) -> np.ndarray:
        return self.cuboid().contains(points)

    def encode(self) -> str:
        return json.dumps((self.center, self.size, self.degrees))

    @classmethod
    def decode(cls, text: str) -> BoxParameters:
        center, size, degrees = json.loads(text)
        box = cls(tuple(center), tuple(size), tuple(degrees))
        box.cuboid()
        if np.any(np.abs(box.degrees) > 360):
            raise ValueError("旋转范围为 −360° 至 360°。")
        return box

    @classmethod
    def centered(cls, points) -> BoxParameters:
        low, high = np.percentile(np.asarray(points)[:, :3], (10, 90), axis=0)
        return cls(tuple((low + high) / 2), tuple(np.maximum((high - low) / 2, MIN_SIZE)), (0.0, 0.0, 0.0))


def local_mask(window) -> np.ndarray | None:
    scope = getattr(window, "_cargo_box_scope", None)
    return scope[1] if scope and scope[0] is window.frame else None


def constrain_indices(window, indices):
    """Preserve order and duplicates when filtering original point indices."""
    scope = local_mask(window)
    if scope is None:
        return indices
    indices = np.asarray(indices, dtype=np.int64)
    return indices[scope[indices]]


def set_local(window, mask):
    region = np.asarray(mask, dtype=bool)
    if region.shape != (len(window.points),) or not region.any():
        raise ValueError("局部模式至少需要一个框内点。")
    window._cargo_box_scope = (window.frame, region.copy())
    window.cloud.set_visible_mask(region)
    window.refresh_cloud()
    window.show_status(f"局部模式显示 {np.count_nonzero(region):,} 个框内点。")


def exit_local(window):
    if local_mask(window) is None:
        return
    window._cargo_box_scope = None
    window.cloud.set_visible_mask(np.ones(len(window.points), dtype=bool))
    window.refresh_cloud()
    window.show_status("已退出局部模式，显示全部原始点。")


def _remembered(window) -> BoxParameters:
    text = window.settings.value("box/parameters", "")
    if text:
        try:
            return BoxParameters.decode(text)
        except (TypeError, ValueError):
            pass
    return BoxParameters.centered(window.points)


def open_box(window):
    """Preview a box in the main 3D view and apply one undoable assignment."""
    from PyQt6 import QtCore as C, QtWidgets as W

    if window.doc is None or not len(window.points):
        window.show_status("请先打开一帧点云。")
        return
    if window.job:
        window.show_status("请先取消推理或等待结果再调整立方体。")
        return

    dialog = W.QDialog(window)
    dialog.setWindowTitle("三维立方体选区")
    layout = W.QVBoxLayout(dialog)
    layout.addWidget(W.QLabel("青色为框内点。可赋予当前类别，或进入只显示框内点的局部模式。"))
    grid = W.QGridLayout()
    layout.addLayout(grid)
    for column, axis in enumerate(("X", "Y", "Z"), 1):
        grid.addWidget(W.QLabel(axis), 0, column)

    controls = []
    for index, (title, minimum, maximum, step, suffix) in enumerate((
        ("中心", -1e9, 1e9, 0.1, " m"), ("尺寸", MIN_SIZE, 1e9, 0.1, " m"),
        ("旋转", -360.0, 360.0, 5.0, "°"),
    ), 1):
        grid.addWidget(W.QLabel(title), index, 0)
        for column in range(1, 4):
            control = W.QDoubleSpinBox()
            control.setDecimals(3 if suffix == " m" else 1)
            control.setRange(minimum, maximum)
            control.setSingleStep(step)
            control.setSuffix(suffix)
            grid.addWidget(control, index, column)
            controls.append(control)

    def parameters():
        numbers = tuple(control.value() for control in controls)
        return BoxParameters(numbers[:3], numbers[3:6], numbers[6:])

    def fill(box):
        for control, value in zip(controls, (*box.center, *box.size, *box.degrees), strict=True):
            control.setValue(value)

    fill(_remembered(window))
    controls_row = W.QHBoxLayout()
    layout.addLayout(controls_row)
    for title, view in (("俯视", "top"), ("正视", "front"), ("侧视", "side")):
        button = W.QPushButton(title)
        button.clicked.connect(lambda _, direction=view: window.cloud.set_view(direction))
        controls_row.addWidget(button)
    reset = W.QPushButton("居中默认框")
    reset.clicked.connect(lambda: fill(BoxParameters.centered(window.points)))
    controls_row.addWidget(reset)

    count = W.QLabel()
    layout.addWidget(count)
    buttons = W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Cancel)
    buttons.button(W.QDialogButtonBox.StandardButton.Cancel).setText("取消")
    apply = buttons.addButton("给框内点赋类", W.QDialogButtonBox.ButtonRole.ActionRole)
    isolate = buttons.addButton("只显示框内点", W.QDialogButtonBox.ButtonRole.ActionRole)
    show_all = buttons.addButton("退出局部模式", W.QDialogButtonBox.ButtonRole.ActionRole)
    layout.addWidget(buttons)

    old_visibility = local_mask(window)
    show_all.setEnabled(old_visibility is not None)
    window.cloud.set_visible_mask(np.ones(len(window.points), dtype=bool))

    def update_preview():
        all_hits = np.flatnonzero(parameters().mask(window.points))
        assignable = constrain_indices(window, all_hits)
        window.refresh_cloud()
        highlight = np.tile(np.asarray([40, 240, 255], dtype=np.uint8), (len(all_hits), 1))
        window.cloud.set_colors(highlight, all_hits)
        text = f"命中 {len(all_hits):,} 个原始点"
        if old_visibility is not None:
            text += f"，当前局部可赋类 {len(assignable):,} 个点"
        count.setText(text)
        apply.setEnabled(bool(len(assignable) and window.classes.currentData()))
        isolate.setEnabled(bool(len(all_hits)))

    timer = C.QTimer(dialog)
    timer.setInterval(70)
    timer.setSingleShot(True)
    timer.timeout.connect(update_preview)
    for control in controls:
        control.valueChanged.connect(lambda: timer.start())

    choice = None

    def selected(action):
        nonlocal choice
        choice = action
        dialog.accept()

    apply.clicked.connect(lambda: selected("label"))
    isolate.clicked.connect(lambda: selected("isolate"))
    show_all.clicked.connect(lambda: selected("show_all"))
    buttons.rejected.connect(dialog.reject)
    update_preview()
    dialog.adjustSize()
    bounds = window.frameGeometry()
    dialog.move(bounds.right() - dialog.width() - 24, bounds.top() + 90)
    try:
        dialog.exec()
    finally:
        timer.stop()
        if old_visibility is not None:
            window.cloud.set_visible_mask(old_visibility)
        window.refresh_cloud()

    if choice == "show_all":
        exit_local(window)
    elif choice:
        box = parameters()
        hit_mask = box.mask(window.points)
        if choice == "isolate":
            if hit_mask.any():
                set_local(window, hit_mask)
                window.settings.setValue("box/parameters", box.encode())
        else:
            ids = constrain_indices(window, np.flatnonzero(hit_mask))
            category = window.classes.currentData()
            if len(ids) and category:
                changed = window.doc.assign_semantic(ids, category, overwrite=True)
                window.settings.setValue("box/parameters", box.encode())
                window.refresh_cloud()
                window.refresh_photo()
                window.show_status(f"立方体赋类修改 {changed:,} 个点，可撤销。")
