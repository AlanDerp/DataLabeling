#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
export PYTHONPATH="$PWD/releases/cargo-central-1.2.0-rc3${CARGO_TRT_LIBS:+:$CARGO_TRT_LIBS}"
if [[ -z ${CARGO_PYTHON:-} ]]; then
    if [[ ! -x .venv/bin/python ]]; then
        py=${PYTHON:-python3}
        if [[ -z ${PYTHON:-} ]] && command -v python3.11 >/dev/null; then py=python3.11; fi
        "$py" -c 'import sys; assert (3,10)<=sys.version_info[:2]<=(3,12), "Set PYTHON to Python 3.10, 3.11 or 3.12 with venv"'
        "$py" -m venv .venv
    fi
    export CARGO_PYTHON="$PWD/.venv/bin/python"
    if ! "$CARGO_PYTHON" -c 'import importlib.metadata as m,sys; sys.exit(any(m.version(k)!=v for k,v in (line.strip().split("==") for line in open("requirements.txt") if line.strip())))' 2>/dev/null; then
        "$CARGO_PYTHON" -m pip install --disable-pip-version-check --only-binary=:all: -r requirements.txt
    fi
fi
"$CARGO_PYTHON" -c 'import numpy, PIL, cv2, yaml, sqlite3'
mode=demo
if [[ -n ${CARGO_DATA:-} ]]; then mode=external; fi
data=${CARGO_DATA:-"$PWD/.runtime/demo-data"}
state=${CARGO_STATE:-"$PWD/.runtime/$mode-state"}
port=${CARGO_PORT:-8789}
action=${1:-run}
if (( $# )); then shift; fi
case "$action" in
    full) exec bash tools/full.sh "$@" ;;
    test)
        (cd cargo_glass_v2 && "$CARGO_PYTHON" -m unittest discover -v)
        (cd releases/cargo-central-1.2.0-rc3 && "$CARGO_PYTHON" -m unittest cargo_central.test_permissions cargo_central.test_flow)
        exec "$CARGO_PYTHON" tools/smoke.py ;;
    check) exec "$CARGO_PYTHON" tools/smoke.py ;;
    run|init|center) ;;
    *) echo 'Usage: bash deploy.sh [run|full|init|test|check|center]' >&2; exit 2 ;;
esac
if [[ "$action" == run ]]; then
    for arg in "$@"; do
        case "$arg" in --wifi*|--tailscale-review*)
            if [[ "$mode" == demo ]]; then echo '演示仅限本机。外部访问需配置 CARGO_DATA。' >&2; exit 2; fi ;;
        --cert*|--key*) ;;
        --*) echo '请用 CARGO_DATA、CARGO_STATE、CARGO_PORT 配置路径和端口。' >&2; exit 2 ;;
        esac
    done
fi
"$CARGO_PYTHON" cargo_glass_v2/bootstrap.py "$data" "$state" "$mode"
case "$action" in
    init) echo "State: $state" ;;
    center)
        case ${1:-} in user|disable|import) ;; *) echo 'center user NAME ROLE | disable NAME | import PATH TITLE ANNOTATOR REVIEWER'; exit 2 ;; esac
        exec "$CARGO_PYTHON" -m cargo_central --data "$state/center" "$@" ;;
    run) exec "$CARGO_PYTHON" cargo_glass_v2/server.py --data "$data" --state "$state" --port "$port" "$@" ;;
esac
