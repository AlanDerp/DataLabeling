"""FP32 CPU inference for V2. Mirrors ranges.cu and fusion_v2.inputs for point labels."""
import json
import numpy as np
import onnxruntime as ort
from scipy.spatial import cKDTree
from scipy.special import softmax
import torch
from fusion_v2 import Fusion
from runtime import D, ROOT, S, H, W, ORIGIN, DX


def project(x, means, stds):
    """Nearest return in each range pixel, ties broken by source order."""
    a, b, c = x[:, :3].T
    yaw = np.degrees(np.arctan2(b,c))
    pitch = np.degrees(np.arctan2(a,np.hypot(b,c)))
    valid = (c>0) & (yaw>=-60) & (yaw<=60) & (pitch>=-54) & (pitch<=16)
    ids = np.flatnonzero(valid)
    u = ((yaw[ids]+60)/120*384).astype(int).clip(0,383)
    v = ((1-(pitch[ids]+54)/70)*192).astype(int).clip(0,191)
    pixels = v*384+u
    ranges = np.linalg.norm(x[:,:3],axis=1)
    order = np.lexsort((ids,ranges[ids],pixels))
    px, start = np.unique(pixels[order],return_index=True)
    winners = ids[order[start]]
    image = np.zeros((5,192*384),np.float32)
    values = np.column_stack((ranges[winners],x[winners]))
    image[:,px] = ((values-means)/stds).T
    return image.reshape(1,5,192,384), winners, px, ranges


def lift(x, winners, px, ranges, logits):
    """Map dust/clean evidence back to original rows and count local returns."""
    xyz = x[:,:3]
    tree = cKDTree(xyz)
    features = np.zeros((len(x),5),np.float32)
    for col, radius in enumerate((.015,.03,.06),1):
        features[:,col] = tree.query_ball_point(xyz,radius,return_length=True)-1
    features[:,0] = -1
    features[:,4] = 1000
    if not len(winners):
        return features
    prob = softmax(logits.reshape(3,-1)[:,px],axis=0)
    dist, nearest = cKDTree(xyz[winners]).query(xyz,k=3)
    # For occupied pixels the projected winner has exclusive evidence.
    dist[winners] = (0,np.inf,np.inf)
    nearest[winners,0] = np.arange(len(winners))
    valid = dist <= (.08+.015*ranges[:,None])
    weight = valid / np.maximum(dist**2,.000025)
    nearest = nearest.clip(max=len(winners)-1)
    dust = (weight * prob[2,nearest]).sum(axis=1)
    total = (weight * (prob[1,nearest]+prob[2,nearest])).sum(axis=1)
    keep = valid[:,0]
    features[keep,0] = dust[keep]/np.maximum(total[keep],1e-16)
    features[keep,4] = dist[keep,0]
    return features


def cells(x):
    basis = np.array([[-.00822584,.99996617,0],[.67552788,.00555697,.7373135],
                      [.73728856,.00606502,-.67555074]],dtype='f')
    local = x[:,:3] @ basis.T
    local[:,2] += 2.201824
    u,v = np.floor((local[:,:2]-np.asarray(ORIGIN,'f'))/DX).astype(np.int64).T
    idx = np.where((u>=0)&(u<W)&(v>=0)&(v<H),v*W+u,S)
    return idx, local[:,2]


def summarize(bev,x,idx,z,prob=None):
    """Reduce one scan by bird's-eye cell. Row S is reserved for out-of-grid points."""
    n = np.bincount(idx,minlength=S+1)
    keys = np.flatnonzero(n[:S])
    lo = np.full(S+1,np.inf,'f')
    hi = np.full(S+1,-np.inf,'f')
    np.minimum.at(lo,idx,z)
    np.maximum.at(hi,idx,z)
    near = z <= lo[idx]+np.float32(.04)
    def sums(values):
        return np.bincount(idx,weights=values,minlength=S+1)[keys]
    count = n[keys]
    base_n = sums(near)
    base = sums(z*near)/base_n
    mean = sums(z)/count
    first = 10 if prob is None else 0
    bev[keys,first:first+4] = np.column_stack((base,np.log1p(count)*.25,
        np.minimum(4,(hi[keys]-lo[keys])*5),np.minimum(4,(mean-base)*8)))
    if prob is None:
        common = keys[bev[keys,1]>0]
        bev[common,14] = ((bev[common,0]-bev[common,10])*10).clip(-4,4)
        bev[common,15] = 1
    else:
        peak = np.zeros(S+1,'f')
        np.maximum.at(peak,idx,prob)
        sigma = np.sqrt(np.maximum(0,sums(z.astype(float)**2)/count-mean**2))
        bev[keys,4:10] = np.column_stack((sigma*5,sums(x[:,3])*20/count,
            sums(prob)/count,peak[keys],sums(prob>=.5)/count,base_n/count))


def inputs(x, aligned, f):
    bev = np.zeros((S+1,16),'f')
    idx,z = cells(x)
    p = np.maximum(0,f[:,0])
    summarize(bev,x,idx,z,p)
    summarize(bev,aligned,*cells(aligned))
    b = bev[idx]
    pts = np.column_stack((p,f[:,0]<0,.2*np.log((p+.0001)/(1.0001-p)),
        np.log1p(f[:,1:4])*np.array([.4,.32,.25],'f'),np.minimum(2,f[:,4]*25),
        x[:,3]*16,z,np.minimum(4,(z-b[:,0])*10),
        np.where(b[:,11]>0,((z-b[:,10])*10).clip(-4,4),0),b[:,[1,2,6,8,15]]))
    return tuple(torch.from_numpy(a).unsqueeze(0) for a in (bev[:S].reshape(H,W,16),pts,idx))


class CpuDust:
    def __init__(self):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 4
        opts.inter_op_num_threads = 1
        self.range_net = ort.InferenceSession(str(D/'dust.onnx'),opts,providers=['CPUExecutionProvider'])
        config = json.loads((ROOT/'local_config.json').read_text())['normalization']
        self.norm = tuple(np.array(config[k],'f') for k in ('means','stds'))
        ck = torch.load(D/'fusion.pt',map_location='cpu',weights_only=True)
        self.threshold = float(ck['threshold'])
        self.fusion = Fusion().eval()
        self.fusion.load_state_dict(ck['model'])

    @torch.inference_mode()
    def predict(self,x,prev,transform):
        if not len(x):
            return np.zeros(0,bool)
        if np.any(x[:,3]<0) or (prev is not None and np.any(prev[:,3]<0)):
            raise ValueError('Expected nonnegative intensity')
        x = np.asarray(x,'f')
        cur,winners,px,ranges = project(x,*self.norm)
        older,aligned = cur,x
        if prev is not None:
            aligned = np.array(prev,'f',copy=True)
            aligned[:,:3] = aligned[:,:3] @ transform[:3,:3].T + transform[:3,3]
            older = project(aligned,*self.norm)[0]
        logits, = self.range_net.run(['logits'],dict(current=cur,previous=older))
        f = lift(x,winners,px,ranges,logits)
        scores,_ = self.fusion(*inputs(x,aligned,f))
        return (scores[0].sigmoid().numpy()>=self.threshold)
