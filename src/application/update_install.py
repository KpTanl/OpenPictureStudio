"""本机上的程序更新：下载好的安装包放在哪里、还能不能用，以及怎样启动它。

安装包和下载记录都在 ``.storage`` 里，不随资料目录迁移。每个操作都先拿到文件锁，几个窗口不会同时下载或同时安装。
"""

from __future__ import annotations

import ctypes
from dataclasses import asdict, dataclass, replace
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import uuid

from ..utils.app_info import APP_VERSION
from ..utils.installation import install_mode, interrupted_installer
from ..utils.user_paths import application_root
from .github_release import Installer, find_installer, installer_chunks, is_version, newer
from .storage_paths import bootstrap_root, check_plain_path, file_lock, storage_path

logger = logging.getLogger(__name__)
LAUNCHED, REPORTED = "launched", "reported"


@dataclass(frozen=True)
class Download:
    installer: Installer
    attempt: str = ""  # 空：还没装过；LAUNCHED：启动过安装包；REPORTED：已经提示过没装上
    token: str = ""


def _folder():
    return bootstrap_root() / "updates"


def _record():
    return bootstrap_root() / "update.json"


def _refused():
    """更新包没装上的那个版本记在这里：再更新到它时改用完整安装包。"""
    return bootstrap_root() / "update-full.txt"


def _lock(is_cancelled=None):
    """给了 is_cancelled 就等别的窗口用完，否则拿不到立即报错。"""
    return file_lock(bootstrap_root() / "update-install.lock", blocking=is_cancelled is not None,
                     is_cancelled=is_cancelled or (lambda: False))


def _load():
    try:
        record = json.loads(_record().read_text(encoding="utf-8"))
        installer = Installer(**record["installer"])
        download = Download(installer, record["attempt"], record.get("token", ""))
    except (OSError, ValueError, TypeError, KeyError):
        return None
    valid = (is_version(installer.version) and (not installer.base or is_version(installer.base))
             and type(installer.size) is int
             and isinstance(installer.sha256, str) and re.fullmatch(r"[0-9a-f]{64}", installer.sha256)
             and download.attempt in ("", LAUNCHED, REPORTED))
    return download if valid else None


def _applicable(installer):
    """比现在的版本新，更新包还要正好是从现在的版本更新。"""
    return newer(installer.version) and installer.base in ("", APP_VERSION)


def _save(download):
    temporary = _record().with_suffix(".tmp")
    temporary.write_text(json.dumps(asdict(download)), encoding="utf-8")
    os.replace(temporary, _record())


def _clear():
    _record().unlink(missing_ok=True)
    check_plain_path(_folder())
    shutil.rmtree(_folder(), ignore_errors=True)


def _intact(installer):
    try:
        with (_folder() / installer.name).open("rb") as stream:
            return (os.fstat(stream.fileno()).st_size == installer.size
                    and hashlib.file_digest(stream, "sha256").hexdigest() == installer.sha256)
    except OSError:
        return False


def find(version, is_cancelled):
    """要更新到这个版本时该下载的安装包。"""
    try:
        full = _refused().read_text(encoding="utf-8") == version
    except (OSError, ValueError):
        full = False
    return find_installer(version, is_cancelled, full=full)


def resume(is_cancelled):
    """程序启动时：清掉用不上的下载，返回还能装的那一份，以及要提示用户的上次更新结果。"""
    with _lock(is_cancelled):
        download = _load()
        if download is None or not _applicable(download.installer) or not _intact(download.installer):
            _clear()
            installed = download is not None and download.attempt and download.installer.version == APP_VERSION
            return None, "update.installed" if installed else ""
        if download.attempt != LAUNCHED:
            return download.installer, ""
        if download.installer.base:
            _refused().write_text(download.installer.version, encoding="utf-8")
            _clear()
            return None, "update.package_refused"
        _save(replace(download, attempt=REPORTED))
        return download.installer, "update.incomplete"


def fetch(installer, progress, is_cancelled):
    """下载并核对安装包，返回本次下载记录。复用其他窗口的文件时返回 None。"""
    with _lock(is_cancelled):
        download = _load()
        if download is not None and download.installer == installer and _intact(installer):
            return None
        _clear()
        partial = _folder() / (installer.name + ".part")
        try:
            # 目录里只有这一个文件：安装程序会从自己所在的目录找 DLL
            _folder().mkdir(parents=True)
            with partial.open("wb") as stream:
                for chunk in installer_chunks(installer, is_cancelled):
                    stream.write(chunk)
                    progress(stream.tell() * 100 // installer.size)
            os.replace(partial, _folder() / installer.name)
            download = Download(installer, token=uuid.uuid4().hex)
            _save(download)
            return download
        except BaseException as error:
            _clear()
            if isinstance(error, OSError) and not isinstance(error, InterruptedError):
                raise ValueError("update.error.disk") from error
            raise


def verify(is_cancelled):
    """安装前再核对一次，返回现在下载好的那一份：它可能已经被别的窗口换过。内容对不上就删掉。"""
    with _lock(is_cancelled):
        download = _load()
        if download is None or not _applicable(download.installer):
            raise ValueError("update.error.missing")
        if not _intact(download.installer):
            _clear()
            raise ValueError("update.error.verification")
        return download.installer


def discard(installer, owner=None):
    """取消时只删本次下载，跳过版本时可清理共享缓存。"""
    deadline = time.monotonic() + 5
    with _lock(lambda: time.monotonic() >= deadline):
        download = _load()
        if download is not None and download.installer == installer and (owner is None or download == owner):
            _clear()


def repairable():
    """能把上次安装接着装完的安装包；没有就返回 None。"""
    with _lock():
        download = _load()
        if download is None:
            return None
        installer = download.installer
        if interrupted_installer(install_mode()) == (installer.version, installer.sha256) and _intact(installer):
            return installer
        return None


def launch(installer, *, wizard=False):
    """启动用户确认过的这份安装包，它等程序退出后安装。上次静默没装上，这次就用安装向导。启动不了返回 False。"""
    try:
        with _lock():
            mode, download = install_mode(), _load()
            allowed = (interrupted_installer(mode) == (installer.version, installer.sha256) if wizard
                       else _applicable(installer))
            if not mode or not allowed or download is None or download.installer != installer or not _intact(installer):
                logger.warning("没有可以启动的安装包，或者它已经被换过")
                return False
            logs = storage_path("logs", application_root("APPDATA") / "logs")
            logs.mkdir(parents=True, exist_ok=True)
            command = [str(_folder() / installer.name), "/NORESTART", "/OPSUPDATE",
                       "/ALLUSERS" if mode == "machine" else "/CURRENTUSER", f"/LOG={logs / 'install.log'}"]
            if not wizard and not download.attempt:
                command.append("/SILENT")
            _save(replace(download, attempt=LAUNCHED))
            # 子进程会沿用 PyInstaller 设的 DLL 目录，也就是马上要被替换的程序目录
            ctypes.windll.kernel32.SetDllDirectoryW(None)
            # 让安装进度窗和 UAC 确认能显示在最前
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
            subprocess.Popen(command, cwd=_folder())
            return True
    except (OSError, ValueError):
        logger.warning("无法启动安装包", exc_info=True)
        return False
