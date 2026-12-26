"""按样板对齐另一张照片的曝光和白平衡。校准窗口和成组套用风格共用；只读文件头，不解码。"""

from __future__ import annotations

import math
from contextlib import contextmanager
from dataclasses import dataclass

import numpy as np

from ..core.photo_engine import white_balance_gain
from ..core.raw_calibration import read_white_balance
from ..core.tools.color import color_identity
from .capture_metadata import CaptureMetadata, read_capture_metadata

MATCH_ITEMS = ("exposure", "white_balance")


@dataclass(frozen=True)
class PhotoReading:
    """一张照片的拍摄参数和拍摄白平衡。"""
    raw: bool
    capture: CaptureMetadata
    white_balance: tuple | None = None  # (相机颜色矩阵, 解码时三个通道乘的增益)
    problem: str = ""                   # 白平衡读不到的原因


@contextmanager
def _slot(sources, cancelled):
    """读文件头也占一个后台计算名额。"""
    with sources.resources.working_memory(16 * 1024 ** 2, cancelled), sources.compute.borrow(cancelled, priority=2, threads=1):
        yield


def _capture(path):
    try:
        return read_capture_metadata(path)
    except (OSError, ValueError, SyntaxError, TypeError, KeyError):
        return CaptureMetadata()


def read_capture(sources, path, cancelled):
    with _slot(sources, cancelled):
        return _capture(path)


def read_photo(sources, path, cancelled):
    with _slot(sources, cancelled):
        capture = _capture(path)
        if not sources.supports_quick_preview(path):
            return PhotoReading(False, capture)
        try:
            return PhotoReading(True, capture, read_white_balance(path))
        except ValueError as error:
            return PhotoReading(True, capture, problem=str(error))


def match_sample(sample, photo, sample_ui, photo_version, operations):
    """两张照片在同样的光线下拍时，photo 的曝光、色温和色调要设成多少才和样板一样。
    sample_ui 是样板的调色参数，photo_version 是 photo 的处理版本。
    返回 (数值, {项目: {"reason": 没对齐的原因, "chroma_ev": 彩色部分的误差}})。"""
    cameras = [(value.capture.make.casefold(), value.capture.model.casefold()) for value in (sample, photo)]
    if not (sample.raw and photo.raw and sample.capture.model and cameras[0] == cameras[1]):
        raise ValueError("calibration.camera_mismatch")
    version = color_identity(sample_ui, ui=True)[1]
    if photo_version != version:
        raise ValueError("batch.incompatible_version")
    values, notes, brighter = {}, {}, 0.0
    if "white_balance" in operations:
        notes["white_balance"] = note = {"reason": ""}
        try:
            matched, brighter, note["chroma_ev"] = _match_white_balance(sample, photo, sample_ui)
            values.update(matched)
        except ValueError as error:
            note["reason"] = str(error)
    if "exposure" in operations:
        notes["exposure"] = note = {"reason": ""}
        try:
            if version == 1:
                raise ValueError("batch.incompatible_version")
            stops = sample.capture.exposure() - photo.capture.exposure() - brighter
            amount = sample_ui["exposure_amt"] + round(stops * 100)
            if not -300 <= amount <= 300:
                raise ValueError("calibration.ev_range")
            values["exposure_amt"] = amount
        except ValueError as error:
            note["reason"] = str(error)
    return values, notes


def _match_white_balance(sample, photo, sample_ui):
    """让同一块中性灰在两张照片里颜色一样。返回 (色温色调, 灰色因此亮了多少档, 彩色部分的误差)。"""
    if sample.problem or photo.problem:
        raise ValueError(sample.problem or photo.problem)
    (sample_matrix, sample_gains), (matrix, gains) = sample.white_balance, photo.white_balance
    gray = sample_gains[1] / sample_gains  # 样板认为是灰色的东西，在相机里的原始值
    colors = np.array([(1, 1, 1), (.5, 1, 1), (1, .5, 1), (1, 1, .5), (1, .5, .5), (.5, 1, .5), (.5, .5, 1)]) * gray
    before = (colors * sample_gains) @ sample_matrix.T * white_balance_gain(sample_ui["temperature"], sample_ui["tint"])
    after = (colors * gains) @ matrix.T
    if before[0].min() <= 0 or after[0].min() <= 0:
        raise ValueError("calibration.wb_range")
    needed = np.log2(before[0] / after[0])
    red, blue = needed[0] - needed[1], needed[2] - needed[1]
    temperature, tint = round(100 * (red - blue) / 2.7), round(100 * (red + blue) / 1.6)  # white_balance_gain 的反算
    if not (-100 <= temperature <= 100 and -100 <= tint <= 100):
        raise ValueError("calibration.wb_range")
    after = after * white_balance_gain(temperature, tint)
    difference = np.log2(np.maximum(after, 1e-3) / np.maximum(before, 1e-3))
    luminance = np.array([.2126, .7152, .0722])
    return ({"temperature": temperature, "tint": tint}, math.log2(after[0] @ luminance / (before[0] @ luminance)),
            float(np.ptp(difference, axis=1).max()))
