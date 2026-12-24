from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes
from dataclasses import dataclass, field

from PySide6.QtCore import QSettings

from ..utils.app_info import APP_NAME


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _protect(data: bytes, *, decrypt: bool = False) -> bytes:
    if sys.platform != "win32":
        raise ValueError("AI_KEY_STORAGE_UNAVAILABLE")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    function.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    ]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = _DataBlob(len(data), buffer)
    output = _DataBlob()
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise ValueError("AI_KEY_READ_FAILED" if decrypt else "AI_KEY_SAVE_FAILED")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel32.LocalFree(output.data)


@dataclass(frozen=True)
class ModelSettings:
    endpoint: str = ""
    model: str = ""
    api_key: str = field(default="", repr=False)


class AssistantSettingsStore:
    """早期版本里单一模型的设置：只读，用来转成现在的连接和模型。"""


    def __init__(self):
        self.settings = QSettings(APP_NAME, "AIAssistant")
        self.error = None

    def load(self) -> ModelSettings:
        self.error = None
        key = ""
        encrypted = self.settings.value("api_key_protected", "")
        if encrypted:
            try:
                key = _protect(base64.b64decode(encrypted, validate=True), decrypt=True).decode("utf-8")
            except (ValueError, OSError):
                self.error = "AI_KEY_READ_FAILED"
        return ModelSettings(
            str(self.settings.value("endpoint", "")),
            str(self.settings.value("model", "")), key,
        )
