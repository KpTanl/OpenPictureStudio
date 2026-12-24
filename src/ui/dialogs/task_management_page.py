from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QGridLayout, QProgressBar, QVBoxLayout, QWidget

from resources.styles.theme_variables import SPACING_MD, px
from ..themed_mixin import ThemedI18nMixin
from ..widgets.apple_button import AppleButton, AppleDestructiveButton, ApplePrimaryButton
from ..widgets.collapsible_card import CollapsibleCard
from ..widgets.management_page import ManagementPage, management_label
from ..services.model_task_runner import ModelTaskRunner


class TaskManagementPage(QWidget, ThemedI18nMixin):
    """模型页与运行组件页共用的部分：文件卡片、操作按钮、下载进度，以及任务有变化时的刷新。

    子类放好自己的内容后调用 _add_task_controls()，并实现 refresh()、_details() 与 _act(操作名)。
    """

    ACTIONS = ()

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self._rows = ()
        self._detail_key = ""
        self._init_themed_i18n()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._page = ManagementPage(self)
        layout.addWidget(self._page)

    def _add_task_controls(self):
        self._files = CollapsibleCard("", self, is_expanded=False)
        self.details = management_label(self, "managementCaption", selectable=True)
        self._files.add_widget(self.details)
        self._page.body_layout.addWidget(self._files)
        self.progress = QProgressBar(self)
        self._page.footer_layout.addWidget(self.progress)
        buttons = QGridLayout()
        buttons.setSpacing(px(SPACING_MD))
        self.actions = {}
        for index, action in enumerate(self.ACTIONS):
            button_type = {"download": ApplePrimaryButton, "uninstall": AppleDestructiveButton}.get(action, AppleButton)
            button = button_type(parent=self)
            button.clicked.connect(lambda checked=False, name=action: self._act(name))
            buttons.addWidget(button, index // 2, index % 2)
            self.actions[action] = button
        self._page.footer_layout.addLayout(buttons)
        self._page.navigation.selection_changed.connect(self._details)
        self.runner = ModelTaskRunner(self.service, self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(100)
        self._timer.timeout.connect(self.refresh)
        self.runner.changed.connect(lambda: self._timer.start() if not self._timer.isActive() else None)

    @staticmethod
    def _megabytes(size):
        return f"{size / 1e6:.1f} MB"

    def _show_key(self, key):
        """换了一项时收起文件卡片并回到顶部。"""
        if key != self._detail_key:
            self._detail_key = key
            self._files.set_expanded(False)
            self._page.scroll.verticalScrollBar().setValue(0)

    def _set_info(self, values, hidden=()):
        for name, value in values.items():
            group = "models.column." if name in ("version", "download", "installed") else "management."
            self._info.set_row(name, self._tr(group + name), value, visible=name not in hidden)

    def _show_progress(self, item, size=None):
        """任务进行中的进度；没有下载大小时只表示正在忙。"""
        self.progress.setVisible(True)
        if item.state == "downloading" and size is not None:
            self.progress.setRange(0, size)
            self.progress.setValue(item.downloaded)
            self.progress.setFormat(f"{item.downloaded / 1e6:.1f} / {self._megabytes(size)}")
        else:
            self.progress.setRange(0, 0)

    def close_subscription(self):
        self._timer.stop()
        self.runner.close()
        self._cleanup_themed_i18n()
