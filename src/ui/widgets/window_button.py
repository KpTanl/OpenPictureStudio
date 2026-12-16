from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from ..theme import get_theme_tokens, to_qcolor

BUTTON_WIDTH = 46
_GLYPH = 10
_RESTORE_OFFSET = 2
MINIMIZE, MAXIMIZE, RESTORE, CLOSE = "minimize", "maximize", "restore", "close"


class WindowButton(QAbstractButton):
    def __init__(self, kind: str, parent: QWidget):
        super().__init__(parent)
        self._kind = kind
        self._external: Optional[tuple[bool, bool]] = None
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def kind(self) -> str:
        return self._kind

    def set_kind(self, kind: str) -> None:
        if kind != self._kind:
            self._kind = kind
            self.update()

    def set_external_state(self, hovered: bool, pressed: bool) -> None:
        """悬停与按下由外部给出，用于鼠标消息归系统的按钮。"""
        if (hovered, pressed) != self._external:
            self._external = (hovered, pressed)
            self.update()

    def state(self) -> tuple[bool, bool]:
        if not self.isEnabled():
            return False, False
        if self._external is not None and any(self._external):
            return self._external
        return self.underMouse(), self.isDown()

    def sizeHint(self) -> QSize:
        return QSize(BUTTON_WIDTH, BUTTON_WIDTH)

    def paintEvent(self, event: QPaintEvent) -> None:
        tokens = get_theme_tokens()
        hovered, pressed = self.state()
        painter = QPainter(self)
        if hovered or pressed:
            if self._kind == CLOSE:
                background = tokens["danger_hover" if pressed else "danger"]
            else:
                background = tokens["well" if pressed else "control"]
            painter.fillRect(self.rect(), to_qcolor(background))
        if not self.isEnabled():
            color = tokens["text_disabled"]
        elif self._kind == CLOSE and (hovered or pressed):
            color = tokens["on_danger"]
        else:
            color = tokens["text_primary" if hovered or pressed else "text_secondary"]
        painter.setPen(QPen(to_qcolor(color), 1))
        # 图形的线落在像素中心，1 像素宽的线才不发虚
        left = (self.width() - _GLYPH) // 2 + 0.5
        top = (self.height() - _GLYPH) // 2 + 0.5
        if self._kind == MINIMIZE:
            y = top + _GLYPH // 2
            painter.drawLine(QPointF(left, y), QPointF(left + _GLYPH, y))
        elif self._kind == MAXIMIZE:
            painter.drawRect(QRectF(left, top, _GLYPH, _GLYPH))
        elif self._kind == RESTORE:
            side = _GLYPH - _RESTORE_OFFSET
            back = QRectF(left + _RESTORE_OFFSET, top, side, side)
            front = QRectF(left, top + _RESTORE_OFFSET, side, side)
            painter.drawLine(back.topLeft(), back.topRight())
            painter.drawLine(back.topRight(), back.bottomRight())
            painter.drawLine(back.topLeft(), QPointF(back.left(), front.top()))
            painter.drawLine(back.bottomRight(), QPointF(front.right(), back.bottom()))
            painter.drawRect(front)
        else:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.drawLine(QPointF(left, top), QPointF(left + _GLYPH, top + _GLYPH))
            painter.drawLine(QPointF(left + _GLYPH, top), QPointF(left, top + _GLYPH))
        painter.end()
