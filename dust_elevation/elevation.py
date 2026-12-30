"""GPU resident and NumPy APIs. Inputs float32 Nx4 XYZI after usable, finite and ego filtering."""

from fusion_v2 import *



class Elevation:
    def __init__(self, version="fusion", capture=True, capacity=114688):
        self.version = version
        assert version in ("range", "fusion")
        self.net = RangeNet()
        self.threshold = 0.5
        if version == "fusion":
            ck = torch.load(D / "fusion.pt", map_location="cpu", weights_only=True)
            self.model = Fusion()
            self.model.load_state_dict(ck["model"])
            self.threshold = ck["threshold"]
            self.model.eval().to(
                device="cuda", dtype=torch.float16, memory_format=torch.channels_last
            )
        self.graph = None
        if capture:
            self.x = empty((capacity, 4)).fill_(-1)
            self.p = empty(self.x.shape).fill_(-1)
            self.T = asgpu(np.eye(4, dtype="f"))
            for _ in range(4):
                self.core(self.x, self.p, self.T)
            self.graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(self.graph, stream=self.net.stream):
                self.out = self.core(self.x, self.p, self.T)

    @torch.inference_mode()
    def core(self, x, prev, T):
        v2 = self.version == "fusion"
        f, aligned = self.net.forward(x, prev, T, v2)
        if v2:
            q, idx, b, pts = inputs(x, aligned, f)
            z, a = self.model(b[None].half(), pts[None].half(), idx[None])
            prob = z[0].float().sigmoid()
        else:
            q = coords(x)
            idx = grid(q)
            prob = f[:, 0]
        dust = prob >= self.threshold
        h, n = raster(q, dust, idx)
        source = (n > 0).to(torch.uint8)
        if v2:
            # Fill only cells lost to dust with measured support nearby. Never overwrite a retained return.
            aux = a[0].float()
            est = b[:, :, 0] + 0.1 * aux[:, :, 0]
            sigma = 0.1 * F.softplus(aux[:, :, 3])
            # Flat-patch interpolation only, with at least 8 multi-return supporting cells.
            valid = (n >= 4) & ((h[1] - h[2]) < 0.085)
            z = torch.where(valid, h[0], 0.0)
            stats = torch.stack([z, z * z, valid.float()])
            sums = F.avg_pool2d(stats[None], 5, 1, 2, divisor_override=1)[0]
            mean = sums[0] / sums[2].clamp_min(1.0)
            var = sums[1] / sums[2].clamp_min(1.0) - mean.square()
            fill = (
                (n == 0)
                & (b[:, :, 1] > 0)
                & (sums[2] >= 8)
                & (var < 0.025**2)
                & (sigma < 0.10)
                & ((est - mean).abs() < 0.08)
            )
            fused = torch.where(fill, mean + 0.20 * (est - mean), h[0])
            source = torch.where(fill, 2, source)
        else:
            fused = h[0]
        return dict(
            height_m=h[0],
            max_m=h[1],
            min_m=h[2],
            count=n,
            source=source,
            completed_m=fused,
            dust=dust,
            probability=prob,
        )

    @torch.inference_mode()
    def gpu(self, x, prev=None, T=None):
        # Graph outputs alias reusable buffers, copy before subsequent calls if needed.
        if (
            self.graph is None
            or len(x) > len(self.x)
            or (prev is not None and len(prev) > len(self.p))
        ):
            return self.core(x, prev, T)
        self.x.fill_(-1)
        self.x[: len(x)].copy_(x)
        if prev is None:
            self.p.copy_(self.x)
            self.T.fill_(0)
            self.T.diagonal().fill_(1)
        else:
            self.p.fill_(-1)
            self.p[: len(prev)].copy_(prev)
            self.T.copy_(T)
        self.graph.replay()
        return {k: (v[: len(x)] if v.ndim == 1 else v) for k, v in self.out.items()}

    def numpy(self, x, prev=None, T=None, full=True):
        for a in [x, prev]:
            if a is not None and (
                a.ndim != 2
                or a.shape[1] != 4
                or not np.isfinite(a).all()
                or a[:, 3].min(initial=0) < 0
            ):
                raise ValueError(
                    "Expect filtered Nx4 finite XYZI with nonnegative intensity."
                )
        if prev is not None and (
            T is None or T.shape != (4, 4) or not np.isfinite(T).all()
        ):
            raise ValueError("T_previous_to_current required")
        raw = self.gpu(
            asgpu(x),
            asgpu(prev) if prev is not None else None,
            asgpu(T) if prev is not None else None,
        )
        return {
            k: v.cpu().numpy()
            for k, v in raw.items()
            if full or k in ["height_m", "count", "dust"]
        }
