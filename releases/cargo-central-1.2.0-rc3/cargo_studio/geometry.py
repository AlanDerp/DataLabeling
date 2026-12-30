"""Project rectified views onto unchanged input point rows and fuse class evidence."""

from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class Calibration:
    image_size: tuple[int, int]
    camera_matrix: np.ndarray
    point_to_camera: np.ndarray


@dataclass(frozen=True)
class Projection:
    indices: np.ndarray
    pixels: np.ndarray
    depths: np.ndarray
    image_size: tuple[int, int]


@dataclass(frozen=True)
class ViewEvidence:
    labels: np.ndarray
    visible_indices: np.ndarray
    conflict_indices: np.ndarray
    by_class: dict[int, np.ndarray]


@dataclass(frozen=True)
class FusionResult:
    labels: np.ndarray
    conflict_indices: np.ndarray
    accepted_indices: np.ndarray
    visible_indices: np.ndarray
    by_class: dict[int, np.ndarray]
    per_camera: dict[str, ViewEvidence]


def load_calibration(path: str | Path) -> Calibration:
    """Read X-AnyLabeling pinhole JSON for an already rectified image."""
    data = json.loads(Path(path).read_bytes())
    if data.get('camera_model', 'pinhole') != 'pinhole' or data.get('distortion_model', 'none') != 'none':
        raise ValueError('Projection requires pinhole calibration for a rectified image.')
    if data.get('distortion_coefficients'):
        raise ValueError('Rectified image calibration must have no distortion coefficients.')
    size = data['image_size']
    matrix = np.asarray(data['camera_matrix'], dtype=np.float64)
    transform = np.asarray(data['T_pointcloud_to_camera'], dtype=np.float64)
    if len(size) != 2 or any(type(side) is not int or side < 1 for side in size):
        raise ValueError('image_size must contain two positive integers [width, height].')
    if matrix.shape != (3, 3) or not np.isfinite(matrix).all() or not np.allclose(matrix[2], (0, 0, 1)):
        raise ValueError('camera_matrix must be a finite 3×3 pinhole matrix.')
    if matrix[0, 0] <= 0 or matrix[1, 1] <= 0:
        raise ValueError('Camera focal lengths must be positive.')
    if transform.shape != (4, 4) or not np.isfinite(transform).all() or not np.allclose(transform[3], (0, 0, 0, 1)):
        raise ValueError('T_pointcloud_to_camera must be a finite 4×4 rigid transform.')
    rotation = transform[:3, :3]
    if not np.allclose(rotation @ rotation.T, np.eye(3), atol=1e-5) or not np.isclose(np.linalg.det(rotation), 1, atol=1e-5):
        raise ValueError('T_pointcloud_to_camera has an invalid rotation.')
    return Calibration(tuple(size), matrix, transform)


def project_points(
    xyz: np.ndarray, calibration: Calibration, *, cell_px: int = 8,
    depth_tolerance_m: float = 0.10, min_depth_m: float = 0.10,
) -> Projection:
    """Return original row indices, XY pixel centers and optical depths for one view."""
    xyz = np.asarray(xyz, dtype=np.float64)
    if xyz.ndim != 2 or xyz.shape[1] != 3:
        raise ValueError('xyz must have shape (N, 3).')
    if type(cell_px) is not int or cell_px < 1:
        raise ValueError('cell_px must be a positive integer.')
    if not np.isfinite((depth_tolerance_m, min_depth_m)).all() or min(depth_tolerance_m, min_depth_m) < 0:
        raise ValueError('Projection depth thresholds must be finite and nonnegative.')
    width, height = calibration.image_size
    transform = calibration.point_to_camera
    source = np.flatnonzero(np.isfinite(xyz).all(axis=1))
    optical = xyz[source] @ transform[:3, :3].T + transform[:3, 3]
    front = np.isfinite(optical).all(axis=1) & (optical[:, 2] > min_depth_m)
    source, optical = source[front], optical[front]
    depths = optical[:, 2]
    image = optical @ calibration.camera_matrix.T
    with np.errstate(divide='ignore', over='ignore', invalid='ignore'):
        centers = np.rint(image[:, :2] / depths[:, None])
    valid = ((centers[:, 0] >= 0) & (centers[:, 0] < width) &
             (centers[:, 1] >= 0) & (centers[:, 1] < height))
    source, depths = source[valid], depths[valid]
    pixels = centers[valid].astype(np.intp)
    order = np.argsort(depths, kind='stable')
    pixel_keys = pixels[:, 0] + width * pixels[:, 1]
    _, first = np.unique(pixel_keys[order], return_index=True)
    order = order[first]
    source, pixels, depths = source[order], pixels[order], depths[order]
    columns = (width + cell_px - 1) // cell_px
    cells = pixels[:, 0] // cell_px + columns * (pixels[:, 1] // cell_px)
    occupied, inverse = np.unique(cells, return_inverse=True)
    nearest_depth = np.full(occupied.size, np.inf)
    np.minimum.at(nearest_depth, inverse, depths)
    kept = depths <= nearest_depth[inverse] + depth_tolerance_m
    return Projection(source[kept], pixels[kept], depths[kept], calibration.image_size)


