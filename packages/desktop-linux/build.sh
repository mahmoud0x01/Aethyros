#!/usr/bin/env bash
# Builds Aethyros for Linux (x86_64 AppImage): the engine sidecar, a self-contained Python runtime with the service, the
# web interface, and the Tauri window. Run on Linux x86_64 with: bun 1.3.14, Node 22+, Rust, uv, npm, and the Tauri
# system libraries (libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf file).
#
#   packages/desktop-linux/build.sh            everything
#   SKIP_ENGINE=1 ... build.sh                 reuse packages/desktop/out/main
#
# Output: packages/desktop-linux/src-tauri/target/release/bundle/appimage/Aethyros_<version>_amd64.AppImage
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
out=$here/build/resources
node_bin=${AETHYROS_NODE_BINARY:-$(command -v node)}
python_version=${AETHYROS_PYTHON_VERSION:-3.12}

echo "== engine"
if [ -z "${SKIP_ENGINE:-}" ]; then
  (cd "$repo" && bun install --ignore-scripts)
  (cd "$repo/packages/opencode" && AETHYROS_ENGINE_CHANNEL=${AETHYROS_ENGINE_CHANNEL:-fork} bun script/build-node.ts)
  (cd "$repo/packages/desktop" && rm -rf out && NODE_OPTIONS=--max-old-space-size=4096 ./node_modules/.bin/vite build --config sidecar.vite.config.ts)
fi
engine_out=${AETHYROS_ENGINE_OUT:-$repo/packages/desktop/out/main}
[ -f "$engine_out/sidecar.js" ] || { echo "no engine build at $engine_out"; exit 1; }

echo "== resources"
rm -rf "$out" && mkdir -p "$out/bin" "$out/sidecar/out" "$out/Licenses" "$out/python"
"$node_bin" -e 'if (+process.versions.node.split(".")[0] < 22) { console.error("Node 22+ needed"); process.exit(1) }'
cp "$node_bin" "$out/bin/node"
cp "$repo/packages/desktop-native/Scripts/sidecar-host.mjs" "$out/sidecar/"
cp -a "$engine_out" "$out/sidecar/out/main"
printf '{"name":"aethyros-engine-sidecar","private":true,"type":"module"}\n' > "$out/sidecar/package.json"
(cd "$out/sidecar" && npm install --no-save --no-package-lock --omit=dev --no-audit --no-fund \
  @lydell/node-pty-linux-x64@1.2.0-beta.12 @parcel/watcher-linux-x64-glibc@2.5.1 @msgpackr-extract/msgpackr-extract-linux-x64@3.0.4)
# musl builds are for Alpine; glibc systems never load them, and the AppImage tools cannot read them.
find "$out/sidecar/node_modules" -name "*musl*" -exec rm -rf {} + 2>/dev/null || true

echo "== python"
python_home=$(uv python find "$python_version" --managed-python 2>/dev/null || true)
[ -n "$python_home" ] || { uv python install "$python_version"; python_home=$(uv python find "$python_version" --managed-python); }
python_root=$(readlink -f "$(dirname "$(readlink -f "$python_home")")/..")
cp -a "$python_root/." "$out/python/"
[ ! -L "$out/python" ] || { echo "python copy is a link"; exit 1; }
find "$out/python" -name EXTERNALLY-MANAGED -delete
py=$out/python/bin/python3.12
"$py" -m pip install --quiet --no-warn-script-location --disable-pip-version-check \
  "fastapi>=0.115,<1" "httpx>=0.27,<1" "psycopg[binary]>=3.2,<4" "uvicorn>=0.32,<1" pgserver
# Tests, caches and headers are not needed to run.
find "$out/python" -depth \( -name __pycache__ -o -name tests -o -name test -o -name idle_test \) -type d -exec rm -rf {} + 2>/dev/null || true
rm -f "$out/python/lib/python3.12/lib-dynload/_tkinter"*.so
rm -rf "$out/python/include" "$out/python/lib/python3.12/ensurepip" "$out/python/lib/python3.12/idlelib" "$out/python/lib/python3.12/tkinter" "$out/python/lib/tcl"* "$out/python/lib/tk"* "$out/python/lib/itcl"* "$out/python/lib/thread"*

echo "== service and interface"
mkdir -p "$out/aethyros"
cp "$repo/packages/aethyros/aethyros/"*.py "$repo/packages/aethyros/aethyros/"*.sql "$out/aethyros/"
cp -a "$here/ui" "$out/ui"
cp "$repo/LICENSE" "$out/Licenses/LICENSE.txt"
cp "$repo/THIRD-PARTY-NOTICES.md" "$out/Licenses/THIRD-PARTY-NOTICES.txt"
du -sh "$out"/*

echo "== window and AppImage"
cd "$here"
[ -x node_modules/.bin/tauri ] || npm install --no-audit --no-fund
NO_STRIP=true ./node_modules/.bin/tauri build --bundles appimage
ls -la "$here/src-tauri/target/release/bundle/appimage/"
