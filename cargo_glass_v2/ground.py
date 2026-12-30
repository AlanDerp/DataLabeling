"""Conservative ground candidates for the November DustCloud front camera."""
import cv2
import numpy as np

# Same local vertical axis and mounting height as the DustCloud viewer.
UP = np.array([.73728856, .00606502, -.67555074])
SENSOR_HEIGHT = 2.201824
FLOOR_BAND = .10


def near_floor(xyz, usable):
    height = xyz @ UP + SENSOR_HEIGHT
    return usable & (np.abs(height) <= FLOOR_BAND)


def support_image(proj, near, size):
    """Require nearby low returns. Reject unsupported areas and mixed depth edges."""
    width, height = size
    u, v = proj.pixels.T
    maps = np.zeros((height, width, 2), np.float32)
    np.add.at(maps[:, :, 0], (v, u), 1.)
    np.add.at(maps[:, :, 1], (v, u), near[proj.indices].astype('f'))
    radius = max(3, round(width/120))
    n = 2 * radius + 1
    counts = cv2.boxFilter(maps, -1, (n,n), normalize=False, borderType=cv2.BORDER_CONSTANT)
    total, low = counts[:, :, 0], counts[:, :, 1]
    return (low >= 4) & (low >= total * .75)


def refine(floor, ore, arm, support=None):
    """Return a fresh mask. Exclusion masks are never written as labels."""
    height, width = floor.shape
    r = max(1, round(min(width, height)/270))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2*r+1, 2*r+1))
    exclude = cv2.dilate((ore | arm).astype('uint8'), kernel).astype(bool)
    keep = floor & ~exclude
    if support is not None:
        keep &= support
    # Drop isolated residuals, never grow into excluded pixels.
    clean = cv2.morphologyEx(keep.astype('uint8'), cv2.MORPH_OPEN, kernel)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(clean, connectivity=8)
    large = stats[:, cv2.CC_STAT_AREA] >= max(16, int(.0004 * width * height))
    large[0] = False
    return keep & large[labels]
