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
_POINTER_EVENTS = frozenset((
    QEvent.Type.MouseButtonPress,
    QEvent.Type.MouseButtonDblClick,
    QEvent.Type.NonClientAreaMouseButtonPress,
    QEvent.Type.NonClientAreaMouseButtonDblClick,
))
_TAB_KEYS = frozenset((Qt.Key.Key_Tab, Qt.Key.Key_Backtab))


def _apply_focus_visible(widget: Optional[QWidget], visible: bool) -> None:
    if widget is None or not isValid(widget):
        return
    if bool(widget.property(_PROPERTY)) == visible:
        return
    widget.setProperty(_PROPERTY, visible)
    if isinstance(widget, (QPushButton, QToolButton)):
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
    widget.update()


class _FocusVisibleFilter(QObject):
    def __init__(self, app: QApplication):
        super().__init__(app)
        self._keyboard = False
        self._current: Optional[weakref.ReferenceType[QWidget]] = None

    def _current_widget(self) -> Optional[QWidget]:
        if self._current is None:
            return None
        widget = self._current()
        if widget is None or not isValid(widget):
            self._current = None
            return None
        return widget

    def _clear_current(self) -> None:
        current = self._current_widget()
        self._current = None
        _apply_focus_visible(current, False)

    def _set_current(self, widget: QWidget) -> None:
        current = self._current_widget()
        if current is not None and current is not widget:
            _apply_focus_visible(current, False)
        self._current = weakref.ref(widget)
        _apply_focus_visible(widget, True)

    def reset(self) -> None:
        self._keyboard = False
        self._clear_current()
        _apply_focus_visible(QApplication.focusWidget(), False)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        event_type = event.type()
        if event_type in _POINTER_EVENTS:
            if self._keyboard or self._current is not None:
                self._keyboard = False
                self._clear_current()
                _apply_focus_visible(QApplication.focusWidget(), False)
        elif event_type == QEvent.Type.KeyPress:
            if event.key() in _TAB_KEYS:
                self._keyboard = True
                focused = QApplication.focusWidget()
                if focused is not None and isValid(focused):
                    self._set_current(focused)
        elif event_type == QEvent.Type.FocusIn and isinstance(watched, QWidget):
            reason = event.reason()
            if reason in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                          Qt.FocusReason.ShortcutFocusReason):
                self._keyboard = True
            elif reason == Qt.FocusReason.MouseFocusReason:
                self._keyboard = False
            if self._keyboard:
                self._set_current(watched)
            else:
                self._clear_current()
                _apply_focus_visible(watched, False)
        elif event_type == QEvent.Type.FocusOut and isinstance(watched, QWidget):
            if self._current_widget() is watched:
                self._current = None
            _apply_focus_visible(watched, False)
        return False


def install_focus_visible(app: Optional[QApplication] = None) -> Optional[_FocusVisibleFilter]:
    """为 QApplication 安装一次键盘焦点可见性过滤器。"""
    target = app or QApplication.instance()
    if target is None:
        return None
    existing = getattr(target, _ATTR, None)
    if isinstance(existing, _FocusVisibleFilter) and isValid(existing):
        return existing
    tracker = _FocusVisibleFilter(target)
    target.installEventFilter(tracker)
    setattr(target, _ATTR, tracker)
    return tracker


def has_focus_visible(widget: QWidget) -> bool:
    """控件当前是否处于应绘制焦点描边的键盘焦点状态。"""
    return widget.hasFocus() and bool(widget.property(_PROPERTY))
