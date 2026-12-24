"""Collects the files that differ from the previous release, for the update package.

Reads the previous release's install-manifest.txt and the one just written into the program folder. Copies every
new or changed file to <output>/files and both manifests to <output>, then prints the previous version. Prints
nothing when the previous release is not older than this one: there is nothing to update from.

Usage:
    python tools/update_package.py <program-dir> <previous-manifest> <output-dir>
"""

from __future__ import annotations

import argparse
from pathlib import Path, PureWindowsPath
import shutil

if __package__:
    from .install_manifest import MANIFEST_NAME
else:
    from install_manifest import MANIFEST_NAME

BASE_NAME = "base-manifest.txt"


def read_manifest(path):
    header, version, _source, *entries = path.read_text(encoding="utf-8-sig").splitlines()
    if header != "OPS-INSTALL\t1" or not version.startswith("version\t") or not entries:
        raise ValueError(f"Not an installation manifest: {path}")
    files = {}
    for entry in entries:
        digest, _size, name = entry.split("\t")
        files[name] = digest
    return version.removeprefix("version\t"), files


def prepare_update(program, base, output):
    parts = [tuple(map(int, read_manifest(path)[0].split("."))) for path in (base, program / MANIFEST_NAME)]
    if parts[0] >= parts[1]:
        return ""
    base_version, before = read_manifest(base)
    _, after = read_manifest(program / MANIFEST_NAME)
    for name, digest in after.items():
        if before.get(name) != digest:
            relative = Path(*PureWindowsPath(name).parts)
            target = output / "files" / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(program / relative, target)
    shutil.copy2(program / MANIFEST_NAME, output / MANIFEST_NAME)
    shutil.copyfile(base, output / BASE_NAME)
    return base_version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("program", type=Path)
    parser.add_argument("base", type=Path)
    parser.add_argument("output", type=Path)
    arguments = parser.parse_args()
    print(prepare_update(arguments.program, arguments.base, arguments.output))
