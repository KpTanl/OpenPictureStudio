from __future__ import annotations

import json
from dataclasses import asdict

from PySide6.QtCore import QPoint, QSize, QTimer, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from resources.styles.theme_variables import (ASSISTANT_CONTEXT_EDIT_HEIGHT, ASSISTANT_MODEL_LIST_HEIGHT,
                                              ASSISTANT_SETTINGS_FIELD_WIDTH, SPACING_LG, SPACING_MD, SPACING_SM,
                                              SPACING_XL, SPACING_XS, px)
from ...application.assistant_images import MIN_REGION_SIDE
from ...application.assistant_models import (AssistantConnection, AssistantFieldError, AssistantModel,
                                             builtin_reasoning, canonical_model_name, endpoint_url, new_id)
from ..icons import themed_icon
from ..themed_mixin import ThemedI18nMixin
from ..widgets.apple_button import AppleButton, AppleGhostButton, AppleIconButton, ApplePrimaryButton
from ..widgets.apple_menu import AppleDropDown, AppleMenu
from ..widgets.apple_spin_box import AppleSpinBox
from ..widgets.assistant_composer import AssistantTextEdit
from ..widgets.assistant_evaluations import EvaluationSettings
from ..widgets.assistant_transcript import assistant_error_text
from ..widgets.collapsible_card import CollapsibleCard
from ..widgets.management_page import ManagementListGroup, ManagementListItem, ManagementPage, management_label
from ..widgets.message_dialog import DialogButton, ask_choice, confirm_destructive
from ..widgets.segmented_control import AppleSegmentedControl
from ..widgets.setting_row import SettingRow, SettingSection
from ..widgets.toggle_button import ToggleButton
from ..widgets.toggle_switch import ToggleSwitch


_MODEL, _CONNECTION, _EVALUATION, _ADD, _ADVANCED, _BUDGET = range(6)


class _ParameterRow(AppleButton):
    def __init__(self, parent):
        super().__init__(parent=parent)
        self.setObjectName("assistantParameter")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        line = QHBoxLayout(self)
        line.setContentsMargins(0, px(SPACING_MD), 0, px(SPACING_MD))
        line.setSpacing(px(SPACING_SM))
        self.label = management_label(self, "settingRowTitle", wrap=False)
        self.detail = management_label(self, "managementCaption")
        self.detail.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(self.label)
        line.addWidget(self.detail, 1)
        for label in (self.label, self.detail):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_title(self, text):
        self.label.setText(text)
        self.setAccessibleName(text)

    def sizeHint(self) -> QSize:
        return self.layout().sizeHint()

    def minimumSizeHint(self) -> QSize:
        return self.layout().minimumSize()


def _tokens(value):
    if value == 1_048_576:
        return "1M"
    if value in (32_768, 65_536):
        return f"{value // 1024}K"
    if value and value % 10_000 == 0 and value >= 1_000_000:
        return f"{value / 1_000_000:g}M"
    return f"{value // 1000}K" if value and value % 1000 == 0 else str(value)


