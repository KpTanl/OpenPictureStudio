"""滤镜面板背后的事：滤镜库读写、导入导出、存为滤镜、缩略图。面板只管控件和参数。

工作区交来两个入口：
  - color_params()：这张照片调色面板的参数，存为滤镜「包含当前调色」时用；
  - base_source()：缩略图的底图，(键, 取图函数)，取图函数 fetch(长边, 是否取消) 在后台线程里调。
缩略图在后台线程里用滤镜的 CPU 执行入口逐个算；停手 300 ms 后才算，底图的键没变时只补没算过的滤镜。
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from ...application.filter_library import SUFFIX, FilterImportError, FilterLibrary
from ...core.project.project_store import atomic_write

logger = logging.getLogger(__name__)

# 历史里「应用滤镜」那一步的标签前缀，后面是滤镜的名字（内置滤镜是文案键）
FILTER_APPLY = "filter.apply:"
NONE = ""
# 缩略图长边：格子 96 像素的两倍，高分屏也清楚
THUMBNAIL = 192


def _render(linear, settings, table):
    from ...core.mixer_sampling import linear_to_srgb
    from ...core.photo_engine import RenderSource
    from ...core.tools.filter import execute
    source = RenderSource(linear, None, "srgb8", "", False, linear.shape[1::-1], "srgb-direct")
    pixels = source.pixels if settings is None else execute(source, settings, execution_input=table).pixels
    rgb = np.ascontiguousarray((np.clip(linear_to_srgb(pixels), 0, 1) * 255 + .5).astype(np.uint8))
    height, width = rgb.shape[:2]
    return QImage(rgb.data, width, height, width * 3, QImage.Format.Format_RGB888).copy()


class FilterController(QObject):
    entries_changed = Signal()
    thumbnails_changed = Signal()
    _computed = Signal(int, object, object, object)

    def __init__(self, panel, luts):
        super().__init__(panel)
        self.panel = panel
        self.luts = luts
        self.library = FilterLibrary(luts)
        self.color_params = lambda: None
        self.base_source = lambda: None
        self._entries = None
        self._thumbnails = {}
        self._base_key = self._base = None
        self._generation = 0
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ops-filter-thumbnails")
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._start)
        self._computed.connect(self._deliver)

    def thumbnail(self, entry_id):
        """这个滤镜（NONE 是不加滤镜的底图）的缩略图 QImage；还没算好时为 None。"""
        return self._thumbnails.get(entry_id)

    def refresh(self):
        self._timer.start()

    def cancel(self):
        """停下还没算完的缩略图；面板之后还会用。"""
        self._timer.stop()
        self._generation += 1

    def _start(self):
        if not self.panel.isVisible():
            return
        source = self.base_source()
        if source is None:
            return
        key, fetch = source
        same = key == self._base_key
        missing = [entry for entry in self.entries() if not same or entry.entry_id not in self._thumbnails]
        if same and not missing:
            return
        self._generation += 1
        generation, base = self._generation, self._base if same else None

        def cancelled():
            return generation != self._generation

        def work():
            linear = base
            if linear is None:
                from ...core.photo_engine import srgb_to_linear
                image = fetch(THUMBNAIL, cancelled)
                if image is None or cancelled():
                    return
                linear = srgb_to_linear(np.asarray(image, np.float32) / 255)
            images = {} if same else {NONE: _render(linear, None, None)}
            for entry in missing:
                if cancelled():
                    return
                try:
                    table = self.luts.load(entry.settings["lut"], cancelled) if entry.settings["lut"] else None
                    images[entry.entry_id] = _render(linear, entry.settings, table)
                except (OSError, ValueError) as error:
                    logger.debug("滤镜缩略图跳过 entry=%s reason=%s", entry.entry_id, error)
            try:
                self._computed.emit(generation, key, linear, images)
            except RuntimeError:
                pass

        self._pool.submit(work)

    def _deliver(self, generation, key, base, images):
        if generation != self._generation:
            return
        if key != self._base_key:
            self._thumbnails = {}
        self._base_key, self._base = key, base
        self._thumbnails.update(images)
        self.thumbnails_changed.emit()

    def entries(self):
        if self._entries is None:
            self._entries = self.library.entries()
        return self._entries

    def entry(self, entry_id):
        return next((entry for entry in self.entries() if entry.entry_id == entry_id), None)

    def selected(self, settings):
        """和这组参数（不算强度）相同的滤镜；没有时为 None。"""
        return next((entry for entry in self.entries() if entry.matches(settings)), None)

    def name(self, entry):
        return self.panel._tr(entry.name) if entry.builtin else entry.name

    def category_name(self, entry):
        if entry.builtin:
            return self.panel._tr("filter.category.builtin")
        return entry.category or self.panel._tr("filter.category.mine")

    def categories(self):
        return tuple(sorted({entry.category for entry in self.entries() if entry.category}, key=str.casefold))

    def category_key(self, entry):
        """分类条上的键：builtin、mine，或 user: 加用户起的分类名。"""
        return "builtin" if entry.builtin else "user:" + entry.category if entry.category else "mine"

    def category_keys(self):
        """有滤镜的分类，按内置、我的、用户起的分类排。"""
        present = {self.category_key(entry) for entry in self.entries()}
        return [key for key in ("builtin", "mine", *("user:" + name for name in self.categories())) if key in present]

    def _category(self, text):
        """输入的分类：空的或写的就是「我的」时存成默认。"""
        text = text.strip()
        return "" if text == self.panel._tr("filter.category.mine") else text

    def save(self, name, category, settings, include_color):
        """存为滤镜；没存下时返回 None。"""
        color = self.color_params() if include_color else None
        try:
            entry = self.library.save(name, self._category(category), settings, color)
        except (OSError, ValueError) as error:
            logger.warning("存为滤镜失败 reason=%s", error)
            return None
        self._changed()
        return entry

    def rename(self, entry, name):
        self.library.update(entry.entry_id, name=name)
        self._changed()

    def set_category(self, entry, category):
        self.library.update(entry.entry_id, category=self._category(category))
        self._changed()

    def delete(self, entry):
        self.library.delete(entry.entry_id)
        self._changed()

    def export(self, entry, path):
        """按后缀导出 .opsfilter 或 .cube；没写成时返回 False。"""
        path = Path(path)
        try:
            payload = (self.library.exchange(entry, self.name(entry)) if path.suffix.lower() == SUFFIX
                       else self.library.cube(entry, self.name(entry)))
            atomic_write(path, payload)
        except (OSError, ValueError) as error:
            logger.warning("导出滤镜失败 path=%s reason=%s", path, error)
            return False
        return True

    def lut_missing(self, settings):
        return bool(settings.get("lut")) and not self.luts.has(settings["lut"])

    def import_files(self, paths):
        """逐个导入；返回 (导入的条目, [(文件名, 原因文案键)])。"""
        imported, failures = [], []
        for path in paths:
            try:
                imported.append(self.library.import_file(path))
            except FilterImportError as error:
                failures.append((path, error.args[0]))
        if imported:
            self._changed()
        return imported, failures

    def _changed(self):
        self._entries = None
        self.entries_changed.emit()
        self.refresh()
