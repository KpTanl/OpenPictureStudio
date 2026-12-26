"""插件效果：一次插件运行把每个像素改了多少倍。

插件算得慢，拖滑块时画面不能等它。每次真正运行之后记下效果，拖动期间把它乘到新画面上（工具 plugin_effect），
松手后再换成真结果。这一步只出现在拖动时的预览里，不进草稿、历史、项目和导出。
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, replace
import json
from threading import Lock
import uuid
from weakref import WeakValueDictionary

import numpy as np

from ..core.contracts.image_plugins import EFFECT_TOOL
from ..core.contracts.tools import ToolReference
from ..core.tools.catalog import ParameterContract, ParameterField
from ..core.workflow.executor import input_fingerprint
from .gpu_pixel_ops import GpuPixelOp

EFFECT_PARAMETERS = ParameterContract((ParameterField("effect", str, ""),), neutral=lambda params: not params["effect"])
EFFECT_REFERENCE = ToolReference(EFFECT_TOOL, 1, EFFECT_TOOL + ".float", "1")
EFFECT_SIDE = 2048  # 效果留这么大就够；画面更大时放大使用
KEPT = 3            # 留最近几个插件步骤的效果
FLOOR = 1e-3        # 很暗的像素除不出可靠的倍数，两边各垫一点
_live = WeakValueDictionary()  # 编号 → 效果；用着它的人（PluginEffects、正在画的一帧）放手就没了


@dataclass(frozen=True, eq=False)
class PluginEffect:
    ratio: np.ndarray  # H×W×3
    params: str
    upstream: str
    seconds: float     # 那次运行插件用的时间
    pixels: int        # 那次运行的像素数
    id: str

    def __post_init__(self):
        self.ratio.setflags(write=False)
        _live[self.id] = self

    def sized(self, size):
        if self.ratio.shape[1::-1] == tuple(size):
            return self.ratio
        import cv2
        return cv2.resize(self.ratio, tuple(size), interpolation=cv2.INTER_LINEAR)


def effect_key(source_path, geometry, reference):
    """照片、之前的裁剪和旋转、插件版本：这些变了，像素就对不上了。"""
    return source_path, input_fingerprint(geometry), reference


def effect_params(settings):
    return json.dumps(settings, sort_keys=True)


def _smaller(pixels):
    import cv2
    height, width = pixels.shape[:2]
    scale = EFFECT_SIDE / max(height, width)
    if scale >= 1:
        return pixels
    return cv2.resize(pixels, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA)


class PluginEffects:
    """每个插件步骤最近一次的效果。"""

    def __init__(self):
        self._latest, self._lock = OrderedDict(), Lock()

    def record(self, key, before, after, settings, upstream, seconds):
        """before、after 是内存里连续的 H×W×3。"""
        import cv2
        floor = (FLOOR,) * 4
        ratio = cv2.divide(cv2.add(_smaller(after), floor), cv2.add(np.maximum(_smaller(before), 0), floor))
        effect = PluginEffect(ratio, effect_params(settings), upstream, seconds, before.shape[0] * before.shape[1],
                              uuid.uuid4().hex)
        with self._lock:
            self._latest[key] = effect
            self._latest.move_to_end(key)
            while len(self._latest) > KEPT:
                self._latest.popitem(last=False)

    def latest(self, key):
        with self._lock:
            return self._latest.get(key)


def execute(source, params):
    if not params["effect"]:
        return source
    return replace(source, pixels=source.pixels * _live[params["effect"]].sized(source.pixels.shape[1::-1]),
                   patches=(), patch_base_identity=())


def _packed(ratio):
    import cv2
    result = np.ones((*ratio.shape[:2], 4), np.float32)
    cv2.mixChannels([ratio], [result], [0, 0, 1, 1, 2, 2])
    return result


def _run(ops, image, settings, bounds, full_size, prepared):
    """与 CPU 同样是逐像素相乘（beauty.wgsl 的 6 号）；效果在显卡上留一份，每帧不用重传。"""
    effect = _live[settings["effect"]]
    ratio = ops.backend.table(ops.artifact(image), "plugin.effect", (effect.id, tuple(full_size)),
                              lambda: _packed(effect.sized(full_size)), ops.cancelled)
    if tuple(bounds) != (0, 0, *full_size):
        ratio = ops.view(ratio, bounds)
    return ops.stage(image, 6, auxiliary=ratio)


def _sample():
    """自检用的效果：倍数从 0 到 2.5，处处不同。"""
    y, x = np.mgrid[:41, :47].astype(np.float32)
    return PluginEffect(np.stack((x / 46, y / 40, (x + y) / 86), axis=-1) * np.float32(2.5), "", "", 0, 47 * 41, "sample")


_SAMPLE = _sample()
EFFECT = GpuPixelOp(capable=lambda settings: not settings["effect"] or settings["effect"] in _live, run=_run,
                    cases=({"effect": _SAMPLE.id},))
