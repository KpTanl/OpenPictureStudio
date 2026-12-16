from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainter, QPen

from resources.styles.theme_variables import PROGRESS_RING_DIAMETER, PROGRESS_RING_STROKE
from ..theme import get_theme_tokens, to_qcolor
from .apple_button import AppleIconButton


class ProgressRingButton(AppleIconButton):
    def __init__(self, parent=None):
        super().__init__(size=self.COMPACT, parent=parent)
        self._ratio = None

    def set_ratio(self, ratio: float | None) -> None:
        self._ratio = min(1.0, max(0.0, ratio)) if ratio is not None else None
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        tokens = get_theme_tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        diameter = PROGRESS_RING_DIAMETER
        ring = QRectF((self.width() - diameter) / 2, (self.height() - diameter) / 2, diameter, diameter)
        painter.setPen(QPen(to_qcolor(tokens["track" if self.isEnabled() else "control_disabled"]),
                            PROGRESS_RING_STROKE))
        painter.drawEllipse(ring)
        if self._ratio:
            painter.setPen(QPen(to_qcolor(tokens["accent" if self.isEnabled() else "text_disabled"]),
                                PROGRESS_RING_STROKE))
            painter.drawArc(ring, 90 * 16, -round(self._ratio * 360 * 16))
        painter.end()
