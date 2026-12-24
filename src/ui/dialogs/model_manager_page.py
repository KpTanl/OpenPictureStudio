from PySide6.QtWidgets import QFileDialog

from ..widgets.apple_menu import AppleDropDown
from ..widgets.management_page import ManagementInfo, ManagementListGroup, ManagementListItem, status_kind
from ..widgets.status_badge import StatusBadge
from .task_management_page import TaskManagementPage


class ModelManagerPage(TaskManagementPage):
    ACTIONS = ("download", "import", "default", "uninstall", "cancel", "clear")

    def __init__(self, service, capability=None, parent=None, *, backend_status=None):
        super().__init__(service, parent)
        self._backend_status = backend_status
        self.filter = AppleDropDown(self)
        self.filter.addItem("", None)
        for cap in ("super_resolution", "denoise", "deblur", "segmentation", "face_detection", "face_localization"):
            self.filter.addItem("", cap)
        self.filter.setCurrentIndex(max(0, self.filter.findData(capability)))
        self._page.navigation_layout.insertWidget(0, self.filter)
        self._default_badge = StatusBadge("success", parent=self)
        self._page.header_actions.addWidget(self._default_badge)
        self._info = ManagementInfo(("version", "download", "installed", "runtime", "license",
                                     "source", "references", "temporary"), self)
        self._page.body_layout.addWidget(self._info)
        self._add_task_controls()
        self.filter.currentIndexChanged.connect(self.refresh)
        self.retranslate_ui()

    def retranslate_ui(self):
        blocked = self.filter.blockSignals(True)
        for index in range(self.filter.count()):
            cap = self.filter.itemData(index)
            self.filter.setItemText(index, self._tr("models.capability." + cap if cap else "models.all"))
        self.filter.blockSignals(blocked)
        self.filter.setAccessibleName(self._tr("management.model_filter"))
        self._files.set_title(self._tr("management.files"))
        self._default_badge.set_status("success", self._tr("management.default_model"))
        for name, button in self.actions.items():
            button.setText(self._tr("models.action." + name))
        self.refresh()

    def _selected(self):
        key = self._page.navigation.selected_key()
        return next((item for item in self._rows if item.descriptor.key.token == key), None)

    def select_model(self, token):
        self.filter.setCurrentIndex(max(0, self.filter.findData(None)))
        self.refresh()
        return self._page.select_key(token)

    def show_capability(self, capability):
        """只列出某一类能力的模型；不认识的能力时列出全部。"""
        self.filter.setCurrentIndex(max(0, self.filter.findData(capability)))
        self.refresh()

    def refresh(self):
        self._rows = self.service.list(self.filter.currentData())
        items = tuple(ManagementListItem(item.descriptor.key.token,
            item.descriptor.name + (" ★" if item.default else ""),
            self._tr("models.state." + item.state) + " · " + item.descriptor.key.revision,
            "sparkles") for item in self._rows)
        if self._page.navigation.set_groups((ManagementListGroup("models",
                self._tr("management.model_count", count=len(items)), items),)):
            self._page.ensure_selection_visible()
        self._details()

    def _details(self):
        item = self._selected()
        self.progress.hide()
        self.actions["cancel"].setVisible(item is not None and item.state in ("queued", "downloading", "verifying", "waiting"))
        self.actions["clear"].setVisible(item is not None and item.temporary_bytes > 0)
        self._show_key(item.descriptor.key.token if item is not None else "")
        self._info.setVisible(item is not None)
        self._files.setVisible(item is not None)
        self._page.badge.setVisible(item is not None)
        self._default_badge.setVisible(item is not None and item.default)
        self._page.set_notice()
        if item is None:
            for button in self.actions.values():
                button.setEnabled(False)
            self.details.clear()
            self._page.title.setText(self._tr("models.title"))
            self._page.subtitle.setText(self._tr("management.models_empty"))
            return
        descriptor = item.descriptor
        self._page.title.setText(descriptor.name)
        self._page.subtitle.setText(self._tr("models.capability." + descriptor.capability))
        self._page.badge.set_status(status_kind(item.state), self._tr("models.state." + item.state))
        readonly = item.descriptor.adapter in ("bundled", "legacy")
        active = item.state in ("queued", "downloading", "verifying", "waiting", "uninstalling", "discovering", "cleaning")
        self.actions["download"].setEnabled(not readonly and not active and item.state != "installed")
        self.actions["import"].setEnabled(not readonly and not active and not item.managed)
        self.actions["cancel"].setEnabled(item.state in ("queued", "downloading", "verifying", "waiting"))
        self.actions["uninstall"].setEnabled(item.managed and item.state == "installed")
        self.actions["default"].setEnabled(not readonly and not active)
        self.actions["clear"].setEnabled(not readonly and not active and item.temporary_bytes > 0)
        runtime = self.service.runtime_status(item.descriptor)
        if not item.descriptor.runtime:
            backend = self._tr("models.runtime.bundled")
        elif not runtime.available:
            state_key = "runtime.library.state." + runtime.state if runtime.state in ("restart", "update") else "runtime.state." + runtime.state
            backend = self._tr("runtime.library." + runtime.runtime) + " · " + self._tr(state_key)
        elif item.descriptor.runtime == "onnxruntime" and self._backend_status is not None:
            backend = self._tr("inference.backend." + self._backend_status().backend)
        else:
            backend = self._tr("runtime.library." + runtime.runtime)
        if item.descriptor.runtime:
            backend += " · " + self._tr("runtime.library.source." + runtime.source)
            if runtime.version:
                backend += " " + runtime.version
        values = {"version": descriptor.key.revision,
            "download": self._megabytes(descriptor.download_size),
            "installed": self._megabytes(item.installed_bytes), "runtime": backend,
            "license": descriptor.license, "source": descriptor.source,
            "references": self._tr("management.reference_count", count=self.service.reference_count(descriptor.key)),
            "temporary": self._megabytes(item.temporary_bytes)}
        self._set_info(values, hidden=() if item.temporary_bytes > 0 else ("temporary",))
        text = descriptor.key.token
        for file in descriptor.files:
            text += f"\n{file.name}\nSHA-256: {file.digest}"
        if item.paths:
            text += "\n" + "\n".join(path for _, path in item.paths)
        self.details.setText(text)
        if item.error:
            self._page.set_notice(self._tr(item.error), "warning")
        elif readonly:
            self._page.set_notice(self._tr("management.model_readonly"))
        elif descriptor.runtime and not runtime.available:
            self._page.set_notice(backend, "warning")
        if active:
            self._show_progress(item, descriptor.download_size)

    def _act(self, name):
        item = self._selected()
        if item is None:
            return
        key = item.descriptor.key
        if name == "download":
            self.service.install(key)
        elif name == "cancel":
            self.service.cancel(key)
        elif name == "clear":
            self.service.clear_temporary(key)
        elif name == "default":
            self.service.set_default(key)
        elif name == "import":
            path, _ = QFileDialog.getOpenFileName(self, self._tr("models.action.import"), "",
                                                 self._tr("models.import_filter"))
            if path:
                self.service.install(key, import_path=path)
        elif name == "uninstall":
            from ..widgets.message_dialog import show_confirm
            if show_confirm(self, self._tr("models.action.uninstall"), self._tr("models.uninstall_confirm",
                            name=item.descriptor.name, version=key.revision,
                            size=f"{item.installed_bytes / 1e6:.1f}",
                            count=self.service.reference_count(key)), default_yes=False):
                self.service.uninstall(key)
