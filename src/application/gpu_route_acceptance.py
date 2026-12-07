"""AI 工具显卡路线的自动验收：在代码生成的样图上先走 CPU 得到对照，再走显卡，用 GpuToolRoutes.qualify() 比较。"""
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from uuid import uuid4

import numpy as np

from ..core.contracts.execution import CPU_BACKEND_IDENTITY, ExecutionContext, ExecutionTarget, current_execution
from ..core.contracts.gpu import DevicePixels, GpuArtifact, GpuExecutionError, GpuResident
from ..core.contracts.result import ErrorCode
from ..core.execution_memo import current_memo, freeze
from ..core.photo_engine import RenderSource
from .shared_stages import SharedStageStore


def sample(width, height, alpha):
    """渐变、噪声、细线，中间一块亮的椭圆当主体；横竖尺寸由调用方给奇数。
    alpha：mixed 有全透明、半透明和不透明三种区域，zero 全透明，None 不带透明通道。"""
    y, x = np.mgrid[:height, :width].astype(np.float32)
    pixels = np.stack((x / width, y / height, (x + y) / (width + height)), axis=-1) * .7 + .05
    pixels += np.random.default_rng(width * 7919 + height).normal(0, .04, pixels.shape)
    subject = ((x - width / 2) / (width * .3)) ** 2 + ((y - height / 2) / (height * .35)) ** 2 < 1
    pixels[subject] = pixels[subject] * .3 + (.6, .45, .35)
    pixels[(x.astype(int) // 7) % 9 == 0] = .9
    pixels[(y.astype(int) // 11) % 13 == 0] = .02
    mask = None
    if alpha == "zero":
        mask = np.zeros((height, width), np.float32)
    elif alpha == "mixed":
        mask = np.ones((height, width), np.float32)
        mask[:height // 3, :width // 3] = 0
        mask[height // 2:, width // 2:] = np.clip((x[height // 2:, width // 2:] - width // 2) / (width / 2), 0, 1)
    return RenderSource(np.clip(pixels, 0, 1).astype(np.float32), mask, "linear32", "gpu-acceptance", False,
                        (width, height), "srgb-direct", content_identity=("gpu-acceptance", width, height, alpha))


def groups(route, params):
    """[(样图尺寸与透明, 参数, 这组覆盖的场景)]。参数从这一步的参数改出来，模型选择不变，每组都用到这条路线的全部模型。"""
    tool = route.reference.tool_id
    if tool == "denoise":
        from .gpu_denoise import GpuDenoise
        tile = GpuDenoise.tile_spec(route.layouts["denoise_model"])[0]
        settings = {**params, "method": "ai", "strength": 55, "color_strength": 45, "sharpen": 25}
        return [((tile + 33, 151, "mixed"), settings,
                 ("ai", "tiles", "tail", "luma", "chroma", "sharpen", "combined", "alpha", "edge")),
                ((min(203, tile - 1), min(151, tile - 1), None), settings, ("small",))]
    if tool == "bg_remove":
        settings = {**params, "mode": "ai", "edge_radius": max(2, params["edge_radius"])}
        return [((241, 181, "mixed"), {**settings, "bg_type": "transparent"}, ("ai", "edge", "transparent", "alpha")),
                ((241, 181, "mixed"), {**settings, "bg_type": "white"}, ("white",)),
                ((241, 181, "mixed"), {**settings, "bg_type": "black"}, ("black",))]
    if tool == "id_photo":
        from ..core.tools.id_photo import LAYOUT_SHEET, LAYOUT_SINGLE
        settings = {**params, "ai_matting": True, "background": params["background"] or [255, 255, 255],
                    "crop_rect": [.3, .08, .7, .92]}
        return [((241, 301, "mixed"), {**settings, "layout": LAYOUT_SINGLE}, ("ai", "crop", "single", "alpha", "background")),
                ((241, 301, "mixed"), {**settings, "layout": LAYOUT_SHEET}, ("sheet",))]
    step = min(model.tile - 2 * model.overlap for model in route.models.values())
    tiles = step + 17, 97, "mixed"
    common = ("tiles", "alpha", "transparent", "layout", "chain", *route.models)
    if "super_resolution" not in route.models:
        return [(tiles, params, common), ((61, 47, "zero"), params, ("all_transparent",))]
    # 2 倍、4 倍、4K 用同一张样图：CPU 对照里放大之前的几步只算一遍（见 _Memo）
    return [(tiles, {**params, "target": "2x", "fit": "contain"}, (*common, "2x", "contain")),
            (tiles, {**params, "target": "4x", "fit": "cover"}, ("4x",)),
            (tiles, {**params, "target": "4k", "fit": "cover"}, ("4k", "cover")),
            (tiles, {**params, "target": "4k", "fit": "pad"}, ("pad",)),
            ((61, 47, "zero"), {**params, "target": "2x"}, ("all_transparent",))]


_TARGET = ExecutionTarget(None, None, None, None, None, None, white_point=None, gamut=None, alpha_mode=None,
                          input_adapter="legacy", output_adapter="legacy")


@contextmanager
def _cpu(cancelled):
    """CPU 执行上下文：其中创建和运行的推理会话都走 CPU。"""
    token = current_execution.set(ExecutionContext(uuid4().hex, (), "", _TARGET, (), 0, *CPU_BACKEND_IDENTITY, 0,
                                                   2, "operator", cancelled, "gpu_acceptance"))
    try:
        yield
    finally:
        current_execution.reset(token)


class _Memo:
    """CPU 对照的中间结果，按样图分开存：几组参数用同一张样图时，模型只跑一遍。"""

    def __init__(self):
        self.values, self.input_identity, self.domain = {}, (), None

    def memo(self, name, key, load):
        entry = SharedStageStore.key("memo:" + name, (self.input_identity, self.domain, key))
        if entry not in self.values:
            self.values[entry] = freeze(load())
        return self.values[entry]


def _reference(backend, executor, source, settings, cancelled, scope=None):
    """CPU 对照。"""
    scope = scope or _Memo()
    scope.input_identity = source.content_identity
    token = current_memo.set(scope)
    try:
        with _cpu(cancelled), backend.compute.borrow(cancelled, priority=2, threads=1, expand=True) as lease:
            result = executor.execute(source, settings, {"is_cancelled": cancelled, "threads": lease.threads, "node_id": ""})
    finally:
        current_memo.reset(token)
    if not result.success:
        if result.error.code == ErrorCode.CANCELLED:
            raise CancelledError()
        raise ValueError(result.error.message_key)
    return replace(result.data, content_identity=source.content_identity)


def _upload(backend, source, cancelled):
    height, width = source.pixels.shape[:2]
    packed = np.empty((height, width, 4), np.float32)
    packed[..., :3] = source.pixels
    packed[..., 3] = 1 if source.alpha is None else source.alpha
    identity = backend.snapshot().identity
    with backend.borrow(cancelled, priority=2):
        device = backend._device
        if device is None or backend.snapshot().identity != identity:
            raise GpuExecutionError("device_changed", "GPU selection changed")
        carrier = backend._native_call(lambda: device.upload_packed(packed, cancelled))
    artifact = GpuArtifact(GpuResident(carrier, identity, identity=source.content_identity), backend, (), source.source_path)
    return replace(source, pixels=DevicePixels((height, width, 3)),
                   alpha=None if source.alpha is None else DevicePixels((height, width)),
                   gpu_image=artifact, backend_identity=identity)


def accept(routes, route, params, cancelled):
    """逐组先走 CPU 得到对照，再逐个场景走显卡比较；有一项不一致就停。返回验收记录。"""
    backend = routes.backend
    plan = groups(route, params)
    missing = route.required - {case for _, _, cases in plan for case in cases}
    if missing:
        raise ValueError("GPU 工具验收缺少场景：" + ",".join(sorted(missing)))
    started, cpu, gpu, worst = perf_counter(), 0.0, 0.0, 0
    memory = sum(Path(path).stat().st_size for path in route.resources.values()) * 4
    scope, uploads = _Memo(), {}
    session_timer = []
    previous_timer = getattr(backend._local, "session_timer", None)
    backend._local.session_timer = session_timer
    with _cpu(cancelled):
        executor = route.definition.create_executor(route.resources)
    try:
        with backend.compute.request_context(cancelled, priority=2), backend.resources.working_memory(memory, cancelled):
            for size, settings, cases in plan:
                checked = route.definition.parameters.normalize(settings, route.reference.params_version)
                if not checked.success:
                    raise ValueError("GPU 工具验收参数无效")
                source = sample(*size)
                begin = perf_counter()
                expected = _reference(backend, executor, source, checked.data, cancelled, scope)
                cpu += perf_counter() - begin
                if size not in uploads:
                    uploads[size] = _upload(backend, source, cancelled)
                gpu_source = uploads[size]
                begin = perf_counter()
                outcome = routes.qualify(route.identity, gpu_source, checked.data, expected, cases, cancelled)
                gpu += perf_counter() - begin
                worst = max(worst, outcome["max_lsb"])
                if not outcome["passed"]:
                    return {"passed": False, "case": outcome["case"], "max_lsb": outcome["max_lsb"],
                            "share": outcome["share"]}
    finally:
        backend._local.session_timer = previous_timer
        executor.close()
    session_s = sum(session_timer)
    return {"passed": route.capable, "max_lsb": worst, "cpu_ms": round(cpu * 1000),
            "gpu_ms": round(max(0.0, gpu - session_s) * 1000), "session_ms": round(session_s * 1000),
            "seconds": round(perf_counter() - started, 1)}
