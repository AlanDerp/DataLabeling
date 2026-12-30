"""Independent, offline SAM 3 semantic inference worker."""
import argparse
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid


VIEWS = ('forward', 'forward_hd')
LOCAL_CHECKPOINT = Path.home() / 'Documents/ChatGPT/WorkpPreperation/models/facebook/sam3'


@dataclass(frozen=True)
class BoxPrompt:
    boxes: tuple[tuple[float, ...], ...]
    box_labels: tuple[int, ...]


@dataclass(frozen=True)
class Prompt:
    class_id: int
    name: str
    text: str
    threshold: float
    view_boxes: dict[str, BoxPrompt]


def read_boxes(data: dict, class_id: int) -> BoxPrompt:
    boxes, labels = data.get('boxes', []), data.get('box_labels', [])
    if not isinstance(boxes, list) or not isinstance(labels, list) or len(boxes) != len(labels):
        raise ValueError(f'Class {class_id}: boxes and box_labels must be equal-length arrays.')
    if any(type(label) is not int or label not in (0, 1) for label in labels):
        raise ValueError(f'Class {class_id}: box labels must be 0 or 1.')
    for box in boxes:
        if (not isinstance(box, list) or len(box) != 4 or
                any(type(x) not in (int, float) or not 0 <= x <= 1 for x in box) or
                box[0] >= box[2] or box[1] >= box[3]):
            raise ValueError(f'Class {class_id}: boxes require normalized [xmin,ymin,xmax,ymax].')
    return BoxPrompt(tuple(tuple(box) for box in boxes), tuple(labels))


def read_request(path: Path) -> tuple[dict[str, Path], list[Prompt]]:
    data = json.loads(path.read_bytes())
    if not isinstance(data, dict):
        raise ValueError('The request must be a JSON object.')
    images, classes = data.get('images'), data.get('classes')
    if not isinstance(images, dict) or not images or images.keys() - set(VIEWS):
        raise ValueError('images must map forward and/or forward_hd to file paths.')
    resolved = {}
    for view, value in images.items():
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'{view}: expected a local image file path.')
        image = (path.parent / value).resolve()
        if not image.is_file():
            raise ValueError(f'{view}: image does not exist: {image}')
        resolved[view] = image
    if not isinstance(classes, list) or not classes:
        raise ValueError('classes must be a nonempty array.')
    prompts, class_ids = [], set()
    for item in classes:
        if not isinstance(item, dict):
            raise ValueError('Each class must be a JSON object.')
        class_id, text, threshold = item.get('id'), item.get('text'), item.get('threshold', .5)
        if type(class_id) is not int or not 0 < class_id <= 0xffffffff or class_id in class_ids:
            raise ValueError('Class ids must be unique positive uint32 integers.')
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'Class {class_id}: text must be nonempty.')
        name = item.get('name', text.strip())
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f'Class {class_id}: name must be nonempty.')
        if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
            raise ValueError(f'Class {class_id}: threshold must be in [0, 1].')
        view_boxes = item.get('view_boxes', {})
        if not isinstance(view_boxes, dict) or view_boxes.keys() - images.keys():
            raise ValueError(f'Class {class_id}: view_boxes may only name requested views.')
        if any(not isinstance(prompt, dict) for prompt in view_boxes.values()):
            raise ValueError(f'Class {class_id}: each view_boxes value must be an object.')
        resolved_boxes = {view: read_boxes(boxes, class_id) for view, boxes in view_boxes.items()}
        if 'boxes' in item or 'box_labels' in item:
            if 'view_boxes' in item or len(images) != 1:
                raise ValueError(f'Class {class_id}: specify boxes by view for a multi-view job.')
            resolved_boxes[next(iter(images))] = read_boxes(item, class_id)
        class_ids.add(class_id)
        prompts.append(Prompt(class_id, name.strip(), text.strip(), float(threshold), resolved_boxes))
    return resolved, prompts


def checkpoint_path(explicit: Path | None) -> Path:
    """Resolve an explicit, configured, bundled, or existing local model directory."""
    configured = os.environ.get('CARGO_SAM3_CHECKPOINT')
    choices = [explicit] if explicit is not None else (
        [Path(configured)] if configured else [Path(__file__).resolve().parents[1] / 'model', LOCAL_CHECKPOINT]
    )
    for base in choices:
        base = base.expanduser().resolve()
        if (base / 'model.safetensors').is_file() and (base / 'config.json').is_file():
            return base
    raise ValueError('SAM 3 checkpoint unavailable. Use --checkpoint or CARGO_SAM3_CHECKPOINT with the local model directory.')


