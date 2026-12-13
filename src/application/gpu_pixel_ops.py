"""显卡像素算子：工具在自己的 ToolModule.gpu_pixel 里声明，后端选择、整幅执行、分条和启动自检都只按声明办事。

声明（GpuPixelOp）：
  - capable(settings)：这组参数显卡能不能做；
  - halo(settings, full_size)：分条时上下各多读的行数；
  - memory(settings, size)：工作内存（字节）；
  - prepare(context, settings)：可选，整幅和分条都在逐块执行前调一次，返回值原样交给 run。
    context 有 ops、size（这一步整幅输入的宽高）、key（源图和前面各步的标识），
    input(first, last) 取这一步输入的几行，rows(reserved) 是留出 reserved 字节后一次能取的行数，
    recent(key)、keep(key, value) 跨帧留结果；
  - run(ops, image, settings, bounds, full_size, prepared)：用 GpuImageOps 排出着色器步骤，返回结果图。
    bounds 是这一块在整幅里的 (左, 上, 右, 下)，整幅执行时就是整幅；
  - cases、case_assets：自检用的参数组，以及它们引用的资源（资源类型表）。
实现编号取工具登记里的版本：(工具, 参数版本, 工具 + ".float", 实现版本)。
"""
from __future__ import annotations

from concurrent.futures import CancelledError
from contextlib import ExitStack
from dataclasses import dataclass
from functools import lru_cache
import logging
from typing import Callable

import numpy as np

from ..core.contracts.gpu import GpuArtifact, GpuExecutionError, GpuResident

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GpuPixelOp:
    capable: Callable
    run: Callable
    cases: tuple = ()
    case_assets: Callable | None = None
    halo: Callable = lambda settings, full_size: 0
    memory: Callable = lambda settings, size: size[0] * size[1] * 32
    prepare: Callable | None = None


def implementation(tool_id, module):
    return tool_id, module.parameters.version, tool_id + ".float", module.implementation_version


@lru_cache(maxsize=1)
def declarations():
    """{实现编号: (工具, 工具登记)}，只含声明了显卡像素算子的工具。"""
    from .tool_modules import MODULES
    return {implementation(tool_id, module): (tool_id, module)
            for tool_id, module in MODULES.items() if module.gpu_pixel is not None}


def key(identity):
    """实现编号在 qualification.json 里的写法。"""
    return f"{identity[2]}:{identity[3]}"


def declaration(reference):
    from .tool_modules import MODULES
    module = MODULES.get(reference.tool_id)
    if module is None or module.gpu_pixel is None or implementation(reference.tool_id, module) != (
            reference.tool_id, reference.params_version, reference.implementation_id, reference.implementation_version):
        return None
    return module


def working_memory(graph, steps):
    """各像素算子步骤里最大的工作内存。steps 是 {节点: (输入尺寸, …)}。"""
    from ..core.contracts.tools import ToolReference
    peak = 0
    for node in graph.nodes:
        if node.node_id not in steps or node.node_type != "tool":
            continue
        try:
            module = declaration(ToolReference.from_dict(node.params))
        except (KeyError, TypeError, ValueError):
            continue
        if module is not None:
            settings = module.parameters.normalize(node.params["settings"], module.parameters.version).data
            if settings is not None:
                peak = max(peak, module.gpu_pixel.memory(settings, steps[node.node_id][0]))
    return int(peak)


def updated(source, artifact):
    from .gpu_geometry import GpuGeometry
    return GpuGeometry.updated(source, artifact)


def execute(backend, module, source, settings, cancelled, assets):
    """整幅执行一步像素算子。"""
    from .gpu_image_ops import GpuImageOps
    if source.gpu_image is None:
        raise GpuExecutionError("chain_capability_missing", "GPU pixel operation needs a device image")
    if module.parameters.is_neutral(settings, module.parameters.version):
        return source
    op = module.gpu_pixel
    if not op.capable(settings):
        raise GpuExecutionError("chain_capability_missing", "GPU pixel operation cannot run these settings")
    width, height = source.pixels.shape[1], source.pixels.shape[0]
    ops = GpuImageOps(backend, cancelled, assets)
    prepared = (op.prepare(WholeContext(ops, source.gpu_image, (width, height)), settings)
                if op.prepare is not None else None)
    result = op.run(ops, source.gpu_image, settings, (0, 0, width, height), (width, height), prepared)
    return updated(source, result)


