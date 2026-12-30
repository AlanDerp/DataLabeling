from runtime import *
from torch import nn
import torch.nn.functional as F


def inputs(x, aligned, f):
    bev = empty((S + 1, 16)).zero_()
    q = coords(x)
    ix = grid(q)
    for k, (a, idx) in enumerate([(q, ix), (coords(aligned), None)]):
        if idx is None:
            idx = grid(a)
        head = empty(S, torch.int32).fill_(-1)
        link = empty(len(a), torch.int32)
        cuda().run("cells", len(a), a, idx, head, link, len(a))
        cuda().run("summarize", S, a, head, link, f, bev, k)
    pts = empty((len(q), 16))
    cuda().run("build_points", len(q), q, ix, f, bev, pts, len(q))
    return q, ix, bev[:S].view(H, W, 16), pts


class Fusion(nn.Module):
    def __init__(self):
        super().__init__()

        def block(cin, d):
            return nn.Sequential(
                nn.Conv2d(cin, 24, 3, padding=d, dilation=d, bias=False),
                nn.BatchNorm2d(24),
                nn.SiLU(),
            )

        self.bev = nn.Sequential(
            block(16, 1), block(24, 2), block(24, 3), block(24, 1), nn.Conv2d(24, 16, 1)
        )
        self.point = nn.Sequential(
            nn.Linear(32, 32), nn.SiLU(), nn.Linear(32, 16), nn.SiLU(), nn.Linear(16, 1)
        )

    def fields(self, b):
        return self.bev(b.permute(0, 3, 1, 2)).permute(0, 2, 3, 1)

    def forward(self, b, x, ix):
        h = self.fields(b)
        v = h.view(len(b), S, 16).gather(
            1, ix.long().clamp_max(S - 1).unsqueeze(2).expand(-1, -1, 16)
        )
        v = torch.where((ix < S).unsqueeze(2), v, 0.0)
        logits = self.point(torch.cat((x, v), -1)).squeeze(2)
        return logits, h