def _labels_to_indices(labels: np.ndarray, class_ids: set[int]) -> dict[int, np.ndarray]:
    return {class_id: np.flatnonzero(labels == class_id) for class_id in sorted(class_ids)}


def fuse_masks(
    num_points: int, projections: dict[str, Projection], masks: dict[str, dict[int, np.ndarray]],
) -> FusionResult:
    """Use one agreed positive per row. Mixed evidence abstains and is listed as conflict."""
    if type(num_points) is not int or num_points < 0:
        raise ValueError('num_points must be a nonnegative integer.')
    unknown = set(masks) - set(projections)
    if unknown:
        raise ValueError(f'Masks for unprojected cameras: {sorted(unknown)}')
    labels = np.zeros(num_points, dtype='<u4')
    conflicts = np.zeros(num_points, dtype=bool)
    visible = np.zeros(num_points, dtype=bool)
    class_ids = set()
    views = {}
    for camera, projection in projections.items():
        indices, pixels = projection.indices, projection.pixels
        width, height = projection.image_size
        if (indices.ndim != 1 or indices.dtype.kind not in 'iu' or
                pixels.shape != (len(indices), 2) or pixels.dtype.kind not in 'iu' or
                np.any(indices < 0) or np.any(indices >= num_points) or
                len(np.unique(indices)) != len(indices) or
                np.any(pixels < 0) or np.any(pixels[:, 0] >= width) or np.any(pixels[:, 1] >= height)):
            raise ValueError(f'{camera}: invalid projection indices or pixels.')
        visible[indices] = True
        local = np.zeros(num_points, dtype='<u4')
        local_conflicts = np.zeros(num_points, dtype=bool)
        camera_classes = set()
        for class_id, mask in masks.get(camera, {}).items():
            if isinstance(class_id, (bool, np.bool_)) or not isinstance(class_id, (int, np.integer)):
                raise ValueError('Class ids must be positive uint32 integers.')
            if not 0 < class_id <= np.iinfo(np.uint32).max:
                raise ValueError('Class ids must be positive uint32 integers.')
            mask = np.asarray(mask)
            if mask.shape != (height, width) or mask.dtype.kind not in 'bui':
                raise ValueError(f'{camera}/{class_id}: expected a binary mask of shape {(height, width)}.')
            if not np.isin(mask, [0, 1, 255]).all():
                raise ValueError(f'{camera}/{class_id}: expected binary mask values 0, 1 or 255.')
            hits = indices[mask[pixels[:, 1], pixels[:, 0]] != 0]
            local_conflicts[hits] |= (local[hits] != 0) & (local[hits] != class_id)
            local[hits] = class_id
            camera_classes.add(class_id)
        local[local_conflicts] = 0
        positive = local != 0
        conflicts |= local_conflicts | (positive & (labels != 0) & (labels != local))
        labels[positive] = local[positive]
        class_ids.update(camera_classes)
        views[camera] = ViewEvidence(local, np.sort(indices), np.flatnonzero(local_conflicts),
                                     _labels_to_indices(local, camera_classes))
    labels[conflicts] = 0
    return FusionResult(labels, np.flatnonzero(conflicts), np.flatnonzero(labels), np.flatnonzero(visible),
                        _labels_to_indices(labels, class_ids), views)
