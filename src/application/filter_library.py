"""滤镜库：每个滤镜一条几百字节的 JSON 条目，记名字、分类和滤镜节点的参数；参数里的 lut 是摘要，本体在 LUT 仓。

内置的在 resources/filters，只读，按文件名排序，名字是文案键；用户的在「用户滤镜预设」下的 filters，
分类是用户自己起的文字，空字符串表示默认的「我的」。删一个用户滤镜只删条目，LUT 可能还有照片在用。
.opsfilter 只用于导入导出：条目加 LUT 原文（cube），一个文件就能拷到别的电脑。

烘焙（bake_cube）：33³ 个显示编码的格点转线性，先过调色里能烘的那几项，再过滤镜的 LUT、分级和褪色，
转回显示编码写成 .cube。存为滤镜、导出 .cube、做内置滤镜都用它。
"""
from __future__ import annotations

import copy
import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..core.filters.lut import MAX_BYTES, LutError, cube_text, lattice
from ..core.filters.pack import SEGMENTS
from ..core.project.project_store import atomic_write
from ..core.tools.filter import FILTER_PARAMETERS, is_empty

logger = logging.getLogger(__name__)

ENTRY_FORMAT = "ops-filter-entry"
EXCHANGE_FORMAT = "ops-filter"
VERSION = 1
SUFFIX = ".opsfilter"
MAX_EXCHANGE_BYTES = 24 * 1024 * 1024
BAKE_SIZE = 33
# 「包含当前调色」时烘进 LUT 的调色项；曝光、白平衡、RAW 底子、高光阴影黑白、细节和蒙版不烘
BAKED_COLOR = ("contrast_amt", "curves", "color_mixer", "vibrance_amt", "saturation_amt")
# 滤镜里在 LUT 那一段起作用的参数；柔光、暗角、颗粒按像素位置算，作为参数另存
GRADING = (*(f"{segment}_{part}" for segment in SEGMENTS for part in ("hue", "sat", "lum")), "balance", "fade")
_SCALED = ("glow", "vignette", "grain")


def builtin_directory():
    from ..utils.model_paths import get_project_root
    return get_project_root() / "resources" / "filters"


def user_directory():
    from ..utils.user_paths import home_root
    return home_root() / "presets" / "filters"


class FilterImportError(ValueError):
    """不合格的导入文件；args[0] 是说明原因的文案键。"""


@dataclass(frozen=True)
class FilterEntry:
    entry_id: str
    name: str
    category: str
    settings: dict
    builtin: bool = False

    def matches(self, settings):
        """节点参数（不算强度）和这个滤镜相同。"""
        return {**settings, "strength": 0} == {**self.settings, "strength": 0}

    def params(self, strength=None):
        """套用这个滤镜时写进节点的整组参数；strength 不为 None 时换成这个强度。"""
        params = {**FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version), **copy.deepcopy(self.settings)}
        if strength is not None:
            params["strength"] = strength
        return params


def selected(entries, settings, chosen=None):
    """和这组参数（不算强度）相同的滤镜；有几个时先认点选的 chosen，再认强度也相同的，然后是排在前面的。没有时为 None。"""
    return min((entry for entry in entries if entry.matches(settings)),
               key=lambda entry: (entry.entry_id != chosen, entry.settings["strength"] != settings["strength"]),
               default=None)


def based_on(entries, settings, chosen=None):
    """这组参数用的是哪个滤镜的 LUT，有几个时先认点选的 chosen；没用 LUT 或滤镜已经删掉时为 None。"""
    return min((entry for entry in entries if settings["lut"] and entry.settings["lut"] == settings["lut"]),
               key=lambda entry: entry.entry_id != chosen, default=None)


def describe_filter(settings, entries):
    """描述一组滤镜参数：条目 ID、名称、是否内置、强度、是否手调过；没有滤镜时为 None。"""
    if not settings:
        return None
    params = {**FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version), **settings}
    if is_empty(params):
        return None
    exact = selected(entries, params)
    source = exact or based_on(entries, params)
    return {"entry": source.entry_id if source else None, "name": source.name if source else None,
            "builtin": bool(source and source.builtin), "strength": params["strength"], "modified": exact is None}


