"""Checks that a folder holds exactly the files of one release and that each installer matches its .sha256 file.

Usage:
    python tools/check_installers.py <folder> --version=X.Y.Z
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import re


def check_installers(folder, version):
    prefix = f"OpenPictureStudio-{version}"
    names = {path.name for path in folder.iterdir()}
    updates = [name for name in names
               if re.fullmatch(re.escape(prefix) + r"-update-from-\d+\.\d+\.\d+\.exe", name)]
    installers = [f"{prefix}-setup.exe", *updates]
    expected = {f"{prefix}-install-manifest.txt", *installers, *(name + ".sha256" for name in installers)}
    if names != expected or len(updates) > 1:
        raise SystemExit(f"Unexpected release files: {sorted(names)}")
    for name in installers:
        digest = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        if (folder / (name + ".sha256")).read_text(encoding="utf-8") != f"{digest}  {name}\n":
            raise SystemExit(f"Checksum mismatch: {name}")
        print(f"{name}: {(folder / name).stat().st_size / 1024 ** 2:.1f} MiB, SHA256 {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--version", required=True)
    arguments = parser.parse_args()
    check_installers(arguments.folder, arguments.version)
