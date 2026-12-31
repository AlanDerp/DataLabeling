"""Persistent offline semantic and interactive SAM 3 worker. One JSON line per job."""
import os, sys, json, base64, io, traceback, gc
from pathlib import Path
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
                  TOKENIZERS_PARALLELISM='false',HF_HUB_DISABLE_PROGRESS_BARS='1')
from PIL import Image
import torch
from transformers import Sam3Model,Sam3Processor,Sam3TrackerModel,Sam3TrackerProcessor
torch.set_num_threads(5)
device='cuda' if os.getenv('CARGO_BACKEND')!='cpu' and torch.cuda.is_available() else 'cpu'
checkpoint=os.environ.get('CARGO_SAM3_CHECKPOINT',str(Path(__file__).resolve().parents[1]/'models/sam3'))
models={}
last=None
features=None
@torch.inference_mode()
def infer(job):
    global last,features
    point=job['mode']=='point'
    if point not in models:
        # Two workbenches share this GPU. Keep only the active mode resident.
        if models:
            last=features=None
            models.clear()
            gc.collect()
            if device=='cuda':torch.cuda.empty_cache()
        P,M=(Sam3TrackerProcessor,Sam3TrackerModel) if point else (Sam3Processor,Sam3Model)
        models[point]=(P.from_pretrained(checkpoint,local_files_only=True),
            M.from_pretrained(checkpoint,local_files_only=True,use_safetensors=True).eval().to(device))
    proc,model=models[point]
    with Image.open(job['image']) as source:
        image=source.convert('RGB')
    w,h=image.size
    if point:
        pts=[[x*w,y*h] for x,y,_ in job['points']]
        inp=proc(images=image,input_points=[[pts]],input_labels=[[[p[2] for p in job['points']]]],return_tensors='pt').to(device)
        pred=model(**inp)
        best=pred.iou_scores[0,0].argmax().item()
        logits=proc.post_process_masks(pred.pred_masks.cpu(),inp['original_sizes'].cpu(),binarize=False)[0][0,best]
        mask=logits.sigmoid()>job['threshold']
    else:
        if last!=(job['image'],job['mtime']):
            inp=proc(images=image,return_tensors='pt')
            features=model.get_vision_features(pixel_values=inp.pixel_values.to(device))
            last=job['image'],job['mtime']
        params={}
        if job['boxes']:
            boxes=[[x*w,y*h,u*w,v*h] for x,y,u,v,_ in job['boxes']]
            params=dict(input_boxes=[boxes],input_boxes_labels=[[b[4] for b in job['boxes']]],original_sizes=[[h,w]])
        tokens=proc(text=job['text'],return_tensors='pt',**params).to(device)
        tokens.pop('original_sizes',None)
        result=model(vision_embeds=features,**tokens)
        mask=proc.post_process_semantic_segmentation(result,threshold=job['threshold'],target_sizes=[(h,w)])[0].bool()
    data=io.BytesIO()
    Image.fromarray(mask.cpu().numpy()).save(data,'PNG')
    return dict(png=base64.b64encode(data.getvalue()).decode(),pixels=int(mask.sum()),device=device)


def infer_with_fallback(job):
    global device, last, features
    try:
        return infer(job)
    except torch.cuda.OutOfMemoryError:
        if device != 'cuda':
            raise
    # Leave the except block first so that the failed CUDA frame is collectible.
    print('SAM 3: GPU memory exhausted. Retrying on CPU for this worker.',file=sys.stderr,flush=True)
    last=features=None
    models.clear()
    gc.collect()
    torch.cuda.empty_cache()
    device='cpu'
    return infer(job)


if __name__=='__main__':
    for line in sys.stdin:
        try:
            print(json.dumps(infer_with_fallback(json.loads(line))),flush=True)
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            if device=='cuda':torch.cuda.empty_cache()
            print(json.dumps(dict(error=type(exc).__name__)),flush=True)
