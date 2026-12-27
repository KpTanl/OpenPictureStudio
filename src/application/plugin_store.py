"""已安装的图像插件：核对插件包、安装、换版本、卸载。

``plugins/`` 下每个版本一个文件夹，直接从那里运行。``installed.json`` 按顺序记着装了哪些；
同一个插件装着几个版本时，新加的步骤用排在最后的那个。
"""

from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass, replace
import json
import logging
import os
from pathlib import Path
import shutil
import stat
from threading import RLock
import time
import uuid
import zipfile
import zlib

from ..core.contracts.result import CoreOperationError
from .image_plugins import MANIFEST, Fingerprint, ImagePluginPackage, fingerprint, inside, read_manifest, refuse
from .storage_paths import data_root, file_lock

logger = logging.getLogger(__name__)

MAX_BYTES, MAX_FILES = 2 << 30, 10_000
_STAGING = ".new-"


@dataclass(frozen=True)
class InstalledPlugin:
    plugin_id: str
    version: str
    root: Path
    files: Fingerprint
    manifest: dict | None = None    # 能用时才有
    issue: str = ""                 # 不能用的原因

    @property
    def digest(self):
        return self.files.digest

    @property
    def size(self):
        return sum(size for _, size, _ in self.files.stamps)

    @property
    def tool_ids(self):
        nodes = self.manifest["declared_nodes"] if self.manifest else ()
        return tuple(f"{self.plugin_id}.{node['node_id']}" for node in nodes)


def _bad(reason):
    refuse("error.plugin.package", message=reason)


