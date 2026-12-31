"""Read-only DustCloud inference. One worker owns the inference backend."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
import sys
import os
import threading
import traceback

import numpy as np
from cargo_central.store import Fault, require


def read_points(ds, rec, i):
    ws, frame = ds.source(rec, i)
    with np.load(ws / frame["file"], allow_pickle=False) as data:
        points = data["xyzi"]
        mask = data["usable"].astype(bool) & ~data["robot"].astype(bool)
    if points.shape != (frame["points"], 4) or mask.shape != (len(points),):
        raise ValueError("DustCloud source size mismatch")
    mask &= np.isfinite(points).all(axis=1)
    return points[mask], mask


def pose(f):
    if f["pose_valid"]:
        t = np.asarray(f["T_fixed_lidar"], dtype=float)
        if t.shape == (4, 4) and np.isfinite(t).all():
            return t


def previous(ds, rec, i):
    # Always follow recording order, including after random seeks or a change of user.
    if i <= 0:
        return None, None, None
    _, cur = ds.source(rec, i)
    _, old = ds.source(rec, i - 1)
    dt = cur["time_s"] - old["time_s"]
    if cur["continuity"] != old["continuity"] or not 0 < dt <= 0.15:
        return None, None, None
    t, p = pose(cur), pose(old)
    if t is None or p is None:
        return None, None, None
    try:
        transform = np.linalg.solve(t, p).astype("f")
    except np.linalg.LinAlgError:
        return None, None, None
    if not np.isfinite(transform).all():
        return None, None, None
    points, _ = read_points(ds, rec, i - 1)
    if not len(points):
        return None, None, None
    return points, transform, old["message_id"]


class DustEngine:
    def __init__(self):
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="fusion-v2")
        self.slots = threading.BoundedSemaphore(6)
        self.net = None
        self.cpu = os.getenv("CARGO_BACKEND") == "cpu"

    def start(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dust_elevation"))
        if self.cpu:
            from cpu_dust import CpuDust
            self.net = CpuDust()
            return
        from elevation import Elevation, torch
        self.torch = torch
        self.stream = torch.cuda.Stream()
        with torch.cuda.stream(self.stream):
            self.net = Elevation("fusion")

    @lru_cache(maxsize=48)
    def infer(self, ds, rec, i):
        points, usable = read_points(ds, rec, i)
        prev, transform, prev_id = previous(ds, rec, i)
        if self.net is None:
            self.start()
        if self.cpu:
            prediction = self.net.predict(points, prev, transform)
        else:
            with self.torch.cuda.stream(self.stream):
                prediction = self.net.numpy(points, prev, transform, full=False)["dust"]
        mask = np.zeros(len(usable), dtype="u1")
        mask[usable] = prediction
        return mask.tobytes(), {
            "X-Backend": "cpu" if self.cpu else "tensorrt", "X-Model": "fusion-v2", "X-Threshold": float(self.net.threshold),
            "X-Previous": prev_id if prev_id is not None else "single",
            "X-Usable": len(points), "X-Dust": int(mask.sum()),
            "X-Frame": ds.source(rec, i)[1]["message_id"],
        }

    def predict(self, ds, rec, i):
        require(self.slots.acquire(False), 429, "扬尘分割任务较多，请稍后重试")
        try:
            return self.pool.submit(self.infer, ds, rec, i).result()
        except Exception:
            traceback.print_exc()
            raise Fault(503, "V2 推理失败，请检查推理环境、权重或点云数据。草稿未修改。")
        finally:
            self.slots.release()
