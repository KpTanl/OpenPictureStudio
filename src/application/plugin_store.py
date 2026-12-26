"""已安装的图像插件：核对插件包、安装、换版本、卸载。

``plugins/`` 下每个版本一个文件夹，直接从那里运行。``installed.json`` 按顺序记着装了哪些；
同一个插件装着几个版本时，新加的步骤用排在最后的那个。
"""

from __future__ import annotations

from concurrent.futures import CancelledError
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

    def _save(self, plugins):
        """写清单，写成了才换掉内存里的。"""
        text = json.dumps([{"plugin_id": plugin.plugin_id, "version": plugin.version, "folder": plugin.root.name,
                            "stamps": plugin.files.stamps, "listing": plugin.files.listing.decode("utf-8")}
                           for plugin in plugins], ensure_ascii=False, indent=1)
        temporary = self._index.with_suffix(".tmp")
        with file_lock(self.directory / ".lock", blocking=True):
            temporary.write_text(text, encoding="utf-8")
            os.replace(temporary, self._index)
        self._installed = tuple(plugins)

    def inspect(self, path, *, is_cancelled=lambda: False):
        """解开插件包并核对一遍，还不安装。返回的插件放在临时文件夹里，之后 install 或 discard。"""
        folder = self.directory / (_STAGING + uuid.uuid4().hex)
        folder.mkdir(parents=True)
        try:
            try:
                _unpack(path, folder, is_cancelled)
            except CoreOperationError:
                raise
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError) as error:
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
        with self._lock:
            previous = next((plugin for plugin in self._installed if plugin.digest == staged.digest), None)
            if previous is not None and not previous.issue:
                self.discard(staged)
                self.use(previous.digest)
                return previous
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
                self._save([*(item for item in self._installed if item is not previous), plugin])
            except BaseException:
                self._tools.unregister_image_plugin(plugin.digest)
                self.discard(plugin)
                raise
            return plugin

    def use(self, digest):
        """换用已经装着的一个版本。"""
        with self._lock:
            plugin = next(plugin for plugin in self._installed if plugin.digest == digest)
            self._save([*(item for item in self._installed if item is not plugin), plugin])
            self._tools.prefer_image_plugin(digest)

    def uninstall(self, digest):
        with self._lock:
            plugin = next(plugin for plugin in self._installed if plugin.digest == digest)
            self._save([item for item in self._installed if item is not plugin])
            self._tools.unregister_image_plugin(digest)
            self.discard(plugin)  # 有文件还被占用时，下次启动再删
