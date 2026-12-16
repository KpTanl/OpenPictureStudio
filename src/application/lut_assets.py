from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from concurrent.futures import CancelledError
from contextlib import contextmanager
from pathlib import Path
from threading import Lock

from ..core.filters.lut import LutError, parse_cube
from ..core.project.assets import ProjectAssetError, verify_digest
from ..core.project.project_store import atomic_write
from ..core.tools.filter import ASSET_TYPE

_PARSED = 16


def builtin_directory():
    from ..utils.model_paths import get_project_root
    return get_project_root() / "resources" / "luts"


def user_directory():
    from ..utils.user_paths import home_root
    return home_root() / "presets" / "luts"


class LutAssetStore:
    """LUT 仓：.cube 原文按 SHA-256 命名，写了不改。用户的在「用户滤镜预设」下，内置的随程序发布、只读。

    项目资源类型表（project_assets.py）只用 asset_type 到 import_asset 这一组；put、load、prepare 是 LUT 自己的。
    """

    asset_type = ASSET_TYPE
    suffix = ".cube"
    schema_version = 5
    error_key = "error.lut.asset"

    def __init__(self, directory=None, builtin=None):
        self.directory = Path(directory) if directory is not None else user_directory()
        self.builtin = Path(builtin) if builtin is not None else builtin_directory()
        self._parsed = OrderedDict()
        self._lock = Lock()

    def error(self, path):
        return ProjectAssetError(path, self.asset_type, self.error_key)

    @staticmethod
    def _checked(digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("error.lut.asset")
        return digest

    def bundled(self, digest):
        return (self.builtin / (self._checked(digest) + self.suffix)).is_file()

    def path(self, digest):
        name = self._checked(digest) + self.suffix
        builtin = self.builtin / name
        return builtin if builtin.is_file() else self.directory / name

    def entry(self, digest, reference):
        return {**reference, "size": self.load(digest).shape[0]}

    def validate(self, path, digest, size, cancelled=lambda: False):
        verify_digest(path, digest, self.asset_type, cancelled, self.error_key)
        try:
            table = parse_cube(Path(path).read_bytes())
        except (OSError, LutError) as error:
            raise self.error(path) from error
        if size is not None and table.shape[0] != size:
            raise self.error(path)
        if cancelled():
            raise CancelledError()
        return table

    def put(self, payload, cancelled=lambda: False):
        """收一份 .cube 原文，校验后进仓，返回摘要；解析好的表留给随后的 load。不合格时抛 LutError。"""
        table = parse_cube(payload)
        digest = hashlib.sha256(payload).hexdigest()
        destination = self.path(digest)
        try:
            verify_digest(destination, digest, self.asset_type, cancelled, self.error_key)
        except ProjectAssetError:
            destination.parent.mkdir(parents=True, exist_ok=True)
            atomic_write(destination, bytes(payload), is_cancelled=cancelled)
        self._remember(self._cache_key(digest), table)
        return digest

    def import_asset(self, path, digest, size, cancelled):
        from ..core.project.project_store import ProjectStore
        self.validate(path, digest, size, cancelled)
        destination = self.path(digest)
        if Path(path).resolve() != destination.resolve():
            destination.parent.mkdir(parents=True, exist_ok=True)
            try:
                ProjectStore().copy_artifact(Path(path), destination, digest, is_cancelled=cancelled, replace_corrupt=True)
            except (OSError, ValueError) as error:
                raise self.error(path) from error

    def load(self, digest, cancelled=lambda: False):
        """解析好的表 (N, N, N, 3)，最近用过的几份留在内存里。"""
        key = self._cache_key(digest)
        with self._lock:
            table = self._parsed.get(key)
            if table is not None:
                self._parsed.move_to_end(key)
                return table
        table = self.validate(self.path(digest), digest, None, cancelled)
        self._remember(key, table)
        return table

    def _cache_key(self, digest):
        path = self.path(digest)
        try:
            stat = path.stat()
        except OSError as error:
            raise self.error(path) from error
        return digest, str(path), stat.st_size, stat.st_mtime_ns

    def _remember(self, key, table):
        with self._lock:
            self._parsed[key] = table
            self._parsed.move_to_end(key)
            while len(self._parsed) > _PARSED:
                self._parsed.popitem(last=False)

    def has(self, digest):
        try:
            return self.path(digest).is_file()
        except ValueError:
            return False

    @contextmanager
    def prepare(self, source, params, cancelled):
        yield self.load(params["lut"], cancelled) if params.get("lut") else None
