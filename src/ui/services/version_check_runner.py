
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import logging
import sys
from threading import Event
import time

from PySide6.QtCore import QObject, QSettings, QTimer, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from ...utils.app_info import APP_NAME
from ...application.github_release import DOWNLOAD_URL, newer, release_page
from ...application.storage_paths import bootstrap_root
from ...application.version_check import QUIET_SECONDS, RESULT_VALID, UpdateState, VersionCheckService

logger = logging.getLogger(__name__)
FIRST_CHECK_DELAY_MS = 5000
CHECK_INTERVAL_MS = 60 * 60 * 1000  # 程序一直开着时，每小时再查一次
# 存储键 -> UpdateState 字段
_PREFERENCES = {"enabled": "enabled", "skipped_version": "skipped_version", "quiet_until_utc": "quiet_until"}


def _preferences(state):
    return {field: getattr(state, field) for field in _PREFERENCES.values()}


class _SettingsStore:
    def __init__(self):
        self._settings = QSettings(APP_NAME, "Update")

    def value(self, key, default):
        return self._settings.value(key, default)

    def set_value(self, key, value):
        self._settings.setValue(key, value)

    def sync(self):
        self._settings.sync()

    def ok(self):
        return self._settings.status() == QSettings.Status.NoError


class VersionCheckRunner(QObject):
    changed = Signal(object)
    failed = Signal(str)
    _completed = Signal(str, object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = UpdateState()
        self._service = VersionCheckService(_SettingsStore, bootstrap_root() / "update-check.lock")
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ops-update")
        self._cancelled = Event()
        self._automatic_cancel = None
        self._closed = False
        self._operation = ""
        self._manual = False
        self._pending_manual = False
        self._pending = {}  # 待保存的提醒偏好，键为存储键
        self._dismissed = False
        self._confirmed = _preferences(self.state)
        self._automatic_due = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._automatic)
        self._completed.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        self._submit("load", lambda: self._service.load(self._cancelled.is_set))
        if getattr(sys, "frozen", False):
            self._timer.start(FIRST_CHECK_DELAY_MS)

    def _submit(self, name, operation):
        self._operation = name
        self.state = replace(self.state, busy=name == "check", saving=name == "settings")
        self.changed.emit(self.state)
        try:
            self._pool.submit(self._run, name, operation)
        except RuntimeError:
            self._deliver(name, None, "update.error.settings")

    def _run(self, name, operation):
        state, error = None, ""
        try:
            state = operation()
        except InterruptedError:
            if self._cancelled.is_set():
                return
            error = "interrupted"
        except Exception:
            logger.exception("更新任务失败：%s", name)
            error = "update.error.settings"
        if not self._cancelled.is_set():
            try:
                self._completed.emit(name, state, error)
            except RuntimeError:
                logger.debug("更新任务接收方已释放")

    def _automatic(self):
        if self._closed:
            return
        self._timer.start(CHECK_INTERVAL_MS)
        self._automatic_due = True
        if not self._operation and self.state.enabled:
            self.check()

    def check(self, manual=False):
        if self._closed:
            return
        if self._operation:
            if manual:
                if self._operation == "check":
                    self._manual = True
                else:
                    self._pending_manual = True
            return
        if not manual and (not self.state.enabled or not self._automatic_due):
            return
        self._automatic_due = False
        self._manual = manual
        # 关闭自动检查时撤销尚未联网的自动查询；手动检查只随退出取消
        cancel = None if manual else Event()
        self._automatic_cancel = cancel
        is_cancelled = self._cancelled.is_set if cancel is None else (
            lambda: self._cancelled.is_set() or cancel.is_set())
        self.state = replace(self.state, status="checking", error="", warning="")
        self._submit("check", lambda: self._service.check(manual, is_cancelled))

    def set_enabled(self, enabled):
        """「实时检查更新」。"""
        if self._closed:
            return
        if not enabled and self._automatic_cancel is not None:
            self._automatic_cancel.set()
        self._edit(enabled=bool(enabled))

    def set_skipped(self, skip):
        """「不再提醒这个版本的更新」：记下当前查到的版本；没查到版本时不可选。"""
        if self._closed or (skip and not self.state.version):
            return
        self._edit(skipped_version=self.state.version if skip else "")

    def set_quiet(self, quiet):
        """「7 天内不再提醒更新」。"""
        if self._closed:
            return
        self._edit(quiet_until=time.time() + QUIET_SECONDS if quiet else 0)

    def _edit(self, **fields):
        for key, field in _PREFERENCES.items():
            if field in fields:
                self._pending[key] = fields[field]
        state = replace(self.state, **fields, saving=True)
        # 改偏好只会立刻收起提醒；要重新出现，等保存完成后按新偏好再判断
        self.state = replace(state, notification=state.notification and self._eligible(state))
        self.changed.emit(self.state)
        self._drain()

    def _eligible(self, state):
        now = time.time()
        return (getattr(sys, "frozen", False) and not self._dismissed and state.enabled and bool(state.version)
                and 0 <= now - state.checked_at < RESULT_VALID and newer(state.version)
                and not state.skipping() and not state.quiet(now))

    def _drain(self):
        if self._closed or self._operation:
            return
        if self._pending:
            values, self._pending = self._pending, {}
            self._submit("settings", lambda: self._service.save(values, lambda: False))
        elif self._pending_manual:
            self._pending_manual = False
            self.check(manual=True)
        elif self._automatic_due and self.state.enabled:
            self.check()

    @Slot(str, object, str)
    def _deliver(self, name, state, error):
        if self._closed:
            return
        self._operation = ""
        if name == "check":
            self._automatic_cancel = None
        interrupted = error == "interrupted"
        if interrupted:
            state = replace(self.state, **self._confirmed, status="idle")
        elif state is None:
            state = replace(self.state, **self._confirmed, error=error, status="failed")
        else:
            self._confirmed = _preferences(state)
        if name == "check" and self._manual and (interrupted or (state.cached and state.status != "failed")):
            self._pending_manual = True
        if self._pending:
            state = replace(state, **{_PREFERENCES[key]: value for key, value in self._pending.items()})
        eligible = self._eligible(state)
        if name == "check" and state.status == "failed":
            # 这次没查成：已经在提醒的照旧，不新冒出提醒
            eligible = eligible and self.state.notification
        self.state = replace(state, busy=False, saving=bool(self._pending),
                             notification=eligible and (name != "check" or not self._manual))
        self.changed.emit(self.state)
        self._drain()

    def dismiss(self):
        self._dismissed = True
        self.state = replace(self.state, notification=False)
        self.changed.emit(self.state)

    def open_page(self, version=""):
        """在浏览器里打开这个版本的发布页；不给版本时打开最新版的。"""
        if not QDesktopServices.openUrl(QUrl(release_page(version) if version else DOWNLOAD_URL)):
            self.failed.emit("update.error.browser")

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._cancelled.set()
        if self._pending:
            values, self._pending = self._pending, {}
            self._pool.submit(self._run, "settings", lambda: self._service.save(values, lambda: False))
        self._pool.shutdown(wait=False, cancel_futures=False)
