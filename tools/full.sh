#!/usr/bin/env bash
# Called by deploy.sh at the repository root.
set -euo pipefail
export CARGO_DUST_MODELS=${CARGO_DUST_MODELS:-"$PWD/models/dust"}
export CARGO_SAM3_CHECKPOINT=${CARGO_SAM3_CHECKPOINT:-"$PWD/models/sam3"}
export CARGO_BACKEND=${CARGO_BACKEND:-auto}
if [[ "$CARGO_BACKEND" == auto ]]; then
    free_mib=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null | sed -n '1p' || true)
    if [[ ${CUDA_VISIBLE_DEVICES-unset} != "" && ${CUDA_VISIBLE_DEVICES-} != -1 && "$free_mib" =~ ^[0-9]+$ ]] && (( free_mib >= 2048 )); then
        CARGO_BACKEND=gpu
    else
        CARGO_BACKEND=cpu
    fi
fi
if [[ "$CARGO_BACKEND" != gpu && "$CARGO_BACKEND" != cpu ]]; then
    echo 'CARGO_BACKEND must be cpu, gpu or auto' >&2
    exit 2
fi
echo "Cargo Studio V2 · $CARGO_BACKEND"
"$CARGO_PYTHON" tools/models.py
export PIP_DISABLE_PIP_VERSION_CHECK=1
# Compare installed distributions before calling pip so a warm start works offline.
installed() {
    local binary="$1"
    shift
    "$binary" - "$@" <<'PY'
from importlib.metadata import version, PackageNotFoundError
from pathlib import Path
import sys

def lines(items):
    for item in items:
        if item.endswith(".txt") and not item.startswith("-r "):
            yield from lines(Path(item).read_text().splitlines())
        elif item.startswith('-r '):
            yield from lines([item[3:]])
        elif item and not item.startswith('#'):
            yield item
try:
    for item in lines(sys.argv[1:]):
        package, wanted = item.strip().split('==')
        current = version(package)
        if current != wanted and ('+' in wanted or current.partition('+')[0] != wanted):
            sys.exit(1)
except PackageNotFoundError:
    sys.exit(1)
PY
}
if [[ "$CARGO_BACKEND" == cpu ]]; then
    backend=${CARGO_CPU_PYTHON:-"$PWD/.venv-cpu/bin/python"}
    if [[ -z ${CARGO_CPU_PYTHON:-} ]]; then
        if [[ ! -x "$backend" ]]; then "$CARGO_PYTHON" -m venv .venv-cpu; fi
        if ! installed "$backend" requirements-cpu.txt torch==2.14.1+cpu; then
            "$backend" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.14.1 torchvision==0.29.2
            "$backend" -m pip install -r requirements-cpu.txt
        fi
    fi
    export CARGO_SAM3_PYTHON=${CARGO_SAM3_PYTHON:-"$backend"}
    "$backend" -c 'import torch, onnxruntime, scipy, cv2'
else
    backend=${CARGO_GPU_PYTHON:-"$PWD/.venv-gpu/bin/python"}
    if [[ -z ${CARGO_GPU_PYTHON:-} ]]; then
        if [[ ! -x "$backend" ]]; then "$CARGO_PYTHON" -m venv .venv-gpu; fi
        if ! installed "$backend" requirements.txt torch==2.7.0+cu128 cuda-bindings==12.9.11 tensorrt-cu12==10.13.3.9; then
            "$backend" -m pip install -r requirements.txt
            "$backend" -m pip install --index-url https://download.pytorch.org/whl/cu128 torch==2.7.0
            "$backend" -m pip install cuda-bindings==12.9.11 tensorrt-cu12==10.13.3.9
        fi
    fi
    if [[ -z ${CARGO_SAM3_PYTHON:-} ]]; then
        export CARGO_SAM3_PYTHON="$PWD/.venv-sam/bin/python"
        if [[ ! -x "$CARGO_SAM3_PYTHON" ]]; then "${SAM_PYTHON:-$CARGO_PYTHON}" -m venv .venv-sam; fi
        if ! installed "$CARGO_SAM3_PYTHON" requirements-sam.txt; then
            "$CARGO_SAM3_PYTHON" -m pip install -r requirements-sam.txt
        fi
    fi
    "$backend" -c 'import torch, tensorrt, cuda.bindings.nvrtc, cv2; assert torch.cuda.is_available(), "CUDA unavailable. Try CARGO_BACKEND=cpu bash deploy.sh"'
    # Only use the pinned original engine on the hardware it was built for.
    if [[ ${CARGO_REBUILD_ENGINE:-0} == 1 ]]; then
        unset CARGO_DUST_ENGINE
        "$backend" dust_elevation/build_engine.py
    elif [[ -z ${CARGO_DUST_ENGINE:-} ]]; then
        if "$backend" -c 'import torch, tensorrt, sys; sys.exit(not (torch.cuda.get_device_name(0)=="NVIDIA GeForce RTX 4070 Ti SUPER" and tensorrt.__version__=="10.13.3.9"))' &&
           "$CARGO_PYTHON" tools/models.py --original-engine; then
            export CARGO_DUST_ENGINE="$CARGO_DUST_MODELS/original.engine"
        elif [[ ! -s "$CARGO_DUST_MODELS/dust_fp16.engine" ]]; then
            "$backend" dust_elevation/build_engine.py
        fi
    fi
fi
"$CARGO_SAM3_PYTHON" -c 'from transformers import Sam3Model,Sam3Processor,Sam3TrackerModel,Sam3TrackerProcessor'
if [[ ${1:-} == --check-models ]]; then
    "$backend" cargo_glass_v2/check_models.py dust
    exec "$backend" cargo_glass_v2/check_models.py sam
fi
export CARGO_PYTHON="$backend"
exec bash deploy.sh run "$@"
