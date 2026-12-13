from __future__ import annotations

from collections import OrderedDict, deque
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from itertools import count
from threading import Condition, Thread, get_ident, local
from time import monotonic, perf_counter
import logging
import os
from weakref import WeakSet, WeakValueDictionary

from ..core.contracts.execution import CPU_BACKEND_IDENTITY, current_execution
from ..core.contracts.gpu import GpuArtifact, GpuResident, GpuExecutionError, cpu_recovery, display_target
from .image_compute_settings import ImageComputeSettings, MIB
from .image_resources import queue_order

logger = logging.getLogger(__name__)


STABLE_STAGES = ("face.", "color.face.", "color.weight", "color.mask.", "color.brush.", "color.asset.",
                 "color.field.base", "beauty.field.", "shape.mask", "lasso.mask")
# 帧内结果按槽位保留时单份字节上限的下限（100 万像素）；显存缓存额度够大时上限更高，见 retain
RETAINED_BYTES = 16 * 1024 ** 2
# 记住最近多少个蒙版槽位上一帧的定义
MASK_SEEN = 64


def _frame_bound(value):
    if type(value) is tuple:
        return bool(value) and value[0] == "gpu.frame" or any(_frame_bound(item) for item in value)
    return False


@dataclass(eq=False)
class _Frame:
    identity: tuple
    device: object
    budget: int
    cancelled: object
    priority: object
    family: tuple = None
    selection_reason: str = ""
    results: WeakValueDictionary = field(default_factory=WeakValueDictionary)
    stable: list = field(default_factory=list)
    masks: dict = field(default_factory=dict)
    # 只在这一帧里用的中间结果，帧结束就放掉，例如分条时的滤波系数、美颜结果、旋转前的行块
    scratch: dict = field(default_factory=dict)


class _Selection(tuple):
    """准入结果：对外保持 (身份, 原因) 二元组，同时附带帧入口回收显存所需的估算。"""

    def __new__(cls, identity, reason, *, peak=0, models=0, one_model=0, keep=frozenset()):
        result = super().__new__(cls, (identity, reason))
        result.peak = peak
        result.models = models
        result.one_model = one_model
        result.keep = frozenset(keep)
        return result


@dataclass(frozen=True)
class _MaskRows:
    """分条时一个蒙版的整幅权重，每 4 个像素存成一组，以及已经写好的行段。
    key：按槽位存时生成它的蒙版定义，同一槽位换了定义就换一张。"""
    carrier: object
    rows: tuple = ()
    key: tuple = None


def _merged(rows, span):
    result = []
    for first, last in sorted((*rows, span)):
        if result and first <= result[-1][1]:
            result[-1] = result[-1][0], max(result[-1][1], last)
        else:
            result.append((first, last))
    return tuple(result)


@dataclass(frozen=True)
class _Checkpoint:
    carrier: object
    key: tuple
    output: object
    # 按槽位保留的帧内结果（retain），区别于整个节点的结果（keep）：显存吃紧时先放掉它们
    partial: bool = False

    @property
    def carriers(self):
        image = getattr(self.output, "gpu_image", None)
        return (self.carrier, *(patch.artifact.resident.carrier for patch in (image.patches if image is not None else ())))


class _ResidentCache(OrderedDict):
    """显存里保留的结果。渲染线程持占用标记读写它；界面换图、预算判定、改设置的线程不持
    占用标记、只持后端的状态锁也会删它。所以每个操作都在同一把状态锁（lock，可重入）里完成，
    跨多步的读写由调用处用 lock 包住。不另设一把锁：删除条目时可能触发要取状态锁的析构。"""

    def __init__(self, lock):
        super().__init__()
        self.allocations = {}
        self.nbytes = 0
        self.lock = lock

    def __setitem__(self, key, value):
        with self.lock:
            self.pop(key, None)
            for carrier in getattr(value, "carriers", (value.carrier,)):
                allocation = carrier.allocation_id
                size, users = self.allocations.get(allocation, (carrier.nbytes, 0))
                self.allocations[allocation] = size, users + 1
                if not users:
                    self.nbytes += size
            super().__setitem__(key, value)

    def pop(self, key, default=None):
        with self.lock:
            value = super().pop(key, default)
            if value is not default:
                for carrier in getattr(value, "carriers", (value.carrier,)):
                    allocation = carrier.allocation_id
                    size, users = self.allocations[allocation]
                    if users == 1:
                        del self.allocations[allocation]
                        self.nbytes -= size
                    else:
                        self.allocations[allocation] = size, users - 1
            return value

    def clear(self):
        with self.lock:
            super().clear()
            self.allocations.clear()
            self.nbytes = 0

    def recent(self, key, match=None):
        """取一份并标为最近使用；给了 match 时只认保存键相同的那份。没有则为 None。"""
        with self.lock:
            value = self.get(key)
            if value is None or match is not None and value.key != match:
                return None
            self.move_to_end(key)
            return value


@dataclass(frozen=True)
class GpuStatus:
    state: str = "idle"
    tier: str = "C"
    name: str = ""
    backend: str = "CPU"
    device: str = ""
    reason: str = "not_probed"
    revision: str = ""
    generation: int = 0
    budget_bytes: int = 0
    allocated_bytes: int = 0
    cache_bytes: int = 0
    uploaded_bytes: int = 0
    readback_bytes: int = 0
    submissions: int = 0
    cpu_ms: float = 0.0
    gpu_ms: float = 0.0

    @property
    def identity(self):
        return ("gpu", self.revision, self.device + ":" + str(self.generation)) if self.state == "ready" else CPU_BACKEND_IDENTITY


