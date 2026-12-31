from pathlib import Path
import os, sys, json, time, ctypes as C

for name in ["OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"]:
    os.environ[name] = "1"
ROOT = Path(__file__).resolve().parent
D = Path(os.environ.get('CARGO_DUST_MODELS', ROOT.parent / 'models/dust'))
import numpy as np
from functools import lru_cache
import torch

torch.set_num_threads(1)
H, W = 128, 256
S = H * W
DX = 0.06
ORIGIN = (-7.68, -1.2)


def check(ret):
    err, *out = ret
    if int(err):
        raise RuntimeError(str(err))
    return out[0] if out else None


class Kernels:
    def __init__(self, file):
        from cuda.bindings import nvrtc as rt, driver as cu

        self.cu = cu
        dev = torch.cuda.get_device_capability()
        torch.cuda.current_stream()
        program = check(
            rt.nvrtcCreateProgram((ROOT / file).read_bytes(), file.encode(), 0, [], [])
        )
        opts = [("--gpu-architecture=sm_%d%d" % dev).encode(), b"--std=c++17"]
        res = rt.nvrtcCompileProgram(program, len(opts), opts)
        if int(res[0]):
            buf = b" " * check(rt.nvrtcGetProgramLogSize(program))
            rt.nvrtcGetProgramLog(program, buf)
            raise RuntimeError(buf.decode())
        data = b" " * check(rt.nvrtcGetCUBINSize(program))
        check(rt.nvrtcGetCUBIN(program, data))
        self.mod = check(cu.cuModuleLoadData(data))
        self.fn = {}
        check(rt.nvrtcDestroyProgram(program))

    def run(self, func, n, *args, bs=128):
        if not n:
            return
        cu = self.cu
        if func not in self.fn:
            self.fn[func] = check(cu.cuModuleGetFunction(self.mod, func.encode()))
        params = [
            C.c_void_p(t.data_ptr())
            if torch.is_tensor(t)
            else C.c_float(t)
            if type(t) == float
            else C.c_int(t)
            for t in args
        ]
        pp = (C.c_void_p * len(params))(*(C.addressof(a) for a in params))
        check(
            cu.cuLaunchKernel(
                self.fn[func],
                (n + bs - 1) // bs,
                1,
                1,
                bs,
                1,
                1,
                0,
                torch.cuda.current_stream().cuda_stream,
                C.addressof(pp),
                0,
            )
        )


@lru_cache(None)
def cuda():
    return Kernels("ranges.cu")


def empty(shape, dtype=torch.float32):
    return torch.empty(shape, dtype=dtype, device="cuda")


def asgpu(p):
    return torch.as_tensor(p, device="cuda", dtype=torch.float32).contiguous()


def coords(x):
    y = empty((len(x), 4))
    cuda().run("localFrame", len(x), x, y, len(x))
    return y


def make_bins(p):
    head = empty(1 << 19, torch.int32).fill_(-1)
    link = empty(len(p), torch.int32)
    cuda().run("bucket", len(p), p, head, link, len(p))
    return head, link


def grid(q):
    x = ((q[:, 0] - ORIGIN[0]) / DX).floor().long()
    y = ((q[:, 1] - ORIGIN[1]) / DX).floor().long()
    return torch.where((x >= 0) & (x < W) & (y >= 0) & (y < H), y * W + x, S)


def grid_np(q):
    x, y = np.floor((q[:, :2] - ORIGIN) / DX).astype(int).T
    return np.where((x >= 0) & (x < W) & (y >= 0) & (y < H), y * W + x, S)


def raster(q, dust, idx=None):
    # Segmented rank selection including only observed, non-dust returns.
    h = empty((3, S))
    counts = empty(S, torch.int32)
    head = empty(S, torch.int32).fill_(-1)
    link = empty(len(q), torch.int32)
    if idx is None:
        idx = grid(q)
    cuda().run("perCell", len(q), idx, dust.contiguous(), head, link, len(q))
    cuda().run("elevation", S, q, head, link, h, counts)
    return h.view(3, H, W), counts.view(H, W)


class RangeNet:
    def __init__(self):
        import gpu_pipeline

        self.cur = empty((1, 5, 192, 384))
        self.prev = empty(self.cur.shape)
        self.logits = empty((1, 3, 192, 384))
        cfg = json.loads((ROOT / "local_config.json").read_text())
        self.norm = asgpu(cfg["normalization"]["means"] + cfg["normalization"]["stds"])
        self.stream = torch.cuda.current_stream()
        self.engine = gpu_pipeline._Engine(
            Path(os.getenv("CARGO_DUST_ENGINE") or D / "dust_fp16.engine"),
            dict(current=self.cur, previous=self.prev, logits=self.logits),
            self.stream,
        )

    def project(self, p, img):
        winner = empty(73728, torch.int64).fill_(2**63 - 1)
        pix = empty(len(p), torch.int32)
        cuda().run("project", len(p), p, winner, pix, len(p))
        cuda().run("image", 73728, p, winner, self.norm, img)
        return winner, pix

    def forward(self, x, prev, T, need_stats=True):
        assert self.stream == torch.cuda.current_stream()
        win, pix = self.project(x, self.cur)
        if prev is None:
            self.prev.copy_(self.cur)
            aligned = x
        else:
            aligned = empty(prev.shape)
            cuda().run("transform", len(prev), prev, T, aligned, len(prev))
            self.project(aligned, self.prev)
        self.engine.run()
        prob = self.logits.softmax(1)
        bins = make_bins(x)
        feat = empty((len(x), 5))
        cuda().run(
            "lift", len(x), x, *bins, pix, win, prob, feat, len(x), int(need_stats)
        )
        return feat, aligned
