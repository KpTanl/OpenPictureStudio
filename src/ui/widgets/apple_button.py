"""操作按钮：主操作、组合主操作、确认、危险、描边、中性底、浅强调、文字和图标。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QFont, QFontMetrics, QIcon
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy, QWidget

from resources.styles.theme_variables import CONTROL_HEIGHT, CONTROL_HEIGHT_COMPACT, TOOL_BUTTON_SIZE
from ..icons import themed_icon


def bold_text_extra(button: QPushButton) -> int:
    """选中态文字加粗后多出的宽度。样式表里的字重不参与尺寸计算，由选中时加粗的按钮自己留出。"""
    bold = QFont(button.font())
    bold.setWeight(QFont.Weight.DemiBold)
    regular = button.fontMetrics().horizontalAdvance(button.text())
    return max(0, QFontMetrics(bold).horizontalAdvance(button.text()) - regular)


class AppleButton(QPushButton):
    """次要按钮（中性底）。"""

    OBJECT_NAME = "appleButton"
    ICON_ROLE = "text_primary"

    def __init__(self, text: str = "", parent: Optional[QWidget] = None, *, compact: bool = False):
        super().__init__(text, parent)
        self.setObjectName(self.OBJECT_NAME)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        if compact:
            self.setProperty("compact", True)
            self.setFixedHeight(CONTROL_HEIGHT_COMPACT)
        else:
            self.setMinimumHeight(CONTROL_HEIGHT)

    def set_icon_name(self, name: str) -> None:
        self.setIcon(themed_icon(name, role=self.ICON_ROLE) if name else QIcon())


class AppleBrandButton(AppleButton):
    """主操作按钮（品牌渐变）。"""

    OBJECT_NAME = "appleBrandButton"
    ICON_ROLE = "on_brand"


class ApplePrimaryButton(AppleButton):
    """确认按钮（强调色）。"""

    OBJECT_NAME = "applePrimaryButton"
    ICON_ROLE = "on_accent"


class AppleDestructiveButton(AppleButton):
    """危险按钮，用于删除、清除等不可撤回的操作。"""

    OBJECT_NAME = "appleDestructiveButton"
    ICON_ROLE = "on_danger"


class AppleTintedButton(AppleButton):
    OBJECT_NAME = "appleTintedButton"
    ICON_ROLE = "accent"


class AppleGhostButton(AppleButton):
    OBJECT_NAME = "appleGhostButton"
    ICON_ROLE = None

    def __init__(self, text: str = "", parent=None, *, compact: bool = False, on_canvas: bool = False):
        super().__init__(text, parent, compact=compact)
        self.setProperty("onCanvas", on_canvas)


class AppleIconButton(AppleButton):
    OBJECT_NAME = "appleIconButton"
    SMALL = 24
    COMPACT = CONTROL_HEIGHT_COMPACT
    INSET = CONTROL_HEIGHT - 2
    _ICON_SIZES = {SMALL: 14, COMPACT: 18, INSET: 16, TOOL_BUTTON_SIZE: 20}

    def __init__(self, icon: QIcon | str | None = None, size: int = TOOL_BUTTON_SIZE,
                 parent=None, *, circular: bool = False, filled: bool = False):
        super().__init__("", parent)
        self.setProperty("filled", filled)
        self.setProperty("circular", circular)
        self.setProperty("compact", size == self.COMPACT)
        self.setFixedSize(size, size)
        edge = self._ICON_SIZES.get(size, 20)
        self.setIconSize(QSize(edge, edge))
        if isinstance(icon, str):
            self.set_icon_name(icon)
        elif icon is not None:
            self.setIcon(icon)

    def set_icon_name(self, name: str) -> None:
        role = "on_accent" if self.property("filled") else None
        self.setIcon(themed_icon(name, role=role, checked_role=role or "accent"))


class _SplitAction(AppleButton):
    OBJECT_NAME = "appleSplitAction"


class _SplitMenu(AppleButton):
    OBJECT_NAME = "appleSplitMenu"
    ICON_ROLE = "on_brand"


class AppleSplitButton(QFrame):
    """共用一个品牌底色的主操作与菜单，分别接受焦点与启用状态。主操作不可用时整块变淡，菜单仍可打开。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("appleSplitButton")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.primary = _SplitAction(parent=self)
        self.options = _SplitMenu(parent=self)
        self.options.setFixedWidth(CONTROL_HEIGHT)
        self.options.setIconSize(QSize(16, 16))
        layout.addWidget(self.primary)
        layout.addWidget(self.options)
        self.primary.installEventFilter(self)
        self._sync_muted()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.primary and event.type() == QEvent.Type.EnabledChange:
            self._sync_muted()
        return super().eventFilter(watched, event)

    def _sync_muted(self) -> None:
        muted = not self.primary.isEnabled()
        for widget in (self, self.options):
            widget.setProperty("muted", muted)
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        self.options.setIcon(themed_icon("chevron-down", role="on_filled_disabled" if muted else _SplitMenu.ICON_ROLE))
