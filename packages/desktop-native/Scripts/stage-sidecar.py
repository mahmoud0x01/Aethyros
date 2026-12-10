#!/usr/bin/env python3
"""Stage the Aethyros Engine sidecar for the app bundle: the engine built from source (packages/desktop/out/main), the
host script, and the engine's native dependencies for this Mac (node-pty, the file watcher, msgpackr).

    Scripts/stage-sidecar.py <destination> [--source /Applications/Aethyros.app]

With --source, the native dependencies are copied from an installed Aethyros instead of being installed with npm.
"""

import argparse
import json
import platform
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve()
ENGINE_OUT = HERE.parents[2] / "desktop/out/main"
NATIVE = {"@lydell/node-pty-darwin-{arch}": "1.2.0-beta.12", "@parcel/watcher-darwin-{arch}": "2.5.1",
          "@msgpackr-extract/msgpackr-extract-darwin-{arch}": "3.0.4"}


def stage(destination: Path, source: Path | None = None) -> None:
    if not (ENGINE_OUT / "sidecar.js").is_file():
        raise SystemExit(f"Build the engine first: no {ENGINE_OUT}/sidecar.js (see the README, Building from source)")
    destination.mkdir(parents=True, exist_ok=False)
    shutil.copytree(ENGINE_OUT, destination / "out/main", symlinks=True)
    shutil.copy2(HERE.with_name("sidecar-host.mjs"), destination / "sidecar-host.mjs")
    (destination / "package.json").write_text(json.dumps({"name": "aethyros-engine-sidecar", "private": True, "type": "module"}) + "\n")
    installed = source / "Contents/Resources/sidecar/node_modules" if source else None
    if installed and installed.is_dir():
        shutil.copytree(installed, destination / "node_modules", symlinks=True)
        return
    arch = "arm64" if platform.machine() == "arm64" else "x64"
    packages = [f"{name.format(arch=arch)}@{version}" for name, version in NATIVE.items()]
    subprocess.run(["npm", "install", "--no-save", "--no-package-lock", "--omit=dev", "--no-audit", "--no-fund", *packages],
                   cwd=destination, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("destination", type=Path)
    parser.add_argument("--source", type=Path, default=None, help="an installed Aethyros.app to take the native dependencies from")
    args = parser.parse_args()
    stage(args.destination, args.source)
