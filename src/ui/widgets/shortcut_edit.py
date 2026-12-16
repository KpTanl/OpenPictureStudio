from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QKeyCombination, Qt, Signal
from PySide6.QtGui import QKeyEvent, QKeySequence
from PySide6.QtWidgets import QPushButton, QWidget

from resources.styles.theme_variables import CONTROL_HEIGHT

_SHORTCUT_WIDTH = 150


class ShortcutEdit(QPushButton):
    """快捷键录入框：点一下开始录，按下组合键即录入；录入中按 Esc 放弃，按退格或删除清空。

    只有用户录入才发出 sequence_edited，显示的内容由 set_sequence 投影。
    """

    sequence_edited = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("shortcutEdit")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAutoDefault(False)
        self.setMinimumHeight(CONTROL_HEIGHT)
        self.setFixedWidth(_SHORTCUT_WIDTH)
        self._sequence = ""
        self._recording = False
        self._recording_text = ""
        self._empty_text = ""
        self.clicked.connect(lambda: self._set_recording(not self._recording))
        self._refresh()

    def sequence(self) -> str:
        return self._sequence

    def is_recording(self) -> bool:
        return self._recording

    def set_sequence(self, sequence: str) -> None:
        self._sequence = sequence
        self._set_recording(False)

    def set_texts(self, recording: str, empty: str) -> None:
        self._recording_text, self._empty_text = recording, empty
        self._refresh()

    def _set_recording(self, recording: bool) -> None:
        self._recording = recording
        self._refresh()

    def _refresh(self) -> None:
        shown = QKeySequence(self._sequence).toString(QKeySequence.SequenceFormat.NativeText)
        text = self._recording_text if self._recording else shown or self._empty_text
        self.setText(text.replace("&", "&&"))
        state = "recording" if self._recording else "empty" if not shown else "set"
        if self.property("state") != state:
            self.setProperty("state", state)
            self.style().unpolish(self)
            self.style().polish(self)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._recording:
            super().keyPressEvent(event)
            return
        event.accept()
        key = event.key()
        if key in (Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt, Qt.Key.Key_Meta, Qt.Key.Key_unknown):
            return
        modifiers = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        plain = modifiers == Qt.KeyboardModifier.NoModifier
        self._set_recording(False)
        if plain and key == Qt.Key.Key_Escape:
            return
        if plain and key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.sequence_edited.emit("")
            return
        try:
            sequence = QKeySequence(QKeyCombination(modifiers, Qt.Key(key)))
        except ValueError:
            return
        self.sequence_edited.emit(sequence.toString(QKeySequence.SequenceFormat.PortableText))

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if self._recording:
            event.accept()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:
        self._set_recording(False)
        super().focusOutEvent(event)
