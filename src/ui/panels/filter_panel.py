"""滤镜面板：一个滤镜就是滤镜节点的一组参数，强度一个滑块管全部。

最上面的卡片写着当前滤镜，点开是选滤镜的下拉窗口：点一个把它的参数整组写进节点，窗口开着可以接着试。
强度和去掉滤镜都在卡片上；下面是各效果的分组，在滤镜之上继续调。
滤镜库读写、导入导出、缩略图在 FilterController，这里只管控件和参数。
"""
from __future__ import annotations

import copy
import logging
import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QScrollArea, QStackedWidget, QVBoxLayout,
                               QWidget)

from resources.styles.semantic_colors import TRACK_GRADIENTS
from resources.styles.theme_variables import SPACING_MD, SPACING_SM, px
from .base_tool_panel import BaseToolPanel
from ...core.tools.filter import FILTER_PARAMETERS, is_empty
from ..dialogs.name_dialog import ask_name
from ..services.filter_controller import FILTER_APPLY, NONE, FilterController
from ..widgets.action_button import plain_action_text
from ..widgets.apple_button import AppleCompactButton
from ..widgets.apple_menu import AppleMenu
from ..widgets.collapsible_card import CollapsibleCard
from ..widgets.filter_browser import FilterBrowser, FilterCard
from ..widgets.message_dialog import confirm_destructive
from ..widgets.segmented_control import AppleSegmentedControl

logger = logging.getLogger(__name__)

ALL = "all"
_PRELOADED = 12  # 下拉窗口收着时提前算好的缩略图：最上面三行，一打开就有
_SEGMENTS = (("shadow", "filter.grading.shadows", "Shadows"), ("mid", "filter.grading.midtones", "Midtones"),
             ("high", "filter.grading.highlights", "Highlights"))
_SEGMENT_ROWS = (("hue", "filter.grading.hue", "Hue"), ("sat", "filter.grading.saturation", "Saturation"),
                 ("lum", "filter.grading.luminance", "Luminance"))
# 色彩分级之后的卡片：(标题键, 默认标题, ((参数, 行名称键, 默认名称), ...))
_CARDS = (
    ("filter.card.fade", "Fade", (("fade", "filter.amount", "Amount"),)),
    ("filter.card.glow", "Glow", (("glow", "filter.amount", "Amount"), ("glow_radius", "filter.radius", "Radius"),
                                  ("glow_warmth", "filter.warmth", "Warmth"))),
    ("filter.card.vignette", "Vignette", (("vignette", "filter.amount", "Amount"),
                                          ("vignette_midpoint", "filter.midpoint", "Midpoint"),
                                          ("vignette_feather", "filter.feather", "Feather"))),
    ("filter.card.grain", "Grain", (("grain", "filter.amount", "Amount"), ("grain_size", "filter.size", "Size"))),
)


