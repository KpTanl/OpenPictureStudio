"""绑定到动作的图标按钮：点击即触发动作，可用状态、悬停提示和快捷键随动作变化。"""

from __future__ import annotations

import re
from typing import Optional, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QWidget

from resources.styles.theme_variables import TOOL_BUTTON_SIZE
from .apple_button import AppleIconButton
from .apple_menu import AppleMenu
from .tooltip import set_tooltip


def plain_action_text(text: str) -> str:
    """去掉动作文字里的助记符、省略号和末尾括号里的助记键，得到按钮与提示用的文字。"""
    cleaned = text.replace("&", "").replace("...", "").replace("…", "").strip()
    return re.sub(r"\([A-Za-z0-9]\)$", "", cleaned).strip()


def shortcut_text(action: QAction) -> str:
    return action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)


class ActionIconButton(AppleIconButton):
    def __init__(self, action: QAction, icon_name: str, parent: Optional[QWidget] = None, *,
                 size: int = TOOL_BUTTON_SIZE, circular: bool = False):
        super().__init__(icon_name, size, parent, circular=circular)
        self._action = action
        self.clicked.connect(action.trigger)
        action.changed.connect(self._sync)
        self._sync()

    def _sync(self) -> None:
        self.setEnabled(self._action.isEnabled())
        text = plain_action_text(self._action.text())
        self.setAccessibleName(text)
        set_tooltip(self, text, shortcut_text(self._action))


class MenuActionButton(ActionIconButton):
    """直接点击触发第一个动作；右键列出同组的全部动作。"""

    def __init__(self, actions: Sequence[QAction], icon_name: str, parent: QWidget, *, circular: bool = False):
        super().__init__(actions[0], icon_name, parent, circular=circular)
        self._menu = AppleMenu(self)
        for action in actions:
            self._menu.addAction(action)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda position: self._menu.popup(self.mapToGlobal(position)))

    def menu_actions(self) -> list[QAction]:
        return self._menu.actions()