def _settings(value):
    """条目或交换文件里的参数，过一遍契约；不合格时抛 FilterImportError。"""
    if not isinstance(value, dict):
        raise FilterImportError("filter.import.format")
    checked = FILTER_PARAMETERS.normalize({**FILTER_PARAMETERS.defaults(VERSION), **value}, VERSION)
    if not checked.success:
        raise FilterImportError("filter.import.format")
    return checked.data


def _text(value, *, allow_empty=False):
    if not isinstance(value, str) or len(value) > 200 or not allow_empty and not value.strip():
        raise FilterImportError("filter.import.format")
    return value.strip()


def bake_cube(luts, settings, color=None, title=None, cancelled=lambda: False):
    """滤镜的 LUT、分级和褪色按 settings 的强度烘成一份 33³ .cube 原文；color 是调色面板参数，给了时先过它能烘的那几项。"""
    from ..core.mixer_sampling import linear_to_srgb
    from ..core.photo_engine import RenderSource, render_source, srgb_to_linear
    from ..core.tools.color import COLOR_UI_PARAMETERS, ui_to_engine
    from ..core.tools.filter import render
    grid = lattice(BAKE_SIZE)
    pixels = srgb_to_linear(np.ascontiguousarray(grid.reshape(BAKE_SIZE, BAKE_SIZE * BAKE_SIZE, 3)))
    image = RenderSource(pixels, None, "srgb8", "", False, pixels.shape[1::-1], "srgb-direct")
    if color is not None:
        neutral = COLOR_UI_PARAMETERS.defaults(COLOR_UI_PARAMETERS.version)
        baked = {key: copy.deepcopy(color[key]) for key in BAKED_COLOR if key in color}
        image = render_source(image, ui_to_engine({**neutral, **baked}), threads=1, cancelled=cancelled)
    part = {**FILTER_PARAMETERS.defaults(VERSION), **{key: settings[key] for key in ("strength", "lut", *GRADING)}}
    image = render(image, part, luts.load(part["lut"], cancelled) if part["lut"] else None, cancelled=cancelled)
    table = np.clip(linear_to_srgb(np.asarray(image.pixels, np.float32)), 0, 1).reshape(grid.shape)
    return cube_text(table, title).encode("utf-8")


def baked_settings(settings, lut):
    """烘过之后存进条目的参数：LUT 换成烘好的，强度 100，分级和褪色清零，柔光、暗角、颗粒乘上原来的强度。"""
    scale = settings["strength"] / 100
    result = {**settings, **{key: 0 for key in GRADING}, "strength": 100, "lut": lut}
    result.update({key: int(round(settings[key] * scale)) for key in _SCALED})
    return result