class GpuBackend:
    def __init__(self, compute, resources, *, stages, settings=None, profile_provider=None):
        self.compute, self.resources = compute, resources
        self._stages = stages
        self.settings = settings or ImageComputeSettings()
        self._profile_provider = profile_provider
        self._condition = Condition()
        self._status = GpuStatus()
        self._device = None
        self._worker = None
        self._tasks = deque()
        self._closed = False
        self._generation = 0
        self._busy = False
        self._holder = None
        self._local = local()
        self._serial = count(1)
        self._waiting = {}
        self._cache = _ResidentCache(self._condition)
        # 分条时按槽位保留的蒙版上一帧的定义，用来看定义是否已经不变，见 mask_settled
        self._mask_seen = OrderedDict()
        self._failed = OrderedDict()
        self._window = ()
        self._window_generation = 0
        self._scratch_holds = []
        self._scratch_bytes = 0
        self._model_bytes = 0
        # 量到的模型会话显存，存在 gpu/tool_routes.json，跟着自检的键（显卡、驱动、版本）走
        self._footprints, self._qualification_key = {}, None
        self._card = None
        # 每个执行段上一次的准入估算峰值；某段要的显存变多时这一帧少留闲置缓冲，见 _idle_limit
        self._stage_peaks, self._growing = {}, False
        self._device_models = WeakSet()
        self._face_qualifications = {}
        self._profile = None
        self._session_lost = False
        self._geometry_ready = False
        self._color_ready = False
        self._source_ready = frozenset()
        self._source_reasons = ()
        self._blocks_ready = False
        self._denoise_ready = False
        self._denoise_mismatch = False
        # 通过自检的像素算子实现，以及这次自检测出与 CPU 不一致、改走 CPU 的工具
        self._pixel_ready, self._pixel_mismatch = frozenset(), ()
        # 滤镜的 LUT：按摘要和后端留在显卡上，不属于哪张照片，换照片不清；最多留 4 张，最久没用的先丢
        self._luts = _ResidentCache(self._condition)
        self._implementations = frozenset((("source", "1"), ("export", "1")))
        from .gpu_tool_routes import GpuToolRoutes
        self.routes = GpuToolRoutes(self)

    def _submit(self, operation, *args):
        with self._condition:
            if self._closed:
                return
            self._tasks.append((operation, args))
            if self._worker is None:
                self._worker = Thread(target=self._manage, name="ops-gpu", daemon=True)
                self._worker.start()
            self._condition.notify_all()

    def _manage(self):
        try:
            while True:
                with self._condition:
                    self._condition.wait_for(lambda: self._closed or self._tasks)
                    if self._closed:
                        return
                    operation, args = self._tasks.popleft()
                try:
                    operation(*args)
                except CancelledError:
                    pass
                except Exception:
                    logger.exception("GPU 后台任务失败")
        finally:
            self._retire()

    def tool_capable(self, implementation, settings):
        from .gpu_pixel_ops import declarations
        pixel = declarations().get(implementation)
        if pixel is not None:
            return implementation in self._pixel_ready and pixel[1].gpu_pixel.capable(settings)
        if implementation[0] == "color_adjust":
            from .gpu_color import capable
            return self._color_ready and capable(implementation, settings)
        from .gpu_geometry import capable
        return self._geometry_ready and capable(implementation, settings)

    def execute_tool(self, reference, source, settings, upstream_identity, cancelled, assets=None, context=None):
        from .gpu_strips import is_strip
        if is_strip(source):
            return source.gpu_image.service.extend(source, reference, settings, assets, cancelled, context)
        if self.routes.supported(reference):
            return self.routes.execute(reference, source, settings, context, cancelled)
        from .gpu_pixel_ops import declaration, execute
        module = declaration(reference)
        if module is not None:
            return execute(self, module, source, settings, cancelled, assets)
        if reference.tool_id == "color_adjust":
            from .gpu_color import GpuColor
            return GpuColor(self, assets).execute(reference, source, settings, upstream_identity, cancelled)
        from .gpu_geometry import GpuGeometry
        return GpuGeometry(self).execute(reference, source, settings, upstream_identity, cancelled)

    def resize(self, source, size, box, cancelled):
        from .gpu_geometry import GpuGeometry
        return GpuGeometry(self).resize(source, size, (source.gpu_image.resident.identity, size, box), cancelled, box)

    def face_capable(self, identity):
        required = {"single", "small", "multiple", "edge", "alpha", "crop", "rotation", "no_face"}
        with self._condition:
            return identity[-1] == self._status.identity and required <= self._face_qualifications.get(identity,set())

    def record_face_qualification(self, identity, case, passed):
        with self._condition:
            if identity[-1] != self._status.identity:
                raise GpuExecutionError("device_changed", "Face qualification belongs to another device")
            if passed:
                self._face_qualifications.setdefault(identity,set()).add(case)
            else:
                self._face_qualifications.pop(identity,None)
                self.routes.invalidate(identity)

    def capabilities(self):
        with self._condition:
            info = self._device.info() if self._device is not None else {}
            return {"backend_identity":self._status.identity,"geometry":self._geometry_ready,
                "source_inputs": tuple(sorted(self._source_ready)), "source_reasons": self._source_reasons,
                "source_blocks": self._blocks_ready, "denoise": self._denoise_ready,
                "denoise_mismatch": self._denoise_mismatch,
                "pixel_ops": tuple(sorted(identity[0] for identity in self._pixel_ready)),
                "pixel_mismatch": self._pixel_mismatch,
                "color":self._color_ready,"face_analysis":tuple(identity for identity in self._face_qualifications
                    if self.face_capable(identity)), "tools": self.routes.pending(), "driver": info.get("driver", ""),
                "kernels": {key: info.get(key) for key in ("shader_compiler", "compiler_reason", "kernel_compilation_ms",
                    "kernel_first_submission_ms", "fxc_compilation_ms")}}

    def reset_models(self):
        with self._condition:
            if self._closed:
                return
            self._generation += 1
            self._face_qualifications.clear()
            self.routes.invalidate()
            self._cache.clear()
            self._failed.clear()
            self._status = GpuStatus(generation=self._generation)
            self._condition.notify_all()
        self._submit(self._restart)

    def configure(self, settings):
        with self._condition:
            if self._closed or settings == self.settings:
                return
            previous, self.settings = self.settings, settings
            self._generation += 1
            self._cache.clear()
            self._failed.clear()
            if self._device is None and not self._session_lost:
                self._status = GpuStatus(generation=self._generation)
            self._condition.notify_all()
        if settings.engine == "cpu":
            self._submit(self._retire)
        elif previous.engine == "cpu":
            self._submit(self._restart)
        else:
            self.start()
        self._submit(self._apply_limits, self._generation)

    def _apply_limits(self, generation):
        cancelled = lambda: self._closed or generation != self._generation
        with self.borrow(cancelled):
            if self._device is not None:
                budget = self._budget(self._device.info())
                self._trim(budget)
                self._device.configure(budget, self._idle_limit(budget))
                if self.settings.cache == "off":
                    self._device.trim()
                    self._release_scratch()

    def _restart(self):
        self._retire()
        self.start()

    def _retire(self):
        with self._condition:
            while self._busy:
                self._condition.wait(0.05)
            device, self._device = self._device, None
            card, self._card = self._card, None
            self._geometry_ready = False
            self._color_ready = False
            self._source_ready = frozenset()
            self._source_reasons = ()
            self._blocks_ready = False
            self._denoise_ready = False
            self._pixel_ready = frozenset()
            self._face_qualifications.clear()
            self._cache.clear()
            self._luts.clear()
            self._stage_peaks.clear()
            self._growing = False
            if self._closed:
                state, reason = "disabled", "closed"
            elif self.settings.engine == "cpu":
                state, reason = "disabled", "cpu_selected"
            elif self._session_lost:
                state, reason = "lost", "device_lost"
            else:
                state, reason = "idle", "not_probed"
            self._status = GpuStatus(state=state, reason=reason, generation=self._generation)
        self.routes.clear()
        if card is not None:
            card.close()
        if device is not None:
            for model in tuple(self._device_models):
                model.close()
            device.close()
        self._release_scratch()

    def start(self):
        with self._condition:
            if self._closed or self._session_lost or self.settings.engine == "cpu" or self._status.state in ("probing", "ready", "lost", "unavailable"):
                return
            self._status = GpuStatus(state="probing", reason="probing", generation=self._generation)
            generation = self._generation
        self._submit(self._probe, generation)

    def _probe(self, generation):
        device = None
        cancelled = lambda: self._closed or generation != self._generation
        try:
            if cancelled():
                raise CancelledError()
            import ops_accel
            from .system_profile import detect_profile
            profile = self._profile_provider() if self._profile_provider is not None else detect_profile()
            self._profile = profile
            adapters = [item for item in ops_accel.gpu_adapters() if item["hardware"]]
            for item in adapters:
                known = next((adapter for adapter in profile.adapters if adapter.luid == item["luid"]), None)
                item["dedicated_bytes"] = max(item["dedicated_bytes"], known.dedicated_bytes if known else 0)
            adapters.sort(key=lambda item: (item["kind"] == "DiscreteGpu", item["dedicated_bytes"]), reverse=True)
            if not adapters:
                raise GpuExecutionError("no_adapter", "No hardware D3D12 adapter")
            candidate = adapters[0]
            available = candidate["process_budget"] or candidate["dedicated_bytes"]
            if not available:
                raise GpuExecutionError("budget_unavailable", "GPU process budget is unavailable")
            # 跟着这张卡走：独显按显存的 4/5，核显按内存设置的 3/4；实际还受系统给本进程的显存预算限制
            if candidate["kind"] == "IntegratedGpu":
                limit = min(profile.memory_bytes // 4, self.resources.policy.memory_bytes) * 3 // 4
            else:
                limit = (candidate["dedicated_bytes"] or available) * 4 // 5
            budget = min(limit, int(available * 0.75))
            with self.borrow(cancelled, priority=2), self.host_memory(384 * MIB, cancelled):
                device = ops_accel.GpuDevice(candidate["index"], candidate["luid"], generation, budget)
                if cancelled():
                    raise CancelledError()
                from .gpu_qualification import qualification_key, stored_qualification, store_qualification, stored_footprints
                key = qualification_key(candidate, device.info().get("shader_compiler", "fxc"))
                stored = stored_qualification(key)
                footprints = stored_footprints(key)
                from .gpu_pixel_ops import declarations, key as pixel_key, qualify as qualify_pixel
                if stored is not None:
                    qualification, source_ready, denoise_ready, pixel_ops = stored
                    tested = qualify_pixel(device, self.compute, cancelled, frozenset(pixel_ops))
                    pixel_ops = {**pixel_ops, **tested}
                    if tested and all(pixel_key(identity) in pixel_ops for identity in declarations()):
                        store_qualification(key, qualification, source_ready, denoise_ready, pixel_ops)
                    geometry_ready = color_ready = blocks_ready = True
                    geometry_reason = color_reason = blocks_reason = ""
                    denoise_reason = "" if denoise_ready else "stored_mismatch"
                    source_reasons = ()
                    logger.info("GPU 自检沿用上次的结果 driver=%s", candidate["driver"])
                else:
                    qualification = device.qualify(min(8, self.compute.snapshot().thread_capacity),
                        lambda: self.compute.borrow(cancelled,
                            priority=2, threads=min(8, self.compute.snapshot().thread_capacity)))
                    geometry_ready, geometry_reason = False, "device_qualification"
                    color_ready, color_reason = False, "device_qualification"
                    source_ready, source_reasons = frozenset(), ()
                    blocks_ready, blocks_reason = False, "device_qualification"
                    denoise_ready, denoise_reason = False, "device_qualification"
                    pixel_ops = tested = {}
                    if qualification["max_lsb"] <= 1:
                        from .gpu_qualification import qualify_geometry, qualify_color, qualify_denoise
                        geometry_ready, geometry_reason = self._qualify_tool(device,qualify_geometry,cancelled)
                        color_ready, color_reason = self._qualify_tool(device,qualify_color,cancelled)
                        from .gpu_source_input import qualify_source
                        source_ready, source_reasons = qualify_source(device, self.compute, cancelled)
                        from .gpu_source_input import qualify_blocks
                        blocks_ready, blocks_reason = self._qualify_tool(device, qualify_blocks, cancelled)
                        denoise_ready, denoise_reason = self._qualify_tool(device, qualify_denoise, cancelled)
                        pixel_ops = tested = qualify_pixel(device, self.compute, cancelled)
                    # 只存全部通过的结果：有一项没过时下次照常自检。降噪、像素算子与 CPU 不一致也存下，以后不再测
                    if (qualification["max_lsb"] <= 1 and geometry_ready and color_ready and blocks_ready
                            and not source_reasons and (denoise_ready or denoise_reason.startswith("denoise_numeric"))
                            and all(pixel_key(identity) in pixel_ops for identity in declarations())):
                        store_qualification(key, qualification, source_ready, denoise_ready, pixel_ops)
            if not qualification["max_lsb"] <= 1:
                raise GpuExecutionError("self_check", "GPU qualification did not pass")
            device.trim()
            with self._condition:
                if self._closed or generation != self._generation or self.settings.engine == "cpu":
                    raise CancelledError()
                self._device = device
                self._footprints, self._qualification_key = footprints, key
                self._geometry_ready = geometry_ready
                self._color_ready = color_ready
                self._source_ready, self._source_reasons = source_ready, source_reasons
                self._blocks_ready = blocks_ready
                self._denoise_ready = denoise_ready
                self._denoise_mismatch = stored is None and denoise_reason.startswith("denoise_numeric")
                self._pixel_ready = frozenset(identity for identity in declarations() if pixel_ops.get(pixel_key(identity)))
                self._pixel_mismatch = tuple(sorted(identity[0] for identity in declarations()
                                                    if tested.get(pixel_key(identity)) is False))
                info = device.info()
                compiler = info.get("shader_compiler", "fxc")
                self._status = GpuStatus("ready", "A" if candidate["kind"] == "DiscreteGpu" else "B",
                    candidate["name"], "D3D12 / "+compiler, candidate["luid"], "", ops_accel.GPU_REVISION+":"+compiler,
                    generation, limit, cpu_ms=qualification["cpu_ms"], gpu_ms=qualification["gpu_ms"])
                device = None
                self._condition.notify_all()
                logger.info("GPU 几何资格 ready=%s reason=%s", geometry_ready, geometry_reason)
                logger.info("GPU 调色资格 ready=%s reason=%s", color_ready, color_reason)
                logger.info("GPU 源输入资格 ready=%s reasons=%s", tuple(sorted(source_ready)), source_reasons)
                logger.info("GPU 源分块资格 ready=%s reason=%s", blocks_ready, blocks_reason)
                logger.info("GPU 降噪资格 ready=%s reason=%s", denoise_ready, denoise_reason)
                logger.info("GPU 像素算子资格 %s", pixel_ops)
                logger.info("GPU 内核 compiler=%s compile_ms=%s first_submission_ms=%s fxc_ms=%s reason=%s",
                    compiler, info.get("kernel_compilation_ms"), info.get("kernel_first_submission_ms"),
                    info.get("fxc_compilation_ms"), info.get("compiler_reason"))
            # 整卡显存计数器打开要几百毫秒，放在设备就绪之后；打开前闲置缓冲按读不到整卡占用处理
            from .system_profile import AdapterMemoryCounter
            card = AdapterMemoryCounter.open(candidate["luid"]) if candidate["kind"] == "DiscreteGpu" else None
            with self._condition:
                if generation == self._generation and not self._closed:
                    self._card, card = card, self._card
            if card is not None:
                card.close()
        except Exception as reason:
            with self._condition:
                if generation == self._generation and not self._closed:
                    code = reason.code if isinstance(reason, GpuExecutionError) else str(reason.args[0]) if reason.args else "unavailable"
                    self._session_lost = code == "device_lost"
                    self._status = GpuStatus(state="idle" if isinstance(reason, MemoryError) else
                        "lost" if self._session_lost else "unavailable", reason=code, generation=generation)
            logger.info("GPU 探测结束 reason=%s", reason)
        finally:
            if device is not None:
                device.close()

    def _qualify_tool(self, device, qualify, cancelled):
        try:
            return qualify(device,self.compute,cancelled)
        except (CancelledError,InterruptedError):
            raise CancelledError() from None
        except Exception as reason:
            if device.info()["lost"]:
                raise
            device.trim()
            return False,str(reason)

    def snapshot(self):
        with self._condition:
            status, device = self._status, self._device
            if device is None:
                return status
            info = device.info()
            if info["lost"]:
                self._lost()
                status = self._status
            return replace(status, allocated_bytes=info["allocated_bytes"] + self._model_bytes,
                cache_bytes=self._cache.nbytes + self._luts.nbytes,
                uploaded_bytes=info["uploaded_bytes"], readback_bytes=info["readback_bytes"],
                submissions=info["completed_event"], budget_bytes=self._budget(info))

    @staticmethod
    def _path(path):
        try:
            stat = os.stat(path)
            return os.path.normcase(os.path.abspath(path)), stat.st_mtime_ns, stat.st_size
        except OSError:
            return path, 0, 0

    def family(self, path, workflow, spec):
        return self._path(path), workflow, spec.max_dimension, self._generation

    def hint(self, path, workflow, spec):
        if cpu_recovery.get() is not None or self.settings.engine == "cpu":
            return CPU_BACKEND_IDENTITY
        self.start()
        with self._condition:
            family = self.family(path, workflow.workflow_hash(), spec)
            return self._status.identity if self._failed_reason(family) is None else CPU_BACKEND_IDENTITY

    def _strips(self, source, graph, order, spec, reason, allowed):
        from .gpu_strips import capable
        if allowed and capable(source, graph, order, spec):
            return self._status.identity, "gpu_strips"
        return CPU_BACKEND_IDENTITY, reason

    def select(self, source, graph, target, requirements, order=None, *, workflow_identity=None, strips=True):
        self.start()
        spec = display_target.get()
        with self._condition:
            status = self._status
            if cpu_recovery.get() is not None:
                return CPU_BACKEND_IDENTITY, "cpu_recovery"
            if self.settings.engine == "cpu" or status.state != "ready":
                return CPU_BACKEND_IDENTITY, "cpu_selected" if self.settings.engine == "cpu" else status.reason
            if spec is None:
                return CPU_BACKEND_IDENTITY, "output_adapter_missing"
            if source.is_proxy and any(item.implementation[0] in ("ai_enhance", "id_photo")
                    or item.implementation[0] == "bg_remove" and any(dep[:2] == ("model", "model") for dep in item.dependencies)
                    for item in requirements):
                return CPU_BACKEND_IDENTITY, "model_requires_full_input"
            if not source.content_identity:
                return CPU_BACKEND_IDENTITY, "content_identity_missing"
            from .gpu_geometry import IMPLEMENTATIONS, target_plan
            from .gpu_color import (IMPLEMENTATIONS as COLOR_IMPLEMENTATIONS, DEVICE_BLOCK_BYTES,
                                    workflow_cost, working_memory)
            registered = (self._implementations | (IMPLEMENTATIONS if self._geometry_ready else frozenset())
                          | (COLOR_IMPLEMENTATIONS if self._color_ready else frozenset()) | self._pixel_ready)
            if (source.patches or any("gpu" not in item.engines or not (
                    item.implementation in registered and all(dependency == ("input", item.implementation[2]) for dependency in item.dependencies)
                    or self.routes.supports(item.implementation, item.dependencies))
                    for item in requirements)):
                return CPU_BACKEND_IDENTITY, "stage_capability_missing"
            if (target.colorspace != "linear_srgb" or target.dtype != "float32" or target.white_point != "D65"
                    or target.gamut != "srgb" or target.alpha_mode != "straight"):
                return CPU_BACKEND_IDENTITY, "target_format_missing"
            family = self.family(source.source_path, workflow_identity or graph.workflow_hash(), spec)
            failure = self._failed_reason(family)
            if failure is not None:
                return CPU_BACKEND_IDENTITY, failure
            width, height = target.size
            try:
                steps = {}
                output_size, largest = target_plan(source, graph, order, steps)
                color_cost = workflow_cost(graph,largest)
            except ValueError:
                return self._strips(source, graph, order, spec, "target_limit", strips)
            final_w, final_h = output_size
            out_w, out_h = spec.size_for(final_w, final_h)
            from ..core.contracts.gpu import ImageOutputSpec
            formal = isinstance(spec, ImageOutputSpec)
            if formal:
                largest = max(largest, out_w*out_h, out_w*final_h)
            pixels = width * height
            from .gpu_pixel_ops import working_memory as pixel_memory
            peak = max(pixels * 32, largest * (96 if formal else 64), working_memory(graph, steps), pixel_memory(graph, steps))
            peak += out_w * out_h * (32 if formal else 8)
            tool_peak, tool_cost, models, one_model, keep = self.routes.estimate(requirements, graph, steps)
            # wgpu 建资源前要求预算里还容得下一整块（128 MiB）：最后一块可能只用上一点，按整块留
            peak = max(peak, tool_peak) + DEVICE_BLOCK_BYTES
            info = self._device.info()
            if info["lost"]:
                self._lost()
                return CPU_BACKEND_IDENTITY, "device_lost"
            estimate = status.gpu_ms * largest * max(1, len(requirements), color_cost/8, tool_cost) / 1600000
            if (not formal and ((final_w + out_w - 1) // out_w + 1) * ((final_h + out_h - 1) // out_h + 1) > 4096
                    or max(out_w, out_h) > 32768
                    or (out_w + 7) // 8 > info["max_workgroups"] or (out_h + 7) // 8 > info["max_workgroups"]):
                return CPU_BACKEND_IDENTITY, "target_limit"
            if largest * 16 > min(info["max_binding_size"], info["max_buffer_size"]):
                return self._strips(source, graph, order, spec, "target_limit", strips)
            if status.tier == "B" and estimate > 500:
                return CPU_BACKEND_IDENTITY, "submission_limit"
            need = peak + models
            budget = self._budget(info)
            if need <= budget:
                return _Selection(status.identity, "gpu_stage", peak=peak, models=models, one_model=one_model, keep=keep)
            reserved = self._device.reserved_bytes()
            evictable_other = self.routes.evictable_bytes(keep)
            evictable_all = self.routes.evictable_bytes()
            if peak > self._budget(info, info["process_usage"], freed_models=evictable_all):
                return self._strips(source, graph, order, spec, "target_budget", strips)
            if need <= self._budget(info, reserved, freed_models=evictable_other):
                return _Selection(status.identity, "gpu_stage", peak=peak, models=models, one_model=one_model, keep=keep)
            selected = self._strips(source, graph, order, spec, "target_budget", strips)
            if selected[1] == "gpu_strips":
                return selected
            if one_model > 0 and peak + one_model <= self._budget(info, reserved, freed_models=evictable_all):
                return _Selection(status.identity, "gpu_stage_serial", peak=peak, models=models,
                                  one_model=one_model, keep=keep)
            logger.debug("GPU 预算不足 target=%s working_bytes=%s model_bytes=%s budget_bytes=%s",
                         target.size, peak, models, self._budget(info, reserved, freed_models=evictable_all))
            return CPU_BACKEND_IDENTITY, "target_budget"

    def output(self, source, cancelled, resize=None):
        from ..core.image_resize import plan_resize
        from .gpu_enhancement import GpuEnhancement
        if source.gpu_image is None or resize is None or resize.width is None and resize.height is None:
            return source
        plan = plan_resize(source.pixels.shape[1::-1], resize)
        return GpuEnhancement(self, {}, None, cancelled).layout(source, source.gpu_image, plan, alpha=source.alpha is not None)

    def source_capable(self, source):
        spec = source.input_spec
        if spec is None:
            return False
        with self._condition:
            if self._status.state != "ready" or self.settings.engine == "cpu" or spec.qualification not in self._source_ready:
                return False
            from .gpu_source_input import source_peak
            width, height = spec.size
            out_width, out_height = source.pixels.shape[1::-1]
            info = self._device.info()
            peak = source_peak(spec, (out_width, out_height))
            return (not info["lost"] and max(width, height) <= 32768
                and max(spec.nbytes, out_width * height * 16) <= min(info["max_binding_size"], info["max_buffer_size"])
                and 6 * max(width / out_width, height / out_height) <= 4096
                and (peak <= self._budget(info) or peak <= self._reserved_budget()))

    def prepare_source(self, source_input, metadata, context, cancelled):
        from .gpu_source_input import prepare
        return prepare(self, source_input, metadata, context, cancelled)

    def cached_source(self, metadata, context, cancelled):
        from .gpu_source_input import cached_source
        return cached_source(self, metadata, context, cancelled)

    def prepare_strips(self, source_input, metadata, context, cancelled):
        from .gpu_strips import prepare
        return prepare(self, source_input, metadata, context, cancelled)

    def cached_strips(self, metadata, context, cancelled):
        from .gpu_strips import cached
        return cached(self, metadata, context, cancelled)

    @contextmanager
    def strip_rows(self, top, size):
        """这期间算的是整幅（size）里从 top 行起的一条：各步的结果按条区分，坐标按整幅算。"""
        previous = getattr(self._local, "strip", None)
        self._local.strip = top, tuple(size)
        try:
            yield
        finally:
            self._local.strip = previous

    def strip_frame(self):
        strip = getattr(self._local, "strip", None)
        return None if strip is None else (*strip[1], 0, strip[0])

    def keeps_masks(self, nbytes, key):
        """分条时蒙版 key 的整幅权重（nbytes 字节）是否跨帧保留。这一帧里按先问到的先算，
        保留的合计放得进显存缓存额度的一半就保留；同一帧里同一个蒙版再问，答案不变。"""
        frame = getattr(self._local, "frame", None)
        if frame is None:
            return False
        decided = frame.scratch.setdefault("strip.masks.kept", {})
        decision = decided.get(key)
        if decision is None:
            kept = sum(size for size, keep in decided.values() if keep) + nbytes
            decision = decided[key] = nbytes, kept <= self.settings.cache_bytes(frame.budget) // 2
        return decision[1]

    def mask_settled(self, key, match):
        """槽位 key 的蒙版定义是否已经不变：保留着同一定义的那张，或者上一帧就是这个定义。
        定义刚变时（拖羽化、拖形状时每帧都变）这一帧不保留，旧的那张放掉，免得每帧新建、打包一张整幅的；
        停下后的下一帧起再保留。"""
        with self._cache.lock:
            entry = self._cache.get(key)
            if entry is not None and entry.key == match:
                return True
            if entry is not None:
                self._cache.pop(key)
            previous = self._mask_seen.pop(key, None)
            self._mask_seen[key] = match
            while len(self._mask_seen) > MASK_SEEN:
                self._mask_seen.popitem(last=False)
            return previous == match

    def prepare_mask(self, key, size, match, cancelled):
        """分条前先给要保留的蒙版占上整幅那张的显存，之后各条按剩下的显存定行数。"""
        self._mask_entry(self._local.frame, key, size, match, cancelled)

    def _mask_entry(self, frame, key, size, match, cancelled):
        """这一帧里蒙版 key 的整幅那张：先找这一帧的，再找跨帧保留的；没有或定义（match）不同时新建一张。"""
        with self._hold(frame):
            entry = frame.masks.get(key)
            if entry is None or entry.key != match:
                entry = self._cache.recent(key, match)
                if entry is None:
                    # 同一槽位换了定义时旧的那张先放掉，免得新旧两张同时占着显存
                    self._cache.pop(key, None)
        if entry is None:
            width, height = size
            entry = _MaskRows(self._run(frame, lambda: frame.device.empty(-(-width // 4), height, cancelled)), key=match)
        frame.masks[key] = entry
        return entry

    def mask_rows(self, source, key, compute, cancelled, *, rows=None, match=None):
        """分条时一个蒙版这一条的权重。整幅一张跨帧保留，这一条的行算过就直接用，没算过就现算、写进去。
        返回整幅那张，按整幅行号取用；这一帧提交成功后才记下新写好的行。
        rows：(整幅宽, 整幅高, 这一条的起始行)，不给时取 strip_frame()。match：按槽位存时蒙版的定义。
        compute 返回这一条的权重，RenderSource 或 GpuArtifact 都可以。"""
        if rows is None:
            full_w, full_h, _, top = self.strip_frame()
        else:
            full_w, full_h, top = rows
        count = source.pixels.shape[0]
        width = -(-full_w // 4)
        artifact = source.gpu_image
        frame = self._local.frame
        entry = self._mask_entry(frame, key, (full_w, full_h), match, cancelled)
        if not any(first <= top and top + count <= last for first, last in entry.rows):
            weight = compute()
            weight = getattr(weight, "gpu_image", weight).resident.carrier
            target = entry.carrier
            self._run(frame, lambda: frame.device.color_op(frame.device.view(weight, 0, 0, width, count), weight, weight,
                                                           weight, 22, [], [], cancelled, None, (target, top)))
            entry = frame.masks[key] = _MaskRows(target, _merged(entry.rows, (top, top + count)), match)
        return GpuArtifact(GpuResident(entry.carrier, artifact.backend_identity, None, ("gpu.mask.rows", key)),
                           self, artifact.family, artifact.source_path)

    @contextmanager
    def host_memory(self, size, cancelled):
        if cancelled():
            raise CancelledError()
        hold = self.resources.try_working_memory(size)
        if hold is None:
            raise MemoryError("GPU host memory is unavailable")
        try:
            yield hold
        finally:
            hold.close()

    def mask_asset(self, component, source, assets, cancelled):
        from ..core.photo_engine import RenderSource
        from ..core.contracts.execution import current_execution
        with assets.borrow(component["asset"], component["size"], cancelled) as weights:
            import numpy as np
            with self.resources.working_memory(weights.size*12,cancelled):
                with self.compute.borrow(cancelled, threads=1):
                    pixels = np.broadcast_to(weights[..., None], (*weights.shape, 3)).copy()
                    pixels.setflags(write=False)
                mask = RenderSource(pixels, None, "linear32", source.source_path, False,
                    tuple(component["size"]), "linear_srgb", content_identity=("mask-gray16", component["asset"]))
                context = current_execution.get()
                if context is None:
                    raise GpuExecutionError("mask_context", "GPU mask upload requires an execution context")
                return self.upload(mask, replace(context, content_identity=mask.content_identity,
                    target=replace(context.target, size=tuple(component["size"])), is_cancelled=cancelled))

    def lut(self, artifact, digest, assets, cancelled):
        """LUT 在显卡上的图（宽 N、高 N²），按摘要和后端留着，拖滑块和分条时不再转换、上传。"""
        from ..core.filters.lut import gpu_layout
        from ..core.tools.filter import ASSET_TYPE
        key = digest, artifact.backend_identity
        resident = self._luts.recent(key)
        if resident is None:
            packed = gpu_layout(assets.store(ASSET_TYPE).load(digest, cancelled))
            uploaded = self.operate(artifact, "filter.lut", digest, (packed.shape[1], packed.shape[0]),
                lambda device, abort: device.upload_packed(packed, abort), cancelled, input_identity=())
            resident = replace(uploaded.resident, identity=("gpu.lut", digest))
            with self._condition:
                self._luts[key] = resident
                while len(self._luts) > 4:
                    self._luts.pop(next(iter(self._luts)))
        return GpuArtifact(resident, self, artifact.family, artifact.source_path)

    def interop_probe(self, directml_path=None, cancelled=lambda: False):
        with self.borrow(cancelled):
            if self._device is None:
                raise GpuExecutionError("unavailable", "GPU device is unavailable")
            with self.host_memory(4 * MIB, cancelled):
                try:
                    return self._device.interop_probe(directml_path)
                finally:
                    self._device.trim()
                    self._release_scratch()

    def _budget(self, info, reserved=0, *, freed_models=0):
        accounted = max(info["allocated_bytes"], reserved) + self._model_bytes
        dynamic = max(0, info["process_budget"] * 9 // 10 - max(0, info["process_usage"] - accounted))
        return max(0, min(self._status.budget_bytes, dynamic) - max(0, self._model_bytes - freed_models))

    def _reserved_budget(self):
        return self._budget(self._device.info(), self._device.reserved_bytes())

    def _adjust_model_bytes(self, delta):
        with self._condition:
            self._model_bytes = max(0, self._model_bytes + delta)

    def _card_pressure(self, info):
        used = self._card.used() if self._card is not None else None
        return used, info["process_budget"] * 9 // 10

    def _reclaim(self, satisfied, keep=()):
        """按代价由低到高释放显存，任一级满足 satisfied() 即停：
        闲置缓冲 → 闲置 AI 会话 → 帧内保留结果 → 驻留缓存。"""
        if satisfied():
            return True
        self._device.trim()
        if satisfied():
            return True
        if self._model_bytes:
            self.routes.make_room(satisfied, keep)
            if satisfied():
                return True
        with self._cache.lock:
            partial = [key for key, value in self._cache.items()
                       if getattr(value, "partial", False) and value.carrier.nbytes > RETAINED_BYTES]
            for key in partial:
                self._cache.pop(key)
        if partial:
            self._device.trim()
            if satisfied():
                return True
        if self._cache or self._scratch_holds:
            self._cache.clear()
            self._release_scratch()
            self._device.trim()
            return satisfied()
        return False

    def model_device(self):
        from .system_profile import detect_profile
        profile = self._profile or detect_profile()
        self._profile = profile
        adapters = [item for item in profile.adapters if item.directx12 and item.dxgi_index >= 0]
        selected = next((item for item in adapters if item.luid == self._status.device), None)
        selected = selected or max(adapters, key=lambda item: item.dedicated_bytes, default=None)
        return (selected.dxgi_index, selected.luid) if selected is not None else (0, "dxgi:0")

    def create_device_model(self, path, spec, runtime_path, directml_path, cancelled):
        import hashlib
        from .device_model_session import DeviceModelSession, DeviceTensorSession
        from .model_tensor_metadata import input_dimension_names
        from ..core.contracts.gpu import DeviceTensorModelSpec
        started = perf_counter()
        execution = current_execution.get()
        priority = execution.priority if execution is not None else self.compute.scheduling()[0]
        with self.compute.borrow(cancelled, priority=priority, threads=1):
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1 << 20), b""):
                    if cancelled():
                        raise CancelledError()
                    digest.update(chunk)
            identity = digest.hexdigest(), str(runtime_path), self._path(str(runtime_path)), self._path(str(directml_path))
            try:
                dimensions = list(input_dimension_names(path))
            except (OSError, ValueError):
                dimensions = []
        footprint = self.model_footprint(path, spec.input_size)
        memory = footprint + spec.tensor_bytes
        with self.borrow(cancelled, priority=priority):
            if self._device is None or self.snapshot().state != "ready":
                raise GpuExecutionError("model_device", "GPU model device is unavailable")
            if execution is not None and execution.backend_identity != self.snapshot().identity:
                raise GpuExecutionError("device_changed", "GPU model request belongs to a retired device")
            device = self._device
            budget = self._budget(device.info())
            if not (device.info()["allocated_bytes"] + memory <= budget
                    and (self._status.tier != "B" or self._host_available() >= memory * 2)):
                self._reclaim(lambda: (device.info()["allocated_bytes"] + memory <= self._reserved_budget()
                                       and (self._status.tier != "B" or self._host_available() >= memory * 2)))
                budget = self._reserved_budget()
            if device.info()["allocated_bytes"] + memory > budget:
                raise GpuExecutionError("memory_pressure", "GPU model exceeds device budget")
            device.configure(budget, self._idle_limit(budget))
            held = None
            before = self._model_usage()
            try:
                if self._status.tier == "B":
                    held = self.resources.try_hold_memory(memory)
                with self.host_memory(path.stat().st_size * 2, cancelled):
                    if isinstance(spec, DeviceTensorModelSpec):
                        model = device.create_tensor_model(str(runtime_path), str(directml_path), str(path), spec.input_size,
                            [list(shape) for shape in spec.output_shapes], spec.channels, spec.layout == "nchw",
                            spec.input_colorspace == "srgb" and spec.source_colorspace == "linear_srgb", spec.scale, spec.bias,
                            input_dimensions=dimensions)
                    else:
                        model = device.create_model(str(runtime_path), str(directml_path), str(path), spec.input_size,
                            spec.output_size, spec.channels, spec.layout == "nchw",
                            spec.input_colorspace == "srgb" and spec.source_colorspace == "linear_srgb",
                            spec.output_colorspace == "srgb" and spec.destination_colorspace == "linear_srgb", spec.scale, spec.bias,
                            input_dimensions=dimensions)
                if cancelled():
                    model.close()
                    raise CancelledError()
                session_type = DeviceTensorSession if isinstance(spec, DeviceTensorModelSpec) else DeviceModelSession
                result = session_type(self, model, spec, identity, held)
                result._weights, result._footprint = max(0, self._model_usage() - before), self._footprint_key(path, spec.input_size)
                result._budget_bytes = footprint
                with self._condition:
                    self._model_bytes += result._budget_bytes
                    self._device_models.add(result)
                held = None
                timer = getattr(self._local, "session_timer", None)
                if timer is not None:
                    timer.append(perf_counter() - started)
                return result
            except CancelledError:
                raise
            except Exception as reason:
                if execution is not None and execution.engine == "gpu":
                    self.failed(reason, self.family(execution.source_path, execution.workflow_identity, display_target.get()))
                code = reason.args[0] if reason.args else "model_execution"
                raise GpuExecutionError(str(code), str(reason)) from reason
            finally:
                if held is not None:
                    held.close()

    def release_device_model(self, session):
        with self._condition:
            self._model_bytes = max(0, self._model_bytes - session._budget_bytes)
            session._budget_bytes = 0
            self._device_models.discard(session)

    @staticmethod
    def _footprint_key(path, input_size):
        return f"{os.path.basename(path)}:{os.stat(path).st_size}:{input_size[0]}x{input_size[1]}"

    def model_footprint(self, path, input_size):
        """一个模型会话建好并推理过后常驻的显存：权重加 DirectML 留着的显存池。没量过时按文件大小×5 + 1 GiB 估。"""
        try:
            key, size = self._footprint_key(path, input_size), os.stat(path).st_size
        except OSError:
            return 0
        with self._condition:
            return self._footprints.get(key, size * 5 + 1024 * MIB)

    def _model_usage(self):
        """进程显存里不归 wgpu 管的部分，主要是 DirectML 的权重和显存池。"""
        return self._device.info()["process_usage"] - self._device.reserved_bytes()

    def measure_model(self, session, run):
        """会话第一次推理前后各读一次，量出 DirectML 留下的显存池，连同权重记成它的占用，并存盘给下次用。"""
        if session._footprint is None:
            return run()
        before = self._model_usage()
        result = run()
        footprint = session._weights + max(0, self._model_usage() - before)
        save = None
        with self._condition:
            key, session._footprint = session._footprint, None
            if session._budget_bytes:
                self._model_bytes = max(0, self._model_bytes + footprint - session._budget_bytes)
                session._budget_bytes = footprint
            if self._footprints.get(key) != footprint:
                self._footprints[key] = footprint
                save = self._qualification_key, dict(self._footprints)
        if save is not None:
            from .gpu_qualification import store_footprints
            store_footprints(*save)
        logger.debug("GPU 模型会话显存 model=%s weights_bytes=%s footprint_bytes=%s", key, session._weights, footprint)
        return result

    def _relieve(self):
        """跑完后整卡已用显存仍过线时，从最久没用的闲置会话放起，放到线下为止。"""
        if not self._model_bytes:
            return
        from .gpu_color import DEVICE_BLOCK_BYTES
        info = self._device.info()
        used, line = self._card_pressure(info)
        external = max(0, used - info["process_usage"]) if used is not None else 0

        def below():
            now = self._device.info()
            return now["process_usage"] + external <= now["process_budget"] * 9 // 10 - DEVICE_BLOCK_BYTES

        if not below():
            self.routes.make_room(below)
            logger.debug("GPU 显存过线，放掉最久没用的模型会话 line_bytes=%s card_used=%s process_usage=%s model_bytes=%s",
                         line - DEVICE_BLOCK_BYTES, used, self._device.info()["process_usage"], self._model_bytes)

    @contextmanager
    def model_operation(self, device, cancelled=lambda: False, *, memory_bytes=0, priority=0):
        with self.borrow(cancelled, priority=priority):
            charge = device == self._status.device and self._device is not None
            registered = False
            try:
                if charge:
                    info = self._device.info()
                    budget = self._budget(info)
                    if info["allocated_bytes"] + memory_bytes > budget:
                        self._cache.clear()
                        self._device.trim()
                        self._release_scratch()
                    if self._device.info()["allocated_bytes"] + memory_bytes > budget:
                        raise GpuExecutionError("memory_pressure", "GPU model exceeds device budget")
                    self._adjust_model_bytes(memory_bytes)
                    registered = True
                    self._device.configure(max(0, budget - memory_bytes), 0)
                with self.host_memory(memory_bytes if charge and self._status.tier == "B" else 0, cancelled):
                    yield
            finally:
                if registered:
                    self._adjust_model_bytes(-memory_bytes)

    def _native_call(self, operation, prepare=lambda: None):
        for attempt in range(2):
            try:
                prepare()
                return operation()
            except Exception as reason:
                pressure = isinstance(reason, MemoryError) or bool(reason.args and reason.args[0] == "memory_pressure")
                if attempt or not pressure:
                    raise
                info = self._device.info()
                logger.debug("GPU 显存不足，清空驻留缓存后重试 cache_bytes=%s allocated_bytes=%s process_usage=%s "
                             "process_budget=%s", self._cache.nbytes, info["allocated_bytes"], info["process_usage"],
                             info["process_budget"])
                self._cache.clear()
                self._device.flush()
                self._device.trim()
                self._release_scratch()
                self.routes.trim_models()
                info = self._device.info()
                budget = self._budget(info)
                self._device.configure(budget, self._idle_limit(budget))

    def _idle_limit(self, budget):
        """释放的缓冲留多少给下一帧复用。最多留预算的 1/4（驻留缓存设得更小时按缓存大小）。
        整卡已用（含其他程序）去掉这些闲置，再给下一帧留出同样的 1/4，剩下的才能留：
        整卡超过系统给本进程预算的九成就开始换页，一帧慢几倍。读不到整卡占用时只留 64 MiB 以内。
        某一段第一次出现或估算要的显存比上次多（切到完整预览、开美颜、换更大的图）时，下一帧要的远不止 1/4，
        到下一次准入之前也只留 64 MiB 以内：多留的闲置会把整卡顶过线，系统把一块常驻的整幅缓冲挪进共享内存，
        之后每帧来回搬。"""
        device = self._device
        if self._status.tier == "B" or device is None:
            return 0
        limit = min(budget // 4, self.settings.cache_bytes(budget))
        info = device.info()
        used, line = self._card_pressure(info)
        if used is None:
            return min(64 * MIB, budget // 16, limit)
        value = max(0, min(limit, line - (used - info["idle_bytes"]) - budget // 4))
        return min(value, 64 * MIB) if self._growing else value

    def _failed_reason(self, family):
        failure = self._failed.get(family)
        if failure is None:
            return None
        reason, threshold = failure
        recovered = (self._host_available() >= threshold[1] if isinstance(threshold, tuple) else
                     threshold is not None and self._device is not None and self._budget(self._device.info()) >= threshold)
        if recovered:
            self._failed.pop(family)
            return None
        return reason

    def _failure(self, family, reason, *, retry_budget=None):
        if reason == "memory_pressure" and retry_budget is None and self._device is not None:
            budget = self._budget(self._device.info())
            retry_budget = budget + max(16 * MIB, budget // 10)
        elif reason == "system_memory_pressure":
            available = self._host_available()
            retry_budget = "system", available + max(16 * MIB, available // 10)
        self._failed[family] = reason, retry_budget
        self._failed.move_to_end(family)
        while len(self._failed) > 128:
            self._failed.popitem(last=False)

    def _host_available(self):
        usage = self.resources.usage()
        return max(0, self.resources.policy.memory_bytes - usage["bytes"] - usage["reserved_bytes"])

    @contextmanager
    def borrow(self, cancelled, *, priority=0):
        if self._holder == get_ident():
            yield
            return
        token = object()
        created = monotonic()
        with self.compute.suspend(cancelled):
            with self._condition:
                self._waiting[token] = priority, created
                try:
                    while self._busy or token != min(self._waiting,
                            key=lambda item: queue_order(*self._waiting[item], monotonic())):
                        if self._closed or cancelled():
                            raise CancelledError()
                        self._condition.wait(0.05)
                    if self._closed or cancelled():
                        raise CancelledError()
                    self._busy, self._holder = True, get_ident()
                finally:
                    self._waiting.pop(token, None)
            try:
                yield
            finally:
                with self._condition:
                    self._busy, self._holder = False, None
                    self._condition.notify_all()

    @contextmanager
    def _hold(self, frame):
        with self._condition:
            fast = not self._busy and not self._waiting and self._device is frame.device
            if fast:
                self._busy, self._holder = True, get_ident()
        if not fast:
            with self.borrow(frame.cancelled, priority=frame.priority):
                if self._device is not frame.device:
                    raise GpuExecutionError("device_changed", "GPU selection changed", frame.family)
                yield
            return
        try:
            yield
        finally:
            with self._condition:
                self._busy, self._holder = False, None
                if self._waiting:
                    self._condition.notify_all()

    @contextmanager
    def frame(self, identity, cancelled, family=None, *, admission=None):
        current = getattr(self._local, "frame", None)
        if current is not None:
            if current.identity != identity:
                raise GpuExecutionError("device_changed", "GPU frame belongs to another device", family)
            current.family = current.family or family
            yield current
            return
        context = current_execution.get()
        priority = getattr(cancelled, "priority", context.priority if context is not None else self.compute.scheduling()[0])
        selected_reason = admission[1] if admission is not None else ""
        with self.borrow(cancelled, priority=priority):
            try:
                if self.snapshot().identity != identity:
                    raise GpuExecutionError("device_changed", "GPU selection changed", family)
                device = self._device
                budget = self._budget(device.info())
                if isinstance(admission, _Selection) and admission.peak > 0:
                    key = context.stage_id if context is not None else None
                    previous = self._stage_peaks.get(key)
                    if len(self._stage_peaks) >= 256:
                        self._stage_peaks.clear()
                    self._stage_peaks[key] = admission.peak
                    self._growing = previous is None or admission.peak > previous
                    need = admission.peak + (admission.one_model if selected_reason == "gpu_stage_serial" else admission.models)
                    keep = () if selected_reason == "gpu_stage_serial" else admission.keep
                    if need > budget:
                        ok = self._reclaim(lambda: need <= self._reserved_budget(), keep)
                        if not ok and selected_reason == "gpu_stage" and admission.one_model > 0:
                            selected_reason = "gpu_stage_serial"
                            serial_need = admission.peak + admission.one_model
                            ok = self._reclaim(lambda: serial_need <= self._reserved_budget())
                        if not ok:
                            raise GpuExecutionError("target_budget", "GPU stage admission changed", family)
                        budget = self._reserved_budget()
                self._trim(budget)
                device.configure(budget, self._idle_limit(budget), 500 if self._status.tier == "B" else 0)
            except (CancelledError, InterruptedError):
                raise CancelledError() from None
            except Exception as reason:
                if family is None:
                    raise
                self.failed(reason, family)
        frame = _Frame(identity, device, budget, cancelled, priority, family, selected_reason)
        self._local.frame = frame
        try:
            yield frame
            # 帧内结果先放掉：旋转行块的计算函数引用着这一帧，不清掉会成环，显存要等垃圾回收才还
            frame.scratch.clear()
            with self._hold(frame):
                self._run(frame, lambda: self._share() or device.flush(cancelled))
                for key, resident in frame.stable:
                    self._cache[key] = resident
                for key, entry in frame.masks.items():
                    self._cache[key] = entry
                self._relieve()
                if frame.stable or frame.masks:
                    budget = self._budget(device.info())
                    self._trim(budget)
                    device.configure(budget, self._idle_limit(budget), 500 if self._status.tier == "B" else 0)
        except BaseException:
            frame.scratch.clear()
            device.discard()
            raise
        finally:
            self._local.frame = None

    def _run(self, frame, operation):
        try:
            return self._native_call(operation)
        except (CancelledError, InterruptedError):
            raise CancelledError() from None
        except GpuExecutionError:
            raise
        except Exception as reason:
            self.failed(reason, frame.family)

    def _share(self):
        if self._status.tier == "B":
            allocated = self._device.usage()[0]
            if allocated > self._scratch_bytes:
                self._scratch_holds.append(self.resources.try_hold_memory(allocated - self._scratch_bytes))
                self._scratch_bytes = allocated

    def checkpoint(self, slot, key, identity, cancelled):
        with self.borrow(cancelled):
            entry = self._cache.recent(slot, key)
            if entry is None or entry.output.backend_identity != identity:
                return None
            logger.debug("GPU 节点结果命中 node=%s", slot[2])
            return entry.output

    def keep(self, slot, key, output, cancelled):
        if output.gpu_image is None or output.gpu_image.resident.carrier is None:
            return
        with self.borrow(cancelled):
            if self._status.identity == output.backend_identity:
                self._cache[slot] = _Checkpoint(output.gpu_image.resident.carrier, key,
                                                replace(output, execution_ownership=None))

    def retained(self, slot, key):
        """帧内取用按槽位保留的结果；没有或键不同时为 None。"""
        frame = getattr(self._local, "frame", None)
        if frame is None:
            return None
        with self._hold(frame):
            entry = self._cache.recent(slot, key)
            return None if entry is None else entry.output

    def retain(self, slot, key, artifact, output):
        """登记一份帧内结果：这一帧提交成功后按槽位保留，替换该槽位原有的一份。"""
        frame = getattr(self._local, "frame", None)
        if frame is None:
            return
        # 单份上限随显存缓存额度放宽：额度 2 GiB 时为 64 MiB，容得下原尺寸下最大的人脸区域（400 万像素）
        limit = max(RETAINED_BYTES, self.settings.cache_bytes(frame.budget) // 32)
        if artifact.resident.carrier.nbytes <= limit:
            frame.stable.append((slot, _Checkpoint(artifact.resident.carrier, key, output, partial=True)))

    def operate(self, artifact, name, identity, size, operation, cancelled, *, view=False, input_identity=None):
        frame = getattr(self._local, "frame", None)
        if frame is None or frame.identity != artifact.backend_identity:
            with self.frame(artifact.backend_identity, cancelled, artifact.family):
                return self.operate(artifact, name, identity, size, operation, cancelled, view=view,
                                    input_identity=input_identity)
        frame.family = frame.family or artifact.family
        incoming = artifact.resident.identity if input_identity is None else input_identity
        strip = getattr(self._local, "strip", None)
        if strip is not None:
            identity = identity, ("gpu.frame", *strip)
        key = artifact.source_path, name, incoming, identity, tuple(size)
        try:
            hash(key)
        except TypeError:
            key = artifact.source_path, name, self._stages.key("gpu.operation", (incoming, identity, tuple(size))), incoming
        resident = frame.results.get(key)
        if resident is None:
            stable = name.startswith(STABLE_STAGES) and not _frame_bound(key)
            with self._hold(frame):
                resident = self._cache.recent(key) if stable else None
                if resident is None:
                    carrier = self._run(frame, lambda: operation(frame.device, cancelled))
                    resident = GpuResident(carrier, artifact.backend_identity,
                        artifact.resident.shared_memory if view else None,
                        ("gpu.stage" if stable else "gpu.frame", next(self._serial)))
                    if stable:
                        frame.stable.append((key, resident))
            frame.results[key] = resident
        return GpuArtifact(resident, self, artifact.family, artifact.source_path)

    def _linear_lease(self, artifact, bounds, cancelled):
        context = current_execution.get()
        if context is not None and context.engine == "gpu":
            with self._condition:
                self._failure(artifact.family, "host_boundary")
            raise GpuExecutionError("host_boundary", "GPU chain requested host pixels", artifact.family)
        if artifact.patches:
            artifact = self.resolve(artifact, cancelled, bounds)
            bounds = (0, 0, *artifact.resident.carrier.size)
        key = self._stages.key("gpu.linear_readback", (artifact.backend_identity, artifact.resident.identity, bounds))
        def load(abandoned):
            with self.frame(artifact.backend_identity, abandoned, artifact.family) as frame, self._hold(frame):
                try:
                    left, top, right, bottom = bounds
                    width, height = right-left, bottom-top
                    if left < 0 or top < 0 or width <= 0 or height <= 0 or right > artifact.resident.carrier.size[0] or bottom > artifact.resident.carrier.size[1]:
                        raise ValueError("GPU 读取范围无效")
                    count = width * height * 16
                    device = frame.device
                    with self.host_memory(count * (3 if self._status.tier == "B" else 2), abandoned):
                        result = self._native_call(lambda: device.read_region(artifact.resident.carrier,
                            left, top, width, height, abandoned), lambda: self._prepare(count))
                    result.setflags(write=False)
                    logger.debug("执行交接 stage=%s direction=gpu_to_cpu bounds=%s readback_bytes=%s",
                        context.stage_id if context is not None else "", bounds, count)
                    return result
                except (CancelledError, InterruptedError):
                    raise CancelledError() from None
                except Exception as reason:
                    self.failed(reason, artifact.family)
                finally:
                    self._finish_readback()
        priority = context.priority if context is not None else self.compute.scheduling()[0]
        return self._stages.acquire(key, load, cancelled, priority, retain=False)

    def read_region(self, artifact, bounds, cancelled):
        lease = self._linear_lease(artifact, bounds, cancelled)
        try:
            return lease.value
        finally:
            lease.close()

    def face_metadata(self, artifact, cancelled, *, final=False):
        width, height = artifact.resident.carrier.size
        if ((width > 2 or height > 60) and not (final is True and width == 486 and height <= 50)
                and not (final == "region" and width <= 8192 and height <= 8192)):
            raise GpuExecutionError("face_metadata", "Face metadata readback exceeds its boundary")
        with self.frame(artifact.backend_identity, cancelled, artifact.family) as frame, self._hold(frame):
            try:
                count = width*height*16
                with self.host_memory(count*2,cancelled):
                    result = self._native_call(lambda:frame.device.read_region(artifact.resident.carrier,0,0,width,height,cancelled),
                        lambda: self._prepare(count))
                result.setflags(write=False)
                return result
            except (CancelledError, InterruptedError):
                raise CancelledError() from None
            except Exception as reason:
                self.failed(reason,artifact.family)
            finally:
                self._finish_readback()

    def _prepare(self, count):
        if self._status.tier == "B":
            allocated = self._device.usage()[0] + count
            if allocated > self._scratch_bytes:
                self._scratch_holds.append(self.resources.try_hold_memory(allocated - self._scratch_bytes))
                self._scratch_bytes = allocated

    def face_input(self, artifact, bounds, size, cancelled):
        import numpy as np
        from .gpu_faces import FaceGeometry
        small = FaceGeometry(self, ("face.detection_input", bounds, size)).op(
            artifact, 0, size, cancelled, args=bounds)
        rgba = self.face_metadata(small, cancelled, final="region")
        return np.rint(rgba[..., :3] * 255).astype(np.uint8)

    def materialize(self, artifact, source, cancelled):
        from ..core.execution_memo import ResourceOwner
        width, height = artifact.resident.carrier.size
        lease = self._linear_lease(artifact, (0, 0, width, height), cancelled)
        try:
            rgba = lease.value
            result = replace(source, pixels=rgba[..., :3], alpha=None if source.alpha is None else rgba[..., 3],
                gpu_image=None, backend_identity=artifact.backend_identity, execution_ownership=ResourceOwner((lease,)))
            lease = None
            return result
        finally:
            if lease is not None:
                lease.close()

    def resolve(self, artifact, cancelled, bounds=None):
        if not artifact.patches and bounds is None:
            return artifact
        from .gpu_strips import StripPlan
        if isinstance(artifact.service, StripPlan):
            return artifact.service.resolve_region(artifact, bounds, cancelled)
        from ..core.photo_engine import RenderSource
        from ..core.contracts.gpu import DevicePixels
        from .gpu_geometry import GpuGeometry
        width, height = artifact.resident.carrier.size
        bounds = bounds or (0, 0, width, height)
        left, top, right, bottom = bounds
        base = replace(artifact, patches=())
        pixels = DevicePixels((height, width, 3))
        source = RenderSource(pixels, DevicePixels((height, width)), "linear32", artifact.source_path, False,
                              (width, height), "linear_srgb", gpu_image=base, backend_identity=base.backend_identity)
        geometry = GpuGeometry(self)
        key = artifact.backend_identity, artifact.resident.identity, bounds
        source = geometry.view(source, bounds, key, cancelled, formal_size=(right-left, bottom-top))
        for patch in artifact.patches:
            pl, pt, pr, pb = patch.bounds
            x0, y0, x1, y1 = max(left, pl), max(top, pt), min(right, pr), min(bottom, pb)
            if x0 >= x1 or y0 >= y1:
                continue
            patch_source = RenderSource(DevicePixels((pb-pt, pr-pl, 3)), DevicePixels((pb-pt, pr-pl)), "linear32",
                artifact.source_path, False, patch.reference_size, "linear_srgb", gpu_image=patch.artifact,
                backend_identity=patch.artifact.backend_identity)
            cropped = geometry.view(patch_source, (x0-pl, y0-pt, x1-pl, y1-pt), patch.identity, cancelled)
            source = geometry.compose(source, cropped.gpu_image, (x0-left, y0-top, x1-left, y1-top),
                (key, patch.identity), cancelled, has_alpha=patch.has_alpha)
            key = key, patch.identity, patch.has_alpha
        return source.gpu_image

    def _trim(self, budget, path=None):
        limit = self.settings.cache_bytes(budget) - self._luts.nbytes
        with self._cache.lock:
            if self._cache.nbytes > limit:
                count, nbytes = len(self._cache), self._cache.nbytes
                for key in [key for key in self._cache if key[0] not in self._window] + list(self._cache):
                    if self._cache.nbytes <= limit:
                        break
                    self._cache.pop(key)
                if limit < self.settings.cache_bytes(self._status.budget_bytes):
                    logger.debug("GPU 显存余量不足，驻留缓存缩小 limit_bytes=%s budget_bytes=%s entries=%s freed_bytes=%s",
                                 limit, budget, count - len(self._cache), nbytes - self._cache.nbytes)
        if path is not None and self._window and path not in self._window:
            return False
        return limit > 0

    def upload(self, source, context):
        spec = display_target.get()
        family = self.family(source.source_path, context.workflow_identity, spec)
        key = self._stages.key("gpu.upload", self._input_key(source, context))
        def load(abandoned):
            return self._upload_resident(source, replace(context, is_cancelled=abandoned,
                priority=getattr(abandoned, "priority", context.priority)))
        lease = self._stages.acquire(key, load, context.is_cancelled, context.priority, retain=False, optional=True)
        try:
            return GpuArtifact(lease.value, self, family, source.source_path)
        finally:
            lease.close()

    @staticmethod
    def _input_key(source, context):
        target = replace(context.target, size=source.pixels.shape[1::-1], reference_size=source.orig_size,
            proxy=source.is_proxy, alpha=source.alpha is not None, colorspace=source.colorspace,
            dtype=str(source.pixels.dtype), white_point=source.white_point, gamut=source.gamut,
            color_pipeline=source.color_pipeline, output_adapter="gpu-rgba32")
        return (source.source_path, context.content_identity, source.result_identity or context.input_identity,
                source.backend_identity, target, context.backend_identity)

    def _upload_resident(self, source, context):
        spec = display_target.get()
        family = self.family(source.source_path, context.workflow_identity, spec)
        key = self._input_key(source, context)
        cancelled = context.is_cancelled
        window_generation = self._window_generation
        background = lambda: (context.priority() if callable(context.priority) else context.priority) >= 2
        aborted = lambda: cancelled() or (background() and window_generation != self._window_generation
                                         and source.source_path not in self._window)
        with self.borrow(aborted, priority=context.priority):
            try:
                device = self._device
                if device is None or self.snapshot().identity != context.backend_identity:
                    raise GpuExecutionError("device_changed", "GPU selection changed", family)
                info = device.info()
                budget = self._budget(info)
                if not background() and (not self._window or self._window[0] != source.source_path):
                    self.set_window((source.source_path, *(path for path in self._window if path != source.source_path))[:4])
                retain = self._trim(budget, source.source_path)
                device.configure(budget, self._idle_limit(budget))
                resident = self._cache.recent(key)
                if resident is not None:
                    logger.debug("GPU 内容命中 source=%s bytes=%s", source.source_path, resident.carrier.nbytes)
                else:
                    shared = None
                    try:
                        size = source.pixels.shape[0] * source.pixels.shape[1] * 16
                        if self._status.tier == "B":
                            shared = self.resources.try_hold_memory(size)
                        with self.host_memory(size * 2, aborted):
                            import numpy as np
                            with self.compute.borrow(aborted, priority=context.priority, threads=1):
                                height, width = source.pixels.shape[:2]
                                packed = np.empty((height, width, 4), np.float32)
                                for top in range(0, height, 64):
                                    if aborted():
                                        raise CancelledError()
                                    stop = min(top + 64, height)
                                    packed[top:stop, :, :3] = source.pixels[top:stop]
                                    packed[top:stop, :, 3] = 1 if source.alpha is None else source.alpha[top:stop]
                                packed.setflags(write=False)
                            image = self._native_call(lambda: device.upload_packed(packed, aborted))
                        resident = GpuResident(image, context.backend_identity, shared, self._stages.key("gpu.input", key))
                        shared = None
                    finally:
                        if shared is not None:
                            shared.close()
                    if aborted():
                        raise CancelledError()
                    if retain and (not background() or source.source_path in self._window):
                        self._cache[key] = resident
                        self._trim(budget)
                return resident
            except CancelledError:
                raise
            except InterruptedError:
                raise CancelledError() from None
            except Exception as reason:
                self.failed(reason, family)

    def failed(self, reason, family):
        code = ("system_memory_pressure" if isinstance(reason, MemoryError) else reason.code if isinstance(reason, GpuExecutionError)
                else str(reason.args[0]) if reason.args else "execution_failed")
        with self._condition:
            self._failure(family, code)
            self._cache.clear()
            if code == "device_lost":
                self._lost()
        logger.debug("GPU 尝试结束 code=%s family=%s", code, family)
        if self._device is not None:
            self._device.trim()
        self._release_scratch()
        raise GpuExecutionError(code, str(reason), family) from reason

    def _lost(self):
        if self._closed or self._session_lost:
            return
        self._cache.clear()
        self._status = replace(self._status, state="lost", tier="C", reason="device_lost")
        self._session_lost = True
        self._submit(self._retire)

    def display(self, artifact, size, cancelled, region=None):
        """显示用 RGBA8。size 是整个显示帧的大小；region 为 (left, top, right, bottom) 时只读回显示帧里这一块。"""
        if artifact.patches:
            with self.frame(artifact.backend_identity, cancelled, artifact.family):
                artifact = self.resolve(artifact, cancelled)
        context = current_execution.get()
        priority = context.priority if context is not None else self.compute.scheduling()[0]
        key = self._stages.key("gpu.readback", (artifact.backend_identity, artifact.resident.identity, size, region))
        lease = self._stages.acquire(key, lambda abandoned: self._display(artifact, size, abandoned, region),
                                     cancelled, priority, retain=False, optional=True)
        try:
            return lease.value
        finally:
            lease.close()

    def _display(self, artifact, size, cancelled, region=None):
        started = monotonic()
        with self.frame(artifact.backend_identity, cancelled, artifact.family) as frame, self._hold(frame):
            try:
                left, top, right, bottom = region or (0, 0, *size)
                count = (right - left) * (bottom - top) * 4
                carrier = artifact.resident.carrier
                with self.host_memory(count if self._status.tier == "B" else 0, cancelled):
                    rgba = self._native_call(lambda: frame.device.display(carrier, *size, cancelled, region),
                        lambda: self._prepare(count))
                rgba.setflags(write=False)
                logger.debug("GPU 显示完成 device=%s event=%s readback_bytes=%s duration_ms=%.1f",
                    artifact.backend_identity[2], frame.device.usage()[1], count, (monotonic() - started) * 1000)
                return rgba
            except CancelledError:
                raise
            except InterruptedError:
                raise CancelledError() from None
            except Exception as reason:
                self.failed(reason, artifact.family)
            finally:
                self._finish_readback()

    def _finish_readback(self):
        if self.settings.cache == "off":
            if self._device is not None:
                self._device.trim()
            self._release_scratch()

    def set_window(self, paths):
        with self._condition:
            paths = tuple(paths[:4])
            if paths == self._window:
                return
            self._window, self._window_generation = paths, self._window_generation + 1
            with self._cache.lock:
                for key in tuple(self._cache):
                    if key[0] not in paths:
                        self._cache.pop(key)

    def _release_scratch(self):
        holds, self._scratch_holds = self._scratch_holds, []
        self._scratch_bytes = 0
        for hold in holds:
            hold.close()

    def close(self):
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._generation += 1
            self._tasks.clear()
            self._cache.clear()
            card, self._card = self._card, None
            self._status = GpuStatus(state="disabled", reason="closed", generation=self._generation)
            self._condition.notify_all()
        if card is not None:
            card.close()


