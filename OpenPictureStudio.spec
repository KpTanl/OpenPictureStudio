# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec — OpenPictureStudio full AI build (windowed, onedir)
# Build via:  powershell -ExecutionPolicy Bypass -File build.ps1
# Or directly: .venv\Scripts\pyinstaller.exe OpenPictureStudio.spec
#
# AI models are NOT bundled — the app downloads them on first use (or the user
# places them manually) into %APPDATA%\OpenPictureStudio\OpenPictureStudio\models.

import json
import sys
from fnmatch import fnmatch
from importlib.util import find_spec

from PyInstaller.utils.hooks import collect_submodules, collect_all, copy_metadata

datas = [
    ("resources", "resources"),
]
binaries = []
if os.path.exists("ops_accel.pyd"):
    binaries.append(("ops_accel.pyd", "."))
hiddenimports = collect_submodules("rawpy")
hiddenimports += collect_submodules("tifffile")
hiddenimports += collect_submodules("src.ui.panels")
hiddenimports += collect_submodules("httpx")
hiddenimports += ["anyio._backends._asyncio", "httpcore._backends.anyio", "PySide6.support.deprecated"]
datas += copy_metadata("httpx", recursive=True)
_d, _b, _h = collect_all("certifi")
datas += _d
binaries += _b
hiddenimports += _h


# 图像插件用打包版自带的 Python 运行，带上完整的标准库；界面和测试用的模块除外
_STDLIB_SKIPPED = {"tkinter", "turtle", "turtledemo", "idlelib", "test", "ensurepip", "venv", "lib2to3", "antigravity", "this"}
for _name in sorted(sys.stdlib_module_names - _STDLIB_SKIPPED):
    if not _name.startswith("_") and find_spec(_name) is not None:
        hiddenimports += collect_submodules(_name, filter=lambda name: ".test" not in name)

# mediapipe / rembg / onnxruntime + rembg's matting/fetch deps ship native
# binaries and data files that PyInstaller's static analysis misses.
for _pkg in ("cv2", "mediapipe", "rembg", "onnxruntime", "pymatting", "pooch"):
    _d, _b, _h = collect_all(_pkg)
    datas += _d
    binaries += _b
    hiddenimports += _h

# rembg / pymatting / pooch query importlib.metadata at import time; without
# the .dist-info bundled this raises PackageNotFoundError in the frozen app.
# recursive=True pulls metadata for the whole rembg dependency chain.
datas += copy_metadata("rembg", recursive=True)
datas += copy_metadata("onnxruntime")
datas += copy_metadata("mediapipe")

excludes = [
    "torch",
    "tkinter",
    "pytest",
    "black",
    "ruff",
    "mypy",
    "PyQt5",
    "PyQt6",
    "PySide2",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    # 我们的代码单独放在 _internal 里：依赖没变时程序本体逐字节不变，更新包只带改过的文件
    # img2pdf 是 LGPL：以 .py 文件交付，用户可以替换
    module_collection_mode={"src": "pyc", "resources": "pyc", "img2pdf": "py", "PySide6": "py", "shiboken6": "py"},
)


# QtPdf (PDFium) comes in with the Qt image format plugins; the app never reads PDFs through Qt.
_EXCLUDED_NATIVE = {"opengl32sw.dll", "qt6pdf.dll", "qpdf.dll", "qopensslbackend.dll"}
_WINDOWS_ICU = {"icu.dll", "icuin.dll", "icuuc.dll"}
_QT_OPENSSL = {"libcrypto-3-x64.dll", "libssl-3-x64.dll"}
_PYTHON_PREFIXES = tuple(os.path.normcase(os.path.realpath(prefix)) + os.sep
                         for prefix in (sys.prefix, sys.base_prefix))


def _keep_native_file(entry):
    for path in entry[:2]:
        name = os.path.basename(path).lower()
        if name in _EXCLUDED_NATIVE or fnmatch(name, "opencv_videoio_ffmpeg*.dll"):
            return False
        if name in _WINDOWS_ICU or fnmatch(name, "icudt*.dll"):
            return False
    if os.path.basename(entry[0]).lower() in _QT_OPENSSL:
        return os.path.normcase(os.path.realpath(entry[1])).startswith(_PYTHON_PREFIXES)
    return True


def _keep_data_file(entry):
    """numba 的编译缓存每次打包都不同；resources 里的 .py 已经以 .pyc 收进来。"""
    path = entry[0].replace("\\", "/")
    if path.endswith((".nbi", ".nbc")):
        return False
    return not (path.startswith("resources/") and (path.endswith(".py") or "/__pycache__/" in path))


a.binaries = [entry for entry in a.binaries if _keep_native_file(entry)]
a.datas = [entry for entry in a.datas if _keep_native_file(entry) and _keep_data_file(entry)]

# 实际打包清单，供 tools/collect_licenses.py 归属组件；含本机路径，只留在构建目录
_toc_path = os.path.join(SPECPATH, "build", "bundle_toc.json")
os.makedirs(os.path.dirname(_toc_path), exist_ok=True)
with open(_toc_path, "w", encoding="utf-8") as _toc:
    json.dump({kind: [list(entry[:3]) for entry in getattr(a, kind)]
               for kind in ("pure", "scripts", "binaries", "datas")}, _toc, ensure_ascii=False)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="OpenPictureStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,  # 无控制台黑窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="resources/icons/app.ico",
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="OpenPictureStudio",
)
