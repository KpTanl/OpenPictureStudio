from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel

from resources.styles.theme_variables import SPACING_SM, px
from ...core.tools.color import LEGACY_OPS_LOOK, OPS_LOOK, RAW_BASE_LOOK, canonical_look, color_look_options
from ..themed_mixin import ThemedI18nMixin
from .apple_button import AppleButton
from .apple_menu import AppleDropDown

_LABELS = {
    "none": ("color_adjust.look.none", "Original Color"),
    RAW_BASE_LOOK: ("color_adjust.look.standard", "Standard"),
    OPS_LOOK: ("color_adjust.look.legacy", "OPS Look (Legacy)"),
    LEGACY_OPS_LOOK: ("color_adjust.look.early", "OPS Look (First Version)"),
}


class ColorLookControls(QWidget, ThemedI18nMixin):
    """观感选择器：RAW 有原彩、标准，正在用旧版观感时多一项；旧版曝光的「升级」和旧版观感的「改用滤镜」各占一行。"""

    look_edited = Signal(str)
    upgrade_requested = Signal()
    migrate_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(px(SPACING_SM))
        self._look_row = QWidget(self)
        row = QHBoxLayout(self._look_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(px(SPACING_SM))
        self._label = QLabel(self._look_row)
        self._choice = AppleDropDown(self._look_row)
        self._choice.activated.connect(lambda index: self.look_edited.emit(self._choice.itemData(index)))
        row.addWidget(self._label)
        row.addWidget(self._choice, 1)
        layout.addWidget(self._look_row)
        self._legacy_row, self._legacy_label, self._upgrade_button = self._action_row(self.upgrade_requested)
        self._migrate_row, self._migrate_label, self._migrate_button = self._action_row(self.migrate_requested)
        layout.addWidget(self._legacy_row)
        layout.addWidget(self._migrate_row)
        self._migrate_row.hide()
        self._init_themed_i18n()
        self.set_state("none", 2)

    def _action_row(self, signal):
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(px(SPACING_SM))
        label = QLabel(row)
        label.setObjectName("mutedText")
        label.setWordWrap(True)
        button = AppleButton(parent=row)
        button.clicked.connect(lambda checked=False: signal.emit())
        layout.addWidget(label, 1)
        layout.addWidget(button)
        return row, label, button

    def look(self) -> str:
        return self._choice.currentData()

    def set_state(self, look, process_version, *, version=None, raw=True):
        """程序回填：不发出 look_edited。只有一项可选时不显示下拉框。"""
        looks = color_look_options(look, process_version, version=version, raw=raw)
        if looks != tuple(self._choice.itemData(index) for index in range(self._choice.count())):
            self._choice.clear()
            for value in looks:
                self._choice.addItem("", userData=value)
            self.retranslate_ui()
        self._choice.setCurrentIndex(self._choice.findData(look))
        self._look_row.setVisible(len(looks) > 1)
        self._legacy_row.setVisible(process_version == 1)

    def set_migratable(self, migratable):
        self._migrate_row.setVisible(migratable)

    def cleanup(self):
        self._cleanup_themed_i18n()

    def retranslate_ui(self):
        self._label.setText(self._tr("color_adjust.look.label", "Look"))
        for index in range(self._choice.count()):
            self._choice.setItemText(index, self._tr(*_LABELS[canonical_look(self._choice.itemData(index))]))
        self._legacy_label.setText(self._tr("color_adjust.exposure.legacy", "This photo uses the previous exposure version"))
        self._upgrade_button.setText(self._tr("color_adjust.exposure.upgrade", "Upgrade"))
        self._migrate_label.setText(self._tr("color_adjust.look.migrate_note", "The OPS Look is now a filter"))
        self._migrate_button.setText(self._tr("color_adjust.look.migrate", "Use Filter"))
