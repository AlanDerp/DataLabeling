"""草稿中的二维候选和正负提示。"""
from io import BytesIO
import json
import numpy as np


def encode(masks, prompts):
    payload = {}
    for camera, targets in masks.items():
        for code, mask in targets.items():
            payload[f'{camera}/{code}'] = np.asarray(mask, dtype=bool)
    if not payload and not any(prompts.values()):
        return None
    payload['prompts'] = np.frombuffer(json.dumps(prompts).encode(),np.uint8)
    data = BytesIO()
    np.savez_compressed(data, **payload)
    return data.getvalue()


def decode(blob):
    if not blob:
        return {}, {}
    masks = {}
    with np.load(BytesIO(blob),allow_pickle=False) as data:
        prompts = {int(k):v for k,v in json.loads(data['prompts'].tobytes()).items()}
        for key in data.files:
            if key != 'prompts':
                camera,code = key.rsplit('/',1)
                masks.setdefault(camera,{})[int(code)] = data[key]
    return masks,prompts