class AssistantSettingsPage(ManagementPage, ThemedI18nMixin):
    def __init__(self, runner, parent=None):
        super().__init__(parent)
        self._runner, self._state = runner, runner.state
        self._connection_id, self._model_id = "", ""
        self._signature, self._fields, self._rows = None, {}, {}
        self._field_notes, self._field_pages = {}, {}
        self._diagnostic_ticket, self._diagnostic_target = "", None
        self._edit_revision, self._saving, self._after_save = 0, None, None
        self._discoveries, self._discovery_signature = {}, None
        self._drafts, self._new_models = {}, {}
        self._addition, self._error_field = False, ""
        self._init_themed_i18n()
        self._build_navigation()
        self._build_model()
        self._build_connection()
        page, layout = self._page()
        self.evaluation = EvaluationSettings(page)
        self.evaluation.settings_edited.connect(lambda values: self._runner.command(
            "evaluation_settings", backend=values["backend"], decisions_connection=values["decisions_connection"]))
        layout.addWidget(self.evaluation)
        self.evaluation_note = management_label(page, "managementCaption")
        layout.insertWidget(0, self.evaluation_note)
        self._build_catalog()
        self._build_advanced()
        self._build_budget()
        self._build_footer()
        runner.changed.connect(self._set_state)
        runner.event_received.connect(self._event)
        self._connected = True
        self.retranslate_ui()
        if runner.last_error:
            self._event("error", runner.last_error)

    def _build_navigation(self):
        self.title.hide()
        self.subtitle.hide()
        self.badge.hide()
        content_layout = self.scroll.widget().layout()
        if content_layout.count() > 0:
            header_item = content_layout.takeAt(0)
            if header_item is not None and header_item.layout() is not None:
                header_item.layout().deleteLater()
        detail = self.scroll.parentWidget()
        self.pages = QStackedWidget(detail)
        self.pages.addWidget(self.scroll)
        detail.layout().insertWidget(0, self.pages, 1)
        self._building_page = _MODEL
        self._catalog_origin = _MODEL
        self._feature_buttons = {}
        self._icons = []
        self._unavailable_effort = False
        self.navigation.selection_changed.connect(self._select_connection)
        header_frame = QFrame(detail)
        header_frame.setObjectName("assistantHeader")
        self.header = head = QVBoxLayout(header_frame)
        head.setContentsMargins(px(SPACING_XL), px(SPACING_XL), px(SPACING_XL), px(SPACING_LG))
        head.setSpacing(px(SPACING_MD))
        self.service_title = management_label(header_frame, "settingsPageTitle", wrap=False)
        self.connection_picker = AppleDropDown(header_frame)
        self.connection_picker.setMinimumWidth(140)
        self.connection_picker.setMaximumWidth(220)
        self.connection_picker.activated.connect(self._choose_connection)
        self.add_connection = AppleGhostButton(parent=header_frame)
        self.add_connection.set_icon_name("plus")
        self.add_connection.clicked.connect(self._add_connection)
        self.tabs = AppleSegmentedControl(header_frame)
        self.tabs.add_segments(["", "", ""])
        self.tabs.currentIndexChanged.connect(self._show_page)
        self._issue_tab = -1
        self.back = AppleGhostButton(parent=header_frame)
        self.back.set_icon_name("chevron-left")
        self.back.clicked.connect(lambda: self._show_page(self._catalog_origin if self.pages.currentIndex() == _ADD else _MODEL))
        self.back.hide()
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(px(SPACING_MD))
        line.addWidget(self.service_title, 1)
        line.addWidget(self.connection_picker)
        line.addWidget(self.add_connection)
        head.addLayout(line)
        head.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        head.addWidget(self.back, 0, Qt.AlignmentFlag.AlignLeft)
        detail.layout().insertWidget(0, header_frame)
        content_layout.setContentsMargins(px(SPACING_XL), px(SPACING_LG), px(SPACING_XL), px(SPACING_XL))
        self.body_layout.setSpacing(px(SPACING_LG))

    def _page(self):
        scroll = QScrollArea(self.pages)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget(scroll)
        page.setObjectName("managementContent")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(px(SPACING_XL), px(SPACING_LG), px(SPACING_XL), px(SPACING_XL))
        layout.setSpacing(px(SPACING_LG))
        scroll.setWidget(page)
        self._building_page = self.pages.addWidget(scroll)
        return page, layout

    def _show_page(self, index):
        if index == _ADD and self.pages.currentIndex() != _ADD:
            self._catalog_origin = self.pages.currentIndex()
        self.pages.setCurrentIndex(index)
        nested = index in (_ADD, _ADVANCED, _BUDGET)
        self.tabs.setVisible(not nested)
        self.back.setVisible(nested)
        if nested:
            self._back_text()
        if not nested and self.tabs.currentIndex() != index:
            blocked = self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(index)
            self.tabs.blockSignals(blocked)
        if index != _CONNECTION:
            self.show_key.setChecked(False)
            self._fields["connection.api_key"][0].setEchoMode(QLineEdit.EchoMode.Password)
        if index in (_MODEL, _CONNECTION):
            self._fit_efforts()
        if index == _ADD:
            self.model_search.setFocus()

    def _back_text(self):
        connection = self.pages.currentIndex() == _ADD and self._catalog_origin == _CONNECTION
        key = "connection" if connection else "model"
        self.back.setText(self._tr("assistant.settings_tab." + key))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "effort_segments"):
            self._fit_header()
            self._fit_efforts()
            QTimer.singleShot(0, self, self._fit_efforts)

    def _fit_header(self):
        wide = self.width() >= 940
        self.navigation_scroll.setVisible(wide)
        self.connection_picker.setVisible(not wide and bool(self._connection_id))
        self.add_connection.setVisible(wide or not self._connection_id)

    def _choose_connection(self, index):
        identity = self.connection_picker.itemData(index)
        if identity:
            self._select_connection(identity)
        else:
            self.connection_picker.setCurrentIndex(self.connection_picker.findData(self._connection_id))
            self._add_connection()

    def _build_footer(self):
        self.footer_layout.setContentsMargins(px(SPACING_XL), px(SPACING_MD), px(SPACING_XL), px(SPACING_MD))
        for notice in self._notices.values():
            self.footer_layout.addWidget(notice)
        line = QHBoxLayout()
        line.setSpacing(px(SPACING_SM))
        self.status = management_label(self, "managementCaption")
        self.locate = AppleGhostButton(parent=self)
        self.locate.setProperty("danger", True)
        self.locate.setIcon(themed_icon("alert-triangle", role="danger"))
        self.locate.clicked.connect(self._locate_error)
        self.save = ApplePrimaryButton(parent=self)
        self.save.clicked.connect(self._save)
        self.shortcut = QShortcut(QKeySequence(QKeySequence.StandardKey.Save), self)
        self.shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.shortcut.activated.connect(self._save)
        self.discard = AppleGhostButton(parent=self)
        self.discard.clicked.connect(self._discard_changes)
        self.cancel_test = AppleGhostButton(parent=self)
        self.cancel_test.clicked.connect(self._cancel_diagnostic)
        line.addWidget(self.status, 1)
        line.addWidget(self.locate)
        line.addStretch()
        line.addWidget(self.cancel_test)
        line.addWidget(self.discard)
        line.addWidget(self.save)
        self.footer_layout.addLayout(line)

    def _row(self, section, name, kind="text", *, options=(), low=0, high=1000000, note=False):
        row = SettingRow(section)
        if kind == "choice":
            control = AppleDropDown(row)
            for value in options:
                control.addItem(value, value)
            control.activated.connect(lambda _index: self._edited(name))
        elif kind == "bool":
            control = ToggleSwitch(row)
            control.clicked[bool].connect(lambda _checked: self._edited(name))
        elif kind == "int":
            control = AppleSpinBox(row)
            control.setRange(low, high)
            control.valueEdited.connect(lambda _value: self._edited(name))
        elif kind == "json":
            control = AssistantTextEdit(row)
            control.setFixedHeight(ASSISTANT_CONTEXT_EDIT_HEIGHT)
            control.textEdited.connect(lambda _text: self._edited(name))
        else:
            control = QLineEdit(row)
            if name == "connection.api_key":
                control.setEchoMode(QLineEdit.EchoMode.Password)
            control.textEdited.connect(lambda _text: self._edited(name))
            control.editingFinished.connect(lambda: self._check_field(name))
        if kind in ("text", "json"):
            control.setMinimumWidth(ASSISTANT_SETTINGS_FIELD_WIDTH)
        elif kind != "bool":
            control.setFixedWidth(ASSISTANT_SETTINGS_FIELD_WIDTH)
        row.add_control(control)
        self._field_pages[name] = self._building_page
        section.add_row(row)
        self._fields[name], self._rows[name] = (control, kind, options), row
        if kind == "json":
            control.focus_changed.connect(lambda focused: None if focused else self._check_field(name))
        if note:
            self._field_notes[name] = "assistant.field_note." + name
        return control

    def _icon(self, parent, name, size=16):
        label = QLabel(parent)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon = themed_icon(name, role="text_caption")
        label.setPixmap(icon.pixmap(size, size))
        self._icons.append((label, icon, size))
        return label

    def apply_theme(self, theme_name):
        for label, icon, size in self._icons:
            label.setPixmap(icon.pixmap(size, size))

    def _build_model(self):
        page, layout = self.scroll.widget(), self.body_layout
        picker = QHBoxLayout()
        picker.setSpacing(px(SPACING_SM))
        identity = QVBoxLayout()
        identity.setSpacing(px(SPACING_XS) // 2)
        headline = QHBoxLayout()
        headline.setContentsMargins(0, 0, 0, 0)
        self.model_picker = AppleDropDown(page, flat=True)
        self.model_picker.setProperty("modelTitle", True)
        self.model_picker.setMinimumWidth(72)
        self.model_picker.activated.connect(self._select_model)
        headline.addWidget(self.model_picker)
        headline.addStretch()
        identity.addLayout(headline)
        self.summary = management_label(page, "managementCaption", selectable=True)
        identity.addWidget(self.summary)
        picker.addLayout(identity, 1)
        self.add_model = AppleButton(parent=page)
        self.add_model.set_icon_name("plus")
        self.add_model.clicked.connect(lambda: self._show_page(_ADD))
        self.default_model = AppleIconButton("star", size=AppleIconButton.INSET, parent=page)
        self.default_model.clicked.connect(self._set_default_model)
        picker.addWidget(self.default_model)
        picker.addWidget(self.add_model)
        layout.addLayout(picker)
        self.model_empty = management_label(page, "managementCaption")
        layout.addWidget(self.model_empty)
        self.model_settings = QWidget(page)
        layout.addWidget(self.model_settings)
        body = QVBoxLayout(self.model_settings)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(px(SPACING_LG))
        features_group = QVBoxLayout()
        features_group.setContentsMargins(0, 0, 0, 0)
        features_group.setSpacing(px(SPACING_SM))
        self.feature_title, self.source = self._heading(features_group)
        features = QHBoxLayout()
        features.setContentsMargins(0, 0, 0, 0)
        features.setSpacing(px(SPACING_SM))
        for field in ("image_input", "tool_calling", "streaming"):
            key = "model." + field
            button = ToggleButton(parent=page)
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.clicked[bool].connect(lambda _checked, name=key: self._edited(name))
            self._feature_buttons[key] = button
            self._fields[key] = (button, "bool", ())
            features.addWidget(button, 1)
        features_group.addLayout(features)
        body.addLayout(features_group)
        thinking_group = QVBoxLayout()
        thinking_group.setContentsMargins(0, 0, 0, 0)
        thinking_group.setSpacing(px(SPACING_SM))
        self.thinking_title, self.thinking_note = self._heading(thinking_group)
        self.effort_segments = AppleSegmentedControl(page)
        self.effort_segments.activated.connect(self._pick_effort)
        thinking_group.addWidget(self.effort_segments)
        self.effort = AppleDropDown(page)
        self.effort.setFixedWidth(ASSISTANT_SETTINGS_FIELD_WIDTH)
        self.effort.activated.connect(lambda _index: self._edited("model.default_effort"))
        self._fields["model.default_effort"] = (self.effort, "effort", ())
        self._field_pages["model.default_effort"] = _MODEL
        thinking_group.addWidget(self.effort, 0, Qt.AlignmentFlag.AlignLeft)
        self.effort_error = management_label(page, "settingRowMessage")
        self.effort_error.setProperty("kind", "error")
        self.effort_error.hide()
        thinking_group.addWidget(self.effort_error)
        self.quick_preset = AppleButton(parent=page)
        self.quick_preset.clicked.connect(self._apply_preset)
        thinking_group.addWidget(self.quick_preset, 0, Qt.AlignmentFlag.AlignLeft)
        body.addLayout(thinking_group)
        self.parameters = QVBoxLayout()
        self.parameters.setContentsMargins(0, 0, 0, 0)
        self.parameters.setSpacing(0)
        body.addLayout(self.parameters)
        self.budget = _ParameterRow(page)
        self.advanced = _ParameterRow(page)
        for button, index in ((self.budget, _BUDGET), (self.advanced, _ADVANCED)):
            arrow = self._icon(button, "chevron-right", 16)
            arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            button.layout().addWidget(arrow)
            button.clicked.connect(lambda _checked=False, target=index: self._show_page(target))
            self.parameters.addWidget(button)
        self.tests = {"models": AppleButton(parent=self), "model": AppleButton(parent=self)}
        for key, button in self.tests.items():
            button.clicked.connect(lambda _checked=False, operation=key: self._diagnose(operation))

    def _heading(self, layout):
        line = QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(px(SPACING_SM))
        title = management_label(self, "managementSubheading", wrap=False)
        note = management_label(self, "managementCaption")
        note.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        line.addWidget(title)
        line.addWidget(note, 1)
        layout.addLayout(line)
        return title, note

    def _build_connection(self):
        page, layout = self._page()
        connection_block = QVBoxLayout()
        connection_block.setContentsMargins(0, 0, 0, 0)
        connection_block.setSpacing(0)
        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, px(SPACING_SM))
        heading.setSpacing(px(SPACING_SM))
        self.connection_heading = management_label(page, "managementSubheading", wrap=False)
        heading.addWidget(self.connection_heading, 1, Qt.AlignmentFlag.AlignVCenter)
        self.find_models = AppleGhostButton(parent=page, compact=True)
        self.find_models.set_icon_name("plus")
        self.find_models.clicked.connect(lambda: self._show_page(_ADD))
        heading.addWidget(self.find_models, 0, Qt.AlignmentFlag.AlignVCenter)
        connection_block.addLayout(heading)
        section = SettingSection(page)
        connection_block.addWidget(section)
        layout.addLayout(connection_block)
        self._row(section, "connection.name")
        self._row(section, "connection.endpoint")
        self._row(section, "connection.protocol", "choice", options=("chat_completions", "responses"))
        self._row(section, "connection.api_key")
        self.show_key = AppleIconButton("eye", size=AppleIconButton.INSET, parent=page)
        self.show_key.setCheckable(True)
        self.show_key.ensurePolished()
        self.show_key.toggled.connect(lambda visible: self.show_key.set_icon_name("eye-off" if visible else "eye"))
        self.show_key.clicked[bool].connect(lambda visible: self._fields["connection.api_key"][0].setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password))
        self._rows["connection.api_key"].add_control(self.show_key)
        self._row(section, "connection.authentication", "choice", options=("bearer", "header", "none"))
        self._row(section, "connection.key_header")
        self.connection_options = CollapsibleCard("", page, is_expanded=False, tall=True)
        layout.addWidget(self.connection_options)
        options = SettingSection(self.connection_options)
        self.connection_options.add_widget(options)
        self._row(options, "connection.provider", "choice", options=("generic", "openai", "deepseek"))
        self._row(options, "connection.proxy")
        self._row(options, "connection.headers", "json", note=True)
        for key in ("connect_timeout", "first_event_timeout", "idle_timeout", "total_timeout"):
            self._row(options, "connection." + key, "int", low=1, high=3600)
        self.remove_connection = AppleGhostButton(parent=page)
        self.remove_connection.setProperty("danger", True)
        self.remove_connection.setIcon(themed_icon("trash", role="danger"))
        self.remove_connection.clicked.connect(self._remove_connection)
        remove_line = QHBoxLayout()
        remove_line.setContentsMargins(0, px(SPACING_SM), 0, 0)
        remove_line.addWidget(self.remove_connection)
        remove_line.addStretch()
        self.connection_options.add_layout(remove_line)
        layout.addStretch()

    def _build_catalog(self):
        page, layout = self._page()
        heading = QHBoxLayout()
        self.catalog_title = management_label(page, "managementTitle")
        heading.addWidget(self.catalog_title, 1)
        self.tests["models"].set_icon_name("refresh")
        heading.addWidget(self.tests["models"])
        layout.addLayout(heading)
        self.model_search = QLineEdit(page)
        self.model_search.textEdited.connect(self._render_discovered)
        self.model_search.returnPressed.connect(self._manual_model)
        search = QHBoxLayout()
        search.addWidget(self.model_search, 1)
        self.manual = AppleButton(parent=page)
        self.manual.clicked.connect(self._manual_model)
        search.addWidget(self.manual)
        layout.addLayout(search)
        self.discovery_status = management_label(page, "managementCaption")
        layout.addWidget(self.discovery_status)
        self.discovered_models = QListWidget(page)
        self.discovered_models.setMinimumWidth(0)
        self.discovered_models.setMinimumHeight(ASSISTANT_MODEL_LIST_HEIGHT)
        self.discovered_models.currentItemChanged.connect(self._discovery_selection)
        self.discovered_models.itemActivated.connect(lambda _item: self._import_model())
        layout.addWidget(self.discovered_models, 1)
        self.import_model = AppleButton(parent=page)
        self.import_model.clicked.connect(self._import_model)
        layout.addWidget(self.import_model, 0, Qt.AlignmentFlag.AlignRight)
        layout.addStretch()

    def _build_advanced(self):
        page, layout = self._page()
        self.preset = AppleButton(parent=page)
        self.preset.clicked.connect(self._apply_preset)
        self.preset.set_icon_name("refresh")
        heading = QHBoxLayout()
        self.advanced_title = management_label(page, "managementTitle")
        heading.addWidget(self.advanced_title, 1)
        heading.addWidget(self.tests["model"])
        heading.addWidget(self.preset)
        layout.addLayout(heading)
        self.advanced_tabs = AppleSegmentedControl(page)
        self.advanced_tabs.add_segments(["", "", ""])
        self.advanced_tabs.currentIndexChanged.connect(self._advanced_group)
        layout.addWidget(self.advanced_tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced_groups = [SettingSection(page) for _ in range(3)]
        for group in self.advanced_groups:
            layout.addWidget(group)
        section, thinking, sampling = self.advanced_groups
        self._row(section, "model.model")
        self._row(section, "model.name")
        self._row(section, "model.structured_output", "choice", options=("none", "json", "json_schema"))
        self._row(section, "model.stream_usage", "bool")
        self._row(thinking, "model.reasoning", "choice", options=("none", "effort", "deepseek", "custom"))
        self._row(thinking, "model.efforts", note=True)
        self._row(thinking, "model.reasoning_summary", "bool", note=True)
        self._row(thinking, "model.reasoning_field", note=True)
        self._row(sampling, "model.output_field", "choice", options=("max_tokens", "max_completion_tokens"))
        self._row(sampling, "model.sampling_supported", "bool")
        self._row(sampling, "model.temperature")
        self._row(sampling, "model.top_p")
        self._row(sampling, "model.extra_fields", "json", note=True)
        self.remove_model = AppleGhostButton(parent=page)
        self.remove_model.setProperty("danger", True)
        self.remove_model.setIcon(themed_icon("trash", role="danger"))
        self.remove_model.clicked.connect(self._remove_model)
        remove_line = QHBoxLayout()
        remove_line.setContentsMargins(0, px(SPACING_SM), 0, 0)
        remove_line.addWidget(self.remove_model)
        remove_line.addStretch()
        section.add_layout(remove_line)
        layout.addStretch()
        self._advanced_group(0)

    def _build_budget(self):
        page, layout = self._page()
        self.budget_title = management_label(page, "managementTitle")
        layout.addWidget(self.budget_title)
        section = SettingSection(page)
        layout.addWidget(section)
        self._row(section, "model.context_window", "int", high=10000000, note=True)
        self._row(section, "model.max_output_tokens", "int", low=16)
        self._row(section, "model.reasoning_reserve", "int", note=True)
        layout.addStretch()

    def _advanced_group(self, index):
        for i, group in enumerate(self.advanced_groups):
            group.setVisible(index == i)
        self.pages.widget(_ADVANCED).verticalScrollBar().setValue(0)

    def _connection(self):
        return next((item for item in self._state.get("connections", ()) if item["id"] == self._connection_id), {})

    def _models(self):
        return {item["id"]: item for item in self._state.get("models", ())
                if item["connection_id"] == self._connection_id} | self._new_models

    def _values(self, item):
        return item | self._drafts.get(item.get("id"), {})

    def _read(self, name):
        control, kind, _ = self._fields[name]
        if kind in ("choice", "effort"):
            return control.currentData()
        if kind == "bool":
            return control.isChecked()
        if kind == "int":
            return control.value()
        if kind == "json":
            return control.toPlainText()
        text = control.text().strip()
        if name == "model.efforts":
            return tuple(value.strip() for value in text.replace("，", ",").split(",") if value.strip())
        return text

    @staticmethod
    def _same_field(field, value, saved):
        if field == "efforts":
            return tuple(value or ()) == tuple(saved or ())
        if field in ("headers", "extra_fields") and isinstance(value, str) and isinstance(saved, dict):
            try:
                return json.loads(value.strip() or "{}") == saved
            except ValueError:
                return False
        if field in ("temperature", "top_p") and isinstance(value, str):
            if not value:
                return saved is None
            try:
                return float(value.replace(",", ".")) == saved
            except ValueError:
                return False
        return value == saved

    def _put(self, item, field, value):
        draft = self._drafts.setdefault(item["id"], {})
        if self._same_field(field, value, item[field]):
            draft.pop(field, None)
        else:
            draft[field] = value
        if not draft:
            del self._drafts[item["id"]]

    def _edited(self, name):
        owner, field = name.split(".")
        item = self._connection() if owner == "connection" else self._models().get(self._model_id)
        if not item:
            return
        value = self._read(name)
        self._put(item, field, value)
        if name == "connection.api_key" and value and self._read("connection.authentication") == "none":
            authentication = self._fields["connection.authentication"][0]
            authentication.setCurrentIndex(authentication.findData("bearer"))
            self._put(item, "authentication", "bearer")
        if owner == "connection":
            self._discoveries.pop(self._connection_id, None)
            self._render_discovered()
        if name == "model.reasoning":
            levels = self._read("model.efforts")
            if value == "deepseek":
                levels = builtin_reasoning("deepseek", "deepseek-flash")["efforts"]
            elif value != "none" and not levels:
                levels = self._new_model(self._read("model.model"))["efforts"]
            self._put(item, "efforts", levels)
            self._fields["model.efforts"][0].setText(", ".join(levels))
            if value == "none" or self.effort.currentData() not in levels:
                self._put(item, "default_effort", "")
        if (name == "model.streaming" and canonical_model_name(self._read("model.model")) == "gemini-4-carbon"
                and self._read("model.max_output_tokens") in (32_768, 65_536)):
            limit = 65_536 if value else 32_768
            self._put(item, "max_output_tokens", limit)
            self._fields["model.max_output_tokens"][0].setValue(limit)
        self._changed()
        if name in ("model.reasoning", "model.efforts", "model.default_effort"):
            self._render_efforts(self._values(item))
        self._constraints()

    def _changed(self):
        self._edit_revision += 1
        self._after_save = None
        self._clear_error()
        self._cancel_diagnostic()
        self.set_notice()
        self._save_controls()

    def _apply_preset(self):
        item = self._models()[self._model_id]
        model = self._values(item)
        preset = self._new_model(model["model"])
        for field in ("image_input", "image_effective_long_edge", "image_detail", "tool_calling", "streaming",
                      "reasoning", "efforts", "default_effort", "context_window", "max_output_tokens",
                      "reasoning_reserve", "output_field", "capability_source"):
            self._put(item, field, preset[field])
        self._changed()
        self._refresh_fields()
        self._show_page(_MODEL)

    def _source(self, item, data):
        edits = self._drafts.get(item["id"], {}).keys() - {"name", "default_effort", "capability_source"}
        if edits:
            preset = self._new_model(data["model"])
            if "model" in edits or any(data[field] != preset[field] for field in edits):
                return "manual"
            return preset["capability_source"]
        return data["capability_source"]

    def _validated(self, item, *, focus=True):
        data = self._values(item)
        model = "connection_id" in item
        prefix = "model." if model else "connection."
        field = "extra_fields" if model else "headers"
        try:
            if isinstance(data[field], str):
                data[field] = json.loads(data[field].strip() or "{}")
            if model:
                for field in ("temperature", "top_p"):
                    if isinstance(data[field], str):
                        data[field] = float(data[field].replace(",", ".")) if data[field] else None
        except ValueError:
            self._problem(prefix + field, self._tr("assistant.invalid_json" if field in ("headers", "extra_fields")
                          else "assistant.invalid_number"), item["id"], focus)
            return None
        try:
            if model:
                if not data["name"] or data["name"] == item["model"]:
                    data["name"] = data["model"]
                if data["reasoning"] == "none":
                    data.update(efforts=(), default_effort="", reasoning_summary=False)
                if data["model"] != item["model"]:
                    data["image_detail"] = ""
                    data["image_effective_long_edge"] = 0
                data["capability_source"] = self._source(item, data)
                checked = AssistantModel.from_dict(data)
                checked.validate()
            else:
                AssistantConnection(**data).validate()
        except ValueError as exc:
            code = str(exc)
            text = assistant_error_text({"code": code}, self._tr)
            if code == "AI_EFFORT_INVALID":
                reason = checked.effort_error()
                field = "default_effort" if reason == "default" else "efforts"
                text = self._tr("assistant.effort_error." + reason)
            elif isinstance(exc, AssistantFieldError):
                field = exc.field
                if field in ("temperature", "top_p"):
                    text = self._tr("assistant.invalid_sampling", maximum=2 if field == "temperature" else 1)
                elif field == "image_effective_long_edge":
                    text = self._tr("assistant.invalid_edge", minimum=MIN_REGION_SIDE)
                else:
                    text = self._tr("assistant.invalid_" + field)
            else:
                field = {"AI_PROXY_INVALID": "proxy", "AI_HEADERS_INVALID": "headers",
                         "AI_CONFIGURATION_INVALID": "model" if model else "name", "AI_CONTEXT_BUDGET": "max_output_tokens",
                         "AI_TOP_P_INVALID": "top_p", "AI_FIELDS_INVALID": "extra_fields",
                         "AI_MODEL_MISSING": "model"}.get(code, "model" if model else "endpoint")
                if code == "AI_CONTEXT_BUDGET":
                    text = self._tr("assistant.invalid_budget")
                elif field == "name":
                    text = self._tr("assistant.invalid_name")
            self._problem(prefix + field, text, item["id"], focus)
            return None
        return data

    def _clear_error(self):
        if self._error_field:
            if self._error_field in self._rows:
                self._rows[self._error_field].set_message()
            self.effort_error.hide()
            if self._issue_tab >= 0:
                self.tabs.set_segment_alert(self._issue_tab, False)
                self._issue_tab = -1
            self._error_field = ""

    def _problem(self, name, text, identity, focus):
        if name != "model.default_effort" and name not in self._rows:
            name = "model.model" if name.startswith("model.") else "connection.endpoint"
        if not focus and name != "model.default_effort" and not self._fields[name][0].isVisible():
            return
        if focus and name.startswith("model.") and identity != self._model_id:
            self._switch_model(identity)
        self._clear_error()
        self._error_field = name
        self._fit_efforts()
        self._issue_tab = _CONNECTION if name.startswith("connection.") else _MODEL
        self.tabs.set_segment_alert(self._issue_tab, True)
        if name == "model.default_effort":
            level = self.effort.currentText()
            self.effort_error.setText(self._tr("assistant.unavailable_level", level=level))
            self.effort_error.show()
        else:
            self._rows[name].set_message(text, "error")
        self._save_controls()
        if focus:
            self._locate_error()

    def _locate_error(self):
        name = self._error_field
        if not name:
            return
        if self._field_pages[name] == _ADVANCED:
            for index, group in enumerate(self.advanced_groups):
                if group.isAncestorOf(self._rows[name]):
                    self.advanced_tabs.setCurrentIndex(index)
                    break
        self._show_page(self._field_pages[name])
        if name == "model.default_effort":
            (self.effort if self.effort_segments.isHidden() else self.effort_segments).setFocus()
            target = self.effort_error
        else:
            target = self._rows[name]
            if self.connection_options.isAncestorOf(target):
                self.connection_options.set_expanded(True)
            target.show()
            target.setEnabled(True)
            self._fields[name][0].setFocus()
        scroll = self.pages.currentWidget()
        QTimer.singleShot(0, self, lambda: scroll.ensureWidgetVisible(target))

    def _check_field(self, name):
        if self._saving or not self._fields[name][0].isVisible():
            return
        item = self._connection() if name.startswith("connection.") else self._models().get(self._model_id)
        if item and item["id"] in self._drafts:
            self._validated(item, focus=False)

    def _save(self):
        if self._saving or not self.has_unsaved_changes():
            return
        connection = self._validated(self._connection())
        if not connection:
            self._after_save = None
            return
        models = []
        for identity, item in self._models().items():
            if identity not in self._drafts and identity not in self._new_models:
                continue
            model = self._validated(item)
            if not model:
                self._after_save = None
                return
            if model != item or identity in self._new_models:
                models.append(model)
        if not models and connection == self._connection():
            self._reset()
            self._continue_after_save()
            return
        active = self._connection_id in self._state.get("active_connections", ())
        if active and not confirm_destructive(self, self._tr("assistant.stop_to_save"),
                self._tr("assistant.stop_to_save_note"), self._tr("assistant.stop_and_save")):
            self._after_save = None
            return
        self._cancel_diagnostic()
        self._saving = {"ticket": new_id(), "connection": connection, "models": models}
        self._save_controls()
        self._runner.command("configuration", connection=connection, models=models,
                             ticket=self._saving["ticket"], stop_active=active)

    def has_unsaved_changes(self):
        return bool(self._drafts or self._new_models or self._saving)

    def _save_controls(self):
        count = len(set(self._drafts) | set(self._new_models))
        saving = bool(self._saving)
        self.save.setEnabled(bool(count) and not saving)
        self.discard.setEnabled(bool(count) and not saving)
        enabled = not saving and not self._addition
        self.pages.setEnabled(enabled)
        self.navigation_scroll.setEnabled(enabled)
        self.connection_picker.setEnabled(bool(self._connection_id) and enabled)
        self.add_connection.setEnabled(enabled)
        self.cancel_test.setVisible(bool(self._diagnostic_ticket))
        self.locate.setVisible(bool(self._error_field) and not saving)
        self.status.setVisible(not self._error_field or saving)
        key = ("saving" if saving else
               "pending_changes" if count else "settings_saved" if self._connection_id else "services_title")
        self.status.setText(self._tr("assistant." + key, count=count))

    def _reset(self):
        self._drafts.clear()
        self._new_models.clear()
        self._clear_error()
        self.set_notice()
        self._discoveries.pop(self._connection_id, None)
        self._set_state(self._state)
        self._refresh_fields()

    def _discard_changes(self):
        if not self._saving and confirm_destructive(self, self._tr("assistant.discard_settings"),
                self._tr("assistant.discard_settings_note"), self._tr("assistant.discard_settings")):
            self._cancel_diagnostic()
            self._reset()

    def save_before_close(self, action):
        self._cancel_diagnostic()
        self._when_saved(action)

    def _when_saved(self, action, *, allow_discard=True):
        if self._saving:
            self._after_save = action
            return
        if not self.has_unsaved_changes():
            action()
            return
        buttons = [DialogButton("cancel", self._tr("common.cancel"))]
        if allow_discard:
            buttons.append(DialogButton("discard", self._tr("assistant.discard")))
        buttons.append(DialogButton("save", self._tr("common.save"), "primary"))
        choice = ask_choice(self, self._tr("assistant.save_prompt"), self._tr("assistant.save_prompt_note"),
                            buttons, default="save", escape="cancel")
        if choice == "discard":
            self._reset()
            action()
        elif choice == "save":
            self._after_save = action
            self._save()

    def _continue_after_save(self):
        action, self._after_save = self._after_save, None
        if action:
            action()

    def _set_state(self, state):
        self._state = state
        self.evaluation.set_state(state, self._tr)
        connections = state.get("connections", ())
        if self._connection_id not in {item["id"] for item in connections}:
            self._cancel_diagnostic()
            self._drafts.clear()
            self._new_models.clear()
            default = state.get("default_model")
            self._connection_id = next((model["connection_id"] for model in state.get("models", ())
                                        if model["id"] == default), next(iter(connections), {}).get("id", ""))
        self.navigation.set_groups((ManagementListGroup("connections", self._tr("assistant.connections"), tuple(
            ManagementListItem(item["id"], item["name"], item["endpoint"], "cpu") for item in connections)),),
            preferred_key=self._connection_id)
        self.connection_picker.clear()
        for item in connections:
            self.connection_picker.addItem(item["name"], item["id"])
        self.connection_picker.setCurrentIndex(self.connection_picker.findData(self._connection_id))
        if connections:
            self.connection_picker.addSeparator()
            self.connection_picker.addItem(self._tr("assistant.add_connection"), "", themed_icon("plus"))
        self._fit_header()
        self.connection_picker.setEnabled(bool(connections))
        models = self._models()
        if self._model_id not in models:
            default = state.get("default_model")
            self._model_id = default if default in models else next(iter(models), "")
        self.model_picker.clear()
        for identity, item in models.items():
            data = self._values(item)
            label = data["name"] or data["model"] or self._tr("assistant.unnamed_model")
            if identity == state.get("default_model"):
                label = self._tr("assistant.model_with_default", model=label)
            self.model_picker.addItem(label, identity)
        self.model_picker.setCurrentIndex(self.model_picker.findData(self._model_id))
        previous = self._signature
        self._signature = (self._connection_id, self._model_id)
        if previous != self._signature:
            self._refresh_fields()
            if previous is None or previous[0] != self._connection_id:
                self._show_page(_MODEL if models or not connections else _CONNECTION)
            elif not models and self.pages.currentIndex() in (_ADVANCED, _BUDGET):
                self._show_page(_MODEL)
        for control in (self.remove_connection, self.add_model, self.find_models, self.show_key):
            control.setEnabled(bool(self._connection_id))
        default_selected = bool(models) and self._model_id == state.get("default_model")
        if default_selected:
            selected = self._values(models[self._model_id])
            self.model_picker.setText(selected["name"] or selected["model"] or self._tr("assistant.unnamed_model"))
        self.summary.setVisible(bool(models))
        self.model_picker.setVisible(bool(models))
        self.model_empty.setVisible(not models)
        self.model_empty.setText(self._tr("assistant.configured_models_empty" if connections else "assistant.need_connection"))
        self.model_settings.setVisible(bool(models))
        self.default_model.setVisible(bool(models) and not default_selected)
        if models:
            self._model_caption(self._values(models[self._model_id]))
        self.tests["models"].setEnabled(bool(connections) and not self._diagnostic_ticket)
        self.tests["model"].setEnabled(bool(models) and not self._diagnostic_ticket)
        self._render_discovered()
        self._save_controls()

    def _refresh_fields(self):
        self._clear_error()
        connection = self._values(self._connection())
        model = self._values(self._models().get(self._model_id, {}))
        for name, (control, kind, options) in self._fields.items():
            owner, field = name.split(".")
            values = connection if owner == "connection" else model
            value = values.get(field)
            control.setEnabled(bool(values))
            if kind == "choice":
                control.setCurrentIndex(options.index(value) if value in options else 0)
            elif kind == "bool":
                if isinstance(control, ToggleSwitch):
                    control.set_checked_silent(bool(value))
                else:
                    control.setChecked(bool(value))
            elif kind == "int":
                control.setValue(value or control.minimum())
            elif kind == "json":
                control.setPlainText(value if isinstance(value, str) else json.dumps(value or {}, ensure_ascii=False, indent=2))
            elif kind == "text":
                text = ", ".join(value or ()) if field == "efforts" else "" if value is None else str(value)
                control.setText(text)
        self.show_key.setChecked(False)
        self._fields["connection.api_key"][0].setEchoMode(QLineEdit.EchoMode.Password)
        self._render_efforts(model)
        self._constraints()
        if self._unavailable_effort:
            self._problem("model.default_effort", self._tr("assistant.effort_error.default"), self._model_id, False)

    def _render_efforts(self, model):
        native = model.get("efforts", ()) if model.get("reasoning") != "none" else ()
        selected = model.get("default_effort", "") if model.get("reasoning") != "none" else ""
        levels = list(dict.fromkeys(("", *native)))
        self._unavailable_effort = selected not in levels
        self.effort.clear()
        self.effort_segments.clear()
        for value in levels:
            label = self._tr("assistant.effort." + value, value) if value else self._tr(
                "assistant.automatic" if len(levels) > 5 else "assistant.effort_auto")
            self.effort.addItem(label, value)
            self.effort_segments.add_segment(label, value)
        if self._unavailable_effort:
            self.effort_segments.clear_selection()
            self.effort.addItem(self._tr("assistant.effort." + selected, selected), selected)
            self.effort.setCurrentIndex(len(levels))
            self.effort.setItemEnabled(len(levels), False)
        else:
            index = levels.index(selected)
            self.effort.setCurrentIndex(index)
            self.effort_segments.setCurrentIndex(index)
        self.effort.setEnabled(len(levels) > 1 or self._unavailable_effort)
        self.effort_segments.setEnabled(len(levels) > 1 or self._unavailable_effort)
        self._fit_efforts()

    def _pick_effort(self, index):
        self.effort.setCurrentIndex(index)
        self._edited("model.default_effort")

    def _fit_efforts(self):
        if not hasattr(self, "effort"):
            return
        field_width = max(ASSISTANT_SETTINGS_FIELD_WIDTH, min(320, self.pages.width() - 260))
        for name in ("name", "endpoint", "protocol", "authentication", "key_header", "provider", "proxy", "headers"):
            self._fields["connection." + name][0].setFixedWidth(field_width)
        self._fields["connection.api_key"][0].setFixedWidth(
            max(160, field_width - self.show_key.sizeHint().width() - px(SPACING_SM)))
        width = max(0, self.scroll.viewport().width() - 2 * px(SPACING_XL))
        segments = self.effort_segments.count() <= 6 and self.effort_segments.sizeHint().width() <= width
        self.effort_segments.setVisible(segments)
        self.effort.setVisible(not segments)

    def _model_caption(self, data):
        default = data["id"] == self._state.get("default_model")
        caption = self._tr("management.default_model") if default else ""
        if data["name"] and data["name"] != data["model"]:
            caption = " · ".join(filter(None, (data["model"], caption)))
        self.summary.setText(caption)
        self.summary.setVisible(bool(caption))

    def _constraints(self):
        if self._model_id:
            item = self._models()[self._model_id]
            data = self._values(item)
            source = self._source(item, data)
            self.advanced_title.setText(data["name"] or data["model"])
            self.quick_preset.setVisible(data["reasoning"] == "none" or not data["efforts"] or data["context_window"] == 200_000)
            text_only = canonical_model_name(data["model"]) == "deepseek-v4-pro"
            image = self._fields["model.image_input"][0]
            image.setEnabled(not text_only or bool(data["image_input"]))
            image.setToolTip(self._tr("assistant.no_image_input" if text_only else "assistant.hint.image_input"))
            self._model_caption(data)
            self.source.setText(self._tr("assistant.no_image_input" if text_only else "assistant.preset." + source))
            self.budget.detail.setText(self._tr("assistant.token_limits", context=_tokens(data["context_window"]),
                                                output=_tokens(data["max_output_tokens"])))
        if self._error_field != "connection.endpoint":
            self._endpoint_preview()
        authentication = self._fields["connection.authentication"][0].currentData()
        self._rows["connection.key_header"].setVisible(authentication == "header")
        self._fields["connection.api_key"][0].setEnabled(bool(self._connection_id))
        self.show_key.setEnabled(bool(self._connection_id))
        if self._error_field != "connection.api_key":
            self._rows["connection.api_key"].set_message(
                self._tr("assistant.authentication.key_enables_bearer") if authentication == "none" else "")
        reasoning = self._fields["model.reasoning"][0].currentData()
        effort = self.effort.currentData()
        thinking = reasoning == "deepseek" and effort != "none"
        sampling = self._fields["model.sampling_supported"][0].isChecked()
        self._rows["model.temperature"].setEnabled(bool(self._model_id) and sampling and not thinking)
        if self._error_field != "model.temperature":
            self._rows["model.temperature"].set_message(self._tr("assistant.temperature_thinking") if thinking else "")
        self._rows["model.top_p"].setEnabled(bool(self._model_id) and sampling)
        if self._error_field != "model.top_p":
            self._rows["model.top_p"].set_message(self._tr("assistant.top_p_thinking") if thinking else "")
        self._rows["model.reasoning_field"].setVisible(reasoning == "custom")
        self._rows["model.efforts"].setEnabled(bool(self._model_id) and reasoning != "none")
        self._rows["model.reasoning_summary"].setEnabled(bool(self._model_id) and reasoning == "effort"
            and self._fields["connection.protocol"][0].currentData() == "responses")

    def _endpoint_preview(self):
        row = self._rows["connection.endpoint"]
        endpoint = self._read("connection.endpoint")
        protocol = self._read("connection.protocol")
        if not endpoint:
            row.set_message()
            return
        try:
            path = endpoint_url(endpoint, protocol)
        except ValueError:
            row.set_message()
            return
        suffix = "/responses" if protocol == "chat_completions" else "/chat/completions"
        conflict = endpoint.rstrip("/").endswith(suffix)
        row.set_message(self._tr("assistant.protocol_mismatch", path=path) if conflict else path,
                        "warning" if conflict else "info")

    def _select_connection(self, identity):
        if identity and identity != self._connection_id:
            self._when_saved(lambda: self._switch_connection(identity))
            self._set_state(self._state)

    def _switch_connection(self, identity):
        self._cancel_diagnostic()
        self._connection_id, self._model_id = identity, ""
        self.model_search.clear()
        self.connection_options.set_expanded(False)
        self.set_notice()
        self._set_state(self._state)
        for index in range(self.pages.count()):
            self.pages.widget(index).verticalScrollBar().setValue(0)

    def _select_model(self, index):
        self._switch_model(self.model_picker.itemData(index))

    def _switch_model(self, identity):
        self._cancel_diagnostic()
        self.set_notice()
        self._model_id = identity
        self._set_state(self._state)
        self._show_page(_MODEL)
        self.scroll.verticalScrollBar().setValue(0)
        self.pages.widget(_ADVANCED).verticalScrollBar().setValue(0)

    def _new_model(self, model_id):
        provider = self._read("connection.provider")
        return asdict(AssistantModel(connection_id=self._connection_id, model=model_id, name=model_id,
                                     **builtin_reasoning(provider, model_id)))

    def _manual_model(self):
        self._create_model(self.model_search.text().strip())

    def _create_model(self, model_id):
        if not model_id or not self._connection_id:
            return
        for item in self._models().values():
            if self._values(item)["model"] == model_id:
                self._switch_model(item["id"])
                return
        model = self._new_model(model_id)
        self._new_models[model["id"]] = model
        self.model_search.clear()
        self._changed()
        self._switch_model(model["id"])

    def _create_connection(self, provider):
        if not self._addition:
            self._addition = True
            self._save_controls()
            self._runner.command("add_connection", provider=provider)

    def _set_default_model(self):
        identity = self._model_id
        self._when_saved(lambda: self._runner.command("default_model", identity=identity), allow_discard=False)

    def _add_connection(self):
        menu = AppleMenu(self)
        for provider in ("openai", "deepseek", "generic"):
            menu.addAction(self._tr("assistant.option." + provider),
                           lambda _checked=False, value=provider: self._when_saved(
                               lambda: self._create_connection(value)))
        menu.aboutToHide.connect(menu.deleteLater)
        anchor = self.add_connection if self.add_connection.isVisible() else self.connection_picker
        menu.popup(anchor.mapToGlobal(QPoint(0, anchor.height())))

    def _remove_connection(self):
        if self._saving or not self._connection_id:
            return
        if confirm_destructive(self, self._tr("assistant.delete_connection"),
                self._tr("assistant.delete_connection_note"), self._tr("assistant.delete_connection")):
            identity = self._connection_id
            self._cancel_diagnostic()
            self._drafts.clear()
            self._new_models.clear()
            self._clear_error()
            self._runner.command("delete_connection", identity=identity)

    def _remove_model(self):
        identity = self._model_id
        if not identity or not confirm_destructive(self, self._tr("assistant.delete_model"),
                self._tr("assistant.delete_model_note"), self._tr("assistant.delete_model")):
            return
        if identity in self._new_models:
            del self._new_models[identity]
            self._drafts.pop(identity, None)
            self._changed()
            self._switch_model("")
        else:
            self._when_saved(lambda: self._runner.command("delete_model", identity=identity))

    def _diagnose(self, operation):
        connection = self._validated(self._connection())
        if not connection:
            return
        model = None
        if operation == "model":
            model = self._validated(self._models()[self._model_id])
            if not model:
                return
        self._cancel_diagnostic()
        self._diagnostic_ticket = new_id()
        self._diagnostic_target = (self._connection_id, self._model_id, self._edit_revision)
        self._runner.command("diagnose", connection_id=self._connection_id, model_id=self._model_id,
                             operation=operation, ticket=self._diagnostic_ticket,
                             connection_draft=connection, model_draft=model)
        self.set_notice(self._tr("assistant.diagnostic_running"))
        self._set_state(self._state)

    def _cancel_diagnostic(self):
        if self._diagnostic_ticket:
            self._runner.command("cancel_diagnostic", ticket=self._diagnostic_ticket)
            self.set_notice(self._tr("assistant.error.AI_CANCELLED"))
        self._diagnostic_ticket, self._diagnostic_target = "", None
        if hasattr(self, "cancel_test"):
            self.cancel_test.hide()
            self.tests["models"].setEnabled(bool(self._connection_id))
            self.tests["model"].setEnabled(bool(self._model_id and self._fields["model.model"][0].text().strip()))

    def _event(self, kind, value):
        if kind == "configured" and self._saving and value["ticket"] == self._saving["ticket"]:
            saved, self._saving = self._saving, None
            connection = dict(saved["connection"])
            connection["revision"] += 1
            models = {item["id"]: item for item in self._state.get("models", ())}
            models.update((model["id"], model) for model in saved["models"])
            self._state = dict(self._state, connections=[connection if item["id"] == connection["id"] else item
                                for item in self._state.get("connections", ())], models=list(models.values()))
            self._reset()
            self._continue_after_save()
        elif (kind == "error" and value.get("operation") == "configuration" and self._saving
              and value.get("ticket") == self._saving["ticket"]):
            self._saving, self._after_save = None, None
            self.set_notice(assistant_error_text(value, self._tr), "warning")
            self._save_controls()
        elif kind == "error" and value.get("operation") in ("load", "add_connection", "add_model", "delete_connection",
                                                              "delete_model", "default_model", "evaluation_settings"):
            self._addition = False
            self.set_notice(assistant_error_text(value, self._tr), "warning")
            self._save_controls()
        elif kind == "configuration_added" and self._addition:
            self._addition = False
            self._cancel_diagnostic()
            self._connection_id = value["connection_id"]
            self._model_id = ""
            self.model_search.clear()
            self.connection_options.set_expanded(False)
            self.set_notice()
        elif kind == "diagnostic" and value["ticket"] == self._diagnostic_ticket:
            target = self._diagnostic_target
            self._diagnostic_ticket, self._diagnostic_target = "", None
            if target != (self._connection_id, self._model_id, self._edit_revision):
                return
            if value["success"]:
                self.set_notice(self._tr("assistant.diagnostic_success." + value["operation"]))
                if value["operation"] == "models":
                    models = {model["id"]: model for model in value.get("models", ()) if model["id"].strip()}
                    self._discoveries[self._connection_id] = tuple(models[key] for key in sorted(models, key=str.casefold))
            else:
                self.set_notice(assistant_error_text(value["error"], self._tr), "warning")
            self._set_state(self._state)

    def _render_discovered(self, *_args):
        models = self._discoveries.get(self._connection_id)
        self.manual.setEnabled(bool(self.model_search.text().strip()))
        self.discovered_models.setVisible(bool(models))
        self.import_model.setVisible(bool(models))
        self.discovery_status.setText(self._tr("assistant.models_not_loaded" if models is None else
                                               "assistant.models_empty" if not models else "assistant.models_available",
                                               count=len(models or ())))
        query = self.model_search.text().strip().casefold()
        existing = {self._values(item)["model"] for item in self._models().values()}
        entries = tuple((model["id"], model["id"] in existing) for model in models or () if query in model["id"].casefold())
        signature = (self._connection_id, entries, self._tr("assistant.model_already_added", model=""))
        if signature != self._discovery_signature:
            selected = self.discovered_models.currentItem()
            identity = selected.data(Qt.ItemDataRole.UserRole) if selected else ""
            self.discovered_models.clear()
            self._discovery_signature = signature
            for model_id, added in entries:
                item = QListWidgetItem(self._tr("assistant.model_already_added", model=model_id) if added else model_id)
                item.setData(Qt.ItemDataRole.UserRole, model_id)
                item.setToolTip(model_id)
                self.discovered_models.addItem(item)
                if added:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled)
                elif model_id == identity:
                    self.discovered_models.setCurrentItem(item)
            if not self.discovered_models.currentItem():
                first = next((self.discovered_models.item(index) for index in range(self.discovered_models.count())
                              if self.discovered_models.item(index).flags() & Qt.ItemFlag.ItemIsEnabled), None)
                if first:
                    self.discovered_models.setCurrentItem(first)
        if models and not entries:
            self.discovery_status.setText(self._tr("assistant.models_no_match"))
        self._discovery_selection()

    def _discovery_selection(self, *_args):
        item = self.discovered_models.currentItem()
        self.import_model.setEnabled(bool(item and item.flags() & Qt.ItemFlag.ItemIsEnabled))

    def _import_model(self):
        item = self.discovered_models.currentItem()
        if item and item.flags() & Qt.ItemFlag.ItemIsEnabled:
            identity = item.data(Qt.ItemDataRole.UserRole)
            self._create_model(identity)

    def retranslate_ui(self):
        if not hasattr(self, "save"):
            return
        self.add_connection.setText(self._tr("assistant.add_connection"))
        self.connection_picker.setAccessibleName(self._tr("assistant.connections"))
        self.remove_connection.setText(self._tr("assistant.delete_connection"))
        self.add_model.setText(self._tr("assistant.add_model"))
        self.find_models.setText(self._tr("assistant.add_model"))
        self.manual.setText(self._tr("assistant.add_model_manually"))
        self.remove_model.setText(self._tr("assistant.delete_model"))
        self.default_model.setToolTip(self._tr("assistant.set_default_model"))
        self.default_model.setAccessibleName(self._tr("assistant.set_default_model"))
        self.show_key.setToolTip(self._tr("assistant.show_key"))
        self.show_key.setAccessibleName(self._tr("assistant.show_key"))
        self.cancel_test.setText(self._tr("common.cancel"))
        self.discard.setText(self._tr("assistant.restore_edits"))
        self.save.setText(self._tr("assistant.save_changes"))
        self.save.setToolTip(self._tr("assistant.save_changes") + "  Ctrl+S")
        self.connection_options.set_title(self._tr("assistant.connection_options"))
        self.service_title.setText(self._tr("assistant.services_title"))
        self.feature_title.setText(self._tr("assistant.settings_section.features"))
        self.thinking_title.setText(self._tr("assistant.field.model.default_effort"))
        self.thinking_note.setText(self._tr("assistant.new_chats"))
        self.budget.set_title(self._tr("assistant.settings_section.budget"))
        self.budget_title.setText(self._tr("assistant.settings_section.budget"))
        self.connection_heading.setText(self._tr("assistant.settings_section.connection"))
        self.advanced.set_title(self._tr("assistant.advanced_model"))
        self.advanced.detail.setText(self._tr("assistant.advanced_hint"))
        self.catalog_title.setText(self._tr("assistant.catalog_title"))
        for index, key in enumerate(("basic", "thinking", "generation")):
            self.advanced_tabs.set_segment_text(index, self._tr("assistant.advanced." + key))
        self.advanced_tabs.updateGeometry()
        self.preset.setText(self._tr("assistant.apply_preset"))
        self.evaluation_note.setText(self._tr("assistant.evaluation_immediate"))
        self._back_text()
        self.quick_preset.setText(self._tr("assistant.apply_preset"))
        self.locate.setText(self._tr("assistant.fix_one") + "  ›")
        for key, button in self._feature_buttons.items():
            button.setText(self._tr("assistant.field." + key))
            self._fields[key][0].setAccessibleName(button.text())
            self._fields[key][0].setToolTip(self._tr("assistant.hint." + key.split(".")[1]))
        for name in ("model.stream_usage", "connection.api_key",
                     "model.temperature", "model.top_p"):
            self._fields[name][0].setToolTip(self._tr("assistant.field_note." + name))
        self._fields["connection.endpoint"][0].setPlaceholderText("https://api.example.com/v1")
        self.model_picker.setAccessibleName(self._tr("assistant.settings_section.configured_models"))
        self.effort.setAccessibleName(self.thinking_title.text())
        self.effort_segments.setAccessibleName(self.thinking_title.text())
        self.model_search.setPlaceholderText(self._tr("assistant.search_or_enter"))
        self.model_search.setAccessibleName(self._tr("assistant.search_or_enter"))
        self.discovered_models.setAccessibleName(self._tr("assistant.settings_section.available_models"))
        self.import_model.setText(self._tr("assistant.add_selected_model"))
        for index, key in enumerate(("model", "connection", "evaluation")):
            self.tabs.set_segment_text(index, self._tr("assistant.settings_tab." + key))
        self.tabs.updateGeometry()
        for name, row in self._rows.items():
            note_key = self._field_notes.get(name)
            row.set_text(self._tr("assistant.field." + name), self._tr(note_key) if note_key else "")
        for name, (control, kind, options) in self._fields.items():
            if kind == "choice":
                for index, value in enumerate(options):
                    key = "assistant.authentication.none" if name == "connection.authentication" and value == "none" else "assistant.option." + value
                    control.setItemText(index, self._tr(key, value))
        for key, button in self.tests.items():
            button.setText(self._tr("assistant.verify_models" if key == "models" else "assistant.diagnostic." + key))
        self.tests["model"].setToolTip(self._tr("assistant.model_test_note"))
        self._set_state(self._state)
        self._render_efforts(self._values(self._models().get(self._model_id, {})))
        self._constraints()

    def hideEvent(self, event):
        self._after_save = None
        self._cancel_diagnostic()
        self.show_key.setChecked(False)
        self._fields["connection.api_key"][0].setEchoMode(QLineEdit.EchoMode.Password)
        super().hideEvent(event)

    def cleanup(self):
        self._after_save = None
        self._cancel_diagnostic()
        if self._connected:
            self._connected = False
            for signal, slot in ((self._runner.changed, self._set_state), (self._runner.event_received, self._event)):
                try:
                    signal.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
        self._cleanup_themed_i18n()
