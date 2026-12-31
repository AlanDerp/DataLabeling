"""Restore the exact V2 inference release using an existing Git clone, files, or HTTPS."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
REVISION = "6dc96b93160e4a076453b5e39515570f291d3894"
BASE = f"https://raw.githubusercontent.com/AlanDerp/DataLabeling/{REVISION}/"
SAM = "models/sam3/model.safetensors"
ENGINE = "reference/rtx4070ti-super-trt10.13.3.9/original.engine"
ENGINE_HASH = "7ac95758cda2af6540c8d535e008c31cb8cb33f66144c4ab1a9d0f0eedfb7e84"
BLOCK = 1024 * 1024


def manifest(name):
    entries = {}
    for line in (ROOT / name).read_text().splitlines():
        digest, path = line.split("  ", 1)
        if not path.startswith("models/") or ".." in Path(path).parts or len(digest) != 64:
            raise ValueError(f"Invalid manifest entry in {name}")
        entries[path] = digest
    return entries


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while data := f.read(BLOCK):
            h.update(data)
    return h.hexdigest()


class Release:
    def __init__(self):
        self.source = os.getenv("CARGO_MODEL_SOURCE")
        self.git = bool(not self.source and (ROOT / ".git").exists() and shutil.which("git") and
                        subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", REVISION + "^{commit}"],
                                       stderr=subprocess.DEVNULL).returncode == 0)

    def copy(self, name, out):
        if self.source:
            with (Path(self.source) / name).open("rb") as src:
                shutil.copyfileobj(src, out, BLOCK)
        elif self.git:
            subprocess.run(["git", "-C", str(ROOT), "cat-file", "blob", REVISION + ":" + name],
                           stdout=out, check=True)
        else:
            req = urllib.request.Request(BASE + name, headers={"User-Agent": "DataLabeling-V2"})
            with closing(urllib.request.urlopen(req, timeout=120)) as src:
                shutil.copyfileobj(src, out, BLOCK)

    def install(self, name, expected, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and digest(dest) == expected:
            return dest
        if dest.exists():
            raise RuntimeError(f"Existing file differs from release. Move it aside before retrying: {dest}")
        attempts = 1 if self.git or self.source else 5
        for i in range(attempts):
            try:
                with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                    part = Path(tmp) / "download"
                    with part.open("wb") as out:
                        self.copy(name, out)
                    if digest(part) != expected:
                        raise OSError(f"Checksum mismatch for {name}")
                    part.replace(dest)
                return dest
            except OSError as exc:
                if i == attempts - 1:
                    raise
                print(f"Retry {name}: {exc}", file=sys.stderr, flush=True)
                time.sleep(2**i)


def assemble(release, expected, dest):
    # Only append a verified contiguous prefix. Recheck it on each restart.
    parts = manifest("parts.sha256")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if digest(dest) == expected:
            return
        raise RuntimeError(f"Existing checkpoint differs from release. Move it aside before retrying: {dest}")
    partial = dest.with_suffix(".safetensors.partial")
    with partial.open("a+b") as out:
        out.seek(0)
        pending = list(parts)
        while pending:
            pos = out.tell()
            data = out.read(48 * BLOCK)
            if not data or hashlib.sha256(data).hexdigest() != parts[pending[0]]:
                out.seek(pos)
                break
            pending.pop(0)
        out.truncate()
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp, ThreadPoolExecutor(max_workers=3) as pool:
            # Keep at most three outstanding chunks, even on a slow link.
            def get(name):
                return release.install(name, parts[name], Path(tmp) / Path(name).name)
            jobs = [pool.submit(get, name) for name in pending[:3]]
            for i, name in enumerate(pending):
                path = jobs.pop(0).result()
                with path.open("rb") as src:
                    shutil.copyfileobj(src, out, BLOCK)
                out.flush()
                path.unlink()
                if i + 3 < len(pending):
                    jobs.append(pool.submit(get, pending[i + 3]))
                print(f"SAM 3  {len(parts) - len(pending) + i + 1}/{len(parts)}", flush=True)
    if digest(partial) != expected:
        raise RuntimeError("Assembled checkpoint failed SHA-256 verification")
    partial.replace(dest)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--original-engine", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    release = Release()
    directories = {k: Path(os.getenv(var) or ROOT / "models" / k)
                   for k, var in (("dust","CARGO_DUST_MODELS"), ("sam3","CARGO_SAM3_CHECKPOINT"))}
    runtime = ROOT / ".runtime"
    runtime.mkdir(exist_ok=True)
    with (runtime / "models.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if args.original_engine:
            path = directories["dust"] / "original.engine"
            if args.verify:
                if digest(path) != ENGINE_HASH:
                    raise RuntimeError("Invalid original TensorRT engine")
            else:
                release.install(ENGINE, ENGINE_HASH, path)
            print("Verified original TensorRT engine (SHA-256)")
            return
        entries = manifest("models.sha256")
        # Install license and configuration before assembling the weights.
        for name in sorted(entries, key=lambda n: n == SAM):
            _, group, filename = name.split("/")
            dest = directories[group] / filename
            expected = entries[name]
            if args.verify:
                if not dest.is_file() or digest(dest) != expected:
                    raise RuntimeError(f"Missing or invalid: {dest}")
            elif name == SAM:
                assemble(release, expected, dest)
            else:
                release.install(name, expected, dest)
        print(f"Verified {len(entries)} model files (SHA-256)", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Model setup failed: {exc}") from exc
