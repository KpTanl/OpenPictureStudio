"""滤镜节点在显卡上的声明：着色器 filter.wgsl，参数与 CPU 内核读同一份 pack()。

开柔光时 prepare 先算整幅柔光网格：按网格行分批取这一步的输入，缩进网格，拼好，模糊三遍；
run 出图时在网格上按整幅坐标取值。分条时网格跨帧留着，拖柔光数量、暖色、暗角、颗粒时沿用；整幅时每次现算。
"""
from __future__ import annotations

import hashlib
from functools import lru_cache

import numpy as np

from ..core.filters.lut import cube_text, gpu_layout, lattice
from ..core.filters.pack import glow_grid, pack
from ..core.tools.filter import ASSET_TYPE
from .gpu_pixel_ops import GpuPixelOp

RENDER, REDUCE, BLUR_ROWS, BLUR_COLUMNS = 0, 1, 2, 3
# 只在调色和柔光之后起作用的参数：网格不随它们变
_AFTER_GRID = ("glow", "glow_warmth", "vignette", "vignette_midpoint", "vignette_feather", "grain", "grain_size")


def capable(settings):
    return True


def _lut(ops, image, settings):
    """LUT 在显卡上的图：宽 N、高 N²。"""
    digest = settings["lut"]
    return ops.backend.table(ops.artifact(image), "filter.lut", digest,
        lambda: gpu_layout(ops.assets.store(ASSET_TYPE).load(digest, ops.cancelled)), ops.cancelled) if digest else None


def _args(settings, origin, full_size, lut, grid=None):
    size = lut.resident.carrier.size[0] if lut is not None else 0
    cells = grid.resident.carrier.size if grid is not None else (0, 0)
    return (*pack(settings, full_size), *origin, *full_size, size, *cells, 0, 0)


def prepare(context, settings):
    """开柔光时整幅的柔光网格；不开时为 None。"""
    if not settings["glow"] or not settings["strength"]:
        return None
    ops, (width, height) = context.ops, context.size
    cell, _ = glow_grid(settings["glow_radius"], context.size)
    key = "filter.glow", context.key, tuple(sorted((name, value) for name, value in settings.items()
                                                   if name not in _AFTER_GRID))
    grid = context.recent(key)
    if grid is not None:
        return grid
    columns, rows = -(-width // cell), -(-height // cell)
    batch = max(1, context.rows(columns * rows * 32) // cell) * cell
    parts, lut = [], None
    for top in range(0, height, batch):
        bottom = min(height, top + batch)
        chunk = context.input(top, bottom)
        if lut is None:
            lut = _lut(ops, chunk, settings)
        parts.append(ops.stage(chunk, REDUCE, auxiliary=lut, args=_args(settings, (0, top), context.size, lut),
                               size=(columns, -(-(bottom - top) // cell)), kernel="filter"))
    grid = parts[0] if len(parts) == 1 else ops.assemble(
        parts[0], parts, [(0, index * batch // cell) for index in range(len(parts))], (columns, rows))
    for _ in range(3):
        for mode in (BLUR_ROWS, BLUR_COLUMNS):
            grid = ops.stage(grid, mode, args=_args(settings, (0, 0), context.size, None), kernel="filter")
    return context.keep(key, grid)


def run(ops, image, settings, bounds, full_size, prepared):
    lut = _lut(ops, image, settings)
    return ops.stage(image, RENDER, auxiliary=lut, field=prepared,
                     args=_args(settings, bounds[:2], full_size, lut, prepared), kernel="filter")


def memory(settings, size):
    """一块输出加输入的工作内存；开柔光时再加两张网格。"""
    cell = glow_grid(settings["glow_radius"], size)[0]
    grid = -(-size[0] // cell) * -(-size[1] // cell) * 16 if settings["glow"] else 0
    return size[0] * size[1] * 32 + 2 * grid


@lru_cache(maxsize=1)
def _case_table():
    """自检用的 9³ LUT：通道互相串扰、处处非线性，四面体的六种走法都会用到。"""
    grid = lattice(9).astype(np.float64)
    r, g, b = grid[..., 0], grid[..., 1], grid[..., 2]
    table = np.stack((.75 * np.sqrt(r) + .25 * g * b, g * g * .9 + .1 * r, 1 - .6 * b + .3 * r * g), axis=-1)
    text = cube_text(np.clip(table, 0, 1))
    return hashlib.sha256(text.encode()).hexdigest(), text


def _case_assets():
    from .lut_assets import LutAssetStore
    from .project_assets import ProjectAssets
    from ..core.filters.lut import parse_cube
    digest, text = _case_table()

    class CaseLuts(LutAssetStore):
        def load(self, wanted, cancelled=lambda: False):
            if wanted != digest:
                raise self.error(wanted)
            return parse_cube(text)
    return ProjectAssets((CaseLuts(),))


def _cases():
    digest = _case_table()[0]
    grading = {"shadow_hue": 200, "shadow_sat": 60, "shadow_lum": -30, "mid_hue": 40, "mid_sat": 35, "mid_lum": 20,
               "high_hue": 30, "high_sat": 70, "high_lum": 40, "balance": -35}
    return ({"strength": 100, "lut": digest}, {"strength": 37, "lut": digest},
            {"strength": 80, "lut": digest, **grading, "fade": 45},
            {"strength": 100, "lut": "", "high_hue": 300, "high_sat": 100, "high_lum": -100, "balance": 80, "fade": 100},
            {"strength": 70, "lut": "", "vignette": 85, "vignette_midpoint": 20, "vignette_feather": 70},
            {"strength": 100, "lut": "", "vignette": -60, "vignette_midpoint": 75, "vignette_feather": 5,
             "grain": 100, "grain_size": 100},
            {"strength": 55, "lut": digest, "grain": 80, "grain_size": 1},
            {"strength": 90, "lut": digest, "glow": 100, "glow_radius": 100, "glow_warmth": 60, "grain": 30},
            {"strength": 100, "lut": "", "glow": 70, "glow_radius": 1, "vignette": 40})


FILTER = GpuPixelOp(capable=capable, run=run, cases=_cases(), case_assets=_case_assets, memory=memory, prepare=prepare)
