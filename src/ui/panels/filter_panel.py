"""滤镜面板：一个滤镜就是滤镜节点的一组参数，强度一个滑块管全部。

上面是分类和滤镜缩略图，点一个把它的参数整组写进节点，点「无」去掉滤镜；下面是强度和各效果的卡片，在滤镜之上继续调。
滤镜库读写、导入导出、缩略图在 FilterController，这里只管控件和参数。
"""
from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QStackedWidget,
                               QVBoxLayout, QWidget)

from resources.styles.semantic_colors import TRACK_GRADIENTS
from resources.styles.theme_variables import CONTROL_HEIGHT
from .base_tool_panel import BaseToolPanel
from ...core.tools.filter import FILTER_PARAMETERS, is_empty
from ..dialogs.name_dialog import ask_name
from ..icons import themed_icon
from ..services.filter_controller import FILTER_APPLY, NONE, FilterController
from ..widgets.apple_button import AppleButton, AppleIconButton
from ..widgets.apple_menu import AppleMenu
from ..widgets.chip import ChipGroup
from ..widgets.collapsible_card import CollapsibleCard
from ..widgets.message_dialog import confirm_destructive
from ..widgets.segmented_control import AppleSegmentedControl

logger = logging.getLogger(__name__)

ALL = "all"
_ICON = 72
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


