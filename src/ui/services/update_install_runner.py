"""一键更新：在后台查安装包、下载和核对，记住手头这份下载到了哪一步。

顶栏和关于页的按钮写什么、点了做什么，都由 ``update_action`` 一处判断。
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
import logging
from threading import Event

from PySide6.QtCore import QObject, Signal

from ...application import update_install
from ...application.github_release import Installer, find_installer, newer
from ...utils.app_info import APP_VERSION
from ...utils.installation import install_mode
from .ui_thread_relay import UiThreadRelay

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class InstallState:
    supported: bool = False  # 本机登记过的安装才能一键更新
    status: str = "idle"  # idle、looking（查安装包）、downloading、ready（已下好）、verifying（安装前核对）
    installer: Installer | None = None  # 正在下载或已经下好的那一份
    percent: int = 0
    error: str = ""
    hidden: bool = False  # 点了「重启并更新」旁边的 ×：本次运行不在顶栏显示

    @property
    def version(self):
        return self.installer.version if self.installer else ""


def update_action(check, install):
    """更新按钮此刻要做的事：page 打开发布页，download 下载，cancel 取消下载，install 重启并更新。"""
    if install.status == "downloading":
        return "cancel"
    if install.status in ("ready", "verifying"):
        return "install"
    return "download" if install.supported and check.version and newer(check.version) else "page"


class UpdateInstallRunner(QObject):
    changed = Signal(object)
    found = Signal(object)  # 查到的安装包，等用户确认下载
    verified = Signal(object)  # 用户确认过的安装包核对通过，可以关闭程序去安装它
    notice = Signal(str, str)  # 要提示用户的文案键与版本号

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = InstallState(supported=bool(install_mode()))
        self._relay = UiThreadRelay.shared()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ops-update-install")
        self._cancelled = Event()
        self._closed = False
        self._owned_download = None
        if self.state.supported:
            self._start(lambda cancelled: update_install.resume(cancelled.is_set), self._resumed, status="idle")

    def _set(self, **fields):
        self.state = replace(self.state, **fields)
        self.changed.emit(self.state)

    def _start(self, operation, done, **fields):
        """换掉手头的任务：前一个被取消，它的结果也不再送回。"""
        if self._closed:
            return
        self._cancelled.set()
        cancelled = self._cancelled = Event()
        self._set(error="", **fields)
        self._pool.submit(self._run, operation, done, cancelled)

    def _run(self, operation, done, cancelled):
        result, error = None, ""
        try:
            result = operation(cancelled)
        except InterruptedError:
            return
        except ValueError as problem:
            logger.info("更新没有完成：%s", problem)
            error = str(problem)
        except Exception:
            logger.exception("更新任务失败")
            error = "update.error.disk"
        self._post(cancelled, lambda: self._failed(error) if error else done(result))

    def _post(self, cancelled, callback):
        self._relay.post(lambda: None if cancelled.is_set() else callback())

    def _failed(self, error):
        waiting = self.state.status != "idle"
        self._set(status="idle", installer=None, error=error if waiting else "")
        if waiting:
            self.notice.emit(error, "")

    def _resumed(self, result):
        installer, notice = result
        if installer is not None:
            self._set(status="ready", installer=installer)
        if notice:
            self.notice.emit(notice, APP_VERSION if installer is None else installer.version)

    def look_up(self, version):
        self._start(lambda cancelled: find_installer(version, cancelled.is_set), self._found, status="looking")

    def _found(self, installer):
        self._set(status="idle")
        self.found.emit(installer)

    def download(self, installer):
        def fetch(cancelled):
            shown = 0

            def progress(percent):
                nonlocal shown
                if percent != shown:
                    shown = percent
                    self._post(cancelled, lambda: self._set(percent=percent))

            self._owned_download = None
            self._owned_download = update_install.fetch(installer, progress, cancelled.is_set)

        self._start(fetch, lambda _: self._set(status="ready"), status="downloading",
                    installer=installer, percent=0, hidden=False)

    def cancel(self, installer):
        """取消这次下载；问用户的时候刚好下完了也一样。"""
        if self.state.installer is installer:
            self._drop()

    def _drop(self, *, shared=False):
        """放下手头这份，是本窗口下载的就删掉；shared 时别的窗口下好的也删。"""
        installer = self.state.installer

        def discard(_cancelled):
            if shared or self._owned_download is not None:
                update_install.discard(installer, None if shared else self._owned_download)
            self._owned_download = None

        self._start(discard, lambda _: None, status="idle", installer=None)

    def verify(self):
        self._start(lambda cancelled: update_install.verify(cancelled.is_set), self._verified, status="verifying")

    def _verified(self, installer):
        confirmed = self.state.installer
        self._set(status="ready", installer=installer)
        if installer == confirmed:
            self.verified.emit(installer)
        else:
            self.notice.emit("update.changed", installer.version)

    def follow(self, check):
        """查到了更新的版本，或选了不再提醒这个版本：手头这份下载用不上了。"""
        version = self.state.version
        if version and check.version and (newer(check.version, version)
                                          or check.version == version and check.skipping()):
            self._drop(shared=self.state.status != "downloading")

    def dismiss(self):
        self._set(hidden=True)

    def shutdown(self):
        self._closed = True
        self._cancelled.set()
        self._pool.shutdown(wait=False)
