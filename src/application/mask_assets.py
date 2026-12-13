from __future__ import annotations

import hashlib
import io
from concurrent.futures import CancelledError
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image

from ..core.mask_components import ASSET_TYPE, composite_weight, geometry_hash, prepare_components
from ..core.project.project_store import atomic_write
from ..core.project.assets import ProjectAssetError, verify_digest


class MaskAssetStore:
    """蒙版资源仓：数据目录下的 16 位灰度 PNG，按画面尺寸校验，读出来是权重图。

    项目资源类型表（project_assets.py）只用 asset_type 到 import_asset 这一组；put、borrow、prepare 是蒙版自己的。
    """

    asset_type = ASSET_TYPE
    suffix = ".png"
    schema_version = 3
    error_key = "error.mask.asset"

    def __init__(self, resources=None, directory=None):
        from .storage_paths import data_root
        self.directory = Path(directory) if directory is not None else data_root() / "mask_assets"
        self.resources = resources

    @staticmethod
    def bundled(digest):
        return False

    @staticmethod
    def entry(digest, reference):
        return dict(reference)

    def error(self, path):
        return ProjectAssetError(path, self.asset_type, self.error_key)

    def path(self, digest):
        import re
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("error.mask.asset")
        return self.directory / (digest + self.suffix)

    def validate(self, path, digest, size, cancelled=lambda: False):
        if (not isinstance(size, (list, tuple)) or len(size) != 2
                or any(type(n) is not int or not 1 <= n <= 1600 for n in size)):
            raise self.error(path)
        verify_digest(path, digest, self.asset_type, cancelled, self.error_key)
        try:
            with Image.open(path) as image:
                if image.format != "PNG" or image.mode not in ("I;16", "I;16B", "I") or list(image.size) != list(size):
                    raise self.error(path)
                image.verify()
        except (OSError, ValueError) as error:
            if isinstance(error, ProjectAssetError):
                raise
            raise self.error(path) from error
        if cancelled():
            raise CancelledError()

    def put(self, weights, cancelled):
        if (weights.ndim != 2 or not 1 <= min(weights.shape) <= max(weights.shape) <= 1600
                or not np.isfinite(weights).all()):
            raise ValueError("error.mask.asset")
        if cancelled():
            raise CancelledError()
        with Image.fromarray(np.rint(np.clip(weights, 0, 1) * 65535).astype(np.uint16)) as image, io.BytesIO() as stream:
            image.save(stream, format="PNG")
            payload = stream.getvalue()
        digest = hashlib.sha256(payload).hexdigest()
        destination = self.path(digest)
        try:
            self.validate(destination, digest, (weights.shape[1], weights.shape[0]), cancelled)
        except ProjectAssetError:
            atomic_write(destination, payload, is_cancelled=cancelled)
        self.validate(destination, digest, (weights.shape[1], weights.shape[0]), cancelled)
        return digest

    def import_asset(self, path, digest, size, cancelled):
        from ..core.project.project_store import ProjectStore
        self.validate(path, digest, size, cancelled)
        destination = self.path(digest)
        if Path(path).resolve() != destination.resolve():
            try:
                ProjectStore().copy_artifact(Path(path), destination, digest, is_cancelled=cancelled, replace_corrupt=True)
            except (OSError, ValueError) as error:
                raise self.error(path) from error

    @contextmanager
    def borrow(self, digest, size, cancelled):
        path = self.path(digest)
        try:
            stat = path.stat()
        except OSError as error:
            raise self.error(path) from error
        key = ("mask-asset", str(path.resolve()), digest, tuple(size), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        def load(abandoned):
            self.validate(path, digest, size, abandoned)
            try:
                with Image.open(path) as image:
                    value = np.asarray(image, dtype=np.float32) / np.float32(65535)
            except OSError as error:
                raise self.error(path) from error
            value.setflags(write=False)
            return value
        if self.resources is None:
            yield load(cancelled)
        else:
            with self.resources.acquire(key, "preview", size[0] * size[1] * 16 + 1024 * 1024,
                    load, lambda value: value.nbytes, cancelled) as lease:
                yield lease.value

    @contextmanager
    def prepare(self, source, params, cancelled, *, active_only=True):
        shape, reference_size = source.pixels.shape[:2], source.orig_size
        with self.prepare_size(params, shape, reference_size, cancelled, active_only=active_only) as masks:
            yield masks

    @contextmanager
    def prepare_size(self, params, shape, reference_size, cancelled, *, active_only=True, identities=None):
        masks = prepare_components(params.get("masks"), active_only=active_only)
        if identities is not None:
            masks = tuple(mask for mask in masks if mask.identity in identities)
        with ExitStack() as stack:
            assets = {}
            for mask in masks:
                for component in mask.components:
                    if "asset" in component and component["asset"] not in assets:
                        assets[component["asset"]] = stack.enter_context(self.borrow(component["asset"], component["size"], cancelled))
            result = []
            for mask in masks:
                key = ("mask-weight", geometry_hash(mask), shape, tuple(reference_size), 1)
                def load(abandoned, item=mask):
                    memory = self.resources.working_memory(shape[1] * min(64, shape[0]) * 4 * 32, abandoned) if self.resources else nullcontext()
                    with memory:
                        value = np.empty(shape, np.float32)
                        for start in range(0, shape[0], 64):
                            stop = min(start + 64, shape[0])
                            value[start:stop] = composite_weight(item, shape, start, stop, reference_size, assets, abandoned)
                        value.setflags(write=False)
                        return value
                if self.resources is None:
                    raster = load(cancelled)
                else:
                    lease = stack.enter_context(self.resources.acquire(key, "preview", shape[0] * shape[1] * 4,
                        load, lambda value: value.nbytes, cancelled))
                    raster = lease.value
                result.append(replace(mask, raster=raster))
            yield tuple(result)
