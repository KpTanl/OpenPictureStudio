"""「存为滤镜」：名称、分类，和是否把当前调色一起存进去。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QCompleter, QLineEdit, QWidget

from resources.styles.theme_variables import SPACING_SM, px
from ...i18n import get_translation_service
from ..widgets.apple_choice import AppleCheckBox
from ..widgets.management_page import management_label
from ..widgets.message_dialog import fit_dialog_height
from .name_dialog import NameDialog


class SaveFilterDialog(NameDialog):
    def __init__(self, categories, mine: str, parent: Optional[QWidget] = None):
        tr = get_translation_service().translate
        super().__init__(tr("filter.save.title"), tr("filter.save.name"), action=tr("filter.save.confirm"), parent=parent)
        layout = self.layout()
        index = layout.count() - 1
        caption = management_label(self, "settingRowTitle")
        caption.setText(self._tr("filter.save.category"))
        caption.setContentsMargins(0, px(SPACING_SM), 0, 0)
        self.category = QLineEdit(self)
        self.category.setPlaceholderText(mine)
        self.category.setMaxLength(120)
        completer = QCompleter([mine, *categories], self.category)
        completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.category.setCompleter(completer)
        self.include_color = AppleCheckBox(self._tr("filter.save.include_color"), self)
        note = management_label(self, "settingRowDescription")
        note.setWordWrap(True)
        note.setText(self._tr("filter.save.include_color_note"))
        for offset, widget in enumerate((caption, self.category, self.include_color, note)):
            layout.insertWidget(index + offset, widget)
        layout.insertSpacing(index + 2, px(SPACING_SM))
        fit_dialog_height(self)
        self.name.setFocus()