class WholeContext:
    """整幅执行时交给 prepare 的通用入口：这一步的输入整幅都在，按行截取即可。"""

    def __init__(self, ops, image, size):
        self.ops, self.image, self.size = ops, image, size
        self.key = image.resident.identity

    def input(self, first, last):
        return self.ops.view(self.image, (0, first, self.size[0], last))

    def rows(self, reserved=0):
        return self.size[1]

    def recent(self, key):
        return None

    def keep(self, key, value):
        return value


def cpu_reference(module, source, settings, assets, cancelled):
    with ExitStack() as stack:
        kwargs = {}
        if module.uses_thread_limit:
            kwargs["threads"] = 1
        if module.uses_cancellation:
            kwargs["cancelled"] = cancelled
        if module.prepare_execution is not None:
            kwargs["execution_input"] = stack.enter_context(module.prepare_execution(assets)(source, settings, cancelled))
        return module.execute(source, settings, **kwargs)


def qualify(device, compute, cancelled, done=frozenset()):
    """在 47×41 的合成图上逐个跑各算子的 cases，GPU 与 CPU 的显示 8 位结果差不超过 1 才算过。

    返回 {实现编号写法: 是否通过}；done 里的实现已有结论，不再测。出错的算子不在结果里，下次照常自检。"""
    from ..core.photo_engine import RenderSource
    from .gpu_qualification import _Qualification
    pending = {identity: entry for identity, entry in declarations().items() if key(identity) not in done}
    if not pending:
        return {}
    y, x = np.mgrid[:41, :47]
    with compute.borrow(cancelled, priority=2, threads=1):
        pixels = np.stack(((x % 19) / 18, (y % 17) / 16, ((x * 7 + y * 11) % 37) / 36), axis=-1).astype(np.float32)
        pixels[0, :3] = ((0, 0, 0), (2.5, .03, -.1), (.0003, .0008, .004))
        alpha = ((x + y) % 13).astype(np.float32) / 12
        source = RenderSource(pixels, alpha, "linear32", "qualification", False, (47, 41), "linear_srgb")
    backend = _Qualification(device, cancelled)
    carrier = device.upload(pixels, alpha, cancelled)
    artifact = GpuArtifact(GpuResident(carrier, ("gpu", "qualification", "qualification"), identity=("pixel",)),
                           backend, (), "qualification")
    results = {}
    for identity, (_, module) in pending.items():
        try:
            results[key(identity)] = _passes(device, compute, cancelled, module, source, artifact)
        except (CancelledError, InterruptedError):
            raise
        except Exception as reason:
            if device.info()["lost"]:
                raise
            device.trim()
            logger.info("GPU 像素算子自检出错 implementation=%s reason=%s", key(identity), reason)
    return results


def _passes(device, compute, cancelled, module, source, artifact):
    from ..core.photo_engine import display_rgba8
    from .gpu_image_ops import GpuImageOps
    op = module.gpu_pixel
    assets = op.case_assets() if op.case_assets is not None else None
    width, height = source.orig_size
    for settings in op.cases:
        checked = module.parameters.normalize(settings, module.parameters.version).unwrap()
        with compute.borrow(cancelled, priority=2, threads=1):
            expected = display_rgba8(cpu_reference(module, source, checked, assets, cancelled))
        ops = GpuImageOps(artifact.service, cancelled, assets)
        prepared = op.prepare(WholeContext(ops, artifact, (width, height)), checked) if op.prepare is not None else None
        result = op.run(ops, artifact, checked, (0, 0, width, height), (width, height), prepared)
        actual = device.display(result.resident.carrier, width, height, cancelled)
        if actual.shape != expected.shape:
            return False
        with compute.borrow(cancelled, priority=2, threads=1):
            if int(np.abs(actual.astype(np.int16) - expected.astype(np.int16)).max()) > 1:
                return False
    return True