def emit(event: str, **data) -> None:
    print(json.dumps({'event': event, **data}, ensure_ascii=False), flush=True)


def infer(request: Path, output: Path, checkpoint: Path, *, device: str, threads: int) -> dict:
    images, prompts = read_request(request)
    if threads < 1:
        raise ValueError('threads must be positive.')
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['TRANSFORMERS_OFFLINE'] = '1'
    os.environ['HF_HUB_DISABLE_TELEMETRY'] = '1'
    import torch
    from PIL import Image
    from transformers import Sam3Model, Sam3Processor

    if device == 'cuda' and not torch.cuda.is_available():
        raise RuntimeError('CUDA is unavailable. Check the NVIDIA driver and GPU access, or select --device cpu.')
    torch.set_num_threads(threads)
    output.mkdir(parents=True, exist_ok=True)
    begin = time.perf_counter()
    emit('loading', device=device)
    processor = Sam3Processor.from_pretrained(checkpoint, local_files_only=True)
    model = Sam3Model.from_pretrained(checkpoint, local_files_only=True, use_safetensors=True).eval().to(device)
    revision_path = checkpoint / 'REVISION'
    revision = revision_path.read_text().strip() if revision_path.is_file() else None
    result = {
        'schema_version': 1, 'model': 'facebook/sam3',
        'checkpoint_revision': revision,
        'device': torch.cuda.get_device_name() if device == 'cuda' else 'cpu',
        'head': 'semantic', 'torch': torch.__version__,
        'classes': [dict(id=p.class_id, name=p.name, text=p.text, threshold=p.threshold,
                         view_boxes={view: dict(boxes=spec.boxes, box_labels=spec.box_labels)
                                     for view, spec in p.view_boxes.items()}) for p in prompts],
        'views': {},
    }
    job = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix='.sam3-', dir=output) as temp, torch.inference_mode():
        staging = Path(temp)
        drafts = staging / 'masks'
        drafts.mkdir()
        for view, path in images.items():
            encoded = path.read_bytes()
            with Image.open(BytesIO(encoded)) as source:
                image = source.convert('RGB')
            width, height = image.size
            tokens = processor(images=image, return_tensors='pt')
            vision = model.get_vision_features(pixel_values=tokens.pixel_values.to(device))
            masks, pixels = {}, {}
            for prompt in prompts:
                parameters = {}
                view_prompt = prompt.view_boxes.get(view)
                if view_prompt and view_prompt.boxes:
                    scale = (width, height, width, height)
                    boxes = [[position * unit for position, unit in zip(box, scale)] for box in view_prompt.boxes]
                    parameters = dict(input_boxes=[boxes], input_boxes_labels=[list(view_prompt.box_labels)],
                                      original_sizes=[[height, width]])
                text = processor(text=prompt.text, return_tensors='pt', **parameters).to(device)
                text.pop('original_sizes', None)
                prediction = model(vision_embeds=vision, **text)
                mask = processor.post_process_semantic_segmentation(
                    prediction, threshold=prompt.threshold, target_sizes=[(height, width)]
                )[0].bool()
                filename = f'{view}_{prompt.class_id}.png'
                Image.fromarray(mask.cpu().numpy()).save(drafts / filename)
                key = str(prompt.class_id)
                pixels[key] = int(mask.sum())
                masks[key] = f'masks-{job}/{filename}'
                emit('mask', view=view, class_id=prompt.class_id, foreground_pixels=pixels[key])
            result['views'][view] = {
                'image_size': [width, height], 'image_sha256': hashlib.sha256(encoded).hexdigest(),
                'masks': masks, 'foreground_pixels': pixels,
            }
        result['elapsed_seconds'] = round(time.perf_counter() - begin, 3)
        manifest = staging / 'result.json'
        manifest.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        drafts.replace(output / f'masks-{job}')
        manifest.replace(output / 'result.json')
    emit('completed', result=str(output / 'result.json'))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--checkpoint', type=Path)
    parser.add_argument('--device', choices=('cuda', 'cpu'), default='cuda')
    parser.add_argument('--threads', type=int, default=8)
    args = parser.parse_args(argv)
    try:
        infer(args.request, args.output, checkpoint_path(args.checkpoint), device=args.device, threads=args.threads)
    except (KeyError, ValueError, OSError, RuntimeError) as error:
        print(json.dumps({'event': 'error', 'message': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
