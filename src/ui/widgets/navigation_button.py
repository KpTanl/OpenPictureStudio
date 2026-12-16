from __future__ import annotations

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QPaintEvent
from PySide6.QtWidgets import QPushButton, QSizePolicy, QToolButton, QWidget

from resources.styles.theme_variables import SPACING_SM, SPACING_XS, TOOL_RAIL_WIDTH, px
from ..icons import themed_icon
from .modified_dot import DOT_RADIUS, draw_modified_dot

_BUTTON_HEIGHT = 54
_ICON_SIZE = 22
_ARROW_SIZE = 16


class NavigationButton(QToolButton):
    def __init__(self, icon_name: str, text: str, parent: QWidget):
        super().__init__(parent)
        self._modified = False
        self.setObjectName("navigationButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIcon(themed_icon(icon_name, checked_role="accent"))
        self.setIconSize(QSize(_ICON_SIZE, _ICON_SIZE))
        self.setFixedSize(TOOL_RAIL_WIDTH - 2 * px(SPACING_SM), _BUTTON_HEIGHT)
        self.setText(text)

    def modified(self) -> bool:
        return self._modified

    def set_modified(self, modified: bool) -> None:
        if modified != self._modified:
            self._modified = modified
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self._modified:
            return
        offset = px(SPACING_SM)
        draw_modified_dot(self, QPointF(self.width() - offset, offset))


class DisclosureButton(QPushButton):
    """标题按钮，需要时在右端画「有改动」的圆点。"""

    def __init__(self, parent=None, *, tall: bool = False):
        super().__init__(parent)
        self.marked = False
        self.setObjectName("disclosureButton")
        self.setProperty("tall", tall)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setIconSize(QSize(_ARROW_SIZE, _ARROW_SIZE))

    def set_expanded(self, expanded: bool) -> None:
        self.setIcon(themed_icon("chevron-down" if expanded else "chevron-right", role="text_caption"))

    def set_marked(self, marked: bool) -> None:
        if marked != self.marked:
            self.marked = marked
            self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.marked:
            draw_modified_dot(self, QPointF(self.width() - px(SPACING_XS) - DOT_RADIUS, self.height() / 2))
