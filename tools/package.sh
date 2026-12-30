#!/usr/bin/env bash
# Archive the committed application only, excluding any previous distribution archives.
set -euo pipefail
cd "$(dirname "$0")/.."
git diff --quiet HEAD -- . ':!dist' || { echo 'Commit source changes before packaging.' >&2; exit 1; }
mkdir -p dist
name=DataLabeling-v2.zip
git archive --format=zip -9 --prefix=DataLabeling/ -o "dist/$name" HEAD -- . ':!dist'
(cd dist && sha256sum "$name" > "$name.sha256")
