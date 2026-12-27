"""图像插件包：读声明、核对文件指纹、登记成普通工具、把照片交给插件进程算。"""

from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import cached_property
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
from threading import Lock
from time import perf_counter, sleep
import uuid

import numpy as np

from ..core.contracts.gpu import ImageOutputSpec, display_target
from ..core.contracts.image_plugins import IMAGE_PLUGIN_RESOURCE
from ..core.contracts.result import CoreOperationError, CoreResult, ErrorCode
from ..core.contracts.tools import ImageCapabilities, ToolDescriptor
from ..core.tools.catalog import ParameterContract, ParameterField, ToolDefinition
from .plugin_effects import effect_key
from .plugin_process import PluginFailure, PluginHost, PluginTimeout, packed, run_script, runner_command
from .storage_workspaces import ManagedWorkspace

MANIFEST = "plugin.json"
FUNCTION, SCRIPT = "image/2", "image/1"
# 运行方式：入口文件的扩展名、能用的接口
RUNTIMES = {"subprocess_python": (".py", (FUNCTION, SCRIPT)), "subprocess_executable": (".exe", (SCRIPT,))}
FIELD_TYPES = {"integer": int, "number": (int, float), "boolean": bool, "string": str}


def refuse(key, **details):
    raise CoreOperationError(CoreResult.fail(ErrorCode.INVALID_INPUT, key, details=details).error)


def _invalid(reason):
    """插件的声明有误；原因给插件开发者看，不翻译。"""
    refuse("error.plugin.manifest", message=reason)


def check_text(value):
    """给人看的名称：一个字符串，或者按语言写的 {"zh-CN": …, "en": …, "fr": …}。"""
    texts = value.values() if isinstance(value, dict) and value else (value,)
    if not all(isinstance(text, str) and text.strip() and len(text) <= 80 for text in texts):
        raise ValueError("a name must be a short text, or one text per language")


def inside(root, name):
    """插件目录里的一个文件；拒绝绝对路径和越界。"""
    path = Path(name) if isinstance(name, str) else Path()
    if path.is_absolute() or not path.parts or ".." in path.parts or ":" in name:
        _invalid(f"path is outside the plugin: {name}")
    return root / path


def parameter_step(field):
    """滑块每格是多少：声明里的 step；没写时整数是 1，小数取 10 的幂，整条滑块至少一百格。"""
    if "step" in field or field["type"] == "integer":
        return field.get("step", 1)
    return 10.0 ** math.floor(math.log10((field["maximum"] - field["minimum"]) / 100))


def _check_slider(field):
    if not {"minimum", "maximum"} <= set(field) or not field["minimum"] < field["maximum"]:
        raise ValueError(f"{field['name']} needs a minimum and a larger maximum")
    step = parameter_step(field)
    if type(step) not in ((int,) if field["type"] == "integer" else (int, float)) or step <= 0:
        raise ValueError(f"{field['name']}: step is not a positive {field['type']}")
    counts = [field[key] / step for key in ("minimum", "maximum", "default")]
    if counts[1] - counts[0] > 1_000_000:
        raise ValueError(f"{field['name']}: more than 1000000 steps between minimum and maximum")
    if any(abs(count - round(count)) > 1e-6 for count in counts):
        raise ValueError(f"{field['name']}: minimum, maximum and default must be multiples of the step {step}")


def parameter_contract(node):
    """插件声明的一个工具的参数。"""
    return ParameterContract(tuple(ParameterField(field["name"], FIELD_TYPES[field["type"]], field["default"],
        field.get("minimum"), field.get("maximum"), tuple(field.get("choices", ())))
        for field in node.get("parameters", ())), version=node.get("params_version", 1))


@dataclass(frozen=True)
class Fingerprint:
    """插件目录里每个文件的哈希；大小和修改时间没变时不重算。"""
    stamps: tuple
    listing: bytes

    @cached_property
    def digest(self):
        return hashlib.sha256(self.listing).hexdigest()


