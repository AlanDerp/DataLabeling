#!/bin/bash
# Build on Ubuntu 22.04 x86_64 using the Qt environment in requirements.txt.
set -euo pipefail
studio=$(cd "$(dirname "$0")/.." && pwd)
root=$(dirname "$studio")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
python_bin=${STUDIO_PYTHON:-python3}
qt_root=$("$python_bin" -c 'from PyQt6.QtCore import QLibraryInfo as I;print(I.path(I.LibraryPath.TranslationsPath))')
xcb_lib=${XCB_CURSOR_LIB:-/usr/lib/x86_64-linux-gnu/libxcb-cursor.so.0}
mkdir -p "$studio/dist/cargo-studio-1.1.0"
cd "$root"
"$python_bin" -m PyInstaller --noconfirm --name cargo-studio --onedir --noupx \
    --distpath "$work/portable" --workpath "$work/work" --specpath "$work" --paths "$root" \
    --add-data "$studio/upstream/zh_CN.qm:cargo_studio/upstream" \
    --add-data "$studio/packaging/chevron-*.png:cargo_studio/packaging" \
    --add-data "$studio/classes.json:cargo_studio" \
    --add-data "$studio/packaging/cargo-studio.png:cargo_studio/packaging" \
    --add-data "$qt_root/qtbase_zh_CN.qm:PyQt6/Qt6/translations" \
    --add-binary "$xcb_lib:." "$studio/start.py"
stage="$work/安装目录"
mkdir -p "$stage/usr/bin" "$stage/DEBIAN" "$stage/opt" "$stage/usr/share/applications" "$stage/usr/share/icons/hicolor/256x256/apps" "$stage/usr/share/doc/cargo-studio"
cp -a "$work/portable/cargo-studio" "$stage/opt/"
cp -a "$work/portable/cargo-studio/." "$studio/dist/cargo-studio-1.1.0/"
ln -s /opt/cargo-studio/cargo-studio "$stage/usr/bin/cargo-studio"
cp "$studio/packaging/cargo-studio.desktop" "$stage/usr/share/applications/"
cp "$studio/packaging/cargo-studio.png" "$stage/usr/share/icons/hicolor/256x256/apps/"
cp "$studio/LICENSE" "$studio/README.md" "$studio/审核部署.md" "$stage/usr/share/doc/cargo-studio/"
cp -a "$studio/packaging/licenses" "$stage/usr/share/doc/cargo-studio/"
mkdir "$stage/usr/share/doc/cargo-studio/source"
tar -C "$root" --exclude=cargo_studio/dist --exclude='__pycache__' --exclude='*.pyc' -cf - cargo_studio | tar -xf - -C "$stage/usr/share/doc/cargo-studio/source"
mkdir -p "$stage/usr/share/doc/cargo-studio/source/cargo_studio/dist"
cp "$studio/dist/"{run-sam3,build-backend.sh,verify-backend.py,后端部署.md} "$stage/usr/share/doc/cargo-studio/source/cargo_studio/dist/"
cat > "$stage/DEBIAN/control" <<'EOF'
Package: cargo-studio
Version: 1.1.0
Architecture: amd64
Maintainer: Cargo Studio <maintainer@localhost>
Depends: libc6 (>= 2.35), libgl1, libegl1, libfontconfig1, libx11-6, libxcb1, libxcb-image0, libxcb-render-util0, libxkbcommon-x11-0, libxcb-icccm4, libxcb-keysyms1, libxcb-randr0, libxcb-shm0, libxcb-sync1, libxcb-xfixes0, libxcb-render0, libxcb-shape0, libxcb-xkb1, libx11-xcb1, libdbus-1-3, fonts-noto-cjk | fonts-wqy-microhei
Section: graphics
Priority: optional
Description: 舱内点云标注工作台
 双机位辅助标注、离线模型推理、草稿与审核。
EOF
if [[ -n "${SAM_BUNDLE_DIR:-}" ]]; then
    test -x "$SAM_BUNDLE_DIR/run-sam3"
    if [[ $(stat -c %d "$SAM_BUNDLE_DIR") == $(stat -c %d "$stage/opt") ]]; then
        cp -al "$SAM_BUNDLE_DIR" "$stage/opt/cargo-sam3"
    else
        cp -a "$SAM_BUNDLE_DIR" "$stage/opt/cargo-sam3"
    fi
    package="$studio/dist/cargo-studio-1.1.0-offline-amd64.deb"
else
    package="$studio/dist/cargo-studio-1.1.0-desktop-amd64.deb"
fi
size=$(du -sk "$stage/opt" | awk '{sum+=$1} END{print sum}')
echo "Installed-Size: $size" >> "$stage/DEBIAN/control"
DPKG_DEB_THREADS_MAX=4 dpkg-deb --root-owner-group -Zzstd -z1 --build "$stage" "$package.partial"
mv "$package.partial" "$package"
(cd "$studio/dist" && sha256sum "$(basename "$package")" > "$(basename "$package").sha256")
