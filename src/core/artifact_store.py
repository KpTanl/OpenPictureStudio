from __future__ import annotations

import hashlib
from pathlib import Path

from .contracts import ArtifactRef
from .project.project_store import atomic_write


class ArtifactStore:
    def __init__(self, root: str):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, payload: bytes, *, media_type="image/png", kind="render", producer_node=""):
        extensions = {"image/png": ".png", "image/tiff": ".tiff"}
        digest = hashlib.sha256(payload).hexdigest()
        path = self.root / (digest + extensions[media_type])
        if path.exists():
            if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError("已有产物校验失败")
        else:
            atomic_write(path, payload)
        return ArtifactRef(hash=digest, kind=kind, media_type=media_type,
                           producer_node=producer_node, path=str(path))

    def read(self, ref):
        path = Path(ref.path).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("产物路径越界")
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != ref.hash:
            raise ValueError("产物哈希校验失败")
        return payload
