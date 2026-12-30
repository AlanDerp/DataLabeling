#!/usr/bin/env bash
# Called from deploy.sh at repository root. All large files stay local.
set -euo pipefail
export CARGO_DUST_MODELS=${CARGO_DUST_MODELS:-"$PWD/models/dust"}
export CARGO_SAM3_CHECKPOINT=${CARGO_SAM3_CHECKPOINT:-"$PWD/models/sam3"}
for file in "$CARGO_DUST_MODELS/dust.onnx" "$CARGO_DUST_MODELS/fusion.pt" "$CARGO_SAM3_CHECKPOINT/model.safetensors"; do
    [[ -s "$file" ]] || { echo "缺少 $file，请先按 AGENT.md 准备模型。" >&2; exit 2; }
done
if [[ -z ${CARGO_GPU_PYTHON:-} ]]; then
    if [[ ! -x .venv-gpu/bin/python ]]; then "$CARGO_PYTHON" -m venv .venv-gpu; fi
    gpu="$PWD/.venv-gpu/bin/python"
    "$gpu" -m pip install -r requirements.txt
    "$gpu" -m pip install --index-url https://download.pytorch.org/whl/cu128 torch==2.7.0
    "$gpu" -m pip install cuda-bindings==12.9.11 tensorrt-cu12==10.13.3.9
else
    gpu="$CARGO_GPU_PYTHON"
fi
if [[ -z ${CARGO_SAM3_PYTHON:-} ]]; then
    if [[ ! -x .venv-sam/bin/python ]]; then "${SAM_PYTHON:-$CARGO_PYTHON}" -m venv .venv-sam; fi
    export CARGO_SAM3_PYTHON="$PWD/.venv-sam/bin/python"
    "$CARGO_SAM3_PYTHON" -m pip install -r requirements-sam.txt
fi
"$gpu" -c 'import torch, tensorrt, cuda.bindings.nvrtc, cv2; assert torch.cuda.is_available(), "CUDA unavailable"'
"$CARGO_SAM3_PYTHON" -c 'from transformers import Sam3Model,Sam3Processor,Sam3TrackerModel,Sam3TrackerProcessor'
if [[ ! -s "$CARGO_DUST_MODELS/dust_fp16.engine" || ${CARGO_REBUILD_ENGINE:-0} == 1 ]]; then
    "$gpu" dust_elevation/build_engine.py
fi
"$gpu" cargo_glass_v2/check_models.py dust
"$gpu" cargo_glass_v2/check_models.py sam
export CARGO_PYTHON="$gpu"
exec bash deploy.sh run "$@"