class FilterLibrary:
    def __init__(self, luts, directory=None, builtin=None):
        self.luts = luts
        self.directory = Path(directory) if directory is not None else user_directory()
        self.builtin = Path(builtin) if builtin is not None else builtin_directory()

    def entries(self):
        """内置的在前（按文件名），用户的在后（按名字）。坏的条目跳过。"""
        builtin = [self._read(path, True) for path in sorted(self.builtin.glob("*.json"))]
        user = [self._read(path, False) for path in self.directory.glob("*.json")] if self.directory.is_dir() else []
        return self.merge_entries((), (entry for entry in builtin + user if entry is not None))

    @staticmethod
    def merge_entries(current, added):
        entries = {entry.entry_id: entry for entry in current}
        entries.update((entry.entry_id, entry) for entry in added)
        return tuple(sorted(entries.values(), key=lambda entry: () if entry.builtin else (entry.name.casefold(), entry.entry_id)))

    def entry(self, entry_id):
        return next((entry for entry in self.entries() if entry.entry_id == entry_id), None)

    def _read(self, path, builtin):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if value.get("format") != ENTRY_FORMAT or value.get("version") != VERSION:
                raise FilterImportError("filter.import.format")
            return FilterEntry(("builtin:" if builtin else "") + path.stem, _text(value["name"]),
                               "" if builtin else _text(value.get("category", ""), allow_empty=True),
                               _settings(value["settings"]), builtin)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            logger.warning("滤镜条目无效，已跳过 path=%s reason=%s", path, error)
            return None

    def _write(self, entry_id, name, category, settings):
        self.directory.mkdir(parents=True, exist_ok=True)
        document = {"format": ENTRY_FORMAT, "version": VERSION, "name": name, "category": category, "settings": settings}
        atomic_write(self.directory / f"{entry_id}.json",
                     json.dumps(document, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8"))
        return FilterEntry(entry_id, name, category, settings)

    def add(self, name, category, settings):
        return self._write(uuid.uuid4().hex, _text(name), _text(category, allow_empty=True), _settings(settings))

    def save(self, name, category, settings, color=None):
        """存为滤镜。给了调色面板参数 color 时，连同它能烘的部分和滤镜的 LUT、分级、褪色烘成一份新 LUT。"""
        settings = _settings(settings)
        if color is not None:
            settings = baked_settings(settings, self.luts.put(bake_cube(self.luts, settings, color, name)))
        return self.add(name, category, settings)

    def update(self, entry_id, *, name=None, category=None):
        entry = self.entry(entry_id)
        if entry is None or entry.builtin:
            raise KeyError(entry_id)
        return self._write(entry_id, _text(name) if name is not None else entry.name,
                           _text(category, allow_empty=True) if category is not None else entry.category, entry.settings)

    def delete(self, entry_id):
        entry = self.entry(entry_id)
        if entry is None or entry.builtin:
            raise KeyError(entry_id)
        (self.directory / f"{entry_id}.json").unlink()

    def import_files(self, paths, cancelled=lambda: False):
        """逐个导入，取消时不再导入剩下的；返回 (导入的条目, [(路径, 原因文案键)])。"""
        imported, failures = [], []
        for path in paths:
            if cancelled():
                break
            try:
                imported.append(self.import_file(path))
            except FilterImportError as error:
                failures.append((path, error.args[0]))
        return imported, failures

    def import_file(self, path):
        """导入一个 .cube 或 .opsfilter，成为「我的」里的一个条目。不合格时抛 FilterImportError。"""
        path = Path(path)
        try:
            if path.suffix.lower() == ".cube":
                if path.stat().st_size > MAX_BYTES:
                    raise FilterImportError("filter.import.too_large")
                name = path.stem.strip()[:200] or "LUT"
                return self.add(name, "", {"strength": 100, "lut": self.luts.put(path.read_bytes())})
            if path.suffix.lower() != SUFFIX:
                raise FilterImportError("filter.import.format")
            if path.stat().st_size > MAX_EXCHANGE_BYTES:
                raise FilterImportError("filter.import.file_too_large")
            value = json.loads(path.read_text(encoding="utf-8-sig"))
        except LutError as error:
            raise FilterImportError(error.args[0]) from None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise FilterImportError("filter.import.unreadable") from None
        if not isinstance(value, dict) or value.get("format") != EXCHANGE_FORMAT or value.get("version") != VERSION:
            raise FilterImportError("filter.import.format")
        settings = value.get("settings")
        if not isinstance(settings, dict) or "lut" in settings:
            raise FilterImportError("filter.import.format")
        cube = value.get("cube")
        if cube is not None and not isinstance(cube, str):
            raise FilterImportError("filter.import.format")
        try:
            lut = self.luts.put(cube.encode("utf-8")) if cube else ""
            return self.add(_text(value.get("name")), _text(value.get("category", ""), allow_empty=True),
                            {**settings, "lut": lut})
        except LutError as error:
            raise FilterImportError(error.args[0]) from None
        except (OSError, UnicodeEncodeError):
            raise FilterImportError("filter.import.unreadable") from None

    def cube(self, entry, name):
        """导出 .cube 的内容：只有 LUT、强度 100 时就是原表，否则把 LUT、分级、褪色烘成 33³。"""
        settings = entry.settings
        if settings["lut"] and settings["strength"] == 100 and not any(settings[key] for key in GRADING):
            return self.luts.path(settings["lut"]).read_bytes()
        return bake_cube(self.luts, settings, title=name)

    def exchange(self, entry, name):
        """.opsfilter 的内容：条目加 LUT 原文。name 是导出时显示的名字（内置滤镜的名字要先翻译）。"""
        settings = {key: value for key, value in entry.settings.items() if key != "lut"}
        document = {"format": EXCHANGE_FORMAT, "version": VERSION, "name": name, "category": entry.category,
                    "settings": settings}
        if entry.settings["lut"]:
            document["cube"] = self.luts.path(entry.settings["lut"]).read_text(encoding="utf-8-sig")
        return json.dumps(document, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")
