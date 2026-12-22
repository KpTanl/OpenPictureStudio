"""色块按钮：显示一种颜色，点击后由使用方去改它。

颜色是数据，由 ``set_color()`` 回填；描边与焦点色在绘制时取自当前主题。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from resources.styles.theme_variables import CONTROL_HEIGHT_COMPACT, RADIUS_SMALL, px
from ..focus_visible import has_focus_visible
from ..theme import get_theme_tokens, to_qcolor

_WIDTH = 44


class ColorSwatch(QAbstractButton):
    def __init__(self, parent: Optional[QWidget] = None, *, circular: bool = False, checkable: bool = False):
        super().__init__(parent)
        self._color = (255, 255, 255)
        self._circular = circular
        self.setCheckable(checkable)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def color(self) -> tuple[int, int, int]:
        return self._color

    def set_color(self, color) -> None:
        """程序回填，red、green、blue 各 0 到 255；不发出信号。"""
        color = tuple(int(channel) for channel in color)
        if color != self._color:
            self._color = color
            self.update()

    def sizeHint(self) -> QSize:
        return QSize(CONTROL_HEIGHT_COMPACT if self._circular else _WIDTH, CONTROL_HEIGHT_COMPACT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event) -> None:
        tokens = get_theme_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(0.4)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        focused = has_focus_visible(self)
        role = "accent" if focused else "text_primary" if self.isChecked() else "control_border"
        border = QPen(to_qcolor(tokens[role]), 2 if focused or self.isChecked() else 1)
        if self._circular:
            if self.isChecked() or focused or (self.isEnabled() and self.underMouse()):
                painter.setPen(border)
                painter.drawEllipse(rect)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(*self._color))
            painter.drawEllipse(rect.adjusted(3, 3, -3, -3))
        else:
            painter.setPen(border)
            painter.setBrush(QColor(*self._color))
            radius = px(RADIUS_SMALL)
            painter.drawRoundedRect(rect, radius, radius)
        painter.end()
