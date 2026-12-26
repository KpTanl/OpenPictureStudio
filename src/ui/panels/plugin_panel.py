"""插件工具的面板，按插件声明自动生成。

最上面的开关决定照片用不用这一步：插件的默认参数也可能有效果，不能靠“参数是不是默认值”判断。
改任何参数都会打开它。同一个插件工具每个版本一个面板类，参数按那个版本的声明。
"""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QLineEdit

from ...application.image_plugins import parameter_contract, parameter_step
from ...core.contracts.image_plugins import plugin_digest
from ...i18n import get_translation_service
from ..widgets.apple_menu import AppleDropDown
from ..widgets.parameter_row import ParameterSpec
from ..widgets.toggle_switch import LabeledToggle
from .base_tool_panel import BaseToolPanel


class PluginPanel(BaseToolPanel):
    FIELDS = ()          # 声明里的 parameters
    PLUGIN_VERSION = ""

    @classmethod
    def _default_params(cls):
        return cls.PARAMETER_CONTRACT.defaults(cls.PARAMETER_CONTRACT.version)

    def build_ui(self) -> None:
        self._use = LabeledToggle(parent=self)
        self._use.toggled.connect(self._on_use_toggled)
        self._root_layout.addWidget(self._use)
        self._labels, self._setters = {}, {}
        for field in self.FIELDS:
            self._add_control(field, field["name"])
        self._root_layout.addStretch()
        self.retranslate_ui()

    def _add_control(self, field, name):
        layout = self._root_layout
        if field.get("choices"):
            control = AppleDropDown(self)
            for choice in field["choices"]:
                control.addItem(str(choice), choice)
            control.activated.connect(lambda index: self._edit(name, control.itemData(index)))
            self._setters[name] = lambda value: control.setCurrentIndex(field["choices"].index(value))
        elif field["type"] == "boolean":
            control = self._labels[name] = LabeledToggle(parent=self)
            control.toggled.connect(lambda checked: self._edit(name, checked))
            self._setters[name] = control.set_checked_silent
        elif field["type"] == "string":
            control = QLineEdit(self)
            control.editingFinished.connect(lambda: self._edit(name, control.text()))
            self._setters[name] = control.setText
        else:
            step = parameter_step(field)
            low, high, default = (round(field[key] / step) for key in ("minimum", "maximum", "default"))
            digits = ParameterSpec(name, self.PARAMETER_LABELS[name][0], name, low, high, default,
                                   self.PARAMETER_LABELS[name][1])
            whole = field["type"] == "integer"
            # 每格的值按十进制取整，不留 0.30000000000000004 这样的尾数
            control = self.parameter_row(digits, lambda key, raw: self._edit(
                key, raw * step if whole else round(raw * step, 10)))
            self._setters[name] = lambda value: control.set_value(round(value / step))
            layout.addWidget(control)
            return
        if name not in self._labels:
            self._labels[name] = QLabel(self)
            layout.addWidget(self._labels[name])
        layout.addWidget(control)

    def set_used(self, used: bool) -> None:
        """程序回填：照片上现在有没有这一步。"""
        self._use.set_checked_silent(used)

    def _on_use_toggled(self, used):
        if used:
            self.notify_params_changed(self._params)
        else:
            self.params_changed.emit(None)

    def _edit(self, name, value):
        if self._params[name] != value:
            self.set_used(True)
            self._commit_params({**self._params, name: value})

    def _sync_ui_from_params(self) -> None:
        for name, show in self._setters.items():
            show(self._params[name])

    def reset(self) -> None:
        self.restore_params(self._default_params())
        self.set_used(False)
        self.params_changed.emit(None)

    def retranslate_ui(self) -> None:
        super().retranslate_ui()
        self._use.setText(self._tr("plugins.use"))
        self._use.setDescription(self._tr("plugins.version_text", version=self.PLUGIN_VERSION))
        for name, label in self._labels.items():
            label.setText(self._tr(self.PARAMETER_LABELS[name][0]))


_panels = {}


def _panel_type(plugin, tool_id):
    key = plugin.digest, tool_id
    if key not in _panels:
        node = plugin.manifest["declared_nodes"][plugin.tool_ids.index(tool_id)]
        fields = node.get("parameters", ())
        # 名称放进文案服务，之后标题、历史和编辑栈都按普通的文案键取
        title = f"plugin.{plugin.digest[:16]}.{node['node_id']}"
        get_translation_service().add_plugin_texts({title: node.get("label", node["node_id"]), **{
            f"{title}.{field['name']}": field.get("label", field["name"]) for field in fields}})
        numeric = {field["name"] for field in fields if field["type"] in ("integer", "number") and not field.get("choices")}
        _panels[key] = type("PluginPanel", (PluginPanel,), {
            "TOOL_ID": tool_id, "TOOL_TITLE_KEY": title, "TOOL_TITLE_DEFAULT": node["node_id"],
            "PARAMETER_CONTRACT": parameter_contract(node), "FIELDS": fields, "PLUGIN_VERSION": plugin.version,
            "PARAMETER_LABELS": {field["name"]: (f"{title}.{field['name']}",
                                                 f"x{parameter_step(field)}" if field["name"] in numeric else "")
                                 for field in fields}})
    return _panels[key]


def plugin_panels(store, references):
    """每个插件工具现在该用的面板：{工具: 面板类}。照片上用过的按那个版本，其余按现在用的版本。

    references 是照片上用过的版本：{工具: ToolReference}。没有装的版本不算。"""
    chosen = {tool_id: plugin for plugin in store.current().values() for tool_id in plugin.tool_ids}
    installed = {plugin.digest: plugin for plugin in store.installed() if plugin.manifest}
    for tool_id, reference in references.items():
        plugin = installed.get(plugin_digest(reference.resources))
        if plugin is not None:
            chosen[tool_id] = plugin
    return {tool_id: _panel_type(plugin, tool_id) for tool_id, plugin in chosen.items()}
