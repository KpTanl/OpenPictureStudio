"""窗口按钮：最小化、最大化或还原、关闭，放在顶栏最右侧，代替系统标题栏上的那三个。

只发出请求信号，不操作窗口。最大化按钮上的鼠标消息归系统（悬停时才有分屏布局），它的悬停与按下由
``set_maximize_state()`` 给出；其余两个是普通按钮。图形自己画，颜色在绘制时读取当前主题。
"""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QWidget

from .tooltip import set_tooltip
from .window_button import CLOSE, MAXIMIZE, MINIMIZE, RESTORE, WindowButton


class WindowControls(QWidget):
    minimize_requested = Signal()
    maximize_requested = Signal()
    close_requested = Signal()

    def __init__(self, translate: Callable[[str, str], str], parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._translate = translate
        self._maximized = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._minimize = WindowButton(MINIMIZE, self)
        self._maximize = WindowButton(MAXIMIZE, self)
        self._close = WindowButton(CLOSE, self)
        for button, signal in ((self._minimize, self.minimize_requested), (self._maximize, self.maximize_requested),
                               (self._close, self.close_requested)):
            button.clicked.connect(signal.emit)
            layout.addWidget(button)
        self.retranslate_ui()

    def maximize_button(self) -> QWidget:
        return self._maximize

    def is_maximized(self) -> bool:
        return self._maximized

    def set_maximized(self, maximized: bool) -> None:
        """窗口是否处于最大化：决定中间那个按钮是“最大化”还是“还原”。"""
        self._maximized = bool(maximized)
        self._maximize.set_kind(RESTORE if maximized else MAXIMIZE)
        self.retranslate_ui()

    def set_maximize_state(self, hovered: bool, pressed: bool) -> None:
        self._maximize.set_external_state(hovered, pressed)

    def retranslate_ui(self) -> None:
        tr = self._translate
        texts = ((self._minimize, tr("window.minimize", "Minimize")),
                 (self._maximize, tr("window.restore", "Restore") if self._maximized
                  else tr("window.maximize", "Maximize")),
                 (self._close, tr("window.close", "Close")))
        for button, text in texts:
            button.setAccessibleName(text)
            set_tooltip(button, text)