def _safe_filename(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .") or "filter"


class FilterPanel(BaseToolPanel):
    # 滤镜库的提示，和当前照片无关：切到别的工具、换了照片也要看到
    notice = Signal(str)

    PARAMETER_CONTRACT = FILTER_PARAMETERS
    # 历史里的全称；卡片里的行用更短的名称
    PARAMETER_LABELS = {
        "strength": ("filter.strength", "int"),
        **{f"{segment}_{part}": (f"filter.{segment}_{part}", "int_signed" if part == "lum" else "int")
           for segment, _, _ in _SEGMENTS for part, _, _ in _SEGMENT_ROWS},
        "balance": ("filter.balance", "int_signed"),
        "fade": ("filter.fade", "int"),
        "glow": ("filter.glow", "int"),
        "glow_radius": ("filter.glow_radius", "int"),
        "glow_warmth": ("filter.glow_warmth", "int"),
        "vignette": ("filter.vignette", "int_signed"),
        "vignette_midpoint": ("filter.vignette_midpoint", "int"),
        "vignette_feather": ("filter.vignette_feather", "int"),
        "grain": ("filter.grain", "int"),
        "grain_size": ("filter.grain_size", "int"),
    }
    TOOL_ID = "filter"
    TOOL_TITLE_KEY = "menu.edit.filter"
    TOOL_TITLE_DEFAULT = "Filters"

    def __init__(self, image_path: str, parent: Optional[QWidget] = None, edit_state_store=None, **services):
        super().__init__(image_path, parent=parent, edit_state_store=edit_state_store, **services)
        self.load_panel_source(image_path, self._sync_ui_from_params)

    @staticmethod
    def _default_params():
        return FILTER_PARAMETERS.defaults(FILTER_PARAMETERS.version)

    def build_ui(self) -> None:
        layout = self._root_layout
        self.controller = FilterController(self, self._ensure_render_service().runtime.lut_assets)
        self.controller.entries_changed.connect(self._populate)
        self.controller.wanted = self._wanted_thumbnails

        self._settled_path = None
        self._chosen = None  # 在这张照片上点选的滤镜；几个滤镜参数相同时以它为准
        self._shown = NONE  # 卡片上是哪个滤镜的缩略图
        strength = self.contract_row("strength", "Strength", self._on_value_edited)
        strength.set_inline()
        self._current = FilterCard(strength, self)
        self._current.clicked.connect(self._set_browser_open)
        self._current.cleared.connect(self.reset)
        layout.addWidget(self._current)
        self._browser = FilterBrowser(self, self.controller.thumbnail)
        self._browser.dismissed.connect(lambda: self._set_browser_open(False))
        self._browser.viewport_resized.connect(self._place_browser)
        self.controller.thumbnails_changed.connect(self._on_thumbnails)
        self._browser.picked.connect(self._on_picked)
        self._browser.menu_requested.connect(self._show_menu)
        self._browser.category_changed.connect(self._populate)
        self._browser.import_requested.connect(self._on_import)

        self._missing = QLabel(self)
        self._missing.setWordWrap(True)
        self._missing.setObjectName("mutedText")
        self._missing.hide()
        layout.addWidget(self._missing)

        effects = QHBoxLayout()
        effects.setContentsMargins(0, px(SPACING_SM), 0, 0)
        self._effects_label = QLabel(self)
        self._effects_label.setObjectName("filterTitle")
        effects.addWidget(self._effects_label, 1)
        self._save_button = AppleCompactButton(parent=self)
        self._save_button.clicked.connect(self._on_save)
        effects.addWidget(self._save_button)
        layout.addLayout(effects)
        groups = QWidget(self)
        groups.setObjectName("filterEffects")
        group_layout = QVBoxLayout(groups)
        group_layout.setContentsMargins(0, 0, 0, 0)
        group_layout.setSpacing(0)
        layout.addWidget(groups)

        self._cards = []
        grading = self._card("filter.card.grading", "Color Grading",
                             [*(f"{segment}_{part}" for segment, _, _ in _SEGMENTS for part, _, _ in _SEGMENT_ROWS), "balance"])
        self._segments = AppleSegmentedControl(grading)
        self._segments.add_segments([""] * len(_SEGMENTS))
        pages = QStackedWidget(grading)
        for segment, _, _ in _SEGMENTS:
            page = QWidget(pages)
            rows = QVBoxLayout(page)
            rows.setContentsMargins(0, 0, 0, 0)
            rows.setSpacing(0)
            for part, label_key, fallback in _SEGMENT_ROWS:
                rows.addWidget(self.contract_row(f"{segment}_{part}", fallback, self._on_value_edited,
                                                 label_key=label_key, track=TRACK_GRADIENTS["hue"] if part == "hue" else ()))
            pages.addWidget(page)
        self._segments.bind_stacked_widget(pages)
        grading.add_widget(self._segments)
        grading.add_widget(pages)
        grading.add_widget(self.contract_row("balance", "Balance", self._on_value_edited, label_key="filter.grading.balance"))
        group_layout.addWidget(grading)
        for title_key, title, rows in _CARDS:
            card = self._card(title_key, title, [key for key, _, _ in rows])
            for key, label_key, fallback in rows:
                card.add_widget(self.contract_row(key, fallback, self._on_value_edited, label_key=label_key))
            group_layout.addWidget(card)

        layout.addStretch()
        self.retranslate_ui()

    def _card(self, title_key, title, keys):
        card = CollapsibleCard("", self, is_expanded=False)
        self._cards.append((card, title_key, title))
        self.track_group(card, lambda: self.rows_modified(keys))
        return card

    def retranslate_ui(self) -> None:
        super().retranslate_ui()
        if not hasattr(self, "_save_button"):
            return
        self._save_button.setText(self._tr("filter.save", "Save as Filter…"))
        self._browser.import_button.setText(self._tr("filter.import", "Import…"))
        self._browser.more_button.setToolTip(self._tr("filter.more", "More"))
        self._current.clear_button.setToolTip(self._tr("filter.clear"))
        self._effects_label.setText(self._tr("filter.effects"))
        self._missing.setText(self._tr("filter.lut_missing"))
        for card, title_key, title in self._cards:
            card.set_title(self._tr(title_key, title))
        for index, (_, key, fallback) in enumerate(_SEGMENTS):
            self._segments.set_segment_text(index, self._tr(key, fallback))
        self._populate()

    def _populate(self, category=None) -> None:
        keys = self.controller.category_keys()
        names = {"builtin": self._tr("filter.category.builtin"), "mine": self._tr("filter.category.mine")}
        items = [(ALL, self._tr("filter.category.all"))] + [(key, names.get(key, key[5:])) for key in keys]
        current = category or self._browser.category()
        if current not in keys:
            current = ALL
        self._browser.set_categories(items, current)
        self._browser.set_tiles([(entry.entry_id, self.controller.name(entry)) for entry in self.controller.entries()
                                 if current in (ALL, self.controller.category_key(entry))])
        self._place_browser()
        self._project_selection()
        if self._browser.isVisible():
            self.controller.resume()

    def _project_selection(self) -> None:
        """卡片上写当前滤镜，窗口里选中它；在滤镜上改过效果时仍写它的名字，说明里写「已调整」，窗口里不选中。"""
        if is_empty(self._params):
            entry = source = None
            name, detail = self._tr("filter.choose"), self._tr("filter.none")
        else:
            entry = self.controller.selected(self._params, self._chosen)
            source = entry or self.controller.based_on(self._params, self._chosen)
            name = self.controller.name(source) if source else self._tr("filter.custom")
            detail = self.controller.category_name(entry) if entry else self._tr("filter.adjusted")
        self._shown = source.entry_id if source else NONE
        self._browser.select(entry and entry.entry_id)
        self._current.set_content(self.controller.thumbnail(self._shown), name, detail, not is_empty(self._params))
        self._missing.setVisible(self.controller.lut_missing(self._params))

    def _wanted_thumbnails(self) -> tuple[str, ...]:
        """先算卡片上的，再算窗口里的。窗口收着时只提前算最上面几行，不把整个滤镜库的 LUT 都读进内存。"""
        tiles = self._browser.tile_ids()
        return (self._shown, *(tiles if self._browser.isVisible() else tiles[:_PRELOADED]))

    def _on_thumbnails(self) -> None:
        self._browser.tiles.viewport().update()
        self._current.set_image(self.controller.thumbnail(self._shown))

    # ---- 下拉窗口的展开与收起 ----
    def _set_browser_open(self, opened) -> None:
        self._current.setChecked(opened)
        if opened:
            self._reveal_current()
            self._place_browser()
            self._browser.setVisible(True)
            self._browser.raise_()
            self._current.raise_()
            self.controller.resume()
        else:
            self._browser.setVisible(False)

    def _place_browser(self) -> None:
        """面板比侧栏高时，窗口只铺到看得见的地方。"""
        visible = self.visibleRegion().boundingRect()
        bottom = self.height() if visible.isEmpty() else visible.bottom() + 1
        self._browser.place(self._current.geometry(), bottom - px(SPACING_MD))

    def _reveal_current(self) -> None:
        """窗口从当前滤镜的卡片往下铺，侧栏滚到了下面时先滚回卡片。"""
        area = self.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None:
            area.ensureWidgetVisible(self._current, 0, px(SPACING_MD))

    def _settle_browser(self) -> None:
        """换了照片或重新打开面板时：还没加滤镜就展开让用户选，加过就收起。"""
        if self.isVisible() and self._settled_path != self.image_path:
            self._settled_path = self.image_path
            self._set_browser_open(is_empty(self._params))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_browser"):
            self._place_browser()

    def restore_params(self, params) -> None:
        if params != self._params:
            self._chosen = None
        super().restore_params(params)
        if self._settled_path is not None:
            self._settle_browser()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.controller.refresh()
        if not event.spontaneous():
            self._settled_path = None
            QTimer.singleShot(0, self, self._settle_browser)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not event.spontaneous():
            self._set_browser_open(False)
            self.controller.cancel()

    def _sync_ui_from_params(self) -> None:
        if not hasattr(self, "_cards"):
            return
        self.controller.refresh()
        for key, row in self._parameter_rows.items():
            row.set_value(int(self._params[key]))
        self._project_selection()

    def _on_value_edited(self, key: str, value: int) -> None:
        self._commit_params({**self._params, key: value})
        self._project_selection()

    def _on_picked(self, entry_id) -> None:
        entry = self.controller.entry(entry_id)
        if entry is not None:
            self._apply_entry(entry)

    def _apply_entry(self, entry) -> None:
        """把这个滤镜的参数整组写进节点，历史里记成「应用滤镜「名字」」。"""
        self._chosen = entry.entry_id
        self._revision_label = FILTER_APPLY + entry.name
        try:
            self._apply_params({**self._default_params(), **copy.deepcopy(entry.settings)})
        finally:
            self._revision_label = None
        self._project_selection()

    def _show_menu(self, entry_id, position) -> None:
        entry = self.controller.entry(entry_id)
        if entry is None:
            return
        menu = AppleMenu(self)
        if not entry.builtin:
            menu.addAction(self._tr("filter.menu.rename"), lambda: self._rename(entry))
            menu.addAction(self._tr("filter.menu.category"), lambda: self._change_category(entry))
        menu.addAction(self._tr("filter.menu.export"), lambda: self._export(entry))
        menu.addAction(self._tr("filter.menu.export_lut"), lambda: self._export(entry, lut=True))
        if not entry.builtin:
            menu.addSeparator()
            menu.addAction(self._tr("filter.menu.delete"), lambda: self._delete(entry))
        menu.exec(position)

    def _rename(self, entry) -> None:
        name = ask_name(self, self._tr("filter.rename.title"), self._tr("filter.save.name"), entry.name)
        if name is not None and name.strip() and name.strip() != entry.name:
            self.controller.rename(entry, name)

    def _change_category(self, entry) -> None:
        name = ask_name(self, self._tr("filter.category.title"), self._tr("filter.save.category"),
                        self.controller.category_name(entry))
        if name is not None:
            self.controller.set_category(entry, name)

    def _export(self, entry, *, lut=False) -> None:
        title = plain_action_text(self._tr("filter.menu.export_lut" if lut else "filter.menu.export"))
        dialog = QFileDialog(self, title, "", "LUT (*.cube)" if lut else self._tr("filter.export.filter"))
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("cube" if lut else "opsfilter")
        dialog.selectFile(f"{_safe_filename(self.controller.name(entry))}.{dialog.defaultSuffix()}")
        path = dialog.selectedFiles()[0] if dialog.exec() else ""
        dialog.deleteLater()
        if not path:
            return
        if not self.controller.export(entry, path, lut=lut):
            self.request_status.emit(self._tr("filter.export.failed"))
        elif lut and any(entry.settings[key] for key in ("glow", "vignette", "grain")):
            self.request_status.emit(self._tr("filter.export.color_only"))

    def _delete(self, entry) -> None:
        if confirm_destructive(self, self._tr("filter.delete.title", name=entry.name),
                               self._tr("filter.delete.message"), self._tr("filter.delete.confirm")):
            self.controller.delete(entry)

    def _on_save(self) -> None:
        from ..dialogs.save_filter_dialog import SaveFilterDialog
        dialog = SaveFilterDialog(self.controller.categories(), self._tr("filter.category.mine"), self)
        accepted = dialog.exec()
        name, category, include = dialog.value(), dialog.category.text(), dialog.include_color.isChecked()
        dialog.deleteLater()
        if not accepted:
            return
        entry = self.controller.save(name, category, copy.deepcopy(self._params), include)
        if entry is None:
            self.request_status.emit(self._tr("filter.save.failed"))
            return
        self._chosen = entry.entry_id
        self._project_selection()

    def _on_import(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, self._tr("filter.import.title", "Import Filters"), "",
                                                self._tr("filter.import.filter", "Filters and LUTs (*.cube *.opsfilter)"))
        if not paths:
            return
        category = self._browser.category()
        if len(paths) > 1:
            self._browser.import_button.setEnabled(False)
            self.notice.emit(self._tr("filter.import.running", "Importing {count} filters…", count=len(paths)))
        self.controller.import_files(
            paths, lambda imported, failures: self._on_imported(paths, category, imported, failures))

    def _on_imported(self, paths, category, imported, failures) -> None:
        """导入结束：一个文件直接用上，多个只入库。导入途中换过分类的，停在换到的那一类。"""
        self._browser.import_button.setEnabled(True)
        lines = [self._tr("filter.import.failed", name=Path(path).name, reason=self._tr(reason)) for path, reason in failures]
        if len(paths) > 1 and imported:
            lines.insert(0, self._tr("filter.import.done", count=len(imported)))
        if lines:
            self.notice.emit("\n".join(lines))
        if not imported:
            return
        current = self._browser.category()
        follow_import = current == category
        if follow_import and current != ALL:
            targets = {self.controller.category_key(entry) for entry in imported}
            current = next(iter(targets)) if len(targets) == 1 else ALL
        self._populate(current)
        if len(paths) == 1:
            self._apply_entry(imported[0])
        if follow_import:
            self._browser.scroll_to(imported[0].entry_id)

    def _publish_params(self, params, record_stash):
        """没有 LUT、也没有任何效果的滤镜就是没有滤镜：交出空参数，节点从工作流里去掉。"""
        if is_empty(params):
            self._published_params = copy.deepcopy(params)
            self.params_changed.emit({})
            return
        super()._publish_params(params, record_stash)

    def apply(self):
        try:
            return self.render_panel_image()
        except Exception as error:
            self._processing_error(error)
            return None

    def reset(self) -> None:
        self._apply_params(self._default_params())

    def on_image_path_changed(self, path: str) -> None:
        self.load_panel_source(path, self._sync_ui_from_params)

    def cleanup(self) -> None:
        self._set_browser_open(False)
        self.controller.shutdown()
        super().cleanup()

    def _do_update_preview(self) -> None:
        self.preview_panel_image()
