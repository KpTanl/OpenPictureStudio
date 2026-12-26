"""「工具」页里的插件：列出、安装、换版本、卸载。"""

from concurrent.futures import CancelledError

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QFileDialog

from ...core.contracts.result import CoreOperationError
from ...i18n import tr
from ...i18n.translation_service import localized
from ..services.background_operation import run_background
from ..widgets.apple_button import AppleIconButton
from ..widgets.apple_menu import AppleMenu
from ..widgets.management_page import ManagementInfo, ManagementListItem
from ..widgets.message_dialog import DialogButton, ask_choice, confirm_destructive, show_error
from .storage_page import size_text


def plugin_name(plugin):
    return localized((plugin.manifest or {}).get("name"), plugin.plugin_id)


class PluginSection(QObject):
    """page 是「工具」页的列表与详情；选中的是插件时，由这里填右侧。"""

    changed = Signal(str)  # 装、卸或换了版本；带着插件标识

    def __init__(self, store, page, parent):
        super().__init__(parent)
        self._store, self._page, self._parent = store, page, parent
        self._info = None
        self.more = AppleIconButton("dots", AppleIconButton.COMPACT, parent)
        self.more.clicked.connect(self._show_menu)

    def items(self):
        return tuple(ManagementListItem(plugin.plugin_id, plugin_name(plugin),
                                        tr("plugins.unusable") if plugin.issue else plugin.version, "puzzle")
                     for plugin in self._store.current().values())

    def selected(self):
        return self._store.current().get(self._page.navigation.selected_key())

    def show(self, plugin, *, rebuild):
        """在右侧写出这个插件；rebuild 为真时右侧原来是别的内容。"""
        page = self._page
        page.title.setText(plugin_name(plugin))
        page.subtitle.setText(plugin.version)
        if plugin.issue:
            page.set_notice(tr(plugin.issue), "warning")
        if rebuild:
            self._info = ManagementInfo(("id", "tools", "size", "fingerprint"), page)
            page.replace_body(self._info)
        facts = self._facts(plugin)
        for key in ("id", "tools", "size", "fingerprint"):
            self._info.set_row(key, tr("plugins." + key), facts[key], visible=bool(facts[key]))
        self.more.setToolTip(tr("plugins.more"))

    @staticmethod
    def _facts(plugin):
        nodes = plugin.manifest["declared_nodes"] if plugin.manifest else ()
        joiner = tr("history.joiner", ", ")
        return {"id": plugin.plugin_id, "version": plugin.version,
                "tools": joiner.join(localized(node.get("label"), node["node_id"]) for node in nodes),
                "size": size_text(plugin.size), "fingerprint": plugin.digest[:32] + "\n" + plugin.digest[32:]}

    def _versions(self, plugin_id):
        return [plugin for plugin in self._store.installed() if plugin.plugin_id == plugin_id]

    def _show_menu(self):
        current = self.selected()
        versions = self._versions(current.plugin_id)
        menu = AppleMenu(self._parent)
        if len(versions) > 1:
            for plugin in versions:
                action = menu.addAction(tr("plugins.use_version", version=plugin.version))
                action.setCheckable(True)
                action.setChecked(plugin is current)
                action.setEnabled(not plugin.issue)
                action.triggered.connect(lambda _checked=False, plugin=plugin: self._use(plugin))
            menu.addSeparator()
        menu.addAction(tr("plugins.uninstall", version=current.version)).triggered.connect(lambda: self._uninstall(current))
        menu.exec(self.more.mapToGlobal(self.more.rect().bottomLeft()))
        menu.deleteLater()

    def _attempt(self, action):
        """做一件事；失败时说明原因，返回 None。"""
        try:
            return action()
        except CoreOperationError as error:
            show_error(self._parent, tr("plugins.title"), tr(error.error.message_key, **(error.error.details or {})))
        except OSError as error:
            show_error(self._parent, tr("plugins.title"), str(error))
        return None

    def install(self):
        path = QFileDialog.getOpenFileName(self._parent, tr("plugins.install"), "", tr("plugins.filter"))[0]
        if path:
            self.install_file(path)

    def install_file(self, path):
        staged = self._attempt(lambda: run_background(self._parent,
            lambda cancellation: self._inspect(path, cancellation), label=tr("plugins.checking")))
        if staged is None:
            return
        if not self._confirm(staged):
            self._store.discard(staged)
            return
        plugin = self._attempt(lambda: self._store.install(staged))
        if plugin is not None:
            self.changed.emit(plugin.plugin_id)

    def _inspect(self, path, cancellation):
        try:
            return self._store.inspect(path, is_cancelled=cancellation.is_cancelled)
        except CancelledError:
            return None

    def _confirm(self, staged):
        facts = self._facts(staged)
        detail = [f"{tr('plugins.' + key)}  {facts[key]}" for key in ("id", "version", "tools", "size")]
        detail.append(f"{tr('plugins.fingerprint')}  {staged.digest}")
        others = [plugin.version for plugin in self._versions(staged.plugin_id) if plugin.version != staged.version]
        if others:
            detail += ["", tr("plugins.replaces", versions=tr("history.joiner", ", ").join(others), version=staged.version)]
        buttons = (DialogButton("cancel", tr("common.cancel", "Cancel")),
                   DialogButton("install", tr("plugins.confirm"), "primary"))
        return ask_choice(self._parent, tr("plugins.confirm_title", name=plugin_name(staged)), tr("plugins.confirm_warning"),
                          buttons, detail="\n".join(detail), kind="warning", default="cancel", escape="cancel") == "install"

    def _use(self, plugin):
        self._attempt(lambda: self._store.use(plugin.digest))
        self.changed.emit(plugin.plugin_id)

    def _uninstall(self, plugin):
        if confirm_destructive(self._parent, tr("plugins.uninstall_title", name=plugin_name(plugin), version=plugin.version),
                               tr("plugins.uninstall_message"), tr("plugins.uninstall_confirm")):
            self._attempt(lambda: self._store.uninstall(plugin.digest))
            self.changed.emit(plugin.plugin_id)
