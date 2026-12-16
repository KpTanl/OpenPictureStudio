""".cube 三维 LUT：解析、校验、写出。

输入输出都是 sRGB 显示编码的 0–1 值。表按 .cube 的次序存放：红最快，其次绿，最后蓝，
解析结果是 (N, N, N, 3) 的 float32，下标为 [蓝, 绿, 红]。
"""
from __future__ import annotations

import numpy as np

MAX_BYTES = 20 * 1024 * 1024
SIZES = range(2, 66)


class LutError(ValueError):
    """不合格的 .cube；args[0] 是说明原因的文案键。"""


def _scan_python(text):
    directives, values = [], []
    for raw in text.splitlines():
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        if line[0].isalpha():
            directives.append(line)
        elif values is not None:
            fields = line.split()
            if len(fields) != 3:
                values = None
                continue
            try:
                values.extend(map(float, fields))
            except ValueError:
                values = None
    return directives, None if values is None else np.asarray(values, dtype=np.float64)


def parse_cube(data) -> np.ndarray:
    if isinstance(data, (bytes, bytearray)):
        if len(data) > MAX_BYTES:
            raise LutError("filter.import.too_large")
        try:
            data = bytes(data).decode("utf-8-sig")
        except UnicodeDecodeError:
            raise LutError("filter.import.invalid") from None
    try:
        from ops_accel import lut_scan
    except ImportError:
        lut_scan = _scan_python
    directives, table = lut_scan(data)
    size = None
    for line in directives:
        head, *rest = line.split()
        key = head.upper()
        if key == "LUT_3D_SIZE":
            if size is not None or len(rest) != 1 or not rest[0].isdigit():
                raise LutError("filter.import.invalid")
            try:
                size = int(rest[0])
            except ValueError:
                raise LutError("filter.import.invalid") from None
            if size not in SIZES:
                raise LutError("filter.import.size")
        elif key == "LUT_1D_SIZE":
            raise LutError("filter.import.not_3d")
        elif key in ("DOMAIN_MIN", "DOMAIN_MAX", "LUT_3D_INPUT_RANGE"):
            expected = {"DOMAIN_MIN": [0.0] * 3, "DOMAIN_MAX": [1.0] * 3, "LUT_3D_INPUT_RANGE": [0.0, 1.0]}[key]
            try:
                given = [float(item) for item in rest]
            except ValueError:
                raise LutError("filter.import.invalid") from None
            if given != expected:
                raise LutError("filter.import.domain")
        elif key != "TITLE":
            raise LutError("filter.import.invalid")
    if size is None:
        raise LutError("filter.import.not_3d")
    if table is None or table.size != size ** 3 * 3:
        raise LutError("filter.import.invalid")
    if not np.isfinite(table).all():
        raise LutError("filter.import.values")
    table = table.astype(np.float32).reshape(size, size, size, 3)
    table.setflags(write=False)
    return table


def cube_text(table, title=None) -> str:
    size = table.shape[0]
    clean = " ".join(str(title).replace('"', "'").split()) if title else ""
    lines = [f'TITLE "{clean}"'] if clean else []
    lines.append(f"LUT_3D_SIZE {size}")
    flat = np.asarray(table, dtype=np.float64).reshape(-1, 3)
    lines.extend(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in flat.tolist())
    return "\n".join(lines) + "\n"


def lattice(size) -> np.ndarray:
    """size³ 个格点的显示编码值，次序与 .cube 相同：(size, size, size, 3)，下标 [蓝, 绿, 红]。"""
    axis = np.linspace(0, 1, size, dtype=np.float32)
    b, g, r = np.meshgrid(axis, axis, axis, indexing="ij")
    return np.stack((r, g, b), axis=-1)


def gpu_layout(table) -> np.ndarray:
    """显卡上的 LUT 图：宽 N、高 N²，第 (b·N + g) 行第 r 列是格点 (r, g, b)。"""
    size = table.shape[0]
    packed = np.ones((size * size, size, 4), np.float32)
    packed[..., :3] = np.asarray(table, np.float32).reshape(size * size, size, 3)
    packed.setflags(write=False)
    return packed
