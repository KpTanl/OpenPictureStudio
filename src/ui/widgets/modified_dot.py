"""「有改动」的圆点：工具栏入口和分组标题共用一个样子，颜色在绘制时取当前主题。"""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from ..theme import get_theme_tokens, to_qcolor

DOT_RADIUS = 3.0


def draw_modified_dot(widget: QWidget, center: QPointF) -> None:
    """在控件自己的 paintEvent 里画。"""
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(to_qcolor(get_theme_tokens()["accent"]))
    painter.drawEllipse(center, DOT_RADIUS, DOT_RADIUS)
    painter.end()
