from __future__ import annotations

from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import time

from .app_info import APP_NAME

APPLICATION_MUTEX = "Global\\OpenPictureStudioApp"
MAINTENANCE_MUTEX = "Global\\OpenPictureStudioMaintenance"
ADMISSION_MUTEX = "Global\\OpenPictureStudioAdmission"
PENDING_NAME = ".install-pending.txt"
AFTER_UPDATE = "--after-update"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{8F2C4B7A-1D3E-4C9A-9B6F-A0B1C2D3E4F5}_is1"
_handles = []


def installation_root():
    return Path(sys.executable).absolute().parent if sys.platform == "win32" and getattr(sys, "frozen", False) else None


def _same_place(left, right):
    left, right = (os.path.normcase(os.path.realpath(path)) for path in (left, right))
    return left == right


def install_mode():
    """正在运行的目录登记为哪种安装：user（当前用户）或 machine（所有用户）；没有登记、登记对不上时为空。"""
    root = installation_root()
    if root is None or not (root / "install-manifest.txt").is_file():
        return ""
    import winreg
    modes = []
    for mode, hive in (("user", winreg.HKEY_CURRENT_USER), ("machine", winreg.HKEY_LOCAL_MACHINE)):
        try:
            with winreg.OpenKey(hive, UNINSTALL_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                if _same_place(winreg.QueryValueEx(key, "InstallLocation")[0], root):
                    modes.append(mode)
        except OSError:
            continue
    return modes[0] if len(modes) == 1 else ""


def check_storage_target(target):
    root = installation_root()
    if root is None:
        return
    left, right = (os.path.normcase(os.path.realpath(path)) for path in (root, target))
    try:
        common = os.path.commonpath((left, right))
    except ValueError:
        return
    if common in (left, right):
        raise ValueError("storage.error.installation")


def _kernel():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexExW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    kernel.CreateMutexExW.restype = wintypes.HANDLE
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.ReleaseMutex.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    return kernel


def _create_mutex(kernel, name):
    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("descriptor", ctypes.c_void_p), ("inherit", wintypes.BOOL)]

    security = ctypes.WinDLL("advapi32", use_last_error=True)
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    security.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
    descriptor = ctypes.c_void_p()
    if not security.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            "D:P(A;;0x00100001;;;WD)", 1, ctypes.byref(descriptor), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False)
        handle = kernel.CreateMutexExW(ctypes.byref(attributes), name, 0, 0x00100001)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle
    finally:
        kernel.LocalFree(descriptor)


def _maintenance_active(kernel):
    handle = kernel.OpenMutexW(0x00100000, False, MAINTENANCE_MUTEX)
    if handle:
        kernel.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    if error == 5:
        return True
    if error != 2:
        raise ctypes.WinError(error)
    return False


def _await_maintenance(kernel):
    """安装程序重新打开程序时自己还在收尾：最多等 30 秒，等它退出。"""
    deadline = time.monotonic() + 30
    while _maintenance_active(kernel) and time.monotonic() < deadline:
        time.sleep(0.25)


@contextmanager
def _admission(kernel, name):
    handle = _create_mutex(kernel, name)
    acquired = False
    try:
        result = kernel.WaitForSingleObject(handle, 5000)
        if result not in (0, 0x80):
            raise OSError("update.startup.failed")
        acquired = True
        yield
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


_STARTUP_MESSAGES = {
    "update.startup.maintenance": "Installation or removal is in progress. Please try again later.",
    "update.startup.repair": "The installation did not finish. Run the same installer again, or download it from "
                             "the releases page: https://github.com/KpTanl/OpenPictureStudio/releases",
    "update.startup.resume": "The installation did not finish. Install again with the downloaded {version} installer?",
    "update.startup.failed": "The installation status could not be checked. Please try again."}


def _startup_message(key, style, **fields):
    message = _STARTUP_MESSAGES[key]
    try:
        import winreg
        language = "en"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"Software\\{APP_NAME}\\Language") as settings:
                language = winreg.QueryValueEx(settings, "current")[0]
        except FileNotFoundError:
            pass
        if language in ("en", "fr", "zh-CN"):
            root = Path(getattr(sys, "_MEIPASS", installation_root()))
            catalog = json.loads((root / "resources" / "i18n" / (language + ".json")).read_text(encoding="utf-8"))
            message = catalog.get(key, message)
    except (OSError, ValueError):
        pass
    return ctypes.windll.user32.MessageBoxW(None, message.format(**fields), APP_NAME, style)


def _show_startup_error(key):
    _startup_message(key, 0x10)


def interrupted_installer(mode):
    root = installation_root()
    if not mode or root is None:
        return None
    with (root / PENDING_NAME).open(encoding="utf-8-sig") as stream:
        header, target, scope, location, phase = (stream.readline().rstrip("\r\n") for _ in range(5))
    fields = target.split("\t")
    expected_mode = "machine64" if mode == "machine" else "user"
    if (header != "OPS-PENDING\t1" or len(fields) != 4 or fields[0] != "target"
            or scope != "mode\t" + expected_mode or phase != "phase\tinstalling"
            or os.path.normcase(location) != "root\t" + os.path.normcase(root)):
        return None
    return fields[2], fields[3]


def _resume_installation():
    """上次安装没有完成时，问要不要用已经下载好的同一版安装包接着装；没有、或启动不了时返回 False。"""
    try:
        from ..application.update_install import launch, repairable
        installer = repairable()
        if installer is None:
            return False
        accepted = _startup_message("update.startup.resume", 0x34, version=installer.version) == 6
        return not accepted or launch(installer, wizard=True)
    except Exception:  # 程序文件可能正缺着，读不了就当作没有
        return False


def guard_startup():
    root = installation_root()
    if root is None:
        return True
    sys.dont_write_bytecode = True
    handles = []
    try:
        kernel = _kernel()
        if AFTER_UPDATE in sys.argv:
            sys.argv.remove(AFTER_UPDATE)
            _await_maintenance(kernel)
        with _admission(kernel, ADMISSION_MUTEX):
            if _maintenance_active(kernel):
                raise RuntimeError("update.startup.maintenance")
            if (root / PENDING_NAME).exists():
                raise RuntimeError("update.startup.repair")
            handles.append(_create_mutex(kernel, APPLICATION_MUTEX))
            if _maintenance_active(kernel):
                raise RuntimeError("update.startup.maintenance")
            _handles.extend(handles)
        return True
    except (OSError, RuntimeError) as error:
        for handle in handles:
            kernel.CloseHandle(handle)
        key = str(error) if str(error).startswith("update.startup.") else "update.startup.failed"
        if key != "update.startup.repair" or not _resume_installation():
            _show_startup_error(key)
        return False
