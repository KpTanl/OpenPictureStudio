"""滤镜参数打包：CPU 内核和显卡着色器读同一组浮点。LUT 不在这组里，按摘要另取。

下标（PACK_SIZE 个）：
  0      LUT 混合比例
  1–3    色彩分级阴影段的色偏：色相、饱和度换成的不改亮度的向量，加上明亮度偏移
  4–6    中间调段的色偏
  7–9    高光段的色偏
  10     平衡：分段前亮度取的幂次
  11     褪色：黑位抬起的量
  12     柔光数量
  13–15  柔光颜色：按暖色从白色染向橙红
  16     暗角：画面边缘的曝光档数，负值压暗
  17     暗角半径（按短边）
  18     暗角羽化宽度（按短边）
  19     颗粒幅度，已乘强度和按格子边长算的系数
  20     颗粒格子边长的倒数（像素）
  21     柔光网格的格子边长（像素）
  22     网格上盒式模糊的半径（格）
"""
from __future__ import annotations

import colorsys
import math

PACK_SIZE = 24
SEGMENTS = ("shadow", "mid", "high")
GLOW_TINT = (1.0, 0.55, 0.25)
_LUMA = (0.2126, 0.7152, 0.0722)


def grading_vector(hue, sat, lum):
    """一段色彩分级的色偏：色相换成亮度为 0 的向量，按饱和度缩放，再加上明亮度偏移。"""
    rgb = colorsys.hsv_to_rgb(hue / 360, 1, 1)
    y = sum(c * w for c, w in zip(rgb, _LUMA))
    return tuple((c - y) * sat / 100 * 0.2 + lum / 100 * 0.15 for c in rgb)


def pack(settings, full_size) -> tuple[float, ...]:
    """settings 是校验过的滤镜参数；full_size 是这一步整幅输入的 (宽, 高)。各效果都乘强度。"""
    strength = settings["strength"] / 100
    values = [0.0] * PACK_SIZE
    values[0] = strength if settings["lut"] else 0.0
    for index, segment in enumerate(SEGMENTS):
        vector = grading_vector(settings[segment + "_hue"], settings[segment + "_sat"], settings[segment + "_lum"])
        values[1 + 3 * index:4 + 3 * index] = [component * strength for component in vector]
    values[10] = 2 ** (-settings["balance"] / 50)
    values[11] = 0.12 * settings["fade"] / 100 * strength
    values[12] = settings["glow"] / 100 * strength
    warmth = settings["glow_warmth"] / 100
    values[13:16] = [1 + (tint - 1) * warmth for tint in GLOW_TINT]
    values[16] = -settings["vignette"] / 50 * strength
    values[17] = 0.1 + 1.2 * settings["vignette_midpoint"] / 100
    values[18] = 0.05 + 0.9 * settings["vignette_feather"] / 100
    cell = grain_cell(settings["grain_size"], full_size)
    # 系数让每个像素的标准差等于颗粒在一个像素范围内平均后的标准差；噪声的相关长度约为格子边长的 1.2 倍（实测）
    span = 1.2 * cell
    values[19] = 0.3 * settings["grain"] / 100 * strength * span / math.sqrt(1 + span * span)
    values[20] = 1 / cell
    values[21:23] = glow_grid(settings["glow_radius"], full_size)
    return tuple(float(value) for value in values)


def glow_grid(radius, full_size):
    """柔光网格：(格子边长 s, 网格上盒式模糊的半径)。

    范围是等效高斯的标准差，按短边的 0.2%–3%。s 让网格上的模糊约 8 格，最小为 2；
    三遍半径 r 的盒式模糊方差为 r(r+1)，由此定 r，最小为 1。"""
    sigma = max(1, min(full_size)) * (0.002 + 0.028 * (radius - 1) / 99)
    cell = max(2, round(sigma / 8.49))
    return cell, max(1, round(-0.5 + math.sqrt(0.25 + (sigma / cell) ** 2)))


def glow_margin(radius, full_size):
    """只算一块区域时四边要多读的像素：三遍模糊各 r 格，加上取值和对齐各一格。"""
    cell, blur = glow_grid(radius, full_size)
    return cell, (3 * blur + 2) * cell


def grain_cell(size, full_size):
    """颗粒格子的边长（像素），按整幅短边的比例。"""
    return max(1, min(full_size)) * (0.0003 + 0.0025 * (size - 1) / 99)
