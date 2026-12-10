#!/usr/bin/env python3
"""Package the Halo renderer with the installed OpenCode Fork v2 runtime on macOS."""

import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import tempfile


BLOCK_SIZE = 4 * 1024 * 1024
APP_NAME = "Opencode Fork v3"
ASAR = "Contents/Resources/app.asar"
PLIST = "Contents/Info.plist"


def asar_index(archive):
    marker, span, payload, length = struct.unpack("<4I", archive.read(16))
    if marker != 4 or span != payload + 4 or not 0 < length <= payload - 4:
        raise ValueError("Invalid Electron archive header")
    raw = archive.read(length)
    return json.loads(raw), span + 8, hashlib.sha256(raw).hexdigest()


def entries(directory, prefix=Path()):
    for name, metadata in directory["files"].items():
        path = prefix / name
        if "files" in metadata:
            yield from entries(metadata, path)
        elif "offset" in metadata:
            yield path, metadata


def index_file(content, offset):
    return {
        "size": len(content),
        "offset": str(offset),
        "integrity": {
            "algorithm": "SHA256",
            "hash": hashlib.sha256(content).hexdigest(),
            "blockSize": BLOCK_SIZE,
            "blocks": [hashlib.sha256(content[start : start + BLOCK_SIZE]).hexdigest()
                       for start in range(0, len(content), BLOCK_SIZE)] or [hashlib.sha256(b"").hexdigest()],
        },
    }


def replace_renderer(source_path, target_path, renderer, expected_hash):
    with source_path.open("rb") as source:
        index, data_start, header_hash = asar_index(source)
        if header_hash != expected_hash:
            raise ValueError("The installed v2 archive does not match its recorded header checksum")
        previous = list(entries(index))
        target_renderer = index["files"]["out"]["files"]["renderer"]
        target_renderer["files"] = {}
        chunks = []
        offset = 0
        for path, metadata in previous:
            if path.parts[:2] == ("out", "renderer"):
                continue
            source_offset = data_start + int(metadata["offset"])
            metadata["offset"] = str(offset)
            chunks.append((source_offset, metadata["size"]))
            offset += metadata["size"]

        for path in sorted(renderer.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Unexpected renderer symlink: {path}")
            if not path.is_file():
                continue
            parent = target_renderer["files"]
            parts = path.relative_to(renderer).parts
            for name in parts[:-1]:
                parent = parent.setdefault(name, {"files": {}})["files"]
            content = path.read_bytes()
            parent[parts[-1]] = index_file(content, offset)
            chunks.append(path)
            offset += len(content)

        header = json.dumps(index, ensure_ascii=False, separators=(",", ":")).encode()
        padding = -len(header) % 4
        payload = 4 + len(header) + padding
        with target_path.open("xb") as target:
            target.write(struct.pack("<4I", 4, payload + 4, payload, len(header)))
            target.write(header)
            target.write(b"\0" * padding)
            for chunk in chunks:
                if isinstance(chunk, Path):
                    with chunk.open("rb") as asset:
                        shutil.copyfileobj(asset, target, BLOCK_SIZE)
                else:
                    start, remaining = chunk
                    source.seek(start)
                    while remaining:
                        block = source.read(min(remaining, BLOCK_SIZE))
                        if not block:
                            raise ValueError("Unexpected end of original archive")
                        target.write(block)
                        remaining -= len(block)
    return hashlib.sha256(header).hexdigest()


def normalize_framework_links(bundle):
    # Some v2 installations were copied through an archiver that expanded the
    # framework symlinks. macOS signing requires the standard versioned layout.
    for framework in (bundle / "Contents/Frameworks").glob("*.framework"):
        versions = framework / "Versions"
        current = versions / "Current"
        if current.is_symlink():
            continue
        candidates = [version for version in versions.iterdir() if version != current and version.is_dir()]
        if len(candidates) != 1 or not current.is_dir():
            raise ValueError(f"Unexpected framework version layout: {framework}")
        version = candidates[0]
        for entry in version.iterdir():
            alias = framework / entry.name
            if not alias.exists() or alias.is_symlink():
                continue
            if alias.is_dir():
                shutil.rmtree(alias)
            else:
                alias.unlink()
            alias.symlink_to(Path("Versions/Current") / entry.name, target_is_directory=entry.is_dir())
        shutil.rmtree(current)
        current.symlink_to(version.name, target_is_directory=True)


def rename_executable(bundle, info, name):
    previous = info["CFBundleExecutable"]
    executable = bundle / "Contents/MacOS" / previous
    executable.rename(executable.with_name(name))
    info["CFBundleExecutable"] = name
    info["CFBundleName"] = name
    info["CFBundleDisplayName"] = name


def package(source, renderer, destination):
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(destination)
    if not (renderer / "index.html").is_file():
        raise FileNotFoundError(renderer / "index.html")
    info = plistlib.loads((source / PLIST).read_bytes())
    if info.get("CFBundleIdentifier") != "ai.opencode.fork.v2":
        raise ValueError("Select the installed Opencode Fork v2 application")
    with tempfile.TemporaryDirectory(prefix=".halo-package-", dir=destination.parent) as temp:
        bundle = Path(temp) / destination.name
        subprocess.run(["/bin/cp", "-cR", str(source), str(bundle)], check=True)
        normalize_framework_links(bundle)
        asar = bundle / ASAR
        asar.unlink()
        integrity = info["ElectronAsarIntegrity"]["Resources/app.asar"]
        integrity["hash"] = replace_renderer(source / ASAR, asar, renderer, integrity["hash"])
        info["CFBundleIdentifier"] = "ai.opencode.fork.v3"
        icon = Path(__file__).resolve().parents[1] / "icons/halo.icns"
        shutil.copy2(icon, bundle / "Contents/Resources/icon.icns")
        rename_executable(bundle, info, APP_NAME)
        for helper in (bundle / "Contents/Frameworks").glob("Opencode Fork v2 Helper*.app"):
            helper_info = plistlib.loads((helper / PLIST).read_bytes())
            name = helper.stem.replace("Opencode Fork v2", APP_NAME, 1)
            rename_executable(helper, helper_info, name)
            helper_info["CFBundleIdentifier"] = helper_info["CFBundleIdentifier"].replace("ai.opencode.fork.v2", "ai.opencode.fork.v3", 1)
            (helper / PLIST).write_bytes(plistlib.dumps(helper_info))
            helper.rename(helper.with_name(f"{name}.app"))
        for scheme in info.get("CFBundleURLTypes", []):
            scheme["CFBundleURLName"] = APP_NAME
        (bundle / PLIST).write_bytes(plistlib.dumps(info))
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(bundle)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(bundle)], check=True)
        bundle.rename(destination)
    print(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--source", type=Path, default=Path("/Applications/Opencode Fork v2.app"))
    parser.add_argument("--renderer", type=Path, default=Path(__file__).resolve().parents[1] / "out/halo-renderer")
    options = parser.parse_args()
    package(options.source.resolve(), options.renderer.resolve(), options.destination.absolute())
