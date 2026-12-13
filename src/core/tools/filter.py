"""滤镜节点：一个 LUT 加几种效果，强度一个滑块管全部。

参数都是整数，平铺不嵌套。LUT 只记 SHA-256 摘要，本体由执行前的准备按摘要交来（execution_input）。
尺寸都按这一步整幅输入的短边比例算，代理预览和导出看起来一样。只改 RGB，透明通道原样保留。
"""
from __future__ import annotations

import re
from dataclasses import replace

import numpy as np

from .catalog import ParameterContract, ParameterField
from ..filters.pack import glow_margin, pack

TOOL_ID = "filter"
ASSET_TYPE = "lut-cube"


def _validate(params):
    if params["lut"] and not re.fullmatch(r"[0-9a-f]{64}", params["lut"]):
        raise ValueError("LUT 摘要无效")


# 数量不为 0 时滤镜就有作用的效果参数；单独的色相、平衡没有作用
EFFECTS = ("shadow_sat", "shadow_lum", "mid_sat", "mid_lum", "high_sat", "high_lum", "fade", "glow", "vignette", "grain")


def is_empty(params):
    """没有 LUT、各效果都为 0：这样的滤镜就是没有滤镜，节点从工作流里去掉。"""
    return not params["lut"] and not any(params[key] for key in EFFECTS)


def is_neutral(params):
    return not params["strength"] or is_empty(params)


FILTER_PARAMETERS = ParameterContract((
    ParameterField("strength", int, 100, 0, 100),
    ParameterField("lut", str, ""),
    *(field for segment in ("shadow", "mid", "high") for field in (
        ParameterField(segment + "_hue", int, 0, 0, 359),
        ParameterField(segment + "_sat", int, 0, 0, 100),
        ParameterField(segment + "_lum", int, 0, -100, 100))),
    ParameterField("balance", int, 0, -100, 100),
    ParameterField("fade", int, 0, 0, 100),
    ParameterField("glow", int, 0, 0, 100),
    ParameterField("glow_radius", int, 30, 1, 100),
    ParameterField("glow_warmth", int, 0, 0, 100),
    ParameterField("vignette", int, 0, -100, 100),
    ParameterField("vignette_midpoint", int, 50, 0, 100),
    ParameterField("vignette_feather", int, 50, 0, 100),
    ParameterField("grain", int, 0, 0, 100),
    ParameterField("grain_size", int, 30, 1, 100),
), validate=_validate, neutral=is_neutral)


def asset_references(settings):
    """滤镜引用的 LUT：{摘要: {"type"}}。格点数由 LUT 仓在写项目清单时补上。"""
    lut = settings.get("lut") if isinstance(settings, dict) else None
    return {lut: {"type": ASSET_TYPE}} if lut else {}


def render(source, params, lut, *, origin=(0, 0), full_size=None, threads=1, cancelled=lambda: False):
    """在 source 上加滤镜。source 是整幅里从 origin 起的一块，full_size 是整幅的 (宽, 高)。"""
    if is_neutral(params):
        return source
    import ops_accel
    pixels = np.ascontiguousarray(source.pixels, dtype=np.float32)
    alpha = source.alpha if params["glow"] else None
    if alpha is not None:
        alpha = np.ascontiguousarray(alpha, dtype=np.float32)
    full_size = tuple(full_size or pixels.shape[1::-1])
    output = np.empty_like(pixels)
    ops_accel.filter_render(pixels, output, list(pack(params, full_size)), lut, tuple(origin), full_size,
                            alpha=alpha, threads=max(1, int(threads or 1)), cancelled=cancelled)
    return replace(source, pixels=output)


def execute(source, params, *, threads=1, cancelled=lambda: False, execution_input=None):
    return render(source, params, execution_input, threads=threads, cancelled=cancelled)


def region_input(params, bounds, size):
    """开柔光时四边多读柔光要的边距，对齐到柔光网格的格子。"""
    if is_neutral(params) or not params["glow"]:
        return bounds
    cell, margin = glow_margin(params["glow_radius"], size)
    left, top, right, bottom = bounds
    return (max(0, (left - margin) // cell * cell), max(0, (top - margin) // cell * cell),
            min(size[0], -(-(right + margin) // cell) * cell), min(size[1], -(-(bottom + margin) // cell) * cell))


def execute_region(source, params, context):
    """输入比要的区域大时（柔光的边距），算完裁回要的区域。"""
    left, top = context["input_bounds"][:2]
    result = render(source, params, context.get("execution_input"), origin=(left, top),
                    full_size=context["full_input_size"], threads=context.get("threads", 1),
                    cancelled=context["is_cancelled"])
    out_left, out_top, out_right, out_bottom = context["output_bounds"]
    if result.pixels.shape[1::-1] == (out_right - out_left, out_bottom - out_top):
        return result
    pixels, alpha = result.read_region((out_left - left, out_top - top, out_right - left, out_bottom - top),
                                       context["is_cancelled"])
    return replace(result, pixels=pixels.copy(), alpha=None if alpha is None else alpha.copy())
