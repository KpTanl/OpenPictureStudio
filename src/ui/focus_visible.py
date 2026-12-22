"""键盘焦点可见性：区分键盘导航与鼠标或默认聚焦。

安装到 QApplication 后，仅在键盘导航聚焦时为当前焦点控件标记 ``focusVisible=True``，
供全局样式表和自绘控件决定是否绘制焦点描边。
"""

from __future__ import annotations

import weakref
from typing import Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QToolButton, QWidget
from shiboken6 import isValid

_PROPERTY = "focusVisible"
_ATTR = "_ops_focus_visible_filter"
# Tab、方向键或快捷键移动焦点时，Qt 给所在窗口打上这个标记
_KEYBOARD = Qt.WidgetAttribute.WA_KeyboardFocusChange
_POINTER_EVENTS = frozenset((
    QEvent.Type.MouseButtonPress,
    QEvent.Type.MouseButtonDblClick,
    QEvent.Type.NonClientAreaMouseButtonPress,
    QEvent.Type.NonClientAreaMouseButtonDblClick,
))


def _apply_focus_visible(widget: Optional[QWidget], visible: bool) -> None:
    if widget is None or not isValid(widget) or bool(widget.property(_PROPERTY)) == visible:
        return
    widget.setProperty(_PROPERTY, visible)
    if isinstance(widget, (QPushButton, QToolButton)):
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


class _FocusVisibleFilter(QObject):
    """平时只听焦点变化；键盘移动过焦点才装上过滤器，再按鼠标就卸下。

    全程序的过滤器让每个控件的每个事件都进一次 Python，一直装着会拖慢所有界面操作。"""

    def __init__(self, app: QApplication):
        super().__init__(app)
        self._keyboard = False
        self._current = lambda: None
        app.focusChanged.connect(self._on_focus_changed)

    def _on_focus_changed(self, _previous: Optional[QWidget], widget: Optional[QWidget]) -> None:
        if not self._keyboard and widget is not None and widget.window().testAttribute(_KEYBOARD):
            self._keyboard = True
            self.parent().installEventFilter(self)
            self._mark(widget)

    def _mark(self, widget: Optional[QWidget]) -> None:
        """描边只在一个控件上；None 表示都不画。"""
        current = self._current()
        if current is not widget:
            _apply_focus_visible(current, False)
        self._current = weakref.ref(widget) if widget is not None else lambda: None
        _apply_focus_visible(widget, True)

    def _use_pointer(self) -> None:
        self._keyboard = False
        self.parent().removeEventFilter(self)
        for window in QApplication.topLevelWidgets():
            window.setAttribute(_KEYBOARD, False)
        self._mark(None)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if kind in _POINTER_EVENTS:
            self._use_pointer()
        elif kind == QEvent.Type.FocusIn and isinstance(watched, QWidget):
            if event.reason() == Qt.FocusReason.MouseFocusReason:
                self._use_pointer()
            else:
                self._mark(watched)
        elif kind == QEvent.Type.FocusOut and watched is self._current():
            self._mark(None)
        return False


def install_focus_visible(app: QApplication) -> None:
    """为 QApplication 装一次；重复调用不再装。"""
    if getattr(app, _ATTR, None) is None:
        setattr(app, _ATTR, _FocusVisibleFilter(app))


def has_focus_visible(widget: QWidget) -> bool:
    """控件当前是否处于应绘制焦点描边的键盘焦点状态。"""
    return widget.hasFocus() and bool(widget.property(_PROPERTY))