def _stamps(root):
    found, pending = [], [(str(root), "")]
    while pending:
        folder, prefix = pending.pop()
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_symlink() or entry.is_junction():
                    _invalid(f"links are not allowed: {prefix}{entry.name}")
                if entry.is_dir():
                    pending.append((entry.path, f"{prefix}{entry.name}/"))
                else:
                    stat = entry.stat()
                    found.append((prefix + entry.name, stat.st_size, stat.st_mtime_ns))
    return tuple(sorted(found))


def fingerprint(root, known=None):
    root = Path(root)
    stamps = _stamps(root)
    if known is not None and known.stamps == stamps:
        return known
    files = {}
    for name, *_ in stamps:
        with (root / name).open("rb") as stream:
            files[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return Fingerprint(stamps, json.dumps(files, sort_keys=True).encode("utf-8"))


def read_manifest(root):
    try:
        manifest = json.loads((Path(root) / MANIFEST).read_text(encoding="utf-8"))
    except FileNotFoundError:
        refuse("error.plugin.missing_manifest")
    except ValueError as error:
        _invalid(f"{MANIFEST}: {error}")
    if not isinstance(manifest, dict) or manifest.get("manifest_version") != "2.0" or str(manifest.get("runtime")) not in RUNTIMES:
        refuse("error.plugin.unsupported")
    if not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+", str(manifest.get("plugin_id"))):
        _invalid("plugin_id must look like publisher.name")
    if not isinstance(manifest.get("version"), str) or not 0 < len(manifest["version"]) <= 40:
        _invalid("version is missing")
    if "name" in manifest:
        try:
            check_text(manifest["name"])
        except ValueError as error:
            _invalid(f"name: {error}")
    entry = inside(Path(root), manifest.get("entrypoint"))
    if entry.suffix.lower() != RUNTIMES[manifest["runtime"]][0] or not entry.is_file():
        _invalid(f"entrypoint is not a {RUNTIMES[manifest['runtime']][0]} file in the package")
    nodes = manifest.get("declared_nodes")
    if not isinstance(nodes, list) or not nodes or not all(isinstance(node, dict) for node in nodes):
        _invalid("declared_nodes is empty")
    if len({str(node.get("node_id")) for node in nodes}) != len(nodes):
        _invalid("declared_nodes has a repeated node_id")
    contracts = {str(node.get("contract_version")) for node in nodes}
    if len(contracts) != 1 or not contracts <= set(RUNTIMES[manifest["runtime"]][1]):
        refuse("error.plugin.unsupported")
    return manifest


class ImagePluginPackage:
    """登记着的一个插件包。effects 是记插件效果的地方，known 是安装时算好的指纹。"""

    def __init__(self, directory, trusted_hash, *, effects=None, known=None):
        self.root = Path(directory).resolve()
        self.manifest = read_manifest(self.root)
        self.files = fingerprint(self.root, known)
        self.function = self.manifest["declared_nodes"][0]["contract_version"] == FUNCTION
        self.digest = trusted_hash
        self._check_files(self.files)
        self.effects = effects
        self._lock = Lock()
        self._active, self._closed = 0, False
        self.definitions = tuple(self._definition(node) for node in self.manifest["declared_nodes"])
        self.workspace = ManagedWorkspace("plugins")
        self.resource_path = Path(self.workspace.name) / "files.json"
        self.resource_path.write_bytes(self.files.listing)
        self._host = PluginHost(self._command, self.workspace.name)

    def _definition(self, node):
        name = node.get("node_id")
        try:
            return self._tool(node)
        except (KeyError, TypeError, ValueError) as error:
            _invalid(f"{name}: {error!r}")

    def _tool(self, node):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", node["node_id"]):
            raise ValueError("node_id may only use a-z, 0-9 and _")
        for item in (node, *node.get("parameters", ())):
            if "label" in item:
                check_text(item["label"])
            if item is node:
                continue
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", item["name"]):
                raise ValueError("a parameter name may only use letters, digits and _")
            if item["type"] not in FIELD_TYPES:
                raise ValueError(f"parameter type must be one of {', '.join(FIELD_TYPES)}")
            if item["type"] in ("integer", "number") and not item.get("choices"):
                _check_slider(item)
        timeout = node.get("timeout_sec", 30)
        if type(timeout) not in (int, float) or not 1 <= timeout <= 300:
            raise ValueError("timeout_sec must be between 1 and 300")
        parameters = parameter_contract(node)
        for values in ({}, *({field.name: choice} for field in parameters.fields for choice in field.choices)):
            checked = parameters.normalize(values, parameters.version)
            if not checked.success:
                raise ValueError(f"a default or a choice does not fit its parameter: {checked.error.details}")
        cache = node.get("cache", "deterministic" if node.get("is_deterministic", True) else "never")
        if cache not in ("deterministic", "seeded", "never"):
            raise ValueError("cache must be deterministic, seeded or never")
        if type(node.get("supports_proxy", False)) is not bool:
            raise ValueError("supports_proxy must be true or false")
        image = ImageCapabilities(**node.get("image", {}))
        if (image.colorspace, image.dtype, image.intermediate_precision) != ("linear_srgb", "float32", "float32"):
            raise ValueError("image must be linear_srgb, float32")
        if image.alpha not in ("preserve", "transform") or image.geometry not in ("preserve", "resize"):
            raise ValueError("image alpha or geometry is not supported")
        preserve = image.geometry == "preserve"
        output = node.get("output_size")
        if not preserve and (not isinstance(output, list) or len(output) != 2
                             or any(type(value) is not int or value < 1 for value in output)):
            raise ValueError("a plugin that changes the size must declare output_size")
        output_size = lambda params, size: size if preserve else tuple(output)
        tool_id = f"{self.manifest['plugin_id']}.{node['node_id']}"
        descriptor = ToolDescriptor(tool_id, self.manifest["version"], 1, parameters.version, tool_id + ".image",
            self.manifest["version"], image, ((IMAGE_PLUGIN_RESOURCE, self.digest),))
        return ToolDefinition(descriptor, parameters,
            lambda resources: ImagePluginExecutor(self, node, descriptor, output_size),
            supports_proxy=node.get("supports_proxy", False) and preserve and cache != "never",
            sampling_behavior="preserve" if preserve else "unsupported",
            working_memory=lambda source, params: source.pixels.nbytes * 4 + math.prod(output_size(params, source.pixels.shape[1::-1])) * 64,
            cacheable=lambda params: cache != "never", output_size=output_size)

    def _check_files(self, files):
        if files is None or files.digest != self.digest:
            raise CoreOperationError(CoreResult.fail(ErrorCode.TOOL_RESOURCE_MISSING, "error.plugin.changed",
                details={"tool_id": self.manifest["plugin_id"]}).error)
        self.files = files

    def _command(self):
        """每次启动进程前核对一遍文件：运行的必须是登记的那一份。"""
        try:
            files = fingerprint(self.root, self.files)
        except FileNotFoundError:  # 文件夹没了，例如在另一个 OPS 窗口里卸载了
            files = None
        self._check_files(files)
        entry = self.manifest["entrypoint"]
        if self.manifest["runtime"] == "subprocess_executable":
            return [str(self.root / entry)]
        return runner_command("serve" if self.function else "run", self.root, entry)

    @contextmanager
    def _borrow(self):
        with self._lock:
            if self._closed:
                raise CancelledError()
            self._active += 1
        try:
            yield
        finally:
            with self._lock:
                self._active -= 1
                dispose = self._closed and not self._active
            if dispose:
                self.workspace.cleanup()

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            dispose = not self._active
        self._host.close()
        if dispose:
            self.workspace.cleanup()

    def run(self, node, source, pixels, params, size, cancelled):
        """返回 (像素, 透明度或 None, 用了多少秒)。"""
        info = {"node_id": node["node_id"], "size": list(pixels.shape[1::-1]), "reference_size": list(source.orig_size),
                "proxy": source.is_proxy}
        timeout = float(node.get("timeout_sec", 30))
        with self._borrow():
            if self.function:
                with self._host.borrow(cancelled) as process:
                    return process.run(pixels, source.alpha, params, info, size, timeout, cancelled)
            return self._run_script(source, pixels, params, info, size, timeout, cancelled)

    def _run_script(self, source, pixels, params, info, size, timeout, cancelled):
        width, height = size
        folder = Path(self.workspace.name) / uuid.uuid4().hex
        with self.workspace.reserve(pixels.nbytes * 2 + width * height * 16):
            folder.mkdir()
            try:
                np.save(folder / "input.npy", pixels, allow_pickle=False)
                if source.alpha is not None:
                    np.save(folder / "alpha.npy", source.alpha, allow_pickle=False)
                request = {"protocol": SCRIPT, "api_version": 1, "node_id": info["node_id"], "params": params,
                    "input": {"pixels": str(folder / "input.npy"),
                              "alpha": str(folder / "alpha.npy") if source.alpha is not None else None,
                              **{key: info[key] for key in ("size", "reference_size", "proxy")},
                              "colorspace": source.colorspace, "white_point": source.white_point, "gamut": source.gamut,
                              "alpha_mode": "straight", "dtype": "float32"},
                    "output": {"pixels": str(folder / "output.npy"), "alpha": str(folder / "output-alpha.npy"),
                               "size": [width, height]}}
                started = perf_counter()
                reply = run_script(self._command(), folder, request, timeout, cancelled)
                seconds = perf_counter() - started
                if not isinstance(reply, dict) or reply.get("protocol") != SCRIPT or reply.get("status") != "ok":
                    raise PluginFailure("the plugin did not answer with status ok")
                return (_load(folder / "output.npy", (height, width, 3)),
                        _load(folder / "output-alpha.npy", (height, width)) if reply.get("alpha") else None, seconds)
            finally:
                _remove(folder)


def _remove(folder):
    """插件进程刚结束时，系统可能还没放开里面的文件，要多试几次。"""
    for _ in range(50):
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        sleep(.01)


def _load(path, shape):
    if not path.is_file() or path.stat().st_size > math.prod(shape) * 4 + 4096:
        raise PluginFailure(f"{path.name} is missing or too large")
    try:
        value = np.load(path, allow_pickle=False)
    except ValueError as error:
        raise PluginFailure(f"{path.name}: {error}") from None
    if getattr(value, "dtype", None) != np.float32 or value.shape != shape:
        raise PluginFailure(f"{path.name} must be float32 {shape}")
    return value


class ImagePluginExecutor:
    analyze = None

    def __init__(self, package, node, descriptor, output_size):
        self.package, self.node, self.descriptor, self.output_size = package, node, descriptor, output_size

    def execute(self, source, params, context):
        try:
            return CoreResult.ok(self._execute(source, params, context))
        except CancelledError:
            return CoreResult.fail(ErrorCode.CANCELLED, "error.cancelled")
        except PluginTimeout as error:
            return self._failed(ErrorCode.TIMEOUT, "error.plugin.timeout", str(error))
        except PluginFailure as error:
            return self._failed(ErrorCode.PLUGIN_CRASH, "error.plugin.failed", str(error))

    def _failed(self, code, key, message):
        return CoreResult.fail(code, key, details={"tool_id": self.descriptor.tool_id, "message": message})

    def _execute(self, source, params, context):
        before = packed(source.pixels)
        width, height = self.output_size(params, source.pixels.shape[1::-1])
        pixels, alpha, seconds = self.package.run(self.node, source, before, params, (width, height), context["is_cancelled"])
        if not math.isfinite(float(pixels.sum())) and not np.isfinite(pixels).all():
            raise PluginFailure("the result contains NaN or infinity")
        if self.descriptor.image.alpha == "preserve":
            alpha = source.alpha
        elif alpha is not None and not (alpha.min() >= 0 and alpha.max() <= 1):
            raise PluginFailure("alpha must stay between 0 and 1")
        spec = display_target.get()
        if (self.package.effects is not None and self.descriptor.image.geometry == "preserve"
                and spec is not None and not isinstance(spec, ImageOutputSpec)):
            # 只有显示用的计算才记；批量导出不会把正在编辑的那张的效果挤掉
            self.package.effects.record(effect_key(source.source_path, context["preparation"].nodes, self.descriptor.reference),
                before, pixels, params, context["upstream_identity"][1], seconds)
        same = (width, height) == source.pixels.shape[1::-1]
        return replace(source, pixels=pixels, alpha=alpha, orig_size=source.orig_size if same else (width, height),
                       patches=(), patch_base_identity=(), execution_ownership=None)

    def close(self):
        pass
