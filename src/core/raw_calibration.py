"""RAW 照片的拍摄白平衡和相机颜色矩阵。只打开文件头，不解码，几毫秒一张。"""

from __future__ import annotations

import ctypes
from functools import lru_cache
import os
from pathlib import Path

import numpy as np

_XYZ_RGB = np.array([[.4124564, .3575761, .1804375], [.2126729, .7151522, .0721750], [.0193339, .1191920, .9503041]])


class _Camera(ctypes.Structure):  # libraw_iparams_t 的开头，0.21 与 0.22 相同
    _fields_ = [("before", ctypes.c_char * 340), ("colors", ctypes.c_int), ("filters", ctypes.c_uint),
                ("xtrans", ctypes.c_char * 72), ("names", ctypes.c_char * 5)]


@lru_cache(maxsize=1)
def _library():
    """rawpy 自带的 LibRaw；矩阵 rgb_cam 只有它的 C 接口能读到。"""
    import rawpy
    directory = Path(rawpy.__file__).resolve().parent
    files = [path for pattern in ("raw*.dll", "libraw*.dylib", "libraw*.so*") for path in directory.glob(pattern)]
    if len(files) != 1 or tuple(rawpy.libraw_version[:2]) not in ((0, 21), (0, 22)):
        raise ValueError("calibration.matrix_unavailable")
    library = ctypes.CDLL(str(files[0]))
    handle, integer = ctypes.c_void_p, ctypes.c_int
    wide = os.name == "nt"
    for name, result, arguments in (
            ("libraw_init", handle, [ctypes.c_uint]), ("libraw_close", None, [handle]),
            ("libraw_open_wfile" if wide else "libraw_open_file", integer, [handle, ctypes.c_wchar_p if wide else ctypes.c_char_p]),
            ("libraw_get_iparams", ctypes.POINTER(_Camera), [handle]),
            ("libraw_get_cam_mul", ctypes.c_float, [handle, integer]),
            ("libraw_get_rgb_cam", ctypes.c_float, [handle, integer, integer])):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments
    return library


def read_white_balance(path):
    """返回 (相机原始值到线性 sRGB 的矩阵, 解码时三个通道乘的增益)，和 photo_engine 的解码一致。"""
    from .dcp import xyz_d65_to_srgb_matrix
    try:
        library = _library()
        handle = library.libraw_init(0)
        try:
            opened = (library.libraw_open_wfile(handle, str(path)) if os.name == "nt"
                      else library.libraw_open_file(handle, os.fsencode(path)))
            if opened != 0:
                raise ValueError("calibration.matrix_unavailable")
            camera = library.libraw_get_iparams(handle).contents
            colors, filters, names = camera.colors, camera.filters, camera.names
            gains = np.array([library.libraw_get_cam_mul(handle, index) for index in range(4)], dtype=np.float64)
            matrix = np.array([[library.libraw_get_rgb_cam(handle, row, column) for column in range(4)]
                               for row in range(3)], dtype=np.float64)
        finally:
            library.libraw_close(handle)
    except (AttributeError, OSError) as error:
        raise ValueError("calibration.matrix_unavailable") from error
    if colors != 3 or names != b"RGBG" or filters < 1000 or filters != (filters & 255) * 0x01010101:
        raise ValueError("calibration.raw_unsupported")  # 只认 2×2 的拜耳排列
    gains[3] = gains[3] or gains[1]
    if not np.isfinite(gains).all() or gains.min() <= 0 or abs(gains[3] / gains[1] - 1) > 1e-4:
        raise ValueError("calibration.wb_fallback")
    if not np.isfinite(matrix).all() or np.abs(matrix[:, 3]).max() > 1e-7 or abs(np.linalg.det(matrix[:, :3])) < 1e-8:
        raise ValueError("calibration.matrix_unavailable")
    return xyz_d65_to_srgb_matrix().astype(np.float64) @ _XYZ_RGB @ matrix[:, :3], gains[:3] / gains.min()
