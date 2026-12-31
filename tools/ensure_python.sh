# Runs inside deploy.sh. Prefer a supported system Python without modifying it.
if [[ -n ${PYTHON:-} ]]; then
    py="$PYTHON"
else
    py=""
    for candidate in python3.11 python3.12 python3.10 python3; do
        if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys,venv; sys.exit(not ((3,10)<=sys.version_info[:2]<=(3,12)))' 2>/dev/null; then
            py="$candidate"
            break
        fi
    done
    if [[ -z "$py" ]]; then
        echo 'Installing project-local Python 3.11 with uv ...'
        mkdir -p .runtime
        if command -v uv >/dev/null; then
            uv_cmd=uv
        else
            uv_cmd="$PWD/.runtime/uv/bin/uv"
            if [[ ! -x "$uv_cmd" ]]; then
                python3 -m pip install --target "$PWD/.runtime/uv" --only-binary=:all: 'uv==0.9.18' || {
                    echo 'Please install Python 3.11 with venv and pip, or set PYTHON to a supported interpreter.' >&2
                    exit 1
                }
            fi
        fi
        export UV_PYTHON_INSTALL_DIR="$PWD/.runtime/python"
        "$uv_cmd" python install --no-bin 3.11
        py=$("$uv_cmd" python find --managed-python 3.11)
    fi
fi
"$py" -c 'import sys; sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,12) else "Expected Python 3.10 through 3.12 with venv")'
"$py" -m venv .venv
