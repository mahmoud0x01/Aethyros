#!/bin/bash
# Package the native app.
#   Scripts/package-macos.sh <destination.app>
# Release builds (default) produce Aethyros.app with its own task runtime (portable Python, the task service and an
# embedded PostgreSQL), signed with the hardened runtime. AETHYROS_DIAGNOSTICS_BUILD=1 produces the QA bundle, which
# uses the runtime and database that the QA harness configures and cannot be confused with a release.
# Signing: AETHYROS_SIGN_IDENTITY names a Developer ID; without it the bundle is signed ad hoc ("-").
set -euo pipefail

here=$(cd "$(dirname "$0")/.." && pwd)
destination=${1:?Supply the path for the new native .app bundle}
node_binary=${AETHYROS_NODE_BINARY:-$(command -v node)}
engine_source=${AETHYROS_ENGINE_BUNDLE:-}
diagnostics=${AETHYROS_DIAGNOSTICS_BUILD:-0}
bundle_runtime=${AETHYROS_BUNDLE_RUNTIME:-$([[ $diagnostics == 1 ]] && echo 0 || echo 1)}
identity=${AETHYROS_SIGN_IDENTITY:--}
version=${AETHYROS_VERSION:-1.0.0}
build=${AETHYROS_BUILD:-$(date -u +%Y%m%d%H%M)}
if [[ -e "$destination" || -L "$destination" ]]; then
  echo "Destination already exists: $destination" >&2
  exit 1
fi

scratch=${AETHYROS_SWIFT_BUILD_DIR:-"$here/.build"}
flags=()
if [[ $diagnostics == 1 ]]; then
  flags=(-Xswiftc -DAETHYROS_DIAGNOSTICS)
fi
swift build --package-path "$here" --scratch-path "$scratch" -c release ${flags[@]+"${flags[@]}"}
release=$(swift build --package-path "$here" --scratch-path "$scratch" -c release --show-bin-path)
root=$(mktemp -d "$(dirname "$destination")/.aethyros-package.XXXXXXXX")
trap 'rm -rf "$root"' EXIT
bundle="$root/Aethyros.app"
contents="$bundle/Contents"
mkdir -p "$contents/MacOS" "$contents/Resources/bin"
cp "$release/Aethyros" "$contents/MacOS/Aethyros"
cp "$node_binary" "$contents/Resources/bin/node"
chmod +x "$contents/Resources/bin/node"

# The icon: the Aethyros mark, rendered by Scripts/make-icon.swift into Assets/aethyros-icon-1024.png.
iconset="$root/aethyros.iconset"
mkdir -p "$iconset"
for size in 16 32 128 256 512; do
  sips -z $size $size "$here/Assets/aethyros-icon-1024.png" --out "$iconset/icon_${size}x${size}.png" >/dev/null
  sips -z $((size * 2)) $((size * 2)) "$here/Assets/aethyros-icon-1024.png" --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" -o "$contents/Resources/aethyros.icns"
rm -rf "$iconset"

python3 "$here/Scripts/stage-sidecar.py" ${engine_source:+--source "$engine_source"} "$contents/Resources/sidecar"
cat > "$contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>Aethyros</string>
  <key>CFBundleIdentifier</key><string>com.aethyros.app</string>
  <key>CFBundleName</key><string>Aethyros</string>
  <key>CFBundleDisplayName</key><string>Aethyros</string>
  <key>CFBundleIconFile</key><string>aethyros.icns</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>CFBundleVersion</key><string>$build</string>
  <key>LSMinimumSystemVersion</key><string>26.0</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSHumanReadableCopyright</key><string>© 2026 Aethyros</string>
</dict>
</plist>
PLIST
if [[ $diagnostics == 1 ]]; then
  /usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier com.aethyros.app.qa' \
    -c 'Set :CFBundleDisplayName Aethyros QA' -c 'Add :LSUIElement bool true' "$contents/Info.plist"
fi
# Third-party licenses: the Aethyros Engine began as a fork of an MIT-licensed engine, whose notice must ship with it.
mkdir -p "$contents/Resources/Licenses"
cp "$here"/Assets/Licenses/*.txt "$contents/Resources/Licenses/"
mkdir -p "$contents/Resources/aethyros"
cp "$here"/../aethyros/aethyros/*.py "$here"/../aethyros/aethyros/*.sql "$here"/../aethyros/aethyros/*.mjs "$contents/Resources/aethyros/"
if [[ $bundle_runtime == 1 ]]; then
  "$here/Scripts/stage-runtime.sh" "$contents/Resources/python"
fi
# A manifest of what went in.
{
  echo "Aethyros $version ($build)"
  echo "native: $(git -C "$here" rev-parse --short HEAD 2>/dev/null || echo unknown)$(git -C "$here" diff --quiet 2>/dev/null || echo '+changes')"
  echo "node: $("$contents/Resources/bin/node" --version)"
  echo "engine: built from source${engine_source:+, native modules from $engine_source}"
  [[ $bundle_runtime == 1 ]] && "$contents/Resources/python/bin/python3.12" -E -s -c \
    'import sys, importlib.metadata as m; print("python:", sys.version.split()[0]); [print("  " + d.metadata["Name"] + " " + d.version) for d in sorted(m.distributions(), key=lambda d: d.metadata["Name"].lower())]'
  echo "diagnostics: $diagnostics"
} > "$contents/Resources/manifest.txt"

# Sign every Mach-O inside first, then the app, all with the hardened runtime. The bundle holds no nested bundles
# (checked below), so the inner files can be signed in any order.
entitlements="$here/Scripts/aethyros.entitlements"
if [[ -n $(find "$contents/Resources" \( -name '*.app' -o -name '*.framework' -o -name '*.bundle' \) -print -quit) ]]; then
  echo "Nested bundles need inside-out signing; not supported by this script" >&2
  exit 1
fi
signed=0
while IFS= read -r -d '' file; do
  if file -b "$file" | grep -q 'Mach-O'; then
    codesign --force --options runtime --timestamp=none --entitlements "$entitlements" --sign "$identity" "$file"
    signed=$((signed + 1))
  fi
done < <(find "$contents" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' -o -name '*.node' \) ! -path "$contents/MacOS/*" -print0)
echo "signed $signed inner binaries"
codesign --force --options runtime --timestamp=none --entitlements "$entitlements" --sign "$identity" "$bundle"
codesign --verify --deep --strict --verbose=1 "$bundle"
mv "$bundle" "$destination"
echo "packaged $destination ($(du -sh "$destination" | cut -f1))"