class FilterPanel(BaseToolPanel):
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
        self.controller.thumbnails_changed.connect(self._show_thumbnails)

        self._categories = ChipGroup(4, self)
        self._category_items = None
        self._categories.current_changed.connect(lambda _key: self._populate())
        layout.addWidget(self._categories)

        self._list = QListWidget(self)
        self._list.setObjectName("filterList")
        self._list.setViewMode(QListWidget.ViewMode.IconMode)
        self._list.setMovement(QListWidget.Movement.Static)
        self._list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self._list.setWrapping(True)
        self._list.setWordWrap(True)
        self._list.setUniformItemSizes(True)
        self._list.setIconSize(QSize(_ICON, _ICON))
        self._list.setGridSize(QSize(_ICON + 8, _ICON + 32))
        self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(
            lambda pos: self._show_menu(self._list.itemAt(pos), self._list.viewport().mapToGlobal(pos)))
        self._list.itemClicked.connect(self._on_item_clicked)
        layout.addWidget(self._list)

        self._missing = QLabel(self)
        self._missing.setWordWrap(True)
        self._missing.setObjectName("mutedText")
        self._missing.hide()
        layout.addWidget(self._missing)

        self._strength_row = self.contract_row("strength", "Strength", self._on_value_edited)
        layout.addWidget(self._strength_row)

        actions = QHBoxLayout()
        self._save_button = AppleButton(parent=self)
        self._save_button.clicked.connect(self._on_save)
        actions.addWidget(self._save_button)
        self._import_button = AppleButton(parent=self)
        self._import_button.clicked.connect(self._on_import)
        actions.addWidget(self._import_button)
        actions.addStretch()
        self._more_button = AppleIconButton(themed_icon("dots"), CONTROL_HEIGHT, self)
        self._more_button.clicked.connect(lambda: self._show_menu(
            self._list.currentItem(), self._more_button.mapToGlobal(self._more_button.rect().bottomLeft())))
        actions.addWidget(self._more_button)
        layout.addLayout(actions)

        self._cards = []
        grading = self._card("filter.card.grading", "Color Grading",
                             [f"{segment}_{part}" for segment, _, _ in _SEGMENTS for part, _, _ in _SEGMENT_ROWS])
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
        layout.addWidget(grading)
        for title_key, title, rows in _CARDS:
            card = self._card(title_key, title, [key for key, _, _ in rows])
            for key, label_key, fallback in rows:
                card.add_widget(self.contract_row(key, fallback, self._on_value_edited, label_key=label_key))
            layout.addWidget(card)

        layout.addStretch()
        self.retranslate_ui()

    def _card(self, title_key, title, keys):
        card = CollapsibleCard("", self, is_expanded=False)
        self._cards.append((card, title_key, title, tuple(keys)))
        return card

    def retranslate_ui(self) -> None:
        super().retranslate_ui()
        if not hasattr(self, "_import_button"):
            return
        self._save_button.setText(self._tr("filter.save", "Save as Filter…"))
        self._import_button.setText(self._tr("filter.import", "Import…"))
        self._more_button.setToolTip(self._tr("filter.more", "More"))
        self._missing.setText(self._tr("filter.lut_missing"))
        for card, title_key, title, _ in self._cards:
            card.set_title(self._tr(title_key, title))
        for index, (_, key, fallback) in enumerate(_SEGMENTS):
            self._segments.set_segment_text(index, self._tr(key, fallback))
        self._populate()

    def _populate(self) -> None:
        keys = self.controller.category_keys()
        names = {"builtin": self._tr("filter.category.builtin"), "mine": self._tr("filter.category.mine")}
        items = [(ALL, self._tr("filter.category.all"))] + [(key, names.get(key, key[5:])) for key in keys]
        if items != self._category_items:
            self._category_items = items
            self._categories.set_items(items)
        if self._categories.current() not in (ALL, *keys):
            self._categories.set_current(ALL)
        self._categories.setVisible(len(keys) > 1)
        current = self._categories.current() if len(keys) > 1 else ALL
        self._list.blockSignals(True)
        self._list.clear()
        self._list.addItem(self._item(NONE, self._tr("filter.none", "None")))
        for entry in self.controller.entries():
            if current in (ALL, self.controller.category_key(entry)):
                self._list.addItem(self._item(entry.entry_id, self.controller.name(entry)))
        self._list.blockSignals(False)
        self._fit_list()
        self._show_thumbnails()
        self._project_selection()

    def _fit_list(self) -> None:
        """格子按可用宽度均分；网格不自己滚动，高度正好放下所有行，随整个面板一起滚。"""
        # 列表要比各列总宽多一点才不折行
        width = self._list.viewport().width() - 2
        columns = max(1, width // (_ICON + 8))
        grid = QSize(width // columns, _ICON + 32)
        if grid != self._list.gridSize():
            self._list.setGridSize(grid)
        rows = -(-self._list.count() // columns)
        self._list.setFixedHeight(rows * grid.height() + 2 * self._list.frameWidth() + 4)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_list"):
            self._fit_list()

    def _item(self, entry_id, name):
        item = QListWidgetItem(name)
        item.setData(Qt.ItemDataRole.UserRole, entry_id)
        item.setToolTip(name)
        return item

    def _show_thumbnails(self) -> None:
        blank = QPixmap(_ICON, _ICON)
        blank.fill(Qt.GlobalColor.transparent)
        for index in range(self._list.count()):
            item = self._list.item(index)
            image = self.controller.thumbnail(item.data(Qt.ItemDataRole.UserRole))
            pixmap = QPixmap.fromImage(image) if image is not None else blank
            icon = QIcon(pixmap)
            icon.addPixmap(pixmap, QIcon.Mode.Selected)
            item.setIcon(icon)

    def _project_selection(self) -> None:
        if is_empty(self._params):
            selected = NONE
        else:
            entry = self.controller.selected(self._params)
            selected = entry.entry_id if entry is not None else None
        self._list.blockSignals(True)
        self._list.clearSelection()
        for index in range(self._list.count()):
            item = self._list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == selected:
                item.setSelected(True)
                self._list.setCurrentItem(item)
        self._list.blockSignals(False)
        self._missing.setVisible(self.controller.lut_missing(self._params))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.controller.refresh()

    def _sync_ui_from_params(self) -> None:
        if not hasattr(self, "_cards"):
            return
        self.controller.refresh()
        for key, row in self._parameter_rows.items():
            row.set_value(int(self._params[key]))
        defaults = self._default_params()
        # 回填进来的参数让收起的卡片有了改动时展开它，用户之后再收起不会被反复展开
        for card, _, _, keys in self._cards:
            if not card.is_expanded() and any(self._params[key] != defaults[key] for key in keys):
                card.set_expanded(True)
        self._project_selection()

    def _on_value_edited(self, key: str, value: int) -> None:
        self._commit_params({**self._params, key: value})
        self._project_selection()

    def _on_item_clicked(self, item) -> None:
        entry_id = item.data(Qt.ItemDataRole.UserRole)
        if entry_id == NONE:
            self._apply_params(self._default_params())
            return
        entry = self.controller.entry(entry_id)
        if entry is not None:
            self._apply_entry(entry)

    def _apply_entry(self, entry) -> None:
        """把这个滤镜的参数整组写进节点，历史里记成「应用滤镜「名字」」。"""
        self._revision_label = FILTER_APPLY + entry.name
        try:
            self._apply_params({**self._default_params(), **copy.deepcopy(entry.settings)})
        finally:
            self._revision_label = None

    def _show_menu(self, item, position) -> None:
        entry = self.controller.entry(item.data(Qt.ItemDataRole.UserRole)) if item is not None else None
        if entry is None:
            return
        menu = AppleMenu(self)
        if not entry.builtin:
            menu.addAction(self._tr("filter.menu.rename"), lambda: self._rename(entry))
            menu.addAction(self._tr("filter.menu.category"), lambda: self._change_category(entry))
        menu.addAction(self._tr("filter.menu.export"), lambda: self._export(entry))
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

    def _export(self, entry) -> None:
        name = self.controller.name(entry)
        path, _ = QFileDialog.getSaveFileName(self, self._tr("filter.export.title"), name + ".opsfilter",
                                              self._tr("filter.export.filter"))
        if path and not self.controller.export(entry, path):
            self.request_status.emit(self._tr("filter.export.failed"))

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
        if self.controller.save(name, category, copy.deepcopy(self._params), include) is None:
            self.request_status.emit(self._tr("filter.save.failed"))
            return
        self._project_selection()

    def _on_import(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, self._tr("filter.import.title", "Import Filters"), "",
                                                self._tr("filter.import.filter", "Filters and LUTs (*.cube *.opsfilter)"))
        if not paths:
            return
        imported, failures = self.controller.import_files(paths)
        if failures:
            self.request_status.emit("\n".join(
                self._tr("filter.import.failed", name=Path(path).name, reason=self._tr(reason)) for path, reason in failures))
        if imported:
            self._apply_entry(imported[-1])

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
        self.controller.cancel()
        super().cleanup()

    def _do_update_preview(self) -> None:
        self.preview_panel_image()