def _unpack(path, folder, is_cancelled):
    """把插件包解到 folder。整个目录打成的包，外面多一层文件夹也认。"""
    with zipfile.ZipFile(path) as package:
        entries = [entry for entry in package.infolist() if not entry.is_dir()]
        if len(entries) > MAX_FILES or sum(entry.file_size for entry in entries) > MAX_BYTES:
            refuse("error.plugin.too_large", size=f"{MAX_BYTES >> 30}", files=f"{MAX_FILES}")
        names = [entry.filename for entry in entries]
        tops = {name.split("/")[0] + "/" for name in names}
        prefix = tops.pop() if MANIFEST not in names and len(tops) == 1 else ""
        if len({name.casefold() for name in names}) != len(names):
            _bad("a file appears twice")
        for entry in entries:
            name = entry.filename.removeprefix(prefix)
            target = inside(folder, name)
            if stat.S_ISLNK(entry.external_attr >> 16):
                _bad(f"links are not allowed: {name}")
            if os.name == "nt" and os.path.isreserved(name):
                _bad(f"the file name is not allowed on Windows: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as source, target.open("wb") as output:
                while chunk := source.read(1 << 20):
                    if is_cancelled():
                        raise CancelledError()
                    output.write(chunk)


class PluginStore:
    def __init__(self, tools, directory=None):
        self._tools = tools
        self._directory = Path(directory) if directory is not None else None
        self._lock = RLock()
        self._installed = ()

    @property
    def directory(self):
        return self._directory if self._directory is not None else data_root() / "plugins"

    @property
    def _index(self):
        return self.directory / "installed.json"

    def installed(self):
        with self._lock:
            return self._installed

    def current(self):
        """每个插件现在用的那个版本：{插件标识: InstalledPlugin}。都不能用时是最后装的那个。"""
        return {plugin.plugin_id: plugin for plugin in sorted(self.installed(), key=lambda plugin: not plugin.issue)}

    def load(self):
        """启动时登记装好的插件。有问题的只是用不了，不影响别的。"""
        with self._lock:
            if not self._index.exists():
                return
            try:
                with file_lock(self.directory / ".lock", blocking=True):
                    listed = json.loads(self._index.read_text(encoding="utf-8"))
                    plugins = [InstalledPlugin(item["plugin_id"], item["version"], self.directory / item["folder"],
                                   Fingerprint(tuple(map(tuple, item["stamps"])), item["listing"].encode("utf-8")))
                               for item in listed]
                    self._remove_leftovers({plugin.root.name for plugin in plugins})
            except (OSError, ValueError, KeyError, TypeError):
                logger.exception("插件清单读取失败")
                return
            self._installed = tuple(self._register(plugin) for plugin in plugins)

    def _remove_leftovers(self, used):
        """卸载时还占用着、没删掉的版本，和上次没装完留下的临时文件夹。"""
        for folder in self.directory.iterdir():
            stale = folder.name.startswith(_STAGING) and time.time() - folder.stat().st_mtime > 86400
            if folder.is_dir() and folder.name not in used and (stale or not folder.name.startswith(".")):
                shutil.rmtree(folder, ignore_errors=True)

    def _register(self, plugin):
        try:
            self._tools.register_image_plugin(plugin.root, trusted_hash=plugin.digest, known=plugin.files)
        except (CoreOperationError, OSError) as error:
            logger.warning("插件不能用：%s %s", plugin.plugin_id, plugin.version, exc_info=True)
            key = error.error.message_key if isinstance(error, CoreOperationError) else "error.plugin.changed"
            return replace(plugin, issue=key)
        return replace(plugin, manifest=read_manifest(plugin.root), issue="")

    @contextmanager
    def _changing(self):
        """要改清单时用。文件锁一直拿着，别的 OPS 窗口不会同时改，也不会把刚放好的文件夹当成没用的删掉。"""
        with self._lock, file_lock(self.directory / ".lock", blocking=True):
            yield

    def _save(self, plugin, *, keep=True):
        """把 plugin 放到清单最后，keep 为假时去掉它；写成了才改内存里的。

        清单每次从文件重读：别的 OPS 窗口装的插件这里看不到，但要留着。"""
        listed = []
        if self._index.exists():
            try:
                listed = [item for item in json.loads(self._index.read_text(encoding="utf-8"))
                          if item["folder"] != plugin.root.name]
            except (ValueError, KeyError, TypeError):
                logger.exception("插件清单损坏，重新写一份")
        others = tuple(item for item in self._installed if item.digest != plugin.digest)
        if keep:
            listed.append({"plugin_id": plugin.plugin_id, "version": plugin.version, "folder": plugin.root.name,
                           "stamps": plugin.files.stamps, "listing": plugin.files.listing.decode("utf-8")})
            others += (plugin,)
        temporary = self._index.with_suffix(".tmp")
        temporary.write_text(json.dumps(listed, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, self._index)
        self._installed = others

    def inspect(self, path, *, is_cancelled=lambda: False):
        """解开插件包并核对一遍，还不安装。返回的插件放在临时文件夹里，之后 install 或 discard。"""
        folder = self.directory / (_STAGING + uuid.uuid4().hex)
        folder.mkdir(parents=True)
        try:
            try:
                _unpack(path, folder, is_cancelled)
            except CoreOperationError:
                raise
            except (zipfile.BadZipFile, zlib.error, ValueError, RuntimeError, EOFError) as error:
                _bad(str(error))
            files = fingerprint(folder)
            package = ImagePluginPackage(folder, files.digest, known=files)
            manifest = package.manifest
            package.close()
            for plugin in self.installed():
                if (plugin.plugin_id, plugin.version) == (manifest["plugin_id"], manifest["version"]) and plugin.digest != files.digest:
                    refuse("error.plugin.version_exists", name=manifest["plugin_id"], version=plugin.version)
            return InstalledPlugin(manifest["plugin_id"], manifest["version"], folder, files, manifest)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise

    def discard(self, plugin):
        shutil.rmtree(plugin.root, ignore_errors=True)

    def install(self, staged):
        """装好 inspect 核对过的插件，新加的步骤从此用它。"""
        with self._changing():
            previous = next((plugin for plugin in self._installed if plugin.digest == staged.digest), None)
            if previous is not None:
                if not previous.issue and self._intact(previous):
                    self.discard(staged)
                    self._use(previous)
                    return previous
                self._tools.unregister_image_plugin(previous.digest)
            folder = self.directory / staged.digest[:16]
            try:
                if folder.exists():
                    shutil.rmtree(folder)
                staged.root.rename(folder)
            except OSError:
                self.discard(staged)
                raise
            plugin = self._register(replace(staged, root=folder))
            try:
                if plugin.issue:
                    refuse(plugin.issue)
                self._save(plugin)
            except BaseException:
                self._tools.unregister_image_plugin(plugin.digest)
                self.discard(plugin)
                raise
            return plugin

    @staticmethod
    def _intact(plugin):
        try:
            return fingerprint(plugin.root, plugin.files).digest == plugin.digest
        except (CoreOperationError, OSError):
            return False

    def use(self, digest):
        """换用已经装着的一个版本。"""
        with self._changing():
            self._use(next(plugin for plugin in self._installed if plugin.digest == digest))

    def _use(self, plugin):
        self._save(plugin)
        self._tools.prefer_image_plugin(plugin.digest)

    def uninstall(self, digest):
        with self._changing():
            plugin = next(plugin for plugin in self._installed if plugin.digest == digest)
            self._save(plugin, keep=False)
            self._tools.unregister_image_plugin(digest)
            self.discard(plugin)  # 有文件还被占用时，下次启动再删
