"""滤镜面板背后的事：滤镜库读写、导入导出、存为滤镜、缩略图。面板只管控件和参数。

工作区交来两个入口：
  - color_params()：这张照片调色面板的参数，存为滤镜「包含当前调色」时用；
  - base_source()：缩略图的底图，(键, 取图函数)；键是 (照片会话的编号, 滤镜前工作流的摘要)，取图函数 fetch(短边, 是否取消) 在后台线程里调。
缩略图在后台线程里用滤镜的 CPU 执行入口一张一张算，算好一张显示一张；停手 300 ms 后才开始，底图的键没变时只补没算过的。
面板的 wanted() 给出现在要算哪些：滤镜编号，最要紧的在前；不在里面的不算。
"""
from __future__ import annotations

import logging
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage
from shiboken6 import isValid

from ...application.filter_library import FilterLibrary
from ...core.project.project_store import atomic_write
from .background_operation import start_background

logger = logging.getLogger(__name__)

# 历史里「应用滤镜」那一步的标签前缀，后面是滤镜的名字（内置滤镜是文案键）
FILTER_APPLY = "filter.apply:"
NONE = ""
# 缩略图短边：裁成方图显示在约 60–90 像素的格子里，高分屏也清楚
THUMBNAIL = 160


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
    _computed = Signal(int, str, object, object)

    def __init__(self, panel, luts):
        super().__init__(panel)
        self.panel = panel
        self.luts = luts
        self.library = FilterLibrary(luts)
        self.color_params = lambda: None
        self.base_source = lambda: None
        self.wanted = tuple
        self._entries = None
        self._thumbnails = {}
        self._key = self._fetch = self._base = None
        self._done = set()
        self._busy = False
        self._generation = 0
        self._pool = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self._start)
        self._computed.connect(self._deliver)

    def thumbnail(self, entry_id):
        """这个滤镜（NONE 是不加滤镜的底图）的缩略图 QImage；还没算好时为 None。"""
        return self._thumbnails.get(entry_id)

    def refresh(self):
        """停手后补还没有的缩略图，上次没算成的再试一次；换了照片时先清掉上一张照片的。"""
        source = self.base_source()
        if source is not None and self._key is not None and source[0][0] != self._key[0]:
            self.cancel()
            self._key, self._base, self._thumbnails = None, None, {}
            self.thumbnails_changed.emit()
        self._done &= self._thumbnails.keys()
        self._timer.start()

    def cancel(self):
        """停下缩略图，算好的留着；面板之后还会用。"""
        self._timer.stop()
        self._generation += 1
        self._busy = False

    def shutdown(self):
        self.cancel()
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    def resume(self):
        if self._base is not None and not self._busy and not self._timer.isActive():
            source = self.base_source() if self.panel.isVisible() else None
            if source is not None and source[0] == self._key:
                self._next()
                return
        self.refresh()

    def _ensure_pool(self):
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ops-filter-thumbnails")
        return self._pool

    def _start(self):
        source = self.base_source() if self.panel.isVisible() else None
        if source is None:
            return
        key, fetch = source
        if key != self._key:
            self.cancel()
            self._key, self._fetch, self._base, self._done = key, fetch, None, set()
        self._next()

    def _next(self):
        """算一张：底图还没有时先取底图，然后是 wanted 里最靠前的。一次只排一张，切分类、滚动之后接着算的就是看得见的。"""
        if self._busy:
            return
        entry = None
        if self._base is not None:
            missing = {entry.entry_id: entry for entry in self.entries() if entry.entry_id not in self._done}
            entry = next((missing[entry_id] for entry_id in self.wanted() if entry_id in missing), None)
            if entry is None:
                return
        generation, base, fetch = self._generation, self._base, self._fetch

        def cancelled():
            return generation != self._generation

        def work():
            if cancelled():
                return
            linear, image = base, None
            try:
                if entry is None:
                    from ...core.photo_engine import srgb_to_linear
                    picture = fetch(THUMBNAIL, cancelled)
                    if picture is not None and not cancelled():
                        linear = srgb_to_linear(np.asarray(picture, np.float32) / 255)
                        image = _render(linear, None, None)
                else:
                    table = self.luts.load(entry.settings["lut"], cancelled) if entry.settings["lut"] else None
                    if not cancelled():
                        image = _render(linear, entry.settings, table)
            except CancelledError:
                pass
            except (OSError, ValueError) as error:
                logger.debug("滤镜缩略图跳过 entry=%s reason=%s", entry and entry.entry_id, error)
            except Exception:
                logger.warning("滤镜缩略图出错 entry=%s", entry and entry.entry_id, exc_info=True)
            if cancelled():
                return
            # 没算成也要报一声，面板才会接着算下一张
            try:
                self._computed.emit(generation, entry.entry_id if entry else NONE, linear, image)
            except RuntimeError:
                pass

        self._busy = True
        self._ensure_pool().submit(work)

    def _deliver(self, generation, entry_id, base, image):
        if generation != self._generation:
            return
        self._busy = False
        self._base = base
        self._done.add(entry_id)
        if image is not None:
            self._thumbnails[entry_id] = image
            self.thumbnails_changed.emit()
        if base is not None:
            self._next()

    def entries(self):
        if self._entries is None:
            self._entries = self.library.entries()
        return self._entries

    def entry(self, entry_id):
        return next((entry for entry in self.entries() if entry.entry_id == entry_id), None)

    def selected(self, settings, chosen=None):
        """和这组参数（不算强度）相同的滤镜；有几个时先认点选的 chosen，再认强度也相同的，然后是排在前面的。没有时为 None。"""
        return min((entry for entry in self.entries() if entry.matches(settings)),
                   key=lambda entry: (entry.entry_id != chosen, entry.settings["strength"] != settings["strength"]),
                   default=None)

    def based_on(self, settings, chosen=None):
        """这组参数用的是哪个滤镜的 LUT，有几个时先认点选的 chosen；没用 LUT 或滤镜已经删掉时为 None。"""
        return min((entry for entry in self.entries() if settings["lut"] and entry.settings["lut"] == settings["lut"]),
                   key=lambda entry: entry.entry_id != chosen, default=None)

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
        self._changed(entry)
        return entry

    def rename(self, entry, name):
        self._changed(self.library.update(entry.entry_id, name=name))

    def set_category(self, entry, category):
        self._changed(self.library.update(entry.entry_id, category=self._category(category)))

    def delete(self, entry):
        self.library.delete(entry.entry_id)
        self._changed(removed=entry.entry_id)

    def export(self, entry, path, *, lut=False):
        """导出成 .opsfilter，lut 时是 .cube；没写成时返回 False。"""
        try:
            payload = (self.library.cube if lut else self.library.exchange)(entry, self.name(entry))
            atomic_write(Path(path), payload)
        except (OSError, ValueError) as error:
            logger.warning("导出滤镜失败 path=%s reason=%s", path, error)
            return False
        return True

    def lut_missing(self, settings):
        return bool(settings.get("lut")) and not self.luts.has(settings["lut"])

    def import_files(self, paths, finished):
        """导入滤镜，完成后在界面线程调用 finished(导入的条目, [(路径, 原因文案键)])。

        一个文件当场导入；多个放到后台，切走工具照常进行，面板销毁后不再导入剩下的。
        """
        library = self.library

        def done(value, error):
            if not isValid(self):
                return
            if error is not None:
                logger.error("导入滤镜中断", exc_info=error)
                self._changed()
            imported, failures = value or ([], [])
            if imported:
                self._entries = library.merge_entries(self.entries(), imported)
                self.refresh()
            finished(imported, failures)

        if len(paths) == 1:
            done(library.import_files(paths), None)
            return
        cancellation = start_background(lambda cancel: library.import_files(paths, cancel.is_cancelled), done)
        self.destroyed.connect(cancellation.cancel)

    def _changed(self, entry=None, *, removed=None):
        if entry is not None:
            self._entries = self.library.merge_entries(self.entries(), (entry,))
        elif removed is not None:
            self._entries = tuple(item for item in self.entries() if item.entry_id != removed)
        else:
            self._entries = None
        self.entries_changed.emit()
        self.refresh()
